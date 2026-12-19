"""frame_renderer.py — Runtime Frame 的物理交付（IBus host + Panel Protocol）。

ADR-0013 四分法：libauri 拥有 WHAT 与逻辑呈现面（含 ``AURI_PREEDIT_SURFACE_*``）；
本模块只做物理交付与宿主适配（拷出、epoch/frame_id、pending commit、按位交付
Host/Panel、Panel Show/Hide）。不得发明或改写产品路由语义。

``set_host_preedit_capable`` 仅是 IBus 写入安全阀：Frame 已置 HOST 但宿主无
PREEDIT_TEXT 时 fail closed，不得当作产品路由（WI-P2-1d）。

候选、辅助行只经 :class:`~auri.panel.presenter.CandidatePresenter` 呈现；IBus
LookupTable 与 auxiliary text 不得调用（docs/architecture/ui-native-panel.md §2）。
"""

from __future__ import annotations

import ctypes
import logging
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from gi.repository import GLib, IBus

from auri.abi import types as ffi_safe
from auri.abi.utils import (
    CopiedProjection,
    _iter_strided,
    copy_projection,
    resolve_preedit_surfaces,
)
from auri.domain.utf8_window import byte_to_char_offset_clamped
from auri.adapters import continuation_telemetry
from auri.adapters.config_monitor import panel_style_pref
from auri.panel.client import get_client
from auri.panel.presenter import NO_HIGHLIGHT, CandidateItem, CandidatePresenter
from auri.panel.protocol import (
    BADGE_CLOUD,
    BADGE_NEURAL,
    BADGE_NONE,
    BADGE_USER,
    Preedit,
    PreeditSpan,
    SYMBOL_NAV_CLOSE,
    UserSelectSymbol,
    UserSymbolNav,
)
from auri.panel.symbol_pad import SymbolPadController
from auri.abi.types import (
    AURI_CANDIDATE_BASELINE_SIZE,
    AURI_EXEC_CONTINUATION_REQUESTING,
    AURI_PREEDIT_SURFACE_HOST,
    AURI_PREEDIT_SURFACE_PANEL_AUX,
    AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
    AURI_ERR_INVALID_ARG,
    AURI_ERR_INVALID_SESSION,
    AURI_ERR_STALE,
    AURI_SPAN_BASELINE_SIZE,
    AURI_SPAN_STYLE_DIM,
    AURI_SUCCESS,
    auri_candidate_t,
    auri_span_t,
    auri_string_t,
    safe_auri_output,
    string_to_py,
)
from auri.domain.timing import debug_timing_enabled, emit_timing, emit_timing_always

logger = logging.getLogger(__name__)

# 焦点抖动 / 会话销毁时常见：观察帧带回错误码且无可画投影，不应刷 WARNING。
_EXPECTED_FRAME_ERRORS = frozenset(
    (
        AURI_ERR_INVALID_SESSION,
        AURI_ERR_INVALID_ARG,
        AURI_ERR_STALE,
    )
)


def _resolve_surface_origin(client: str) -> tuple[int, int] | None:
    """热路径 / W0 peek：只读缓存与 X11 旁路，绝不打 AT-SPI IPC。"""
    from auri.adapters.atspi_geometry import resolve_surface_origin
    from auri.adapters.x11_surface_origin import resolve_im_surface_origin

    return resolve_surface_origin(client) or resolve_im_surface_origin(client)


def _refresh_surface_origin(client: str) -> tuple[int, int] | None:
    """Focus warm / W0 arm 各一次：缓存未命中时重读焦点 frame。"""
    from auri.adapters.atspi_geometry import refresh_focus_origin

    return refresh_focus_origin(client) or _resolve_surface_origin(client)


def _resolve_caret_rect(client: str) -> tuple[int, int, int, int] | None:
    from auri.adapters.atspi_geometry import resolve_caret_rect

    return resolve_caret_rect(client)


def _invalidate_origin_cache() -> None:
    """轮询只丢掉 X11 短缓存。AT-SPI 窗口原点在焦点切换前一直有效。"""
    from auri.adapters.x11_surface_origin import clear_origin_cache as clear_x11_cache

    clear_x11_cache()


def _legacy_paren_reading(reading: str) -> bool:
    """旧帧整段括号读音不得嵌进候选 text。"""
    if len(reading) < 2:
        return False
    return (reading.startswith("(") and reading.endswith(")")) or (
        reading.startswith("（") and reading.endswith("）")
    )


def _inline_annotated_reading(reading: str) -> bool:
    """引擎已嵌好的「随(suí)时」：含汉字，不是整段括号/纯拼音。"""
    if not reading or _legacy_paren_reading(reading):
        return False
    return any("\u4e00" <= ch <= "\u9fff" for ch in reading)


def _display_candidate_text(text: str, reading: str) -> str:
    """内嵌「随(suí)时」当候选文案；紧凑拼音与旧整段括号保持词条本身。"""
    reading = (reading or "").strip()
    if _inline_annotated_reading(reading):
        return reading
    return text


def _unpack_candidate_row(row: tuple) -> tuple[str, str, str, int]:
    """CopiedProjection 候选行：`(text, label, reading[, match_quality])`。"""
    text, label, reading, *rest = row
    quality = int(rest[0]) if rest else 0
    return text, label, reading, quality


