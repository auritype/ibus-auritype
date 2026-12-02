"""IBus 总线上窃听 InputContext 光标位置（ADR-0002 P1）。

IBus 常不把 ``SetCursorLocation*`` 交给 Engine（相对坐标「对引擎用处不大」）。
自绘面板禁用 LookupTable 后需在 IBus 私有总线上 ``eavesdrop``，按 focus 的
InputContext 路径投递给 Bridge。

数据生命周期::

    _recent     抢跑缓冲 ≤2s；(path,member)+client；**不是**切回记忆
    bind        挂当前 IC 回调；bind(None) 只解绑，不清表
    detach      Factory 拆线时清表
    切回记忆在 Ext.lastCarets（stable_sequence），见 RestoreLastCaret
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Final

from gi.repository import Gio, GLib  # type: ignore[attr-defined]

logger = logging.getLogger(__name__)

IC_IFACE: Final = "org.freedesktop.IBus.InputContext"
RELATIVE_MEMBER: Final = "SetCursorLocationRelative"
ABSOLUTE_MEMBER: Final = "SetCursorLocation"

CaretCallback = Callable[[int, int, int, int], None]

_MATCH_RULES: Final[tuple[str, ...]] = (
    f"type='method_call',interface='{IC_IFACE}',member='{RELATIVE_MEMBER}',eavesdrop='true'",
    f"type='method_call',interface='{IC_IFACE}',member='{ABSOLUTE_MEMBER}',eavesdrop='true'",
)

_monitor: RelativeCaretMonitor | None = None


def get_relative_caret_monitor() -> RelativeCaretMonitor:
    global _monitor
    if _monitor is None:
        _monitor = RelativeCaretMonitor()
    return _monitor


def parse_caret_body(body: object) -> tuple[int, int, int, int] | None:
    """从 D-Bus ``(iiii)`` 体解析矩形；非法则 ``None``。"""
    if body is None:
        return None
    try:
        unpacked = body.unpack() if hasattr(body, "unpack") else body
    except Exception:
        return None
    if not isinstance(unpacked, (tuple, list)) or len(unpacked) != 4:
        return None
    try:
        x, y, w, h = (int(unpacked[0]), int(unpacked[1]), int(unpacked[2]), int(unpacked[3]))
    except (TypeError, ValueError):
        return None
    return x, y, w, h


# 兼容旧名
parse_relative_body = parse_caret_body

# focus_in_id 的 bind 常晚于光标上报；只保留最近短窗，bind 时回放。
# 不用于「切回记忆」：IC 路径不稳定且会被复用，长记忆会跨窗口串味。
# 条目按 (path, member) 分槽，并带 client；异 client 不回放。
_RECENT_CARET_TTL_S = 2.0
_RECENT_CARET_MAX = 16

# (member, body, ts, client)
_RecentEntry = tuple[str, tuple[int, int, int, int], float, str]
# (path, member) -> entry
_RecentKey = tuple[str, str]


class RelativeCaretMonitor:
    """进程级监视器：一个 D-Bus filter，按 focus 路径路由到当前 Bridge。"""

    def __init__(self) -> None:
        self._conn: Gio.DBusConnection | None = None
        self._filter_id: int | None = None
        self._match_count = 0
        self._path: str | None = None
        self._path_client: str = ""
        self._relative_cb: CaretCallback | None = None
        self._absolute_cb: CaretCallback | None = None
        self._filter_ref: Callable | None = None
        self._recent: dict[_RecentKey, _RecentEntry] = {}
        # _recent 被 D-Bus 过滤线程（Dummy-2）与主线程的 bind 并发访问。
        self._lock = threading.Lock()

    @property
    def focus_path(self) -> str | None:
        return self._path

    @property
    def focus_client(self) -> str:
        return self._path_client

    def attach(self, connection: Gio.DBusConnection) -> None:
        if self._conn is connection and self._filter_id is not None:
            return
        self.detach()
        self._conn = connection
        self._filter_ref = self._on_message
        self._filter_id = connection.add_filter(self._filter_ref, None)
        for rule in _MATCH_RULES:
            try:
                connection.call_sync(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "AddMatch",
                    GLib.Variant("(s)", (rule,)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                )
                self._match_count += 1
            except Exception:
                logger.exception("AddMatch failed for rule %r", rule)
        if self._match_count:
            logger.info(
                "listening for %s and %s on IBus bus (eavesdrop)",
                RELATIVE_MEMBER,
                ABSOLUTE_MEMBER,
            )

    def detach(self) -> None:
        if self._conn is not None and self._filter_id is not None:
            try:
                self._conn.remove_filter(self._filter_id)
            except Exception:
                logger.debug("remove_filter failed", exc_info=True)
        if self._conn is not None and self._match_count:
            for rule in _MATCH_RULES:
                try:
                    self._conn.call_sync(
                        "org.freedesktop.DBus",
                        "/org/freedesktop/DBus",
                        "org.freedesktop.DBus",
                        "RemoveMatch",
                        GLib.Variant("(s)", (rule,)),
                        None,
                        Gio.DBusCallFlags.NONE,
                        -1,
                        None,
                    )
                except Exception:
                    logger.debug("RemoveMatch failed", exc_info=True)
        self._conn = None
        self._filter_id = None
        self._match_count = 0
        self._filter_ref = None
        self._path = None
        self._path_client = ""
        self._relative_cb = None
        self._absolute_cb = None
        # Factory 拆线：释放抢跑缓冲，避免进程内常驻残留。
        with self._lock:
            self._recent.clear()

    def bind(
        self,
        object_path: str | None,
        relative_cb: CaretCallback | None = None,
        absolute_cb: CaretCallback | None = None,
        *,
        client: str = "",
    ) -> None:
        """绑定当前 focus 的 InputContext；路径或回调为空则停投递。

        ``bind(None)`` 只解绑回调与路径，**不清** ``_recent``（同 client 重 bind
        仍可抢跑回放）。有效 bind 时按 TTL 剪枝并淘汰异 client 条目。
        """
        path = (object_path or "").strip() or None
        self._path = path
        self._path_client = (client or "").strip() if path else ""
        self._relative_cb = relative_cb if path and relative_cb else None
        self._absolute_cb = absolute_cb if path and absolute_cb else None
        logger.debug(
            "IC_CARET_BIND path=%r client=%r relative=%s absolute=%s",
            path,
            self._path_client,
            self._relative_cb is not None,
            self._absolute_cb is not None,
        )
        if path:
            self._prune_recent(keep_client=self._path_client)
            self._flush_recent(path)

    def _prune_recent(self, *, keep_client: str) -> None:
        """按 TTL 剪枝；丢掉已打标签且 client 不符的条目。空 client（抢跑）保留。"""
        now = time.monotonic()
        with self._lock:
            kept: dict[_RecentKey, _RecentEntry] = {}
            for key, entry in self._recent.items():
                _m, _b, ts, client = entry
                if now - ts > _RECENT_CARET_TTL_S:
                    continue
                if client and client != keep_client:
                    continue
                kept[key] = entry
            self._recent = kept
            self._cap_recent_locked()

    def _cap_recent_locked(self) -> None:
        if len(self._recent) <= _RECENT_CARET_MAX:
            return
        oldest = sorted(self._recent.items(), key=lambda kv: kv[1][2])
        for key, _ in oldest[: len(self._recent) - _RECENT_CARET_MAX]:
            self._recent.pop(key, None)

    def _remember(
        self, member: str, path: str, body: tuple[int, int, int, int], client: str
    ) -> None:
        now = time.monotonic()
        key: _RecentKey = (path, member)
        with self._lock:
            self._recent[key] = (member, body, now, client)
            self._recent = {
                k: v
                for k, v in self._recent.items()
                if now - v[2] <= _RECENT_CARET_TTL_S
            }
            self._cap_recent_locked()

    def _flush_recent(self, path: str) -> None:
        # 相对与绝对各一条；同 client 才回放。
        for member in (RELATIVE_MEMBER, ABSOLUTE_MEMBER):
            key: _RecentKey = (path, member)
            with self._lock:
                rec = self._recent.pop(key, None)
            if rec is None:
                continue
            _member, body, ts, client = rec
            if time.monotonic() - ts > _RECENT_CARET_TTL_S:
                continue
            # 空 client = 抢跑未打标签；非空且不符 = 异 client，丢弃。
            if client and client != self._path_client:
                logger.debug(
                    "IC caret replay dropped: path=%r member=%s stored_client=%r bound_client=%r",
                    path,
                    member,
                    client,
                    self._path_client,
                )
                continue
            cb = (
                self._relative_cb
                if member == RELATIVE_MEMBER
                else self._absolute_cb
            )
            if cb is None:
                continue
            try:
                cb(*body)
            except Exception:
                logger.exception("IC caret replay failed (%s)", member)

    def _on_message(
        self,
        _connection: Gio.DBusConnection,
        message: Gio.DBusMessage,
        incoming: bool,
        *_user_data: object,
    ) -> Gio.DBusMessage:
        if not incoming:
            return message
        if message.get_message_type() != Gio.DBusMessageType.METHOD_CALL:
            return message
        if message.get_interface() != IC_IFACE:
            return message
        member = message.get_member()
        if member not in (RELATIVE_MEMBER, ABSOLUTE_MEMBER):
            return message
        parsed = parse_caret_body(message.get_body())
        # 零尺寸（w=h=0）是「无光标框」占位上报：既不记住也不投递，避免零尺寸锚点。
        if parsed is not None and parsed[2] == 0 and parsed[3] == 0:
            parsed = None
        msg_path = message.get_path()
        if parsed is not None:
            # 已 bind 同 path：打当前 client；否则空串（抢跑，flush 时允许任意 bound client）。
            tag = (
                self._path_client
                if self._path is not None and msg_path == self._path
                else ""
            )
            self._remember(member, msg_path, parsed, tag)
        logger.debug(
            "IC_CARET_MSG member=%s path=%s bound=%s body=%s",
            member,
            msg_path,
            self._path,
            parsed,
        )
        if self._path is None:
            return message
        if msg_path != self._path:
            return message
        cb: CaretCallback | None
        if member == RELATIVE_MEMBER:
            cb = self._relative_cb
        else:
            cb = self._absolute_cb
        if cb is None or parsed is None:
            return message
        x, y, w, h = parsed
        self._deliver(cb, x, y, w, h)
        return message

    def _deliver(self, cb: CaretCallback, x: int, y: int, w: int, h: int) -> None:
        """把光标投递切回主线程，避免与 presenter 的焦点/渲染并发改写。

        idle_add 非阻塞且线程安全；不阻塞 D-Bus 过滤线程，避免关闭期与主线程互等。
        """
        if self._conn is None:
            # 未 attach（单测）：同步调用，保持测试可确定性。
            self._invoke_cb(cb, x, y, w, h)
            return
        try:
            GLib.idle_add(self._invoke_cb, cb, x, y, w, h)
        except Exception:
            logger.exception("IC caret dispatch failed; delivering inline")
            self._invoke_cb(cb, x, y, w, h)

    @staticmethod
    def _invoke_cb(cb: CaretCallback, x: int, y: int, w: int, h: int) -> int:
        try:
            cb(x, y, w, h)
        except Exception:
            logger.exception("IC caret callback failed")
        return GLib.SOURCE_REMOVE
