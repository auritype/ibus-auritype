"""input_adapter.py — IBus input/event → Session (composition)."""

from __future__ import annotations

import time

import logging

from gi.repository import GLib, IBus

from auri.abi.types import (
    AURI_DISPO_CONSUMED,
    AURI_FOCUS_ENTER,
    AURI_FOCUS_LEAVE,
    AURI_MOD_ALT,
    AURI_MOD_CONTROL,
    AURI_MOD_META,
    AURI_MOD_SHIFT,
    safe_auri_output,
)
from auri.domain.timing import FRAME_BUDGET_S, debug_timing_enabled, emit_timing_line
from auri.adapters.key_policy import (
    focus_direction_for_key,
    is_candidate_page_keyval,
    page_direction_for_key,
    symbol_pad_hotkey_matches,
)
from auri.panel.presenter import boundary_edge, focus_edge
from auri.adapters.platform_mapping import (
    is_secret_purpose,
    map_ibus_content_type,
    map_modifiers,
)

logger = logging.getLogger(__name__)

# IBus 在 Wayland 上常于同一输入上下文里插一拍 FocusOut → client=fake → 原 client。
# 立刻 FocusLeave 会藏面板并拆掉 FirstLocked。推迟离开，占位/同一 client 则取消。
_FOCUS_BOUNCE_MS = 40
_FOCUS_PLACEHOLDERS = frozenset({"", "fake"})


def focus_bounce_action(
    client: str,
    path: str = "",
    *,
    held_client: str = "",
    held_path: str = "",
    leave_pending: bool,
) -> str:
    """``ignore``：保持当前锚点宿主。``same``：离开已取消且 client+path 未变。``switch``：真切换。"""
    name = (client or "").strip()
    ic_path = (path or "").strip()
    hold = held_client or ""
    hold_path = (held_path or "").strip()
    if name.lower() in _FOCUS_PLACEHOLDERS and (leave_pending or hold):
        return "ignore"
    if leave_pending and name == hold and ic_path == hold_path:
        return "same"
    return "switch"


# Shift 键 Keysym（X11）：用于检测孤立 Shift Tap 释放事件，调度到期 wake-up。
SHIFT_L = 0xFFE1
SHIFT_R = 0xFFE2
# 略大于 Core 的 DOUBLE_TAP_WINDOW_MS(250)，保证 GLib 定时器到期时 deadline 已过。
SHIFT_TAP_TIMEOUT_MS = 300
# 诊断用：半角标点（`;` `:` `!` `<` `,` `.`）与全角标点的 keysym。
_SYMBOL_KEYVALS = frozenset(
    {
        0x0021,  # !
        0x002C,  # ,
        0x002E,  # .
        0x003A,  # :
        0x003B,  # ;
        0x003C,  # <
        0xFF01,  # ！
        0xFF0C,  # ，
        0xFF1A,  # ：
        0xFF1B,  # ；
    }
)
# Java XFilterEvent 停在 ProcessKeyEvent 的返回上。超过这个时间界面会明显卡住。
KEY_SYNC_BUDGET_S = 0.050


# X11 Caps_Lock keysym. Caps is the one PassThrough key whose empty frame is a
# real clear: Runtime flushed the composition, but the key must still reach the
# host to toggle the lock. Without this, the host keeps painting the old preedit.
CAPS_LOCK_KEYVAL = 0xFFE5


def should_replace_key_projection(
    is_press: bool, disposition: int, frame, *, force: bool = False
) -> bool:
    """是否用本帧全量替换 preedit/候选镜像。

    PassThrough 修饰键（Ctrl/Alt 按下）常带回空投影：``begin_frame`` 清空后
    Runtime 早退不 ``fast_freeze``。若按「缺省即清除」会藏掉仍在组合中的候选窗，
    导致 Ctrl+←/→ 分词跳转前面板已消失。与 KeyRelease 空帧同理。
    Caps 例外：空帧是 flush 后的真实清屏，由 ``force`` 放行。
    """
    if not is_press:
        return False
    if force:
        return True
    if int(disposition) == AURI_DISPO_CONSUMED:
        return True
    return bool(frame.preedit or frame.candidates or frame.commit)


