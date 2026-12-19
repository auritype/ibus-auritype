"""Panel Protocol 客户端：拉起 ``auritype-panel``、收发、看门狗与退避重启。

进程级单例（:func:`get_client`）。一个引擎进程只有一个面板；各引擎实例的
:class:`~auri.panel.presenter.CandidatePresenter` 共享它，``frame_id`` 与
``epoch`` 因此在进程内全局单调。

全部回调运行在 GLib 主循环线程；本模块不持有任何 IBus 对象。
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
import weakref
from collections import deque
from typing import Callable, Protocol

from gi.repository import GLib

from auri.panel import protocol as p
from auri.runtime_bootstrap import (
    PANEL_DISABLED,
    PANEL_ENV,
    get_runtime,
)

logger = logging.getLogger(__name__)

CHILD_FD = 3

HEARTBEAT_MS = 500
ACK_CHECK_MS = 100
ACK_TIMEOUT_S = 0.2
ACK_MISS_LIMIT = 3
# 快捷键 Toggle：首帧未 Ack 时短暂吞连按；超时后允许再 Toggle，避免丢帧时卡住。
SYMBOL_ACK_GUARD_S = 0.5
BACKOFF_MIN_MS = 100
BACKOFF_MAX_MS = 3200
# 存活超过该时长后退出视为偶发故障，退避归零。
STABLE_S = 10.0
EOF_REAP_GRACE_MS = 1000
# P2-2-a：Hide 后空闲超过该毫秒则退出面板进程；下次 Show 再拉起。0 = 禁用。
# 可用环境变量 AURITYPE_PANEL_IDLE_EXIT_MS 覆盖。
DEFAULT_IDLE_EXIT_MS = 600_000
# 2 参数错误 / 3 协议版本不符 / 5 无 Renderer：重启无意义。4（无 Surface）可能是
# 会话早期显示服务器未就绪，继续按退避重试。
PERMANENT_EXIT_CODES = frozenset({2, 3, 5})


def idle_exit_ms() -> int:
    raw = os.environ.get(
        "AURITYPE_PANEL_IDLE_EXIT_MS", str(DEFAULT_IDLE_EXIT_MS)
    ).strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_IDLE_EXIT_MS


# 写端满时只保留每个槽位的最新一条，按此顺序冲刷（样式 → 锚点 → 显隐）。
_SLOTS = ("style", "anchor", "vis")

_LOG_LEVELS = {
    p.LOG_DEBUG: logging.DEBUG,
    p.LOG_INFO: logging.INFO,
    p.LOG_WARN: logging.WARNING,
    p.LOG_ERROR: logging.ERROR,
}


class PanelListener(Protocol):
    def on_user_select(self, page_index: int) -> None: ...

    def on_user_page(self, direction: int) -> None: ...

    def on_user_action(self, action: int) -> None: ...

    def on_user_select_suggestion(self, slot_index: int) -> None: ...

    def on_user_select_symbol(self, msg: p.UserSelectSymbol) -> None: ...

    def on_user_symbol_nav(self, msg: p.UserSymbolNav) -> None: ...

    def on_symbol_show_failed(self) -> None:
        """面板对 ShowSymbolPad 回了空 Ack（画出失败）。可选实现。"""


def find_panel_executable() -> str | None:
    """解析面板可执行文件（委托 runtime_bootstrap；installed 忽略 CARGO_TARGET_DIR）。"""
    snap = get_runtime(anchor_file=__file__)
    if os.environ.get(PANEL_ENV, "").strip().lower() == PANEL_DISABLED:
        return None
    return snap.panel.path


def spawn_panel(executable: str) -> tuple[int, socket.socket]:
    """以 ``--ipc-fd 3`` 拉起面板；返回 ``(pid, 父端 socket)``。

    ``posix_spawn`` 在多线程进程里安全（Runtime 自有线程，``preexec_fn`` 不可用）；
    Python 自建 fd 默认不可继承，子进程只拿到 0/1/2 与 3。
    """
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        src = child.fileno()
        if src == CHILD_FD:
            src = os.dup(src)
        try:
            pid = os.posix_spawn(
                executable,
                [executable, "--ipc-fd", str(CHILD_FD)],
                os.environ,
                file_actions=[
                    (os.POSIX_SPAWN_DUP2, src, CHILD_FD),
                    (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
                    (os.POSIX_SPAWN_OPEN, 1, os.devnull, os.O_WRONLY, 0),
                ],
            )
        finally:
            if src != child.fileno():
                os.close(src)
    except BaseException:
        parent.close()
        raise
    finally:
        child.close()
    return pid, parent


class PanelClient:
    def __init__(
        self,
        executable: str | None = None,
        *,
        spawner: Callable[[str], tuple[int, socket.socket]] = spawn_panel,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._executable = executable
        self._spawner = spawner
        self._clock = clock
        self._sock: socket.socket | None = None
        self._pid: int | None = None
        self._started_at = 0.0
        self._io_id: int | None = None
        self._out_id: int | None = None
        self._child_id: int | None = None
        self._reap_id: int | None = None
        self._restart_id: int | None = None
        self._idle_id: int | None = None
        self._heartbeat_id: int | None = None
        self._ack_id: int | None = None
        self._backoff_ms = BACKOFF_MIN_MS
        self._idle_exit_ms = idle_exit_ms()
        self._disabled = False
        self._closing = False
        # 空闲主动退出后为 True：子进程退出不调度重启，等下次 Show/start。
        self._parked = False
        self._seq = 0
        self._frame_id = 0
        self._epoch = 0
        self._style = p.Style()
        self._anchor: p.SetAnchor | None = None
        self._vis: p.Show | p.Hide | p.ShowSymbolPad | p.HideSymbolPad | None = None
        self._owner: weakref.ReferenceType[PanelListener] | None = None
        self._pending: dict[str, tuple[p.Msg, bytes]] = {}
        self._unacked: deque[tuple[int, float]] = deque()
        self.renderer: int | None = None
        self.surface: int | None = None
        self.last_exit_code: int | None = None

    # ── 标识 ────────────────────────────────────────────────────────────

    def next_frame_id(self) -> int:
        self._frame_id += 1
        return self._frame_id

    def new_epoch(self) -> int:
        self._epoch += 1
        return self._epoch

    @property
    def connected(self) -> bool:
        return self._sock is not None

    @property
    def shown_frame_id(self) -> int | None:
        if isinstance(self._vis, p.Show):
            return self._vis.frame_id
        if isinstance(self._vis, p.ShowSymbolPad):
            return self._vis.frame_id
        return None

    @property
    def shown_symbol_session_id(self) -> int | None:
        if isinstance(self._vis, p.ShowSymbolPad):
            return self._vis.session_id
        return None

    def symbol_show_pending(self) -> bool:
        """当前 ``ShowSymbolPad`` 已发出、面板尚未 Ack。

        冷启动时首帧绘制可能晚于用户连按；Toggle 在此期间不得关面板。
        超过 ``SYMBOL_ACK_GUARD_S`` 仍未 Ack（例如面板把帧当陈旧丢掉）则放行，
        避免快捷键一直被吞。
        """
        if not isinstance(self._vis, p.ShowSymbolPad):
            return False
        frame_id = self._vis.frame_id
        now = self._clock()
        for fid, sent in self._unacked:
            if fid == frame_id:
                return (now - sent) < SYMBOL_ACK_GUARD_S
        return False

    def is_owner(self, listener: PanelListener) -> bool:
        return self._owner is not None and self._owner() is listener

    # ── 进程生命周期 ────────────────────────────────────────────────────

    def start(self) -> bool:
        if self._sock is not None or self._disabled or self._closing:
            return self._sock is not None
        self._cancel_idle_exit()
        self._parked = False
        if self._executable is None and os.environ.get(PANEL_ENV) == PANEL_DISABLED:
            self._disabled = True
            return False
        exe = self._executable or find_panel_executable()
        if exe is None:
            logger.error("auritype-panel not found; candidates will not be shown")
            self._disabled = True
            return False
        self._executable = exe
        try:
            pid, sock = self._spawner(exe)
        except OSError:
            logger.exception("failed to spawn %s", exe)
            self._schedule_restart()
            return False
        logger.info("panel started pid=%d exe=%s", pid, exe)
        self._pid = pid
        self._child_id = GLib.child_watch_add(
            GLib.PRIORITY_DEFAULT, pid, self._on_child_exit
        )
        self.attach(sock)
        return True

    def attach(self, sock: socket.socket) -> None:
        """接入已连接的 socket 并完成握手；测试可直接传入 socketpair 一端。"""
        sock.setblocking(False)
        self._sock = sock
        self._started_at = self._clock()
        self._io_id = GLib.unix_fd_add_full(
            GLib.PRIORITY_DEFAULT,
            sock.fileno(),
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self._on_readable,
        )
        self._send(p.Hello(p.VERSION, os.getpid()))
        self._send(p.SetStyle(self._style), "style")
        if self._anchor is not None:
            self._send(self._anchor, "anchor")
        if self._panel_visible() and self._vis is not None:
            self._send(self._vis, "vis")
            self._arm_heartbeat()

    def shutdown(self) -> None:
        """引擎退出：请面板退出，不再重启。"""
        self._closing = True
        self._parked = False
        self._cancel_idle_exit()
        if self._sock is not None:
            self._send(p.Shutdown())
        self._teardown()
        if self._restart_id is not None:
            GLib.source_remove(self._restart_id)
            self._restart_id = None

    def _teardown(self, kill: bool = False) -> None:
        # 崩溃/EOF 路径也必须清掉空闲定时器，否则稍后 _on_idle_exit 会误设 _parked，
        # 把已安排的退避重启吃掉。
        self._cancel_idle_exit()
        for attr in ("_io_id", "_out_id", "_heartbeat_id", "_ack_id"):
            source = getattr(self, attr)
            if source is not None:
                GLib.source_remove(source)
                setattr(self, attr, None)
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        self._pending.clear()
        self._unacked.clear()
        if self._pid is not None:
            if kill:
                self._signal(signal.SIGKILL)
            elif self._reap_id is None:
                self._reap_id = GLib.timeout_add(
                    EOF_REAP_GRACE_MS, self._kill_lingering
                )

    def _signal(self, sig: int) -> None:
        if self._pid is None:
            return
        try:
            os.kill(self._pid, sig)
        except ProcessLookupError:
            pass

    def _kill_lingering(self) -> bool:
        self._reap_id = None
        self._signal(signal.SIGKILL)
        return GLib.SOURCE_REMOVE

    def _on_lost(self, reason: str, *, kill: bool = False) -> None:
        logger.warning("panel connection lost (%s) pid=%s", reason, self._pid)
        self._teardown(kill=kill)
        if self._pid is None:
            self._schedule_restart()

    def _on_child_exit(self, pid: int, status: int) -> None:
        if pid != self._pid:
            return
        code = os.waitstatus_to_exitcode(status)
        self.last_exit_code = code
        lived = self._clock() - self._started_at
        self._pid = None
        self._child_id = None
        if self._reap_id is not None:
            GLib.source_remove(self._reap_id)
            self._reap_id = None
        # sock 可能已在 EOF 路径拆掉；仍要取消空闲定时器（见 _teardown 注释）。
        self._cancel_idle_exit()
        if self._sock is not None:
            self._teardown()
        if self._closing or self._parked:
            return
        if code in PERMANENT_EXIT_CODES:
            logger.error("panel exited with %d; not restarting", code)
            self._disabled = True
            return
        logger.warning("panel exited with %d after %.1fs", code, lived)
        if lived >= STABLE_S:
            self._backoff_ms = BACKOFF_MIN_MS
        self._schedule_restart()

    def _schedule_restart(self) -> None:
        if (
            self._restart_id is not None
            or self._disabled
            or self._closing
            or self._parked
        ):
            return
        delay = self._backoff_ms
        self._backoff_ms = min(self._backoff_ms * 2, BACKOFF_MAX_MS)
        logger.info("restarting panel in %d ms", delay)
        self._restart_id = GLib.timeout_add(delay, self._on_restart_due)

    def _on_restart_due(self) -> bool:
        self._restart_id = None
        self.start()
        return GLib.SOURCE_REMOVE

    def _arm_idle_exit(self) -> None:
        self._cancel_idle_exit()
        if (
            self._idle_exit_ms <= 0
            or self._closing
            or self._disabled
            or self._sock is None
        ):
            return
        self._idle_id = GLib.timeout_add(self._idle_exit_ms, self._on_idle_exit)

    def _cancel_idle_exit(self) -> None:
        if self._idle_id is not None:
            GLib.source_remove(self._idle_id)
            self._idle_id = None

    def _panel_visible(self) -> bool:
        return isinstance(self._vis, (p.Show, p.ShowSymbolPad))

    def _on_idle_exit(self) -> bool:
        self._idle_id = None
        if self._closing or self._disabled or self._panel_visible():
            return GLib.SOURCE_REMOVE
        logger.info(
            "panel idle exit after %d ms hidden; will respawn on next show",
            self._idle_exit_ms,
        )
        self._parked = True
        if self._restart_id is not None:
            GLib.source_remove(self._restart_id)
            self._restart_id = None
        if self._sock is not None:
            self._send(p.Shutdown())
        self._teardown()
        return GLib.SOURCE_REMOVE

    # ── 下行 ────────────────────────────────────────────────────────────

    def set_style(self, style: p.Style) -> None:
        if style == self._style:
            return
        self._style = style
        self._send(p.SetStyle(style), "style")

    def set_anchor(self, anchor: p.SetAnchor) -> None:
        self._anchor = anchor
        self._send(anchor, "anchor")

    def show(self, show: p.Show, owner: PanelListener) -> None:
        # Presenter 在 opening 路径会先 start()；此处只取消空闲退出计时。
        self._cancel_idle_exit()
        self._owner = weakref.ref(owner)
        self._vis = show
        self._send(show, "vis")
        self._arm_heartbeat()

    def show_symbol_pad(self, show: p.ShowSymbolPad, owner: PanelListener) -> None:
        self._cancel_idle_exit()
        self._owner = weakref.ref(owner)
        self._vis = show
        self._send(show, "vis")
        self._arm_heartbeat()

    def hide_symbol_pad(self, owner: PanelListener, session_id: int) -> None:
        if not self.is_owner(owner):
            return
        if not isinstance(self._vis, p.ShowSymbolPad):
            return
        if self._vis.session_id != session_id:
            return
        self._vis = p.HideSymbolPad(session_id)
        self._send(self._vis, "vis")
        self._disarm_heartbeat()
        self._arm_idle_exit()

    def hide(self, owner: PanelListener) -> None:
        """只有当前呈现方能隐藏面板；焦点切换的先后顺序不影响新焦点的候选。"""
        if not self.is_owner(owner):
            return
        if isinstance(self._vis, p.ShowSymbolPad):
            self.hide_symbol_pad(owner, self._vis.session_id)
            return
        if not isinstance(self._vis, p.Show):
            return
        self._vis = p.Hide(self._vis.epoch)
        self._send(self._vis, "vis")
        self._disarm_heartbeat()
        self._arm_idle_exit()

    def _send(self, msg: p.Msg, slot: str | None = None) -> None:
        if self._sock is None:
            return
        data = p.encode(msg, self._seq)
        if data is None:
            logger.warning("panel frame too large, dropped %s", type(msg).__name__)
            return
        self._seq = (self._seq + 1) & 0xFFFFFFFF
        if self._pending:
            if slot is not None:
                self._pending[slot] = (msg, data)
            return
        if not self._write(msg, data) and slot is not None:
            self._pending[slot] = (msg, data)
            self._arm_out()

    def _write(self, msg: p.Msg, data: bytes) -> bool:
        """返回 ``False`` 表示对端忙；连接错误转入重启路径。"""
        sock = self._sock
        if sock is None:
            return True
        try:
            sock.send(data)
        except BlockingIOError:
            return False
        except OSError as e:
            self._on_lost(f"send: {e.strerror}")
            return True
        if isinstance(msg, (p.Show, p.ShowSymbolPad)):
            self._unacked.append((msg.frame_id, self._clock()))
            self._arm_ack_check()
        return True

    def _arm_out(self) -> None:
        if self._out_id is None and self._sock is not None:
            self._out_id = GLib.unix_fd_add_full(
                GLib.PRIORITY_DEFAULT,
                self._sock.fileno(),
                GLib.IOCondition.OUT,
                self._on_writable,
            )

    def _on_writable(self, _fd: int, _cond: int) -> bool:
        for slot in _SLOTS:
            item = self._pending.get(slot)
            if item is None:
                continue
            if not self._write(*item):
                return GLib.SOURCE_CONTINUE
            if self._sock is None:
                return GLib.SOURCE_REMOVE
            del self._pending[slot]
        self._out_id = None
        return GLib.SOURCE_REMOVE

    # ── 活性 ────────────────────────────────────────────────────────────

    def _arm_heartbeat(self) -> None:
        if self._heartbeat_id is None and self._sock is not None:
            self._heartbeat_id = GLib.timeout_add(HEARTBEAT_MS, self._on_heartbeat)

    def _disarm_heartbeat(self) -> None:
        if self._heartbeat_id is not None:
            GLib.source_remove(self._heartbeat_id)
            self._heartbeat_id = None

    def _on_heartbeat(self) -> bool:
        # Show 与 ShowSymbolPad 都算可见；否则 Pad 无心跳 → 面板 2s 活性超时自隐。
        if not self._panel_visible() or self._sock is None:
            self._heartbeat_id = None
            return GLib.SOURCE_REMOVE
        self._send(p.Heartbeat())
        return GLib.SOURCE_CONTINUE

    def _arm_ack_check(self) -> None:
        if self._ack_id is None:
            self._ack_id = GLib.timeout_add(ACK_CHECK_MS, self._on_ack_check)

    def _on_ack_check(self) -> bool:
        if self.check_acks():
            return GLib.SOURCE_CONTINUE
        self._ack_id = None
        return GLib.SOURCE_REMOVE

    def check_acks(self) -> bool:
        """返回 ``True`` 表示仍有未确认帧需要继续检查。"""
        now = self._clock()
        overdue = sum(1 for _, sent in self._unacked if now - sent > ACK_TIMEOUT_S)
        if overdue >= ACK_MISS_LIMIT:
            self._on_lost(f"{overdue} frames unacknowledged", kill=True)
            return False
        return bool(self._unacked)

    # ── 上行 ────────────────────────────────────────────────────────────

    def _on_readable(self, _fd: int, cond: int) -> bool:
        sock = self._sock
        if sock is None:
            return GLib.SOURCE_REMOVE
        while True:
            try:
                data = sock.recv(p.MAX_FRAME + 1)
            except BlockingIOError:
                break
            except OSError as e:
                self._io_id = None
                self._on_lost(f"recv: {e.strerror}")
                return GLib.SOURCE_REMOVE
            if not data:
                self._io_id = None
                self._on_lost("eof")
                return GLib.SOURCE_REMOVE
            try:
                _, msg = p.decode(data)
            except p.PanelDecodeError as e:
                logger.warning("bad frame from panel: %s", e)
                continue
            self._dispatch(msg)
            if self._sock is None:
                return GLib.SOURCE_REMOVE
        if cond & (GLib.IOCondition.HUP | GLib.IOCondition.ERR):
            self._io_id = None
            self._on_lost("hangup")
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _dispatch(self, msg: p.Msg) -> None:
        if isinstance(msg, p.Ack):
            while self._unacked and self._unacked[0][0] <= msg.frame_id:
                self._unacked.popleft()
            if self._clock() - self._started_at >= STABLE_S:
                self._backoff_ms = BACKOFF_MIN_MS
            # SymbolPad 画出失败也会 Ack 0×0；收回 Bridge 侧 visible，避免快捷键空关。
            if (
                isinstance(self._vis, p.ShowSymbolPad)
                and msg.frame_id == self._vis.frame_id
                and (msg.w == 0 or msg.h == 0)
            ):
                logger.warning(
                    "symbol pad Ack empty %dx%d frame=%d; treating as hidden",
                    msg.w,
                    msg.h,
                    msg.frame_id,
                )
                sid = self._vis.session_id
                self._vis = p.HideSymbolPad(sid)
                self._disarm_heartbeat()
                self._arm_idle_exit()
                owner = self._owner() if self._owner is not None else None
                failed = getattr(owner, "on_symbol_show_failed", None)
                if callable(failed):
                    try:
                        failed()
                    except Exception:
                        logger.debug("on_symbol_show_failed failed", exc_info=True)
        elif isinstance(
            msg,
            (
                p.UserSelect,
                p.UserPage,
                p.UserAction,
                p.UserSelectSuggestion,
                p.UserSelectSymbol,
                p.UserSymbolNav,
            ),
        ):
            owner = self._owner() if self._owner is not None else None
            if isinstance(msg, (p.UserSelectSymbol, p.UserSymbolNav)):
                if (
                    owner is None
                    or msg.frame_id != self.shown_frame_id
                    or msg.session_id != self.shown_symbol_session_id
                ):
                    logger.debug(
                        "drop %s for stale symbol session/frame",
                        type(msg).__name__,
                    )
                elif isinstance(msg, p.UserSelectSymbol):
                    cb = getattr(owner, "on_user_select_symbol", None)
                    if cb is not None:
                        cb(msg)
                else:
                    cb = getattr(owner, "on_user_symbol_nav", None)
                    if cb is not None:
                        cb(msg)
            elif owner is None or msg.frame_id != self.shown_frame_id:
                logger.debug(
                    "drop %s for stale frame %d", type(msg).__name__, msg.frame_id
                )
            elif isinstance(msg, p.UserSelect):
                owner.on_user_select(msg.page_index)
            elif isinstance(msg, p.UserPage):
                owner.on_user_page(msg.dir)
            elif isinstance(msg, p.UserSelectSuggestion):
                cb = getattr(owner, "on_user_select_suggestion", None)
                if cb is not None:
                    cb(msg.slot_index)
            else:
                owner.on_user_action(msg.action)
        elif isinstance(msg, p.HelloAck):
            self.renderer, self.surface = msg.renderer, msg.surface
            logger.info(
                "panel ready: renderer=%d surface=%d", msg.renderer, msg.surface
            )
        elif isinstance(msg, p.Log):
            logger.log(
                _LOG_LEVELS.get(msg.level, logging.INFO),
                "panel[%d]: %s",
                msg.code,
                msg.detail,
            )


_client: PanelClient | None = None


def get_client() -> PanelClient:
    global _client
    if _client is None:
        _client = PanelClient()
    return _client
