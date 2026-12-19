"""候选呈现：Bridge 视图模型 → Panel Protocol（docs/architecture/ui-native-panel.md §6.1）。

每个引擎实例一份，共享进程级 :class:`~auri.panel.client.PanelClient`。

- 组合周期：面板由隐藏变为可见即开启新 ``epoch``。第一次算出根锚点（或确认没有原点）
  后打上会话锁：组合内后续击键、光标右移、窗口平移都不再重发 ``SetAnchor``（ADR-0003）。
- **W0**（RFC R2.3.1）：首次需要显示候选且锚点未解析时，有界等待已有异步解析结果；
  不阻塞按键返回。预算耗尽 → H0（quality=2）。CaretRoot 在线时，随后第一份
  ``StageCaret`` 成功的相对光标可升级一次；调用失败不消耗这一次。无总线名时不升级。
  CaretRoot 在线且焦点 actor 可用时，超时落点是窗口表面内的 ``quality=3``，不是指针 HUD。
- focus 切换：按 client 名重定坐标空间并丢弃上一宿主的 caret。
- 相对 Surface 光标（ADR-0002）：缓存后经旁路换算再发 ``SetAnchor``；禁止原样发送相对值。
- purpose 为 PASSWORD / PIN 时不显示。
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Callable, Sequence

from auri.panel import protocol as p
from auri.panel.anchor import (
    CARET_ABSOLUTE,
    CARET_NONE,
    CARET_RELATIVE,
    as_preedit_anchor,
    coord_space_for_client,
    valid_caret,
)
from auri.panel.client import PanelClient

logger = logging.getLogger(__name__)

SurfaceOriginResolver = Callable[[str], tuple[int, int] | None]
CaretRectResolver = Callable[[str], tuple[int, int, int, int] | None]
OriginCacheInvalidator = Callable[[], None]
# (delay_ms, callback) -> source_id；callback 返回 False 表示卸下。
TimeoutScheduler = Callable[[int, Callable[[], bool]], int]
TimeoutCanceller = Callable[[int], None]

DEFAULT_PAGE_SIZE = 10
NO_HIGHLIGHT = -1
RELATIVE_ORIGIN_POLL_MS = 400

# 首次显示决策前等待异步 Origin/caret 的默认预算（毫秒）。0 = 立即 H0（测试默认）。
_DEFAULT_W0_WAIT_MS = 80
# W0 窗口内周期性只读缓存（接住迟到的 focus sniff）；非 AT-SPI 遍历。
_W0_ORIGIN_PEEK_MS = 16
# 焦点窗口表面内的降级点，相对 actor 原点。不是客户区，也不是光标。
WINDOW_FALLBACK_X = 48
WINDOW_FALLBACK_Y = 72
WINDOW_FALLBACK_H = 18


def _env_w0_wait_ms() -> int:
    raw = (os.environ.get("AURI_W0_WAIT_MS") or "").strip()
    if not raw:
        return _DEFAULT_W0_WAIT_MS
    try:
        return max(0, int(raw))
    except ValueError:
        return _DEFAULT_W0_WAIT_MS


@dataclass(frozen=True)
class CandidateItem:
    text: str
    label: str = ""
    reading: str = ""


def default_label(slot: int) -> str:
    return str((slot + 1) % 10)


def _normalize_present_suggestions(
    suggestions: Sequence[str | None] | None,
    aux: str | None,
) -> tuple[str | None, ...]:
    """固定 5 槽；显式列表优先，否则仅把 aux 填进槽 0（兼容旧路径）。"""
    slots: list[str | None] = [None] * p.SUGGESTION_SLOTS
    if suggestions is not None:
        for i, s in enumerate(suggestions[: p.SUGGESTION_SLOTS]):
            text = (s or "").strip() if s is not None else ""
            slots[i] = text or None
    elif aux:
        slots[0] = aux
    return tuple(slots)


def boundary_edge(
    direction: int,
    before: tuple[int, int] | None,
    after: tuple[int, int] | None,
) -> int:
    """翻页键按下后页码没变、并且本来就在该方向的边界上时返回 ``±1``。

    ``before`` / ``after`` 是 ``(page, page_count)``。页数未知或页码前进了则返回 0。
    """
    if direction == 0 or before is None or after is None:
        return 0
    page, pages = before
    after_page, _after_pages = after
    if pages <= 0 or after_page != page:
        return 0
    at_edge = (direction > 0 and page + 1 >= pages) or (direction < 0 and page <= 0)
    if not at_edge:
        return 0
    return 1 if direction > 0 else -1


def focus_edge(
    direction: int,
    before: tuple[int, int, int, int] | None,
    after: tuple[int, int, int, int] | None,
) -> int:
    """左右键按下后焦点没动、并且已经在整表首条或末条时返回 ``±1``。

    ``before`` / ``after`` 是 ``(page, page_count, highlight, row_count)``。
    高亮移动、翻到另一页、没有选中、或这一页后面还有候选时返回 0。
    """
    if direction == 0 or before is None or after is None:
        return 0
    page, pages, highlight, rows = before
    after_page, _after_pages, after_highlight, after_rows = after
    if (after_page, after_highlight, after_rows) != (page, highlight, rows):
        return 0
    if pages <= 0 or rows <= 0 or highlight < 0:
        return 0
    if direction > 0 and page + 1 >= pages and highlight >= rows - 1:
        return 1
    if direction < 0 and page <= 0 and highlight == 0:
        return -1
    return 0


def paginate(count: int, page: int, page_size: int) -> tuple[int, int, int, int]:
    """返回 ``(start, end, page, page_count)``；页码夹到有效范围。"""
    size = page_size if page_size > 0 else min(max(count, 1), DEFAULT_PAGE_SIZE)
    pages = max(1, -(-count // size))
    page = min(max(page, 0), pages - 1)
    start = page * size
    return start, min(start + size, count), page, pages


class CandidatePresenter:
    def __init__(
        self,
        client: PanelClient,
        on_select: Callable[[int], None],
        on_page: Callable[[int], None],
        resolve_surface_origin: SurfaceOriginResolver | None = None,
        refresh_surface_origin: SurfaceOriginResolver | None = None,
        resolve_caret_rect: CaretRectResolver | None = None,
        invalidate_origin_cache: OriginCacheInvalidator | None = None,
        *,
        on_action: Callable[[int], None] | None = None,
        on_select_suggestion: Callable[[int], None] | None = None,
        w0_wait_ms: int | None = None,
        schedule_timeout: TimeoutScheduler | None = None,
        cancel_timeout: TimeoutCanceller | None = None,
    ) -> None:
        self._client = client
        self._on_select = on_select
        self._on_page = on_page
        self._on_action = on_action
        self._on_select_suggestion = on_select_suggestion
        self._resolve_surface_origin = resolve_surface_origin
        # W0 arm / focus warm 各至多一次 AT-SPI 重读；peek 只用 resolve_surface_origin。
        self._refresh_surface_origin = refresh_surface_origin
        self._resolve_caret_rect = resolve_caret_rect
        self._invalidate_origin_cache = invalidate_origin_cache
        self._w0_wait_ms = (
            _env_w0_wait_ms() if w0_wait_ms is None else max(0, int(w0_wait_ms))
        )
        self._schedule_timeout = schedule_timeout
        self._cancel_timeout = cancel_timeout
        self._focus_client = ""
        self._focus_path = ""
        self._caret: p.Rect | None = None
        self._caret_kind = CARET_NONE
        self._caret_client = ""
        self._anchor: p.Rect | None = None
        self._anchor_from_atspi = False
        self._anchor_logical = False
        self._anchor_origin: tuple[int, int] | None = None
        self._origin_client = ""
        self._fallback_root: p.Rect | None = None
        self._epoch = 0
        self._visible = False
        self._content: tuple | None = None
        # 最近一次发给面板的边界阻尼。0 表示没有张紧。
        self._edge = 0
        self._secret = False
        # 绝对 caret 的协议坐标空间；None = 未知 client，不得发 quality=0。
        self.coord_space: int | None = None
        self._rel_poll_id: int | None = None
        self._atspi_misses = 0
        self._session_locked = False
        self._hud_sent = False
        self._hud_upgraded = False
        self._rejected_logged = False
        self._caret_held_logged = False
        self._hud_stage_miss_logged = False
        self._caret_root_gen: int | None = None
        # W0：首次显示决策前的有界等待（RFC）。
        self._w0_active = False
        self._w0_epoch = 0
        self._w0_source_id: int | None = None
        self._w0_peek_source_id: int | None = None
        self._w0_started_at: float | None = None
        self._pending_show: tuple | None = None
        from auri.adapters.caret_root import attach

        attach(self._on_caret_root)

    @property
    def visible(self) -> bool:
        return self._visible

    @property
    def epoch(self) -> int:
        return self._epoch

    @property
    def caret_kind(self) -> int:
        return self._caret_kind

    @property
    def w0_active(self) -> bool:
        return self._w0_active

    def set_style(self, style: p.Style) -> None:
        self._client.set_style(style)

    def set_focus_client(self, client: str, path: str = "") -> None:
        """按清空令牌 ``(client, path)`` 决定是否丢掉本 Presenter 的瞬时锚点状态。

        token 变：清 caret/origin/fallback、取消 W0、``clear_all()``（Bridge ``_cache``）。
        token 同：保留。``path`` 只作比较，不是宿主身份；切回记忆在扩展 ``lastCarets``。
        """
        client = client or ""
        ic_path = (path or "").strip()
        token = (client, ic_path)
        prev = (self._focus_client, self._focus_path)
        self._focus_client = client
        self._focus_path = ic_path
        self.coord_space = coord_space_for_client(client)
        if token == prev:
            logger.debug(
                "focus token unchanged client=%r path=%r coord_space=%s",
                client,
                ic_path,
                self.coord_space,
            )
            return
        self._cancel_w0()
        from auri.adapters.caret_root import clear_all

        clear_all()
        self._caret_root_gen = None
        self._hud_upgraded = False
        self._reset_caret_notices()
        self._caret = None
        self._caret_kind = CARET_NONE
        self._caret_client = ""
        self._anchor_origin = None
        self._origin_client = ""
        self._fallback_root = None
        self._anchor_logical = False
        self._atspi_misses = 0
        self._stop_relative_poll()
        logger.debug(
            "focus token client=%r path=%r coord_space=%s",
            client,
            ic_path,
            self.coord_space,
        )

    def apply_surface_origin(self, client: str, origin: tuple[int, int]) -> None:
        """焦点事件写入的窗口原点。击键路径只做加法。"""
        if (client or "") != (self._focus_client or ""):
            return
        self._anchor_origin = (int(origin[0]), int(origin[1]))
        self._origin_client = client or ""
        self._anchor_logical = False
        logger.info(
            "ORIGIN_APPLIED client=%r origin=%s w0_active=%s",
            client,
            self._anchor_origin,
            self._w0_active,
        )
        if self._session_locked or self._hud_sent:
            return
        if self._w0_active:
            self._try_finish_w0()
            return
        if (
            self._visible
            and self._client.is_owner(self)
            and self._caret_kind == CARET_RELATIVE
        ):
            self._send_anchor(probe_atspi=False)

    def set_secret(self, secret: bool) -> None:
        self._secret = secret
        if secret:
            self.hide()

    def set_caret(self, x: int, y: int, w: int, h: int) -> None:
        """绝对根坐标 caret（``SetCursorLocation``）。"""
        logger.debug(
            "caret absolute (%d,%d %dx%d) coord_space=%s", x, y, w, h, self.coord_space
        )
        if not valid_caret(x, y, w, h):
            self._note_rejected_caret("absolute", x, y, w, h)
            return
        self._caret = p.Rect(x, y, w, h)
        self._caret_kind = CARET_ABSOLUTE
        self._caret_client = self._focus_client
        if self._session_locked:
            return
        if self._hud_sent:
            self._note_caret_after_hud("absolute")
            return
        if self._w0_active:
            self._try_finish_w0()
            return
        if self._visible and self._client.is_owner(self) and self._anchor is None:
            self._send_anchor(probe_atspi=False)

    def set_caret_relative(self, x: int, y: int, w: int, h: int) -> None:
        """Surface 相对 caret；经旁路换算后再作根锚点（ADR-0002）。"""
        logger.debug("caret relative (%d,%d %dx%d)", x, y, w, h)
        if not valid_caret(x, y, w, h):
            self._note_rejected_caret("relative", x, y, w, h)
            return
        self._caret = p.Rect(x, y, w, h)
        self._caret_kind = CARET_RELATIVE
        self._caret_client = self._focus_client
        if self._session_locked:
            return
        if self._hud_sent:
            self._try_upgrade_hud_from_stage()
            return
        # 凡有 Origin 解析器的相对 caret 宿主都预取缓存（不限 gtk-im）。
        # CaretRoot 在线时不得用 AT-SPI 原点抢先锁定。
        from auri.adapters.caret_root import bus_owned

        if (
            self._resolve_surface_origin is not None
            and not bus_owned()
            and not self._is_xim_client()
        ):
            self._prefetch_relative_origin()
        if self._w0_active:
            self._try_finish_w0()
            return
        if not self._visible or not self._client.is_owner(self):
            return
        if self._anchor is None:
            self._send_anchor(probe_atspi=False)

    def _reset_caret_notices(self) -> None:
        self._rejected_logged = False
        self._caret_held_logged = False
        self._hud_stage_miss_logged = False

    def _note_rejected_caret(self, kind: str, x: int, y: int, w: int, h: int) -> None:
        """每个组合周期记一次非法光标。``(0,0,0,0)`` 不得进入升级。"""
        if self._rejected_logged:
            return
        self._rejected_logged = True
        logger.info(
            "CARET_REJECTED kind=%s rect=(%d,%d %dx%d) epoch=%d focus=%r",
            kind,
            x,
            y,
            w,
            h,
            self._epoch,
            self._focus_client,
        )

    def _note_caret_after_hud(self, kind: str) -> None:
        """HUD 之后仍不能升级时，每个组合周期记一次，避免每个击键刷日志。"""
        if self._caret_held_logged or self._caret is None:
            return
        self._caret_held_logged = True
        logger.info(
            "CARET_AFTER_HUD kind=%s epoch=%d focus=%r rect=(%d,%d %dx%d)",
            kind,
            self._epoch,
            self._focus_client,
            self._caret.x,
            self._caret.y,
            self._caret.w,
            self._caret.h,
        )

    def _try_upgrade_hud_from_stage(self) -> None:
        """CaretRoot 在线时，用这一份相对光标的 StageCaret 把 HUD 升级一次。

        只接受这次调用的舞台坐标。失败不消耗升级，也不回退到更早的 CaretRoot 缓存。
        无总线名时保持 H0，迟到原点不得借这条路径升级。
        """
        from auri.adapters.caret_root import bus_owned, stage_caret

        if self._session_locked or not self._hud_sent or self._hud_upgraded:
            return
        if (
            not bus_owned()
            or self._caret_kind != CARET_RELATIVE
            or self._caret is None
            or not self._geometry_pair_ok()
        ):
            self._note_caret_after_hud("relative")
            return
        pulled = self._pull_stage_caret(stage_caret)
        if pulled is None:
            if self._hud_stage_miss_logged:
                return
            self._hud_stage_miss_logged = True
            logger.info(
                "HUD_UPGRADE_WAIT epoch=%d focus=%r rect=(%d,%d %dx%d)",
                self._epoch,
                self._focus_client,
                self._caret.x,
                self._caret.y,
                self._caret.w,
                self._caret.h,
            )
            return
        logger.info(
            "HUD_UPGRADE epoch=%d focus=%r rect=(%d,%d %dx%d)",
            self._epoch,
            self._focus_client,
            pulled.x,
            pulled.y,
            pulled.w,
            pulled.h,
        )
        self._commit_locked_anchor(pulled, probe_atspi=False, hud_upgrade=True)

    def _needs_atspi_poll(self) -> bool:
        from auri.adapters.caret_root import bus_owned

        if bus_owned() or self._atspi_misses >= 8:
            return False
        client = (self._focus_client or "").strip().lower()
        app_like = bool(client) and client not in ("gnome-shell", "fake", "xim")
        if self._resolve_surface_origin is not None and (
            self._caret_kind == CARET_RELATIVE
            or (app_like and self._anchor is not None)
        ):
            return True
        if (
            self._resolve_caret_rect is not None
            and app_like
            and self._anchor is None
            and self._caret_kind == CARET_RELATIVE
        ):
            return True
        return False

    def poll_relative_origin(self) -> bool:
        """会话锁期间不采样、不平移。吃掉升级前已排队的定时器。"""
        self._stop_relative_poll()
        return False

    def _start_relative_poll(self) -> None:
        if self._rel_poll_id is not None or not self._needs_atspi_poll():
            return
        try:
            from gi.repository import GLib

            self._rel_poll_id = GLib.timeout_add(
                RELATIVE_ORIGIN_POLL_MS, self.poll_relative_origin
            )
            logger.debug("AT-SPI anchor poll started (%d ms)", RELATIVE_ORIGIN_POLL_MS)
        except Exception:
            logger.exception("failed to start AT-SPI anchor poll")
            self._rel_poll_id = None

    def _stop_relative_poll(self) -> None:
        if self._rel_poll_id is None:
            return
        try:
            from gi.repository import GLib

            GLib.source_remove(self._rel_poll_id)
        except Exception:
            logger.debug("relative poll remove failed", exc_info=True)
        self._rel_poll_id = None

    def _set_anchor_coord_space(self) -> int | None:
        """返回可上线的 coord_space；无法分类时为 None。"""
        if self._anchor_from_atspi:
            return p.COORD_X11_ROOT
        if self._anchor_logical:
            return p.COORD_LOGICAL
        return self.coord_space

    def _prefetch_relative_origin(self, *, probe_caret: bool = True) -> None:
        if self._is_xim_client():
            return
        if self._anchor_origin is None:
            self._snapshot_origin(probe_atspi=True)
        if self._anchor_origin is not None:
            return
        if not probe_caret or self._resolve_caret_rect is None:
            return
        if self._fallback_root is not None:
            return
        try:
            caret = self._resolve_caret_rect(self._focus_client)
        except Exception:
            logger.debug("caret rect prefetch failed", exc_info=True)
            return
        if caret is None:
            return
        x, y, w, h = caret
        if valid_caret(x, y, w, h):
            self._fallback_root = p.Rect(x, y, w, h)
            logger.info(
                "CARET_FALLBACK client=%r rect=(%d,%d %dx%d)",
                self._focus_client,
                x,
                y,
                w,
                h,
            )

    def _is_xim_client(self) -> bool:
        """XIM 桥没有可用的 AT-SPI surface，禁止为它探测 origin/caret。"""
        return (self._focus_client or "").strip().lower() == "xim"

    def _snapshot_origin(self, *, probe_atspi: bool) -> None:
        if (
            not probe_atspi
            or self._resolve_surface_origin is None
            or self._is_xim_client()
        ):
            return
        try:
            origin = self._resolve_surface_origin(self._focus_client)
        except Exception:
            logger.debug("surface origin snapshot failed", exc_info=True)
            origin = None
        self._anchor_origin = origin
        if origin is not None:
            self._origin_client = self._focus_client

    def _geometry_pair_ok(self) -> bool:
        """caret 与 Origin 须同属当前焦点上下文，方可组合为 AnchorRect。"""
        focus = self._focus_client or ""
        if self._caret_kind == CARET_RELATIVE:
            if (self._caret_client or "") != focus:
                return False
            if self._anchor_origin is not None and (self._origin_client or "") != focus:
                return False
        elif self._caret_kind == CARET_ABSOLUTE:
            if (self._caret_client or "") != focus:
                return False
        return True

    def _pull_stage_caret(self, stage_caret) -> p.Rect | None:
        """向 Shell 要焦点窗口的舞台光标。相对矩形必须加上 actor；gnome-shell 的绝对矩形只在落在窗口外时加。"""
        if self._caret is None:
            return None
        client = self._focus_client or ""
        if self._caret_kind == CARET_RELATIVE:
            may_be_global = False
        elif self._caret_kind == CARET_ABSOLUTE and client.startswith("gnome-shell"):
            may_be_global = True
        else:
            return None
        staged = stage_caret(
            self._caret.x,
            self._caret.y,
            self._caret.w,
            self._caret.h,
            may_be_global=may_be_global,
        )
        if staged is None:
            return None
        x, y, w, h = staged
        if not valid_caret(x, y, w, h):
            return None
        self._anchor_logical = True
        return p.Rect(x, y, w, h)

    def _root_caret(self, *, probe_atspi: bool) -> p.Rect | None:
        """``probe_atspi=False``：热路径只用已有原点/绝对 caret。"""
        self._anchor_from_atspi = False
        from auri.adapters.caret_root import (
            bus_owned,
            cached_generation,
            cached_rect,
            stage_caret,
        )

        if bus_owned() and self._caret is not None and self._geometry_pair_ok():
            pulled = self._pull_stage_caret(stage_caret)
            if pulled is not None:
                return pulled

        if bus_owned() and self._caret_kind != CARET_ABSOLUTE:
            rect = cached_rect()
            if rect is None:
                return None
            self._anchor_logical = True
            self._caret_root_gen = cached_generation()
            x, y, w, h = rect
            if valid_caret(x, y, w, h):
                return p.Rect(x, y, w, h)
            return None

        if not self._geometry_pair_ok():
            logger.debug(
                "skip root caret: geometry context mismatch focus=%r caret_client=%r origin_client=%r",
                self._focus_client,
                self._caret_client,
                self._origin_client,
            )
            return None

        if self._caret_kind == CARET_ABSOLUTE and self._caret is not None:
            # 绝对 caret 必须已分类 L/X；未知 client 不得猜测（RFC §7.2）。
            if self.coord_space is None:
                logger.debug(
                    "skip absolute caret: coord_space unknown for client %r",
                    self._focus_client,
                )
                return None
            return self._caret

        if self._caret_kind == CARET_RELATIVE and self._caret is not None:
            origin = self._anchor_origin
            if (
                origin is None
                and self._resolve_surface_origin is not None
                and probe_atspi
            ):
                try:
                    origin = self._resolve_surface_origin(self._focus_client)
                except Exception:
                    logger.debug("surface origin probe failed", exc_info=True)
                    origin = None
                if origin is not None:
                    self._anchor_origin = origin
                    self._origin_client = self._focus_client
            if origin is not None and (self._origin_client or "") == (
                self._focus_client or ""
            ):
                x, y, w, h = as_preedit_anchor(
                    origin[0] + self._caret.x,
                    origin[1] + self._caret.y,
                    self._caret.w,
                    self._caret.h,
                )
                if valid_caret(x, y, w, h):
                    if not self._anchor_logical:
                        self._anchor_from_atspi = True
                    logger.debug(
                        "relative caret resolved via origin (%d,%d) → (%d,%d %dx%d)",
                        origin[0],
                        origin[1],
                        x,
                        y,
                        w,
                        h,
                    )
                    return p.Rect(x, y, w, h)
            if self._fallback_root is not None:
                self._anchor_from_atspi = True
                return self._fallback_root

        if probe_atspi and self._resolve_caret_rect is not None:
            caret = self._resolve_caret_rect(self._focus_client)
            if caret is not None:
                x, y, w, h = caret
                if valid_caret(x, y, w, h):
                    self._anchor_from_atspi = True
                    self._snapshot_origin(probe_atspi=True)
                    logger.debug("AT-SPI character caret (%d,%d %dx%d)", x, y, w, h)
                    return p.Rect(x, y, w, h)
        return None

    def _commit_locked_anchor(
        self, root: p.Rect, *, probe_atspi: bool, hud_upgrade: bool = False
    ) -> None:
        if self._session_locked:
            return
        if self._hud_sent and not (hud_upgrade and not self._hud_upgraded):
            logger.debug(
                "H0: discard late root anchor for epoch %d (HUD already decided)",
                self._epoch,
            )
            return
        if hud_upgrade:
            self._hud_upgraded = True
        if self._anchor_origin is None and not self._anchor_logical:
            self._snapshot_origin(probe_atspi=probe_atspi)
        space = self._set_anchor_coord_space()
        if space is None:
            logger.info(
                "cannot commit root anchor: coord_space unknown for client %r; H0 HUD",
                self._focus_client,
            )
            self._send_hud_anchor()
            return
        self._anchor = root
        self._session_locked = True
        self._client.set_anchor(
            p.SetAnchor(self._epoch, root, 1.0, space, p.QUALITY_COMPOSITION)
        )
        logger.info(
            "ANCHOR_LOCKED epoch=%d client=%r rect=(%d,%d %dx%d) space=%s",
            self._epoch,
            self._focus_client,
            root.x,
            root.y,
            root.w,
            root.h,
            space,
        )

    def _try_window_fallback(self) -> bool:
        """CaretRoot 在线时，把超时落点放进焦点窗口。失败则仍走指针 HUD。

        矩形是 actor 原点加固定内缩，经 ``StageCaret`` 换成舞台坐标。不锁定。
        随后一份成功的相对光标仍可升级为 ``quality=0`` 一次。
        """
        from auri.adapters.caret_root import bus_owned, stage_caret

        if not bus_owned():
            return False
        staged = stage_caret(
            WINDOW_FALLBACK_X,
            WINDOW_FALLBACK_Y,
            0,
            WINDOW_FALLBACK_H,
            may_be_global=False,
        )
        if staged is None:
            return False
        x, y, w, h = staged
        if not valid_caret(x, y, w, h):
            return False
        root = p.Rect(x, y, w, h)
        self._anchor = root
        self._anchor_logical = True
        self._hud_sent = True
        self._client.set_anchor(
            p.SetAnchor(self._epoch, root, 1.0, p.COORD_LOGICAL, p.QUALITY_WINDOW)
        )
        logger.info(
            "WINDOW_FALLBACK epoch=%d focus=%r rect=(%d,%d %dx%d)",
            self._epoch,
            self._focus_client,
            x,
            y,
            w,
            h,
        )
        return True

    def _send_hud_anchor(self) -> None:
        if self._hud_sent:
            return
        if self._try_window_fallback():
            return
        kind = {CARET_NONE: "none", CARET_RELATIVE: "relative"}.get(
            self._caret_kind, "unknown"
        )
        log = logger.debug if self._atspi_misses else logger.info
        log(
            "no root caret for epoch %d (kind=%s); panel uses session HUD (H0)",
            self._epoch,
            kind,
        )
        self._anchor = None
        self._hud_sent = True
        self._client.set_anchor(
            p.SetAnchor(
                self._epoch,
                p.Rect(),
                p.HUD_PLACEHOLDER_SCALE,
                p.HUD_PLACEHOLDER_COORD,
                p.QUALITY_NONE,
            )
        )

    def _send_anchor(self, *, probe_atspi: bool = False) -> None:
        root = self._root_caret(probe_atspi=probe_atspi)
        if root is None:
            self._send_hud_anchor()
            return
        self._commit_locked_anchor(root, probe_atspi=probe_atspi)

    # ── W0 ──────────────────────────────────────────────────────────────

    def _cancel_glib_source(self, sid: int) -> None:
        if self._cancel_timeout is not None:
            try:
                self._cancel_timeout(sid)
            except Exception:
                logger.debug("W0 cancel_timeout failed", exc_info=True)
            return
        try:
            from gi.repository import GLib

            GLib.source_remove(sid)
        except Exception:
            logger.debug("W0 GLib source_remove failed", exc_info=True)

    def _cancel_w0_timer(self) -> None:
        if self._w0_source_id is not None:
            sid = self._w0_source_id
            self._w0_source_id = None
            self._cancel_glib_source(sid)
        if self._w0_peek_source_id is not None:
            sid = self._w0_peek_source_id
            self._w0_peek_source_id = None
            self._cancel_glib_source(sid)

    def _cancel_w0(self) -> None:
        self._cancel_w0_timer()
        self._w0_active = False
        self._w0_started_at = None
        self._pending_show = None

    def _nudge_cached_origin(self, *, probe_caret: bool = False) -> None:
        """W0 窗口内只读 Origin 缓存；``probe_caret`` 仅 arm 时允许一次 AT-SPI caret。"""
        if self._caret_kind != CARET_RELATIVE:
            return
        if self._anchor_origin is not None:
            return
        self._prefetch_relative_origin(probe_caret=probe_caret)

    def _run_w0_origin_refresh(self) -> None:
        """W0 arm 至多一次：焦点 frame 重读写入缓存（非桌面遍历）。"""
        if self._refresh_surface_origin is None or self._anchor_origin is not None:
            return
        try:
            origin = self._refresh_surface_origin(self._focus_client)
        except Exception:
            logger.debug("W0 origin refresh failed", exc_info=True)
            return
        if origin is not None:
            self.apply_surface_origin(self._focus_client, origin)

    def _schedule_w0_origin_nudge(self) -> None:
        """W0：arm idle 一次 refresh；此后 16 ms 只 peek 缓存（不打 AT-SPI）。"""
        if self._schedule_timeout is not None:
            # 单测注入调度器时同步 peek，避免与 deadline timer 抢同一队列。
            self._run_w0_origin_refresh()
            self._nudge_cached_origin(probe_caret=False)
            self._try_finish_w0()
            return
        epoch = self._w0_epoch

        def _idle() -> bool:
            if not self._w0_active or self._w0_epoch != epoch or self._hud_sent:
                return False
            self._run_w0_origin_refresh()
            self._nudge_cached_origin(probe_caret=False)
            self._try_finish_w0()
            return False

        def _tick() -> bool:
            if not self._w0_active or self._w0_epoch != epoch or self._hud_sent:
                self._w0_peek_source_id = None
                return False
            self._nudge_cached_origin(probe_caret=False)
            if self._try_finish_w0():
                self._w0_peek_source_id = None
                return False
            return True

        try:
            from gi.repository import GLib

            GLib.idle_add(_idle, priority=GLib.PRIORITY_HIGH_IDLE)
            self._w0_peek_source_id = int(GLib.timeout_add(_W0_ORIGIN_PEEK_MS, _tick))
        except Exception:
            logger.debug("W0 origin peek schedule unavailable", exc_info=True)

    def _anchor_wait_ms(self) -> int:
        """CaretRoot 在线时的等待要盖住面板服务往返，不用 AT-SPI 的 80ms。"""
        from auri.adapters.caret_root import CARET_ROOT_WAIT_MS, bus_owned

        if bus_owned():
            return max(self._w0_wait_ms, CARET_ROOT_WAIT_MS)
        return self._w0_wait_ms

    def _retry_w0_stage(self) -> bool:
        """CaretRoot 在线时，W0 内重试 StageCaret；返回 False 表示结束 tick。"""
        if not self._w0_active or self._hud_sent or self._session_locked:
            return False
        if self._w0_epoch != self._epoch:
            self._cancel_w0()
            return False
        if self._try_finish_w0():
            return False
        return True

    def _schedule_w0_stage_retry(self) -> None:
        """首次 StageCaret RPC 常因 CaretRoot/扩展冷启动失败；W0 内 16ms 重试。

        不读 AT-SPI；只重发 StageCaret。成功即锁定，不阻塞键盘处理。
        """
        if self._schedule_timeout is not None:
            self._w0_peek_source_id = int(
                self._schedule_timeout(_W0_ORIGIN_PEEK_MS, self._retry_w0_stage)
            )
            return
        try:
            from gi.repository import GLib

            self._w0_peek_source_id = int(
                GLib.timeout_add(_W0_ORIGIN_PEEK_MS, self._retry_w0_stage)
            )
        except Exception:
            logger.debug("W0 stage retry schedule unavailable", exc_info=True)

    def _on_caret_root(self) -> None:
        if self._session_locked:
            return
        if self._w0_active:
            self._try_finish_w0()
            return
        if self._hud_sent and not self._hud_upgraded:
            root = self._root_caret(probe_atspi=False)
            if root is not None:
                self._commit_locked_anchor(root, probe_atspi=False, hud_upgrade=True)

    def _try_restore_last_caret(self) -> bool:
        """切回：扩展 lastCarets → Bridge _cache → 锁定。成功返回 True。"""
        from auri.adapters.caret_root import restore_last_caret

        restore_last_caret()
        return self._try_finish_w0()

    def _arm_w0(self) -> None:
        """W0：缺根锚点时的有界等待。顺序：现成光标 → lastCarets 恢复 → 短重试。"""
        from auri.adapters.caret_root import bus_owned

        self._w0_active = True
        self._w0_epoch = self._epoch
        self._w0_started_at = time.monotonic()
        wait_ms = self._anchor_wait_ms()
        logger.info(
            "W0_STARTED epoch=%d wait_ms=%d focus=%r",
            self._epoch,
            wait_ms,
            self._focus_client,
        )
        if bus_owned():
            if not self._try_finish_w0() and not self._try_restore_last_caret():
                self._schedule_w0_stage_retry()
        else:
            self._nudge_cached_origin(probe_caret=True)
            if self._try_finish_w0():
                return
            self._schedule_w0_origin_nudge()
            if self._try_finish_w0():
                return
        if wait_ms <= 0:
            self._finish_w0(timed_out=True)
            return

        def _cb() -> bool:
            self._on_w0_timeout()
            return False

        if self._schedule_timeout is not None:
            self._w0_source_id = int(self._schedule_timeout(wait_ms, _cb))
            return
        try:
            from gi.repository import GLib

            self._w0_source_id = int(GLib.timeout_add(wait_ms, _cb))
        except Exception:
            logger.debug("W0 schedule unavailable; expire immediately", exc_info=True)
            self._finish_w0(timed_out=True)

    def _try_finish_w0(self) -> bool:
        """若已有有效 AnchorRect，结束 W0 并锁定。返回是否已结束。"""
        if not self._w0_active or self._hud_sent or self._session_locked:
            return False
        if self._w0_epoch != self._epoch:
            self._cancel_w0()
            return False
        root = self._root_caret(probe_atspi=False)
        if root is None:
            return False
        self._finish_w0(timed_out=False, root=root)
        return True

    def _on_w0_timeout(self) -> None:
        if not self._w0_active or self._w0_epoch != self._epoch:
            self._w0_source_id = None
            return
        self._w0_source_id = None
        self._finish_w0(timed_out=True)

    def _finish_w0(self, *, timed_out: bool, root: p.Rect | None = None) -> None:
        if not self._w0_active:
            return
        started = self._w0_started_at
        elapsed_ms = (
            int(round((time.monotonic() - started) * 1000.0))
            if started is not None
            else -1
        )
        self._cancel_w0_timer()
        self._w0_active = False
        self._w0_started_at = None
        if self._session_locked or self._hud_sent:
            self._flush_pending_show()
            return
        if root is None:
            # W0 只消费已有异步结果，超时不再发起新的 AT-SPI 遍历。
            root = self._root_caret(probe_atspi=False)
        if root is not None:
            outcome = "locked"
            self._commit_locked_anchor(root, probe_atspi=timed_out)
        else:
            outcome = "hud"
            self._send_hud_anchor()
            # 超时路径通常刚用 WINDOW_FALLBACK 的固定点调过一次 StageCaret。
            # 服务已被这次调用唤醒，立即用真实 relative caret 再升级一次；
            # 否则要等下一次提交/新 epoch 才会跟随光标。
            if timed_out and self._caret_kind == CARET_RELATIVE:
                self._try_upgrade_hud_from_stage()
        # 结构化一行，供 scripts/analyze-w0-latency.py 统计 P50/P95。
        logger.info(
            "W0_OUTCOME outcome=%s timed_out=%s elapsed_ms=%d wait_ms=%d epoch=%d focus=%r",
            outcome,
            timed_out,
            elapsed_ms,
            self._anchor_wait_ms(),
            self._epoch,
            self._focus_client,
        )
        self._flush_pending_show()

    def expire_w0_for_test(self) -> None:
        """测试：手动触发 W0 预算耗尽。"""
        self._on_w0_timeout()

    def _flush_pending_show(self) -> None:
        pending = self._pending_show
        self._pending_show = None
        if pending is None or self._secret:
            return
        rows, highlight, page, pages, aux, preedit, aux_badge, suggestions = pending
        content = (rows, highlight, page, pages, aux, preedit, aux_badge, suggestions)
        if content == self._content:
            return
        self._publish_show(content, 0)

    def present(
        self,
        *,
        candidates: Sequence[CandidateItem],
        highlight: int = NO_HIGHLIGHT,
        page: int = 0,
        page_size: int = 0,
        aux: str | None = None,
        preedit: p.Preedit | None = None,
        aux_badge: int = 0,
        suggestions: Sequence[str | None] | None = None,
    ) -> None:
        aux = aux or None
        slots = _normalize_present_suggestions(suggestions, aux)
        any_suggestion = any(s for s in slots)
        if self._secret or (
            not candidates and aux is None and preedit is None and not any_suggestion
        ):
            self.hide()
            return
        start, end, page, pages = paginate(len(candidates), page, page_size)
        rows = tuple(
            p.Candidate(
                label=candidates[slot].label or default_label(slot),
                text=c.text,
                reading=c.reading,
            )
            for slot, c in enumerate(candidates[start:end])
        )
        if not 0 <= highlight < len(rows):
            highlight = NO_HIGHLIGHT
        # 兼容 aux = 首个已填槽。
        if aux is None:
            aux = next((s for s in slots if s), None)
        content = (
            rows,
            highlight,
            page,
            pages,
            aux,
            preedit,
            int(aux_badge),
            slots,
        )

        opening = (
            not self._visible or not self._client.is_owner(self)
        ) and not self._w0_active
        if opening:
            self._client.start()
            self._epoch = self._client.new_epoch()
            self._visible = True
            self._content = None
            self._edge = 0
            self._session_locked = False
            self._hud_sent = False
            self._hud_upgraded = False
            self._anchor = None
            self._reset_caret_notices()
            self._cancel_w0()
            root = self._root_caret(probe_atspi=False)
            if root is not None:
                self._commit_locked_anchor(root, probe_atspi=False)
            else:
                self._pending_show = content
                self._arm_w0()
                return

        if self._w0_active:
            self._pending_show = content
            self._try_finish_w0()
            return

        if content == self._content:
            return
        self._publish_show(content, 0)

    def _publish_show(self, content: tuple, edge: int) -> None:
        rows, highlight, page, pages, aux, preedit, aux_badge, suggestions = content
        self._content = content
        self._edge = edge
        show = p.Show(
            frame_id=self._client.next_frame_id(),
            epoch=self._epoch,
            highlight=highlight,
            page=page,
            page_count=pages,
            candidates=rows,
            aux=aux,
            preedit=preedit,
            aux_badge=int(aux_badge),
            edge=edge,
            suggestions=tuple(suggestions),
        )
        self._client.show(show, self)

    def page_bounds(self) -> tuple[int, int] | None:
        """当前 ``(page, page_count)``。面板还没画出来时为 ``None``。"""
        if not self._visible or self._content is None:
            return None
        return (int(self._content[2]), int(self._content[3]))

    def focus_bounds(self) -> tuple[int, int, int, int] | None:
        """当前 ``(page, page_count, highlight, row_count)``。面板还没画出来时为 ``None``。"""
        if not self._visible or self._content is None:
            return None
        rows, highlight, page, pages, *_rest = self._content
        return (int(page), int(pages), int(highlight), len(rows))

    def signal_edge(self, edge: int) -> None:
        """把边界阻尼送到面板。内容去重不会吞掉它。

        ``±1`` 的重复帧仍会发送，用来顺延按住超时。``0`` 在已经松开时不再发送。
        """
        if edge not in (-2, -1, 0, 1, 2):
            edge = 0
        if not self._visible or self._content is None or self._secret:
            self._edge = 0
            return
        if edge == self._edge == 0:
            return
        self._publish_show(self._content, edge)

    def anchor_symbol_pad(self) -> None:
        """符号面板打开：按此刻的文本光标开新 epoch 并锁定锚点，不等 W0。

        面板打开期间上屏带动的光标右移不再重发，免得面板在指针下跳动。
        求不到根锚点时与组合同样降级（窗口内落点或 HUD）。随后清掉会话状态，
        下一次组合照常开自己的 epoch。
        """
        if self._secret:
            return
        if self._visible or self._w0_active:
            # 联想等残留候选收起，但保留空闲时预取的原点，相对光标还要用它换算。
            self._cancel_w0()
            self._visible = False
            self._content = None
            self._edge = 0
            self._stop_relative_poll()
            self._client.hide(self)
        self._session_locked = False
        self._hud_sent = False
        self._hud_upgraded = False
        self._anchor = None
        self._anchor_logical = False
        self._client.start()
        self._epoch = self._client.new_epoch()
        self._reset_caret_notices()
        root = self._root_caret(probe_atspi=False)
        if root is None:
            root = self._restored_last_caret()
        if root is not None:
            self._commit_locked_anchor(root, probe_atspi=False)
        else:
            self._send_hud_anchor()
        self._reset_session()

    def _restored_last_caret(self) -> p.Rect | None:
        """CaretRoot 在线时请扩展给出焦点窗口上次的光标（与 W0 同一条恢复路径）。"""
        from auri.adapters.caret_root import bus_owned, restore_last_caret

        if not bus_owned():
            return None
        restore_last_caret()
        return self._root_caret(probe_atspi=False)

    def hide(self) -> None:
        if not self._visible and not self._w0_active:
            return
        self._cancel_w0()
        self._visible = False
        self._content = None
        self._edge = 0
        self._reset_session()
        self._stop_relative_poll()
        self._client.hide(self)

    def _reset_session(self) -> None:
        self._anchor = None
        self._anchor_origin = None
        self._origin_client = ""
        self._fallback_root = None
        self._anchor_logical = False
        self._atspi_misses = 0
        self._session_locked = False
        self._hud_sent = False
        self._hud_upgraded = False
        self._reset_caret_notices()
        from auri.adapters.caret_root import clear_generation

        clear_generation(self._caret_root_gen)
        self._caret_root_gen = None

    def dispose(self) -> None:
        """引擎销毁：摘 CaretRoot 监听并停定时器，便于 Presenter 回收。"""
        from auri.adapters.caret_root import detach

        detach(self._on_caret_root)
        self._cancel_w0()
        self._stop_relative_poll()

    def on_user_select(self, page_index: int) -> None:
        self._on_select(page_index)

    def on_user_select_suggestion(self, slot_index: int) -> None:
        if self._on_select_suggestion is not None:
            self._on_select_suggestion(int(slot_index))

    def on_user_page(self, direction: int) -> None:
        self._on_page(direction)

    def on_user_action(self, action: int) -> None:
        if self._on_action is not None:
            self._on_action(action)

    def on_user_select_symbol(self, msg: p.UserSelectSymbol) -> None:
        # SymbolPad 由 FrameRenderer 的独立 owner 处理；候选 Presenter 忽略。
        return

    def on_user_symbol_nav(self, msg: p.UserSymbolNav) -> None:
        return

    def on_symbol_show_failed(self) -> None:
        return