class IBusFrameRenderer:
    """Paints Runtime frames: preedit/commit on IBus, candidates on the panel."""

    def __init__(
        self,
        engine,
        session: Any = None,
        presenter: CandidatePresenter | None = None,
    ):
        self._engine = engine
        # 由 EngineController 在构造完成后注入（避免循环依赖）
        self._session = session
        self._frame_hook = None  # callable(copied) | None — set by Controller
        # Render mirror：上一帧是否画出了候选。供 Q `is_candidate_popup_open`，不是「是否在组合」。
        self._popup_open = False
        self._ready_idle = False
        self._presenter = presenter or CandidatePresenter(
            get_client(),
            self._on_panel_select,
            self._on_panel_page,
            resolve_surface_origin=_resolve_surface_origin,
            refresh_surface_origin=_refresh_surface_origin,
            resolve_caret_rect=_resolve_caret_rect,
            invalidate_origin_cache=_invalidate_origin_cache,
            on_action=self._on_panel_action,
            on_select_suggestion=self._on_panel_select_suggestion,
        )
        self._symbol_pad = SymbolPadController()
        # 必须强引用：PanelClient 只 weakref owner，临时对象会在 show 返回后被回收，
        # 随后 UserSelectSymbol / UserSymbolNav 全部因 owner is None 被丢弃。
        self._symbol_owner = self._make_symbol_owner()
        # SymbolPad 只在没有组合时打开（快捷键 / 托盘），不替用户决定候选、不碰组合；
        # 符号经 commit_text 插入光标处。
        self._composing = False
        self._secret = False
        # focus token 镜像；与 presenter 同步，用于跳过同 token 的 origin 重 warm。
        self._focus_token: tuple[str, str] = ("", "")
        self._candidate_actions: (
            tuple[Callable[[int], None], Callable[[int], None]] | None
        ) = None
        self._suggestion_action: Callable[[int], None] | None = None
        self._utility_action: Callable[[int], None] | None = None
        # 宿主 preedit 只清空一次。拼音画在面板 header，不写进文档。
        # 无 PREEDIT_TEXT 能力时不调用 IBus，避免 gnome-shell 弹自带候选窗。
        self._host_preedit = True
        self._host_suppressed = False
        # RFC R1：续写待确认组合是否正写在宿主 preedit（不是面板 header）。
        self._host_hold_visible = False
        # 接受率埋点：只记可见时长/字符数，不记正文。
        self._hold_shown_at: float | None = None
        self._hold_chars = 0
        self._panel_preedit: Preedit | None = None
        # RFC R1：execution_state requesting 位驱动的异步 pump。
        self._async_pending = False
        self._async_source = 0
        self._async_deadline: float | None = None
        # 面板视图模型：同一帧内多处修改合并为一次 Show/Hide。
        self._aux_text = ""
        self._aux_badge = BADGE_NONE
        self._suggestions: list[str | None] = [None] * 5
        self._cand_items: list[CandidateItem] = []
        self._cand_highlight = NO_HIGHLIGHT
        self._cand_page = 0
        self._cand_page_size = 0
        self._batch_depth = 0
        self._panel_dirty = False
        if presenter is None:
            self.refresh_panel_style()
        # Last Frame commit not yet sent to IBus. Presentation delay only.
        # Wayland input-method-v2 hide+commit in one turn share im_serial;
        # GTK4 then paints commit_string on top of the old preedit (你ni).
        self._pending_commit: str | None = None
        # 分句上屏后残部还在组合。宿主常会立刻回一次 Reset，那次不能清组合。
        self._clause_residual = False
        # AURI_DEBUG：pending commit 的产生时刻，flush 时回算 idle 等待耗时。
        self._pending_commit_t0: float | None = None
        self._pending_commit_idle = False
        # Ghost / Speculative（auri_output_t.prediction）；不进 preedit / Slot 0。
        # Tab → Runtime GhostAdoption（内核已接线）；此处只负责可见呈现。
        self._prediction: str | None = None
        # NG-8：0=词典 1=AI·本地 2=AI·云端（candidates/prediction._reserved0）。
        self._enhancement_provenance: int = 0

    def set_frame_hook(self, hook) -> None:
        """Register a callback invoked after each enhancement frame render.

        The hook receives the CopiedProjection and allows the Controller to
        fan out to other presenters (e.g. PropertyUI) without FrameRenderer
        knowing their concrete types.
        """
        self._frame_hook = hook

    # ── 候选面板 ────────────────────────────────────────────────────────────

    @property
    def presenter(self) -> CandidatePresenter:
        return self._presenter

    def set_candidate_actions(
        self, select: Callable[[int], None], page: Callable[[int], None]
    ) -> None:
        """面板点选（页内下标）与翻页（±1）回到输入适配层。"""
        self._candidate_actions = (select, page)

    def set_suggestion_action(self, select: Callable[[int], None]) -> None:
        """ROW3 建议槽点选（槽下标 0..4）回到输入适配层。"""
        self._suggestion_action = select

    def _on_panel_select(self, page_index: int) -> None:
        if self._candidate_actions is not None:
            self._candidate_actions[0](page_index)

    def _on_panel_select_suggestion(self, slot_index: int) -> None:
        if self._suggestion_action is not None:
            self._suggestion_action(slot_index)

    @property
    def symbol_pad_visible(self) -> bool:
        return self._symbol_pad.visible

    @property
    def composing(self) -> bool:
        return self._composing

    def request_symbol_pad(self) -> bool:
        """快捷键 / 托盘入口：有拼音在组合或在密码框里时不打开。

        组合中打开会让符号先于还没选定的词上屏；候选由用户在候选窗里自己决定。
        """
        if self._composing or self._secret:
            logger.info(
                "SymbolPad not opened (composing=%s secret=%s)",
                self._composing,
                self._secret,
            )
            return False
        return self.open_symbol_pad()

    def toggle_symbol_pad(self) -> bool:
        """快捷键：开着就关，关着就按 `request_symbol_pad` 的条件打开。

        冷启动时面板进程刚拉起、首帧还没 Ack：连按不得当成关，否则用户会感觉
        「前几下打不开」（其实开了又被第二下关掉）。
        """
        if self._symbol_pad.visible:
            if get_client().symbol_show_pending():
                logger.info("SymbolPad toggle ignored (waiting for panel Ack)")
                return True
            self.close_symbol_pad()
            logger.info("SymbolPad closed by hotkey")
            return True
        opened = self.request_symbol_pad()
        if opened:
            logger.info("SymbolPad opened by hotkey")
        return opened

    def open_symbol_pad(self) -> bool:
        """OpenSymbolPad（非 Toggle）。已打开则刷新保持打开。"""
        client = get_client()
        show = self._symbol_pad.open(frame_id=client.next_frame_id())
        if show is None:
            logger.warning("SymbolPad unavailable (no symbol.bin)")
            return False
        self._presenter.anchor_symbol_pad()
        if not client.start():
            # open() 已把 visible 置真；拉起失败必须收回，否则下次 Toggle 会空关一次。
            self._symbol_pad.close()
            logger.warning("SymbolPad open aborted (panel not started)")
            return False
        client.show_symbol_pad(show, self._symbol_owner)
        logger.info(
            "SymbolPad show session=%d frame=%d",
            show.session_id,
            show.frame_id,
        )
        return True

    def close_symbol_pad(self, *, restore_candidates: bool = True) -> None:
        hide = self._symbol_pad.close()
        if hide is not None:
            get_client().hide_symbol_pad(self._symbol_owner, hide.session_id)
        if restore_candidates and (
            self._cand_items
            or self._panel_preedit is not None
            or any(self._suggestions)
        ):
            self._mark_panel_dirty()

    def step_symbol_pad(self, direction: int) -> None:
        client = get_client()
        show = self._symbol_pad.step(direction, frame_id=client.next_frame_id())
        if show is not None:
            client.show_symbol_pad(show, self._symbol_owner)

    def move_symbol_pad_focus(self, dx: int, dy: int) -> None:
        client = get_client()
        show = self._symbol_pad.move_focus(dx, dy, frame_id=client.next_frame_id())
        if show is not None:
            client.show_symbol_pad(show, self._symbol_owner)

    def commit_symbol_pad_focus(self) -> None:
        surface = self._symbol_pad.commit_focus()
        if not surface:
            return
        self._emit_commit(surface)
        self._refresh_symbol_pad_after_commit()

    def _make_symbol_owner(self):
        """SymbolPad IPC owner。由 renderer 强持有，供 PanelClient weakref。"""
        renderer = self

        class _Owner:
            def on_user_select(self, page_index: int) -> None:
                pass

            def on_user_page(self, direction: int) -> None:
                pass

            def on_user_action(self, action: int) -> None:
                renderer._on_panel_action(action)

            def on_user_select_suggestion(self, slot_index: int) -> None:
                pass

            def on_user_select_symbol(self, msg: UserSelectSymbol) -> None:
                renderer._on_symbol_select(msg)

            def on_user_symbol_nav(self, msg: UserSymbolNav) -> None:
                renderer._on_symbol_nav(msg)

            def on_symbol_show_failed(self) -> None:
                # 面板接受了帧但画出 0×0：收回 Bridge visible，避免下次快捷键先空关。
                renderer._symbol_pad.close()

        return _Owner()

    def _on_symbol_select(self, msg: UserSelectSymbol) -> None:
        surface = self._symbol_pad.select(msg)
        if not surface:
            return
        self._emit_commit(surface)
        self._refresh_symbol_pad_after_commit()

    def _refresh_symbol_pad_after_commit(self) -> None:
        # Probe with no frame_id first would still bump the controller-local
        # counter on publish; only allocate a process-wide id when MRU changed.
        if not self._symbol_pad.recent_needs_refresh():
            return
        client = get_client()
        refreshed = self._symbol_pad.refresh_after_commit(
            frame_id=client.next_frame_id()
        )
        if refreshed is not None:
            client.show_symbol_pad(refreshed, self._symbol_owner)

    def _on_symbol_nav(self, msg: UserSymbolNav) -> None:
        if msg.action == SYMBOL_NAV_CLOSE:
            self.close_symbol_pad()
            return
        client = get_client()
        show = self._symbol_pad.navigate(msg, frame_id=client.next_frame_id())
        if show is not None:
            client.show_symbol_pad(show, self._symbol_owner)

    def _on_panel_page(self, direction: int) -> None:
        if self._candidate_actions is not None:
            self._candidate_actions[1](direction)

    def set_utility_action(self, action: Callable[[int], None]) -> None:
        """面板工具按钮动作回到 Controller，由 Bridge 执行平台行为。"""
        self._utility_action = action

    def _on_panel_action(self, action: int) -> None:
        if self._utility_action is not None:
            self._utility_action(action)

    def set_caret(self, x: int, y: int, w: int, h: int) -> None:
        self._presenter.set_caret(x, y, w, h)

    def set_caret_relative(self, x: int, y: int, w: int, h: int) -> None:
        self._presenter.set_caret_relative(x, y, w, h)

    def set_focus_client(self, client: str, path: str = "") -> None:
        from auri.adapters.atspi_geometry import note_focus

        ic_path = (path or "").strip()
        token = ((client or ""), ic_path)
        prev = self._focus_token
        self._focus_token = token
        self._presenter.set_focus_client(client, ic_path)
        if token == prev:
            return
        # path/client 变才丢 X11 短缓存并重 warm；note_focus 仍是 client 键（AT-SPI 限制）。
        _invalidate_origin_cache()
        note_focus(client, self._presenter.apply_surface_origin)
        try:
            origin = _refresh_surface_origin(client)
        except Exception:
            logger.debug("focus origin warm failed for %r", client, exc_info=True)
            origin = None
        if origin is not None:
            self._presenter.apply_surface_origin(client, origin)
            logger.info("focus origin warmed for %r: %s", client, origin)

    def set_secret_input(self, secret: bool) -> None:
        self._secret = bool(secret)
        self._presenter.set_secret(secret)

    def set_host_preedit_capable(self, capable: bool) -> None:
        """delivery-only：IBus PREEDIT_TEXT 写入安全阀（非产品路由）。

        Frame ``HOST`` 位由 libauri CapabilitySnapshot 门控；此处只在宿主实际
        无法 ``update_preedit_text`` 时拒绝物理写入。
        """
        capable = bool(capable)
        if capable != self._host_preedit:
            logger.info("host preedit capability -> %s", capable)
        if capable != self._host_preedit:
            if not capable and self._host_hold_visible:
                self._clear_host_hold(reason="capability")
            self._host_preedit = capable
            self._host_suppressed = False

    def hide_panel(self) -> None:
        self._composing = False
        with self._panel_batch():
            self._clear_host_hold(reason="hide")
            self._panel_preedit = None
            self._set_aux("")
            self._clear_candidates()

    @contextmanager
    def _panel_batch(self) -> Iterator[None]:
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
            if self._batch_depth == 0 and self._panel_dirty:
                self._panel_dirty = False
                self._sync_panel()

    def _mark_panel_dirty(self) -> None:
        self._panel_dirty = True
        if self._batch_depth == 0:
            self._panel_dirty = False
            self._sync_panel()

    def _set_aux(self, text: str, badge: int = BADGE_NONE) -> None:
        if text != self._aux_text or badge != self._aux_badge:
            self._aux_text = text
            self._aux_badge = badge
            self._mark_panel_dirty()

    def _set_candidates(
        self,
        items: list[CandidateItem],
        highlighted: int,
        page: int,
        page_size: int,
    ) -> None:
        self._cand_items = items
        self._cand_highlight = (
            int(highlighted)
            if highlighted != ffi_safe.AURI_NO_HIGHLIGHT and 0 <= highlighted
            else NO_HIGHLIGHT
        )
        self._cand_page = max(int(page), 0)
        self._cand_page_size = max(int(page_size), 0)
        self._popup_open = bool(items)
        self._mark_panel_dirty()

    def _clear_candidates(self) -> None:
        self._popup_open = False
        if self._cand_items:
            self._cand_items = []
            self._cand_highlight = NO_HIGHLIGHT
        self._mark_panel_dirty()

    def page_bounds(self) -> tuple[int, int] | None:
        return self._presenter.page_bounds()

    def focus_bounds(self) -> tuple[int, int, int, int] | None:
        return self._presenter.focus_bounds()

    def note_boundary(self, edge: int) -> None:
        self._presenter.signal_edge(int(edge))

    def _sync_panel(self) -> None:
        # SymbolPad 与候选窗互斥：Pad 打开期间不推候选 Show。
        if self._symbol_pad.visible:
            return
        try:
            self._presenter.present(
                candidates=self._cand_items,
                highlight=self._cand_highlight,
                page=self._cand_page,
                page_size=self._cand_page_size,
                aux=self._aux_text or None,
                preedit=self._panel_preedit,
                aux_badge=self._aux_badge,
                suggestions=self._suggestions,
            )
        except Exception:
            logger.exception("candidate panel update failed")

    @staticmethod
    def _candidate_item(
        text: str,
        label: str,
        *,
        reading: str = "",
    ) -> CandidateItem:
        # 内嵌读音写进 text（随(suí)时）；面板 reading 列仍空。
        display = _display_candidate_text(text, reading)
        return CandidateItem(display, label, "")

    # ── 输出帧渲染 ──────────────────────────────────────────────────────────

    def apply_input_frame(self, o, *, replace_projection: bool = True) -> bool:
        """输入类 I 帧：disposition 有事件含义。IBus 发送成功只是 Submitted。

        replace_projection=False（KeyRelease / PassThrough 空投影）：缺省字段不改镜像。
        IBus 会对已吞噬键再送抬起，裸 Ctrl/Alt 也会带回空 PassThrough 帧；
        空帧当成清屏会藏掉仍在组合中的候选窗（破坏 Ctrl+←/→ 分词跳转）。
        """
        if not self._session.accept_sync_frame(o):
            return False
        if o.commit:
            logger.info(
                "continuation diag after commit: 0x%x",
                self._session.continuation_diag_raw(),
            )
        if o.error != AURI_SUCCESS:
            logger.warning("output frame carries error=%d", o.error)
            return o.disposition == ffi_safe.AURI_DISPO_CONSUMED

        # 观察 REQUESTING / 绘制 / 清组合必须在同一 panel_batch 内，
        # 避免先 sync 上屏、随后 clear_preedit 再 sync 空 aux → 一闪而过。
        with self._panel_batch():
            self._observe_execution_state(int(getattr(o, "execution_state", 0) or 0))
            full_commit = self._commit_text_from_frame(o)
            if replace_projection:
                # 全量 commit 后不得再 hide/update 空 preedit（xterm.js 会清掉刚上屏的字）。
                self._paint_preedit_candidates_from_frame(
                    o, skip_host_clear=full_commit
                )
            else:
                self._paint_present_fields_if_any(o)
        self._session.queue_or_execute(
            self._send_presented, copy_projection(self._session.sid, o)
        )
        return o.disposition == ffi_safe.AURI_DISPO_CONSUMED

    def apply_observation_frame(
        self, o, *, report_presented: bool = False, replace_projection: bool = False
    ) -> None:
        """观察类 E 返回帧：disposition 无事件含义，必须忽略。

        replace_projection=True（focus/reset/候选/字段类型）：按帧全量替换渲染镜像，
        缺省 preedit/candidates 视为清除。
        False（presented 回执、caret、surrounding、capability）：缺省字段不改镜像。
        store_and_frame 的观察回执是空投影，当成清屏会把刚画上的预编辑/候选藏掉。
        """
        if not self._session.accept_sync_frame(o):
            return
        self._observe_execution_state(int(getattr(o, "execution_state", 0) or 0))
        if o.commit:
            logger.info(
                "continuation diag after commit: 0x%x",
                self._session.continuation_diag_raw(),
            )
        if o.error != AURI_SUCCESS:
            self._log_frame_error("observation", int(o.error))
            return
        with self._panel_batch():
            full_commit = False
            if report_presented:
                full_commit = self._commit_text_from_frame(o)
            if replace_projection:
                self._paint_preedit_candidates_from_frame(
                    o, skip_host_clear=full_commit
                )
            else:
                self._paint_present_fields_if_any(o)
        if report_presented:
            self._session.queue_or_execute(
                self._send_presented, copy_projection(self._session.sid, o)
            )

    @staticmethod
    def _log_frame_error(kind: str, error: int) -> None:
        if error in _EXPECTED_FRAME_ERRORS:
            logger.debug("%s frame error=%d (lifecycle/churn)", kind, error)
        else:
            logger.warning("%s frame error=%d", kind, error)

    def clear_preedit_on_ibus(self, *, reason: str = "clear") -> None:
        """Empty+invisible then HidePreeditText.

        GTK IBus hide does not clear preedit_string; empty UpdatePreeditText
        does. Wayland v2 maps hide to set_preedit("") + commit(serial).
        Also clears the panel's auxiliary line and any visible continuation hold.

        This is the authoritative "nothing is composing" path: callers must only
        use it when the frame they just received has no hold preedit. Keeping a
        stale hold here would leave a Ready suggestion visible after the Runtime
        already committed or cancelled it.
        """
        self._composing = False
        self._clear_host_hold(reason=reason)
        self._hide_host_preedit_surface()
        if self._panel_preedit is not None:
            self._panel_preedit = None
            self._mark_panel_dirty()
        self._set_aux("")
        self._prediction = None
        self._suggestions = [None] * 5
        self._enhancement_provenance = 0

    def _ingest_prediction(self, o, *, replace: bool) -> None:
        """从帧吸入 Ghost/Speculative 与 ROW3 suggestions。replace=True 时缺省指针视为清除。"""
        if o.prediction:
            p = o.prediction.contents
            self._prediction = string_to_py(p.text) if p.text.len else None
            if self._prediction:
                self._enhancement_provenance = int(getattr(p, "_reserved0", 0) or 0)
        elif replace:
            self._prediction = None
        self._ingest_suggestions(o, replace=replace)

    def _ingest_suggestions(self, o, *, replace: bool) -> None:
        """优先读 auri_output.suggestions；缺字段时用 prediction 填槽 0。"""
        slots: list[str | None] = [None] * 5
        count = int(getattr(o, "suggestion_count", 0) or 0)
        ptr = getattr(o, "suggestions", None)
        if ptr and count > 0:
            n = min(count, 5)
            arr = ctypes.cast(ptr, ctypes.POINTER(auri_string_t))
            for i in range(n):
                s = string_to_py(arr[i])
                slots[i] = s or None
        elif self._prediction:
            slots[0] = self._prediction
        elif not replace:
            return
        if slots != self._suggestions:
            self._suggestions = slots
            self._mark_panel_dirty()

    @staticmethod
    def _suggestion_badge(provenance: int) -> int:
        """C-ABI provenance → 面板 Badge。

        0=词典（拼音前缀等）→ USER「来自词库」；
        1=端侧 → NEURAL「来自本地」；2=云端 → CLOUD「来自云端」。
        """
        if provenance == 1:
            return BADGE_NEURAL
        if provenance == 2:
            return BADGE_CLOUD
        if provenance == 0:
            return BADGE_USER
        return BADGE_NONE

    @staticmethod
    def _format_aux(prediction: str | None) -> str:
        """建议正文。来源走 aux_badge，不写进这串。"""
        return prediction or ""

    def _publish_aux(self) -> None:
        first = next((s for s in self._suggestions if s), None)
        text = first or self._prediction or ""
        badge = (
            self._suggestion_badge(self._enhancement_provenance) if text else BADGE_NONE
        )
        self._set_aux(text, badge)
        if first is None and self._prediction:
            if self._suggestions != [self._prediction, None, None, None, None]:
                self._suggestions = [self._prediction, None, None, None, None]
                self._mark_panel_dirty()

    def _show_host_hold(self, text: str) -> None:
        """续写面板呈现：宿主 preedit 与组合期对齐保持空白，不写入宿主 preedit；
        已确认的续写文本在面板建议区（aux）展示，按空格才上屏。

        等待模型期间不画任何「续写中…」占位：请求可能被确定性门控或模型
        直接判空，占位会让面板闪现后立刻消失。只有 Ready 才占用面板。
        """
        if not text:
            return
        first_show = not self._host_hold_visible
        if first_show:
            self.flush_pending_commit()
            self._suppress_host_preedit()
            self._host_hold_visible = True
            self._hold_shown_at = time.monotonic()
            logger.info("continuation hold shown: chars=%d", len(text))
            continuation_telemetry.record("shown", chars=len(text))
        self._hold_chars = len(text)
        self._panel_preedit = None
        self._prediction = text
        self._suggestions = [text, None, None, None, None]
        self._enhancement_provenance = 2
        self._set_aux(text, BADGE_CLOUD)
        self._clear_candidates()
        self._mark_panel_dirty()

    def _clear_panel_state_only(self) -> None:
        """清面板侧组合呈现，但不向宿主发任何 preedit 更新。

        上屏后宿主侧组合已由 commit 自身结束；再发 update/hide 会在终端类客户端里
        清掉尚未被读取的上屏文本（见 `_apply_commit` 全量提交分支）。
        """
        # 续写 hold 的 "committed" 遥测由 `_commit_text_from_frame` 统一记一次，
        # 这里只复位呈现状态。
        self._composing = False
        self._host_hold_visible = False
        self._hold_shown_at = None
        self._hold_chars = 0
        if self._panel_preedit is not None:
            self._panel_preedit = None
            self._mark_panel_dirty()
        self._prediction = None
        self._suggestions = [None] * 5
        self._enhancement_provenance = 0
        self._set_aux("")

    def _clear_host_hold(self, *, reason: str = "clear") -> None:
        """清除续写面板状态；宿主 preedit 始终保持空白抑制。"""
        if not self._host_hold_visible and not self._aux_text:
            return
        was_visible = self._host_hold_visible
        duration_ms = self._hold_duration_ms()
        chars = self._hold_chars
        self._host_hold_visible = False
        self._hold_shown_at = None
        self._hold_chars = 0
        self._hide_host_preedit_surface()
        if self._panel_preedit is not None:
            self._panel_preedit = None
            self._mark_panel_dirty()
        self._prediction = None
        self._suggestions = [None] * 5
        self._enhancement_provenance = 0
        self._set_aux("")
        if was_visible and reason not in {"commit", "update"}:
            continuation_telemetry.record(
                "discarded", chars=chars, duration_ms=duration_ms, reason=reason
            )
        logger.info("continuation hold cleared (reason=%s)", reason)

    def _hold_duration_ms(self) -> int:
        if self._hold_shown_at is None:
            return 0
        return int((time.monotonic() - self._hold_shown_at) * 1000)

    def _hide_host_preedit_surface(self) -> None:
        """仅清空 IBus 宿主 preedit 表面，不动面板续写 hold。"""
        if not self._host_preedit or self._host_suppressed:
            return
        empty = IBus.Text.new_from_string("")
        self._engine.update_preedit_text(empty, 0, False)
        self._engine.hide_preedit_text()
        self._host_suppressed = True

    def _suppress_host_preedit(self) -> None:
        """delivery-only：宿主组合区保持空白。只发一次，避免每个字母都把 CaretRoot 打回 Idle。"""
        if self._host_hold_visible:
            self._clear_host_hold(reason="replaced")
        self._hide_host_preedit_surface()

    def _write_host_preedit(self, pre_text: str, cursor_char: int) -> None:
        """delivery-only：HOST 表面 → IBus update_preedit_text。"""
        if not self._host_preedit:
            self._suppress_host_preedit()
            return
        cursor = max(0, min(int(cursor_char), len(pre_text)))
        text = IBus.Text.new_from_string(pre_text)
        self._engine.update_preedit_text(text, cursor, True)
        self._engine.show_preedit_text()
        self._host_suppressed = False

    @staticmethod
    def _panel_spans(
        spans: list[tuple[int, int, int]] | None,
    ) -> tuple[PreeditSpan, ...]:
        """Frame (start, end, style) 字节区间 → Panel PreeditSpan（原样转发）。"""
        if not spans:
            return ()
        out: list[PreeditSpan] = []
        for start, end, style in spans:
            if 0 <= int(start) < int(end):
                out.append(PreeditSpan(int(start), int(end), int(style) & 0xFF))
        return tuple(out)

    def _spans_from_preedit(self, pre) -> list[tuple[int, int, int]]:
        if not pre.spans or not pre.num_spans:
            return []
        return [
            (int(span.start), int(span.end), int(span.style))
            for span in _iter_strided(
                pre.spans,
                pre.span_stride,
                pre.num_spans,
                auri_span_t,
                AURI_SPAN_BASELINE_SIZE,
            )
        ]

    def _deliver_preedit(
        self,
        pre_text: str,
        cursor_char: int,
        surfaces: int,
        dim_from: int | None = None,
        spans: list[tuple[int, int, int]] | None = None,
    ) -> None:
        """delivery-only：按 Frame 逻辑呈现面做物理交付（ADR-0013 / WI-P2-1d）。

        不发明产品路由：surfaces 来自 Frame（或旧帧按 kind 的兼容默认）。
        spans 原样下发 Panel（WI-P2-1a）。

        WI-P2-1c：HOST 与 PANEL_COMPOSITION 共用同一 ``pre_text``；两侧同时
        非空时正文必须一致。一侧未置位或宿主无能力 → 该侧为空（抑制），合法。
        """
        surfaces = int(surfaces or 0)
        panel_spans = self._panel_spans(spans)
        # 续写建议（PANEL_AUX）不是用户在打的拼音。
        self._composing = (
            bool(pre_text) and not surfaces & AURI_PREEDIT_SURFACE_PANEL_AUX
        )
        if pre_text and surfaces == 0:
            logger.warning(
                "non-empty preedit with surfaces=0; clearing host/panel composition only"
            )
            self._suppress_host_preedit()
            if self._panel_preedit is not None:
                self._panel_preedit = None
                self._mark_panel_dirty()
            self._publish_aux()
            return

        if surfaces & AURI_PREEDIT_SURFACE_PANEL_AUX:
            self._show_host_hold(pre_text)
            return

        # 同一 Frame 字符串驱动两侧；禁止在此处改写/分叉正文（WI-P2-1c）。
        if surfaces & AURI_PREEDIT_SURFACE_HOST:
            self._write_host_preedit(pre_text, cursor_char)
        else:
            self._suppress_host_preedit()

        if surfaces & AURI_PREEDIT_SURFACE_PANEL_COMPOSITION:
            if pre_text:
                cursor = max(0, min(int(cursor_char), len(pre_text)))
                # 模糊读音嵌在候选 text；组合区不再挂紧凑拼音 hint。
                preedit = Preedit(pre_text, cursor, dim_from, panel_spans, None)
            else:
                preedit = None
            if preedit != self._panel_preedit:
                self._panel_preedit = preedit
                self._mark_panel_dirty()
        elif self._panel_preedit is not None:
            self._panel_preedit = None
            self._mark_panel_dirty()
        self._publish_aux()

    def _schedule_pending_commit(self) -> None:
        if self._pending_commit_idle:
            return
        self._pending_commit_idle = True
        GLib.idle_add(self._idle_flush_pending_commit)

    def _idle_flush_pending_commit(self):
        self._pending_commit_idle = False
        self.flush_pending_commit()
        return False

    def arm_clause_residual(self) -> None:
        """残部还在组合。下一次不是焦点离开的 Reset 先留下它。"""
        self._clause_residual = True

    def clause_residual_armed(self) -> bool:
        return self._clause_residual

    def disarm_clause_residual(self) -> None:
        self._clause_residual = False

    def has_pending_commit(self) -> bool:
        """是否有已产出、尚未送达宿主的 Commit（诊断与 flush 决策用）。"""
        return bool(self._pending_commit)

    def has_scheduled_pending_commit(self) -> bool:
        """延迟中的 Commit 是否已经排进 idle。已排队的别再提前同步 flush。

        终端类客户端（xterm.js）里，同一事件循环回合内的两条 commit 会互相覆盖，
        标点必须等 head 那条先被宿主处理完。
        """
        return bool(self._pending_commit) and self._pending_commit_idle

    def flush_pending_commit(self) -> None:
        text = self._pending_commit
        if not text:
            return
        self._pending_commit = None
        pending_t0, self._pending_commit_t0 = self._pending_commit_t0, None
        c_t0 = time.perf_counter() if debug_timing_enabled() else None
        try:
            self._engine.commit_text(IBus.Text.new_from_string(text))
        except Exception:
            # 总线已断时仍尽量不丢：记日志；调用方可能处于 SIGTERM/disconnect。
            logger.exception(
                "flush_pending_commit failed (chars=%d); text may be lost",
                len(text),
            )
            return
        # 现场诊断：应用侧"没上屏"时必须能区分「没调用 commit_text」与
        # 「调用了但宿主没收」。只记字符数，不落文本（密码上下文安全）。
        logger.info("commit delivered chars=%d", len(text))
        if c_t0 is not None:
            call_us = (time.perf_counter() - c_t0) * 1_000_000.0
            wait_ms = (c_t0 - pending_t0) * 1000.0 if pending_t0 is not None else -1.0
            emit_timing_always(
                f"ibus_commit_flushed: idle_wait={wait_ms:.1f}ms "
                f"commit_call={call_us:.0f}μs chars={len(text)}"
            )
        if self._panel_preedit is None:
            self._suppress_host_preedit()

    def _emit_commit(self, text: str) -> None:
        """一条完整 commit 立即送达宿主。

        不拆条：终端类客户端（VS Code integrated terminal / xterm.js）在
        `compositionend` 之后用 `setTimeout(0)` 才去读隐藏 textarea 的值，同一回合里
        再写第二次会覆盖前一次的文本（现场：拆开后只剩「：」，「你好」丢了）。
        """
        c_t0 = time.perf_counter() if debug_timing_enabled() else None
        if text:
            self._engine.commit_text(IBus.Text.new_from_string(text))
            # 现场诊断：应用侧"没上屏"必须能区分「没调用 commit_text」与
            # 「调用了但宿主没收」。只记字符数，不落文本（密码上下文安全）。
            logger.info("commit delivered chars=%d", len(text))
        if c_t0 is not None:
            emit_timing_always(
                f"ibus_commit_sync: commit_call="
                f"{(time.perf_counter() - c_t0) * 1_000_000.0:.0f}μs chars={len(text)}"
            )

    def _commit_text_from_frame(self, o) -> bool:
        """Hide preedit, then commit. Full commits wait one idle for Wayland.

        Same Frame only: the delayed string is this Frame's commit, not a
        second CoreState. Remaining preedit (clause commit) stays synchronous.

        Returns True when a full (no residual) commit was delivered — callers
        must not follow with ``clear_preedit_on_ibus`` / host hide in the same
        turn (xterm.js would wipe the just-committed text).
        """
        if not o.commit:
            return False
        text = string_to_py(o.commit.contents.text)
        if not text:
            return False
        if self._host_hold_visible:
            continuation_telemetry.record(
                "committed",
                chars=self._hold_chars,
                duration_ms=self._hold_duration_ms(),
                reason="commit",
            )
        remaining = bool(o.preedit and o.preedit.contents.text.len)
        # §31A Host Output Ordering（I22）：一次按键可产生有序多条 Commit
        # （组合中按标点 = 词条 then 标点；Runtime 已在单 commit 通道内按文档序
        # 连接）。宿主侧仍有延迟中的旧 Commit 时，本帧 Commit 绝不能抢在它前面，
        # 也绝不能直接覆盖它——否则宿主会看到乱序或重复文本。先让旧 Commit 落地。
        self.flush_pending_commit()
        if remaining:
            # 残部还在组合：先清宿主 preedit，再举起（挡上屏回声 Reset），再同步上屏。
            self.clear_preedit_on_ibus(reason="commit")
            self.arm_clause_residual()
            self._emit_commit(text)
            return False
        # 全量提交：只送 commit，之后**不再碰宿主 preedit**。
        # xterm.js（VS Code 集成终端）在 compositionend 后用 setTimeout(0) 才读隐藏
        # textarea 的值；本回合里紧跟着发 update_preedit_text("")/hide_preedit_text
        # 会把 textarea 清空，于是整条 commit 静默丢失——现场表现为
        # `nihao：`/`nihao！` 一个字都不上屏，而 gedit 正常。commit 自身已结束组合。
        self._emit_commit(text)
        self._clear_panel_state_only()
        return True

    def _apply_enhancement_copy(self, copied: CopiedProjection) -> None:
        """FrameReady 投影：不得引入新 commit 或 H Mutation。

        缺省字段不是清除（PR-UNIQUE-CORESTATE）。空候选增强帧若当清屏，
        会把随后 I 帧刚画上的候选窗再藏掉，直到切换输入法才恢复。
        """
        if not self._session.frame_is_applicable(copied):
            return
        if copied.error != AURI_SUCCESS:
            self._log_frame_error("enhancement", int(copied.error))
            return
        with self._panel_batch():
            self._paint_copied(copied)
        self._observe_execution_state(int(copied.execution_state or 0))
        self._session.queue_or_execute(self._send_presented, copied)
        if self._frame_hook is not None:
            self._frame_hook(copied)

    def _paint_present_fields_if_any(self, o) -> None:
        """观察回执：只写入帧里实际带的投影，缺省不是清除。"""
        self._ingest_prediction(o, replace=False)
        if o.candidates:
            # `_reserved0` 恒在：0=Lexical（来自词库）是有效值，不能 `or` 粘旧角标。
            self._enhancement_provenance = int(
                getattr(o.candidates.contents, "_reserved0", 0) or 0
            )
        if o.preedit:
            pre = o.preedit.contents
            if pre.text.len:
                pre_text = string_to_py(pre.text)
                kind = int(getattr(pre, "_reserved0", 0) or 0)
                surfaces = resolve_preedit_surfaces(
                    kind, int(getattr(pre, "_reserved1", 0) or 0)
                )
                frame_spans = self._spans_from_preedit(pre)
                self._deliver_preedit(
                    pre_text,
                    self._cursor_char(pre_text, pre.cursor),
                    surfaces,
                    self._dim_from_spans(pre_text, frame_spans),
                    frame_spans,
                )
        elif (
            o.prediction
            and self._panel_preedit is not None
            and not self._host_hold_visible
        ):
            # 仅 prediction 更新：刷新辅助区（保留当前 preedit 镜像）
            self._refresh_auxiliary_only()
        if o.candidates:
            self._render_candidates(
                o.candidates.contents,
                page_size=self._frame_candidate_page_size(o),
                page=self._frame_candidate_page(o),
            )

    @staticmethod
    def _dim_from_spans(text: str, spans: list[tuple[int, int, int]]) -> int | None:
        for start, end, style in spans:
            if style == AURI_SPAN_STYLE_DIM and 0 <= start < end:
                return byte_to_char_offset_clamped(text, start)
        return None

    def _dim_from_preedit(self, pre, text: str) -> int | None:
        return self._dim_from_spans(text, self._spans_from_preedit(pre))

    @staticmethod
    def _cursor_char(pre_text: str, cursor_utf8: int) -> int:
        """UTF-8 字节光标 → 字符下标；非法偏移时钳制，不得中断候选绘制。"""
        return byte_to_char_offset_clamped(pre_text, cursor_utf8)

    def _refresh_auxiliary_only(self) -> None:
        """在已有 preedit 镜像上重画建议底栏。"""
        self._publish_aux()

    def _paint_preedit_candidates_from_frame(
        self, o, *, skip_host_clear: bool = False
    ) -> None:
        # 续写 Ready 占用 aux：不要吸入粘滞 Ghost prediction 把它盖掉。
        if not (self._async_pending or self._host_hold_visible):
            self._ingest_prediction(o, replace=True)
        elif o.prediction is None:
            # 无 prediction 字段时仍按 replace 语义清掉陈旧 Ghost，避免以后泄漏。
            self._prediction = None
            self._suggestions = [None] * 5
        if o.preedit:
            pre = o.preedit.contents
            if pre.text.len:
                pre_text = string_to_py(pre.text)
                kind = int(getattr(pre, "_reserved0", 0) or 0)
                surfaces = resolve_preedit_surfaces(
                    kind, int(getattr(pre, "_reserved1", 0) or 0)
                )
                frame_spans = self._spans_from_preedit(pre)
                self._deliver_preedit(
                    pre_text,
                    self._cursor_char(pre_text, pre.cursor),
                    surfaces,
                    self._dim_from_spans(pre_text, frame_spans),
                    frame_spans,
                )
            elif not skip_host_clear and not self._pending_commit:
                self.clear_preedit_on_ibus(reason="terminal")
        elif not skip_host_clear and not self._pending_commit:
            self.clear_preedit_on_ibus(reason="terminal")
        if self._host_hold_visible:
            self._clear_candidates()
            return
        if o.candidates:
            self._render_candidates(
                o.candidates.contents,
                page_size=self._frame_candidate_page_size(o),
                page=self._frame_candidate_page(o),
            )
        else:
            self._clear_candidates()

    def _paint_copied(self, copied: CopiedProjection) -> None:
        """FrameReady：只写入带来的投影，缺省不是清除。"""
        # 可见的 Ready 只能由权威同步帧（键/焦点/Reset）或提交清除。
        # 迟到的精排/生成 FrameReady 不得用自己的 aux/候选盖住续写面板。
        surfaces = resolve_preedit_surfaces(
            copied.preedit_kind, int(getattr(copied, "preedit_surfaces", 0) or 0)
        )
        # 续写 aux 占用中：非 PANEL_AUX 帧不得盖住（含迟到精排）。
        if self._host_hold_visible and not (surfaces & AURI_PREEDIT_SURFACE_PANEL_AUX):
            return
        # Enhancement 快照含粘滞 prediction（与 C-ABI FrameState 一致）。
        self._prediction = copied.prediction
        # 0=Lexical 有效；勿写成 `x or old`（会把词库角标粘成上一帧的云端/本地）。
        self._enhancement_provenance = int(copied.enhancement_provenance or 0)
        # CopiedProjection 尚未带 suggestions 数组时，用 prediction 填槽 0。
        copied_slots = getattr(copied, "suggestions", None)
        if copied_slots is not None:
            slots = list(copied_slots)[:5]
            while len(slots) < 5:
                slots.append(None)
            self._suggestions = slots
        elif self._prediction:
            self._suggestions = [self._prediction, None, None, None, None]
        else:
            self._suggestions = [None] * 5
        if copied.preedit:
            cursor_char = self._cursor_char(copied.preedit, copied.preedit_cursor)
            frame_spans = list(copied.preedit_spans or [])
            self._deliver_preedit(
                copied.preedit,
                cursor_char,
                surfaces,
                self._dim_from_spans(copied.preedit, frame_spans),
                frame_spans,
            )
        elif copied.prediction:
            self._refresh_auxiliary_only()
        if self._host_hold_visible:
            self._clear_candidates()
        elif copied.candidates:
            rows = [_unpack_candidate_row(row) for row in copied.candidates]
            self._set_candidates(
                [self._candidate_item(t, lb, reading=r) for (t, lb, r, _q) in rows],
                copied.highlighted,
                copied.page,
                copied.candidate_page_size,
            )

    def _send_presented(self, copied: CopiedProjection) -> None:
        # 调用者已通过 queue_or_execute 进入 guard 上下文；
        # 本方法总是在 drain_stashed 或 guard 保护域内执行，无需再锁。
        out = self._session.presented_frame_raw(copied, AURI_SUCCESS)
        with safe_auri_output(out) as frame:
            # 回执帧由 store_and_frame 清空 accumulator 后渲染，投影为空。
            # 只记账，不得替换已经画上去的预编辑/候选。
            self._session.accept_sync_frame(frame.contents)

    # ── RFC R1：异步 pump（宿主 timer）──────────────────────────────────────

    def _observe_execution_state(self, state: int) -> None:
        pending = bool(state & AURI_EXEC_CONTINUATION_REQUESTING)
        if pending != self._async_pending:
            logger.info("continuation requesting=%s", pending)
        if pending:
            self._async_pending = True
            self._schedule_async_pump()
            return
        # Requesting 结束。Ready 的绘制由帧内的 CONTINUATION_HOLD preedit 决定；
        # 这里只停 timer。不要在观察帧里推断「没有 Ready」而清面板：
        # pump 的终态帧会走 replace 投影，由 clear_preedit_on_ibus 统一收尾。
        self._async_pending = False
        if self._host_hold_visible:
            self._async_deadline = None

    def _schedule_async_pump(self) -> None:
        if self._async_source or not self._async_pending or not self._session.rt:
            return
        if self._async_deadline is None:
            self._async_deadline = time.monotonic() + 30.0
        self._async_source = GLib.timeout_add(40, self._on_async_pump)
        logger.info("continuation pump armed")

    def _on_async_pump(self) -> bool:
        self._async_source = 0
        if not self._async_pending or not self._session.rt:
            self._async_deadline = None
            return False
        if self._async_deadline is not None and time.monotonic() > self._async_deadline:
            # 有界：Runtime 自己的 deadline 会结束请求；Linux 只停止轮询。
            self._async_pending = False
            self._async_deadline = None
            return False
        self._session.queue_or_execute(self._pump_async_locked)
        if self._async_pending:
            self._schedule_async_pump()
        return False

    def _pump_async_locked(self) -> None:
        with self._session.process_lock("async_pump"):
            self._session.clear_callback_refs()
            # 必须与 Runtime `now_ms()`（UNIX wall-clock ms）同一时钟；
            # monotonic 会与 Requesting.deadline_ms 错位，造成误超时或永不超时。
            out = self._session.pump_async_raw(int(time.time() * 1000.0))
            if out:
                # 非空泵回帧 = 请求已结束但没有 Ready（空/失败/取消/超时）。
                continuation_telemetry.record("no_ready", reason="pump")
                with safe_auri_output(out) as frame:
                    # 非空泵回帧 = 终态已结束且无 Ready（Empty/Failed/Cancelled/超时）。
                    # 该帧没有 CONTINUATION_HOLD preedit，由 replace 投影清掉面板。
                    logger.info(
                        "continuation pump terminal frame: exec=0x%x diag=0x%x",
                        int(getattr(frame.contents, "execution_state", 0) or 0),
                        self._session.continuation_diag_raw(),
                    )
                    self.apply_observation_frame(
                        frame.contents,
                        report_presented=False,
                        replace_projection=True,
                    )
            self._drain_ready_locked()
        if self._host_hold_visible:
            self._async_pending = False
            self._async_deadline = None

    def _drain_ready_locked(self) -> None:
        for copied in self._session.take_ready_frames():
            self._apply_enhancement_copy(copied)

    def schedule_ready_drain(self) -> None:
        if self._ready_idle:
            return
        self._ready_idle = True
        GLib.idle_add(self._drain_ready)

    def _drain_ready(self):
        self._ready_idle = False
        if not self._session.rt:
            return False
        self._session.queue_or_execute(self._drain_ready_guarded)
        return False

    def _drain_ready_guarded(self) -> None:
        with self._session.process_lock("frame_ready"):
            self._session.clear_callback_refs()
            self._drain_ready_locked()
        if self._host_hold_visible:
            self._async_pending = False
            self._async_deadline = None
        elif self._async_pending:
            self._schedule_async_pump()

    # ── 读音（reading）──────────────────────────────────────────────────────
    #
    # 模糊/纠错：引擎内嵌「随(suí)时」→ 候选 text。紧凑拼音不进组合区 hint。

    def refresh_panel_style(self) -> None:
        self._presenter.set_style(panel_style_pref())

    @staticmethod
    def _frame_candidate_page(o) -> int:
        """帧内候选页下标（`candidates.page`）；缺失 → 0。"""
        cands = getattr(o, "candidates", None)
        if not cands:
            return 0
        try:
            return int(cands.contents.page)
        except Exception:
            return 0

    @staticmethod
    def _frame_candidate_page_size(o) -> int:
        """帧内候选窗每页条数（`epoch.page_size`）；缺失 → 0（退化为单页）。"""
        epoch = getattr(o, "epoch", None)
        if not epoch:
            return 0
        try:
            return int(getattr(epoch.contents, "page_size", 0))
        except Exception:
            return 0

    def _render_candidates(self, c, page_size: int = 0, page: int = 0):
        """把 auri_candidates_t（stride 数组）映射为面板候选。

        Runtime 发**全部**候选（`num` = 总数），`highlighted` 为页内下标；
        分页切片由 presenter 按 `page_size` 完成。
        """
        t0 = time.perf_counter() if debug_timing_enabled() else None
        try:
            n = int(c.num)
            if n <= 0:
                self._clear_candidates()
                return
            items: list[CandidateItem] = []
            for cand in _iter_strided(
                c.items,
                c.item_stride,
                c.num,
                auri_candidate_t,
                AURI_CANDIDATE_BASELINE_SIZE,
            ):
                items.append(
                    self._candidate_item(
                        string_to_py(cand.text),
                        string_to_py(cand.label),
                        reading=string_to_py(cand.reading),
                    )
                )
            self._set_candidates(
                items,
                int(c.highlighted),
                page,
                page_size,
            )
            if t0 is not None:
                elapsed_s = time.perf_counter() - t0
                emit_timing(
                    elapsed_s,
                    f"ibus_render_candidates: n={n} elapsed={elapsed_s * 1_000_000.0:.0f}μs",
                )
        except Exception:
            logger.exception("failed to render candidates")