class IBusInputAdapter:
    """Routes IBus input/focus/capability events into AuriSession."""

    def __init__(self, session, renderer, host, property_ui, engine=None):
        self._session = session
        self._renderer = renderer
        self._host = host
        self._properties = property_ui
        self._engine = engine
        # Platform resource：本物理翻页键已走 process_key Consumed，抑制同拍 do_page_*。
        # 不是 current_page / 候选副本。
        self._paged_in_process_key = False
        # Shift Tap 到期 wake-up 的 GLib 定时器 id（None = 无挂起）。
        self._shift_tap_timer_id = None
        # 上一键之后引擎报告的 preedit 字节数（仅诊断用，不含文本）。
        self._last_preedit_len = 0
        # 组合期间按下的 Shift 已被 IME 吞噬，配对吞掉它的释放。
        self._swallow_shift = False
        # 符号面板快捷键按下已被吞噬，配对吞掉主键的释放。
        self._swallow_symbol_release: int | None = None
        # Caps 首按带确认前缀 Commit：本拍吞噬以便宿主收下 CommitText，
        # idle 再 forward 按下；配对释放同样吞噬并 idle forward，保证灯仍翻转。
        self._caps_commit_forward_armed = False
        # 最近一次 IBus FocusIn 的 client。gnome-shell / fake 不是应用名。
        self._ibus_client = ""
        # 真实客户名（gtk-im 等）刚写入后的短时间。紧随的 fake / gnome-shell
        # 仍是同一次焦点，不能改记成另一个窗口。
        self._real_app_at = 0.0
        # 锚点用的焦点 client。fake 回弹不改它，也不立刻 FocusLeave。
        self._held_focus_client = ""
        self._held_focus_path = ""
        self._focus_leave_id: int | None = None

    # ── S/I 派发：process_key / reset ───────────────────────────────────────

    def process_key(self, keyval, keycode, state) -> bool:
        """IBus 按键入口。返回 True = 吞噬按键（Runtime 判定 consumed）。

        前端不持有模式状态，每键无条件送达 Runtime；
        路由决策由 Runtime 返回帧的 disposition 字段唯一决定。
        """
        modifiers = map_modifiers(state)
        is_press = (state & IBus.ModifierType.RELEASE_MASK) == 0
        self._preedit_len_before = self._last_preedit_len
        if not is_press and self._swallow_symbol_release == int(keyval):
            self._swallow_symbol_release = None
            return True
        if is_press:
            # 抬起不撤。空格抬起往往早于宿主回声 Reset，撤早了残部又会被清掉。
            self._renderer.disarm_clause_residual()
            self._renderer.flush_pending_commit()
            # 符号面板快捷键：没有组合时开/关面板；组合中照常交给 Runtime。
            if (
                not self._renderer.composing
                and symbol_pad_hotkey_matches(int(keyval), modifiers)
                and self._renderer.toggle_symbol_pad()
            ):
                self._swallow_symbol_release = int(keyval)
                return True
            # SymbolPad 键盘合同（D′）：Escape 关；方向键移网格焦点；Enter/空格上屏；
            # PageUp/Down 翻页；普通字符先关再处理一次。
            if self._renderer.symbol_pad_visible:
                from gi.repository import IBus as _IBus

                kv = int(keyval)
                if kv == int(_IBus.KEY_Escape):
                    self._renderer.close_symbol_pad(restore_candidates=True)
                    return True
                if kv in (int(_IBus.KEY_Page_Up), int(_IBus.KEY_KP_Page_Up)):
                    self._renderer.step_symbol_pad(-1)
                    return True
                if kv in (int(_IBus.KEY_Page_Down), int(_IBus.KEY_KP_Page_Down)):
                    self._renderer.step_symbol_pad(1)
                    return True
                if kv in (int(_IBus.KEY_Left), int(_IBus.KEY_KP_Left)):
                    self._renderer.move_symbol_pad_focus(-1, 0)
                    return True
                if kv in (int(_IBus.KEY_Right), int(_IBus.KEY_KP_Right)):
                    self._renderer.move_symbol_pad_focus(1, 0)
                    return True
                if kv in (int(_IBus.KEY_Up), int(_IBus.KEY_KP_Up)):
                    self._renderer.move_symbol_pad_focus(0, -1)
                    return True
                if kv in (int(_IBus.KEY_Down), int(_IBus.KEY_KP_Down)):
                    self._renderer.move_symbol_pad_focus(0, 1)
                    return True
                if kv in (
                    int(_IBus.KEY_Return),
                    int(_IBus.KEY_KP_Enter),
                    int(_IBus.KEY_space),
                    int(_IBus.KEY_KP_Space),
                ):
                    self._renderer.commit_symbol_pad_focus()
                    return True
                # 修饰键本身不关 Pad
                if kv not in (
                    int(_IBus.KEY_Shift_L),
                    int(_IBus.KEY_Shift_R),
                    int(_IBus.KEY_Control_L),
                    int(_IBus.KEY_Control_R),
                    int(_IBus.KEY_Alt_L),
                    int(_IBus.KEY_Alt_R),
                    int(_IBus.KEY_Meta_L),
                    int(_IBus.KEY_Meta_R),
                    int(_IBus.KEY_Super_L),
                    int(_IBus.KEY_Super_R),
                ):
                    self._renderer.close_symbol_pad(restore_candidates=True)
                    # fall through: process this key once

        consumed = False
        # 同步 XIM（Java）会阻塞到本函数返回。50ms 是冻结线；16.7ms 是 60 FPS 帧预算。
        t0 = time.perf_counter()
        debug_timing = debug_timing_enabled()
        lock_us = abi_us = paint_us = 0.0
        preedit_len = 0
        try:
            t_before_lock = time.perf_counter()
            with self._session.process_lock("process_key"):
                lock_us = (time.perf_counter() - t_before_lock) * 1_000_000.0
                bounds_before = self._renderer.page_bounds()
                focus_before = self._renderer.focus_bounds()
                self._session.clear_callback_refs()
                # Keycode 编码不变量：ABI keycode = X11 Keysym，传 keyval
                t_abi = time.perf_counter()
                out = self._session.process_key_raw(keyval, modifiers, is_press)
                abi_us = (time.perf_counter() - t_abi) * 1_000_000.0
                t_paint = time.perf_counter()
                with safe_auri_output(out) as frame:
                    # KeyRelease / PassThrough 空投影不是清组合（Ctrl 按下等）。
                    fdisp = int(frame.contents.disposition)
                    is_caps = int(keyval) == CAPS_LOCK_KEYVAL
                    consumed = self._renderer.apply_input_frame(
                        frame.contents,
                        replace_projection=should_replace_key_projection(
                            is_press,
                            fdisp,
                            frame.contents,
                            force=is_press and is_caps,
                        ),
                    )
                    # 现场诊断（INFO、无文本）：每次 commit 记下产生它的键与修饰位，
                    # 未消费的符号键也记一行——用于区分「引擎没产 commit」与「宿主收不到」。
                    _commit_ptr = frame.contents.commit
                    _commit_chars = (
                        int(_commit_ptr.contents.text.len) if _commit_ptr else 0
                    )
                    if _commit_ptr:
                        logger.info(
                            "key commit keyval=0x%04X mods=0x%X press=%d chars=%d",
                            int(keyval),
                            int(modifiers),
                            int(is_press),
                            _commit_chars,
                        )
                    elif not consumed and int(keyval) in _SYMBOL_KEYVALS:
                        logger.info(
                            "symbol passed through keyval=0x%04X mods=0x%X press=%d",
                            int(keyval),
                            int(modifiers),
                            int(is_press),
                        )
                    # Caps 帧带确认前缀 Commit 时 Runtime 仍标 PassThrough（灯须翻转）。
                    # 同拍返回 False 时，部分宿主（xterm.js 等）会丢掉刚发的 CommitText——
                    # 与组合中 Shift 同病。本拍改为吞噬，idle 再 forward Caps 给宿主翻灯。
                    if is_caps:
                        consumed = self._compose_caps_commit_owned(
                            is_press=is_press,
                            keyval=int(keyval),
                            keycode=int(keycode),
                            state=int(state),
                            commit_chars=_commit_chars,
                            consumed=consumed,
                        )
                    # [shift-debug] log mode on every key for tracing Shift toggle
                    fmode = int(frame.contents.mode)
                    # 只取长度不取文本：前端感知不到 secret 上下文，避免密码泄漏到日志。
                    _pe = frame.contents.preedit
                    preedit_len = _pe.contents.text.len if _pe else 0
                    logger.debug(
                        "[shift-debug] process_key: keyval=0x%04X mode=0x%04X disp=%d is_press=%d",
                        keyval,
                        fmode,
                        fdisp,
                        is_press,
                    )
                    # 现场诊断（DEBUG、无文本）：每键只有长度与判定，用来定位
                    # 「组合在哪个键上消失」。需要时用 AURI_DEBUG=1 打开。
                    if is_press:
                        logger.debug(
                            "key trace keyval=0x%04X mods=0x%X disp=%d mode=0x%X"
                            " preedit_in=%d preedit_out=%d",
                            int(keyval),
                            int(modifiers),
                            fdisp,
                            fmode,
                            self._last_preedit_len,
                            preedit_len,
                        )
                    self._last_preedit_len = preedit_len
                    self._properties.render(
                        fmode, getattr(frame.contents, "lock_obs", 0)
                    )
                    if consumed:
                        self._signal_page_boundary(
                            int(keyval),
                            is_press,
                            bounds_before,
                            focus_before,
                            modifiers,
                        )
                paint_us = (time.perf_counter() - t_paint) * 1_000_000.0
                # Must set before process_lock unwind drains do_page_up/down.
                if consumed and is_press and is_candidate_page_keyval(keyval):
                    self._paged_in_process_key = True
                elif is_press:
                    self._paged_in_process_key = False
        except RuntimeError:
            logger.error("process_key returned NULL frame; conservative pass-through")
            return False
        finally:
            elapsed = time.perf_counter() - t0
            over = elapsed >= FRAME_BUDGET_S
            if debug_timing or over:
                extra = f" preedit_len={preedit_len}" if debug_timing else ""
                emit_timing_line(
                    f"ibus_process_key: lock={lock_us:.0f}μs abi={abi_us / 1000.0:.1f}ms "
                    f"paint={paint_us:.0f}μs total={elapsed * 1000.0:.1f}ms "
                    f"budget={FRAME_BUDGET_S * 1000.0:.3f}ms over={int(over)}{extra}",
                    force=over,
                )
            if elapsed >= KEY_SYNC_BUDGET_S:
                logger.warning(
                    "process_key took %.1fms; sync XIM clients block until this returns",
                    elapsed * 1000.0,
                )
        consumed = self._compose_shift_owned(int(keyval), is_press, consumed)
        # Shift 释放 → 起一次性定时器：孤立 Shift Tap 到期后由 Runtime 时间决议。
        if not is_press and keyval in (SHIFT_L, SHIFT_R):
            self._schedule_shift_tap_timeout()
        return consumed

    def _compose_shift_owned(self, keyval: int, is_press: bool, consumed: bool) -> bool:
        """组合期间 Shift 归 IME：宿主一旦先看到 Shift↓，紧接着的 IME 提交在
        xterm.js（VS Code 集成终端）里会被整条丢掉——现场 `nihao：`/`nihao！` 文字与标点
        都不上屏，而无 Shift 的 `nihao，` 正常。

        按键仍原样送 Runtime（Shift Tap 切模式、`shift_pressed_alone` 判定不变），
        这里只改吞噬判定，并配对吞掉那次 Shift 的释放。
        """
        if keyval not in (SHIFT_L, SHIFT_R):
            return consumed
        if is_press:
            if self._preedit_len_before > 0:
                self._swallow_shift = True
            return consumed or self._swallow_shift
        if self._swallow_shift:
            self._swallow_shift = False
            return True
        return consumed

    def _compose_caps_commit_owned(
        self,
        *,
        is_press: bool,
        keyval: int,
        keycode: int,
        state: int,
        commit_chars: int,
        consumed: bool,
    ) -> bool:
        """Caps 首按带确认前缀 Commit：吞噬本拍，idle forward 以翻转 OS 灯。

        Runtime 合同（INV-24）要求 Caps 本身 PassedThrough，否则锁灯不亮。
        但同拍 PassThrough + CommitText 会被部分宿主丢掉——已确认汉字上屏失败，
        组合窗却已 ClearUI。空确认前缀的 Caps（只清拼音）仍原样透传。
        """
        if is_press:
            if commit_chars <= 0:
                self._caps_commit_forward_armed = False
                return consumed
            self._caps_commit_forward_armed = True
            self._schedule_caps_forward(keyval, keycode, state)
            return True
        if self._caps_commit_forward_armed:
            self._caps_commit_forward_armed = False
            self._schedule_caps_forward(keyval, keycode, state)
            return True
        return consumed

    def _schedule_caps_forward(self, keyval: int, keycode: int, state: int) -> None:
        """把已吞噬的 Caps 按/放延后交给宿主，避免与 CommitText 同串号互踩。"""
        engine = self._engine
        if engine is None:
            return
        kv, kc, st = int(keyval), int(keycode), int(state)

        def _forward() -> bool:
            try:
                engine.forward_key_event(kv, kc, st)
            except Exception:
                logger.exception(
                    "forward Caps Lock failed keyval=0x%04X state=0x%X", kv, st
                )
            return False

        GLib.idle_add(_forward)

    def _signal_page_boundary(
        self, keyval: int, is_press: bool, before, focus_before, modifiers: int
    ) -> None:
        """页码或候选焦点被夹住时通知面板张紧；松开发 0。

        成功翻页或高亮真的移动了也发 0，用来结束上一次张紧。
        Caps Lock / Num Lock 不算修饰，和内核选词路径一致。
        """
        direction = page_direction_for_key(keyval)
        if direction is not None:
            if not is_press:
                self._renderer.note_boundary(0)
                return
            edge = boundary_edge(direction, before, self._renderer.page_bounds())
            self._renderer.note_boundary(edge)
            return
        if modifiers & (
            AURI_MOD_SHIFT | AURI_MOD_CONTROL | AURI_MOD_ALT | AURI_MOD_META
        ):
            return
        focus_dir = focus_direction_for_key(keyval)
        if focus_dir is None:
            return
        if not is_press:
            self._renderer.note_boundary(0)
            return
        edge = focus_edge(focus_dir, focus_before, self._renderer.focus_bounds())
        self._renderer.note_boundary(edge)

    def _schedule_shift_tap_timeout(self) -> None:
        """孤立 Shift Tap：起一次性 GLib 定时器，到期驱动 Runtime 时间决议。

        Deadline / pending 归 Core（`pending_tap_deadline`）；这里只是平台的物理 wake-up。
        """
        if self._shift_tap_timer_id is not None:
            GLib.source_remove(self._shift_tap_timer_id)
            self._shift_tap_timer_id = None
        self._shift_tap_timer_id = GLib.timeout_add(
            SHIFT_TAP_TIMEOUT_MS, self._on_shift_tap_timeout
        )

    def _on_shift_tap_timeout(self) -> bool:
        self._shift_tap_timer_id = None
        session = self._session
        if session is None:
            return GLib.SOURCE_REMOVE
        try:
            now_ms = int(time.time() * 1000.0)
            with session.process_lock("shift_tap_timeout"):
                session.clear_callback_refs()
                out = session.advance_raw(now_ms)
                with safe_auri_output(out) as frame:
                    o = frame.contents
                    # Native→Direct 组合中断：帧带 raw preedit Commit，须全量替换投影
                    # （上屏拼音 + 清候选窗）。无 toggle 的空观察帧仍不扰动组合窗。
                    has_commit = bool(
                        o.commit and getattr(o.commit.contents.text, "len", 0)
                    )
                    self._renderer.apply_observation_frame(
                        o,
                        report_presented=True,
                        replace_projection=has_commit,
                    )
                    self._properties.render(
                        o.mode,
                        getattr(o, "lock_obs", 0),
                    )
        except Exception:
            logger.exception("shift tap timeout advance failed")
        return GLib.SOURCE_REMOVE

    def reset(self):
        """重置会话状态（IBus 上下文重置 / 焦点切换时触发）。

        Rust 层的 reduce_cancel 会 bump epoch、清零 revision，
        admission 层自动拒绝携带旧 epoch/revision 的异步结果，无需前端时间窗口。
        """
        # 分句上屏（空格选出「湖南省」，changshashi 还在组合）会同步 commit。
        # GTK / Wayland 常在这次上屏里回一次 Reset。那是回声，不是用户取消。
        # 焦点已经在离开时仍按真重置处理。
        if (
            self._renderer.clause_residual_armed() is True
            and self._focus_leave_id is None
        ):
            self._renderer.disarm_clause_residual()
            # 回声 Reset 也要先落地延迟中的上屏：漏刷一次就是"字没了"。
            # 但已排进 idle 的不要再同步刷——同回合两条 commit 在终端会互相覆盖。
            if not self._renderer.has_scheduled_pending_commit():
                self._renderer.flush_pending_commit()
            logger.info("ignore reset echoed by clause commit; residual stays")
            return
        self._renderer.disarm_clause_residual()
        if not self._renderer.has_scheduled_pending_commit():
            self._renderer.flush_pending_commit()
        self._session.queue_or_execute(self._send_reset)
        logger.info(
            "input reset. pending_commit=%s", self._renderer.has_pending_commit()
        )

    def _send_reset(self):
        with self._session.process_lock("reset"):
            self._session.clear_callback_refs()
            out = self._session.reset_raw()
            with safe_auri_output(out) as frame:
                self._renderer.apply_observation_frame(
                    frame.contents, report_presented=True, replace_projection=True
                )
                self._properties.render(
                    frame.contents.mode, getattr(frame.contents, "lock_obs", 0)
                )

    # ── E 事件：focus / content-type / candidate / surrounding（经 Stash）──

    # 真实客户名之后，坐标焦点跟着到来的时间。日志里是数毫秒。
    _APP_ANCHOR_S = 0.1

    def _anchor_real_app(self) -> None:
        self._real_app_at = time.monotonic()

    def _app_anchored(self) -> bool:
        return (time.monotonic() - self._real_app_at) < self._APP_ANCHOR_S

    def _cancel_focus_leave(self) -> bool:
        sid = self._focus_leave_id
        if sid is None:
            return False
        self._focus_leave_id = None
        try:
            GLib.source_remove(sid)
        except Exception:
            logger.debug("focus leave cancel failed", exc_info=True)
        return True

    def _commit_focus_leave(self) -> None:
        self._focus_leave_id = None
        self._held_focus_client = ""
        self._held_focus_path = ""
        self.detach_focus_listener()
        self._renderer.flush_pending_commit()
        self._session.queue_or_execute(self._send_focus, False, AURI_FOCUS_LEAVE, "")
        logger.info("Focus out.")

    def focus_in(self, client: str = "", path: str = ""):
        pending = self._cancel_focus_leave()
        ic_path = (path or "").strip()
        action = focus_bounce_action(
            client,
            ic_path,
            held_client=self._held_focus_client,
            held_path=self._held_focus_path,
            leave_pending=pending,
        )
        if action == "ignore":
            logger.info(
                "FOCUS_BOUNCE ignore client=%r path=%r keep=%r keep_path=%r",
                client,
                ic_path,
                self._held_focus_client,
                self._held_focus_path,
            )
            # SymbolPad 在真切应用时也常先收到 fake FocusIn；若只取消离开，
            # 面板会留在别的应用上方，回来后点击无法可靠上屏（抓取/宿主已变）。
            # 有 Pad 时重新武装离开：假回弹会被随后的 same FocusIn 再取消。
            if pending and self._renderer.symbol_pad_visible:
                self.focus_out()
            self._properties.push_properties()
            return
        if action == "same":
            logger.info("FOCUS_BOUNCE same client=%r path=%r", client, ic_path)
            self._properties.push_properties()
            return
        if (
            pending
            and self._held_focus_client
            and (client or "") != self._held_focus_client
        ):
            self._commit_focus_leave()
        self._held_focus_client = client or ""
        self._held_focus_path = ic_path
        # 焦点恢复：重新注册 Property（GNOME Shell 可能丢弃前次注册）
        self._ibus_client = client or ""
        from auri.adapters.mode_policy import app_id_from_client

        if app_id_from_client(self._ibus_client):
            self._anchor_real_app()
        from auri.adapters.atspi_geometry import set_focused_app_listener

        set_focused_app_listener(self._on_focused_app)
        self._properties.push_properties()
        self._renderer.set_focus_client(client, ic_path)
        self._session.queue_or_execute(
            self._send_focus, True, AURI_FOCUS_ENTER, client or ""
        )
        logger.info("Focus in (client %r path %r).", client, ic_path)

    def _on_focused_app(self, app_id: str) -> None:
        """Wayland 焦点的 IBus 客户名只有 gnome-shell。窗口进程名晚到时补上。"""
        from auri.adapters.mode_policy import app_id_from_client

        if not self._session.is_alive:
            return
        if app_id_from_client(self._ibus_client) or self._app_anchored():
            return
        self._session.queue_or_execute(self._apply_focused_app, app_id)

    def _apply_focused_app(self, app_id: str) -> None:
        if not self._session.is_alive:
            return
        with self._session.process_lock("focus-app"):
            if not self._session.is_alive:
                return
            self._session.clear_callback_refs()
            self._session.set_app_identity_raw(app_id)
            out = self._session.focus_raw(True, AURI_FOCUS_ENTER)
            self._paint_focus_frame(out, focused=True)
        logger.info("Focus application %r (ibus client %r).", app_id, self._ibus_client)

    def detach_focus_listener(self) -> None:
        """focus_out / destroy：摘掉本实例的 AT-SPI 焦点回调，避免死会话被补发 focus。"""
        from auri.adapters.atspi_geometry import clear_focused_app_listener

        clear_focused_app_listener(self._on_focused_app)

    def focus_out(self):
        """推迟 FocusLeave。紧随的 ``fake`` / 同一 client 会取消，避免拆掉已锁定锚点。"""
        if self._focus_leave_id is not None:
            return

        def _cb() -> bool:
            if self._focus_leave_id is None:
                return False
            self._commit_focus_leave()
            return False

        try:
            self._focus_leave_id = int(GLib.timeout_add(_FOCUS_BOUNCE_MS, _cb))
        except Exception:
            logger.debug("focus bounce timer unavailable; leave now", exc_info=True)
            self._commit_focus_leave()

    def _send_focus(self, focused: bool, reason: int, client: str = ""):
        if not self._session.is_alive:
            return
        with self._session.process_lock("focus"):
            if not self._session.is_alive:
                return
            self._session.clear_callback_refs()
            if focused:
                from auri.adapters.atspi_geometry import focused_app_image
                from auri.adapters.mode_policy import identity_for_focus

                app_id = identity_for_focus(
                    client,
                    focused_app_image(),
                    anchored=self._app_anchored(),
                )
                if app_id:
                    self._session.set_app_identity_raw(app_id)
                    logger.info("Focus application %r (client %r).", app_id, client)
            out = self._session.focus_raw(focused, reason)
            self._paint_focus_frame(out, focused=focused)

    def _paint_focus_frame(self, out, *, focused: bool) -> None:
        with safe_auri_output(out) as frame:
            self._renderer.apply_observation_frame(
                frame.contents, report_presented=True, replace_projection=True
            )
            if not focused:
                if self._renderer.symbol_pad_visible:
                    self._renderer.close_symbol_pad(restore_candidates=False)
                self._renderer.hide_panel()
            self._properties.render(
                frame.contents.mode,
                getattr(frame.contents, "lock_obs", 0),
                ime_engaged=focused,
            )

    def set_content_type(self, purpose, hints):
        engine = self._engine
        parent = getattr(IBus.Engine, "do_set_content_type", None)
        if parent:
            parent(engine, purpose, hints)
        hint, auri_purpose, direction = map_ibus_content_type(purpose, hints)
        self._host.update_content_type(hint, auri_purpose, direction)
        hints_enum = getattr(IBus, "InputHints", None)
        private = (
            int(getattr(hints_enum, "PRIVATE", 1 << 11)) if hints_enum else (1 << 11)
        )
        self._renderer.set_secret_input(
            is_secret_purpose(purpose) or bool(hints & private)
        )
        self._session.queue_or_execute(
            self._send_content_type, hint, auri_purpose, direction
        )
        logger.info(
            "set_content_type: hint=%d purpose=%d direction=%d "
            "(ibus_purpose=%s ibus_hints=%s)",
            hint,
            auri_purpose,
            direction,
            purpose,
            hints,
        )

    def _send_content_type(self, hint: int, purpose: int, direction: int):
        with self._session.process_lock("content_type"):
            self._session.clear_callback_refs()
            out = self._session.content_type_changed_ex_raw(hint, purpose, direction)
            with safe_auri_output(out) as frame:
                self._renderer.apply_observation_frame(
                    frame.contents, report_presented=True, replace_projection=True
                )
                self._properties.render(
                    frame.contents.mode, getattr(frame.contents, "lock_obs", 0)
                )

    def candidate_clicked(self, index):
        self._session.queue_or_execute(self._send_candidate_selected, int(index))

    def suggestion_clicked(self, slot_index: int):
        self._session.queue_or_execute(self._send_suggestion_selected, int(slot_index))

    def _send_candidate_selected(self, index: int):
        with self._session.process_lock("candidate_selected"):
            self._session.clear_callback_refs()
            out = self._session.candidate_selected_raw(index)
            with safe_auri_output(out) as frame:
                self._renderer.apply_observation_frame(
                    frame.contents, report_presented=True, replace_projection=True
                )
                self._properties.render(
                    frame.contents.mode, getattr(frame.contents, "lock_obs", 0)
                )

    def _send_suggestion_selected(self, slot_index: int):
        with self._session.process_lock("suggestion_selected"):
            self._session.clear_callback_refs()
            out = self._session.suggestion_selected_raw(slot_index)
            with safe_auri_output(out) as frame:
                self._renderer.apply_observation_frame(
                    frame.contents, report_presented=True, replace_projection=True
                )
                self._properties.render(
                    frame.contents.mode, getattr(frame.contents, "lock_obs", 0)
                )

    def page(self, direction: int):
        self._session.queue_or_execute(self._send_candidate_page, int(direction))

    def panel_page(self, direction: int):
        """面板 ‹ › / 滚轮翻页：不是物理翻页键，不受同拍抑制。"""
        self._paged_in_process_key = False
        self.page(direction)

    def _send_candidate_page(self, direction: int):
        if self._paged_in_process_key:
            self._paged_in_process_key = False
            return
        with self._session.process_lock("candidate_page"):
            self._session.clear_callback_refs()
            out = self._session.candidate_page_raw(direction)
            with safe_auri_output(out) as frame:
                o = frame.contents
                # Empty page frame must not replace-hide the page just painted.
                self._renderer.apply_observation_frame(
                    o, report_presented=True, replace_projection=bool(o.candidates)
                )
                self._properties.render(o.mode, getattr(o, "lock_obs", 0))

    def set_surrounding_text(self, text, cursor_pos, anchor_pos):
        engine = self._engine
        parent = getattr(IBus.Engine, "do_set_surrounding_text", None)
        if parent:
            parent(engine, text, cursor_pos, anchor_pos)
        s = text.get_text() if hasattr(text, "get_text") else (text or "")
        self._session.queue_or_execute(
            self._send_surrounding, s, int(cursor_pos), int(anchor_pos)
        )

    def _send_surrounding(self, text: str, cursor_char: int, anchor_char: int):
        with self._session.process_lock("surrounding"):
            self._session.clear_callback_refs()
            out = self._session.surrounding_text_raw(text, cursor_char, anchor_char)
            with safe_auri_output(out) as frame:
                self._renderer.apply_observation_frame(frame.contents)
                self._properties.render(
                    frame.contents.mode, getattr(frame.contents, "lock_obs", 0)
                )

    def set_cursor_location(self, x, y, w, h):
        """Caret bounds → panel anchor + session. Parent vfunc is called by assembly."""
        self._renderer.set_caret(int(x), int(y), int(w), int(h))
        self._session.queue_or_execute(self._send_caret, int(x), int(y), int(w), int(h))

    def set_cursor_location_relative(self, x, y, w, h):
        """Surface-relative caret (IBus bus eavesdrop). Never treated as root coords."""
        self._renderer.set_caret_relative(int(x), int(y), int(w), int(h))

    def _send_caret(self, x: int, y: int, w: int, h: int):
        with self._session.process_lock("caret"):
            self._session.clear_callback_refs()
            out = self._session.caret_bounds_raw(x, y, w, h)
            with safe_auri_output(out) as frame:
                self._renderer.apply_observation_frame(frame.contents)
                self._properties.render(
                    frame.contents.mode, getattr(frame.contents, "lock_obs", 0)
                )

    def set_capabilities(self, caps):
        engine = self._engine
        parent = getattr(IBus.Engine, "do_set_capabilities", None)
        if parent:
            parent(engine, caps)
        surrounding = bool(caps & IBus.Capabilite.SURROUNDING_TEXT)
        preedit_visible = bool(caps & IBus.Capabilite.PREEDIT_TEXT)
        self._host.update_surrounding_capability(surrounding)
        self._host.update_preedit_capability(preedit_visible)
        self._renderer.set_host_preedit_capable(preedit_visible)
        logger.info(
            "set_capabilities: surrounding=%s preedit_text=%s raw=0x%x",
            surrounding,
            preedit_visible,
            int(caps),
        )
        self._session.queue_or_execute(self._send_capability)

    def _send_capability(self):
        with self._session.process_lock("capability"):
            self._session.clear_callback_refs()
            out = self._session.capability_changed_raw(self._host.capabilities)
            with safe_auri_output(out) as frame:
                self._renderer.apply_observation_frame(frame.contents)
                self._properties.render(
                    frame.contents.mode, getattr(frame.contents, "lock_obs", 0)
                )
