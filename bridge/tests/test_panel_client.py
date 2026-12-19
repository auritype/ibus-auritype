#!/usr/bin/env python3
"""PanelClient：握手、Ack 看门狗、点选校验、EOF 与写端满时只保留最新帧。

对端用 socketpair 的另一端在进程内扮演面板，不拉起真实进程。
"""

from __future__ import annotations

import socket
import time
import unittest

from gi.repository import GLib

from auri.panel import protocol as p
from auri.panel.client import ACK_MISS_LIMIT, ACK_TIMEOUT_S, PanelClient
from panel_fakes import frame


def pump(until=lambda: False, timeout: float = 1.0) -> None:
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while ctx.pending():
            ctx.iteration(False)
        if until():
            return
        time.sleep(0.005)


def drain(peer: socket.socket) -> list[p.Msg]:
    out: list[p.Msg] = []
    peer.setblocking(False)
    while True:
        try:
            data = peer.recv(p.MAX_FRAME + 1)
        except BlockingIOError:
            return out
        if not data:
            return out
        out.append(p.decode(data)[1])


class _Listener:
    def __init__(self) -> None:
        self.selected: list[int] = []
        self.paged: list[int] = []
        self.actions: list[int] = []
        self.symbol_failed = 0

    def on_user_select(self, page_index: int) -> None:
        self.selected.append(page_index)

    def on_user_page(self, direction: int) -> None:
        self.paged.append(direction)

    def on_user_action(self, action: int) -> None:
        self.actions.append(action)

    def on_user_select_suggestion(self, slot_index: int) -> None:
        return

    def on_user_select_symbol(self, msg: p.UserSelectSymbol) -> None:
        return

    def on_user_symbol_nav(self, msg: p.UserSymbolNav) -> None:
        return

    def on_symbol_show_failed(self) -> None:
        self.symbol_failed += 1


def _show(client: PanelClient, epoch: int = 1, text: str = "江苏") -> p.Show:
    return p.Show(
        frame_id=client.next_frame_id(),
        epoch=epoch,
        highlight=0,
        page=0,
        page_count=1,
        candidates=(p.Candidate("1", text),),
    )


class PanelClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 100.0
        self.client = PanelClient(
            "/nonexistent", spawner=self._no_spawn, clock=lambda: self.now
        )
        self.mine, self.peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.listener = _Listener()

    def tearDown(self) -> None:
        self.client.shutdown()
        self.peer.close()

    @staticmethod
    def _no_spawn(_exe: str):
        raise OSError("spawning disabled in unit tests")

    def test_handshake_replays_latest_state(self) -> None:
        self.client.set_style(p.Style(size=20.0))
        anchor = p.SetAnchor(
            1, p.Rect(5, 6, 2, 18), 1.0, p.COORD_X11_ROOT, p.QUALITY_COMPOSITION
        )
        self.client.set_anchor(anchor)
        self.client.show(_show(self.client), self.listener)
        self.client.attach(self.mine)
        msgs = drain(self.peer)
        self.assertIsInstance(msgs[0], p.Hello)
        self.assertEqual(frame(msgs[1]), frame(p.SetStyle(p.Style(size=20.0))))
        self.assertEqual(msgs[2], anchor)
        self.assertIsInstance(msgs[3], p.Show, "重启后面板须立即恢复当前候选")

    def test_ack_clears_watchdog(self) -> None:
        self.client.attach(self.mine)
        for _ in range(ACK_MISS_LIMIT):
            show = _show(self.client)
            self.client.show(show, self.listener)
        self.peer.send(frame(p.Ack(show.frame_id, 300, 40)))
        pump(lambda: not self.client._unacked)
        self.now += ACK_TIMEOUT_S * 10
        self.assertFalse(self.client.check_acks())
        self.assertTrue(self.client.connected)

    def test_three_unacked_frames_drop_the_panel(self) -> None:
        self.client.attach(self.mine)
        for _ in range(ACK_MISS_LIMIT - 1):
            self.client.show(_show(self.client), self.listener)
        self.now += ACK_TIMEOUT_S * 2
        self.assertTrue(self.client.check_acks(), "未满 3 帧不判挂起")
        self.client.show(_show(self.client), self.listener)
        self.now += ACK_TIMEOUT_S * 2
        self.client.check_acks()
        self.assertFalse(self.client.connected, "连续 3 帧超时 → 结束并重启面板")

    def test_selection_requires_current_frame(self) -> None:
        self.client.attach(self.mine)
        old = _show(self.client)
        self.client.show(old, self.listener)
        cur = _show(self.client, text="江苏省")
        self.client.show(cur, self.listener)
        self.peer.send(frame(p.UserSelect(old.frame_id, 0), 0))
        self.peer.send(frame(p.UserSelect(cur.frame_id, 1), 1))
        self.peer.send(frame(p.UserPage(cur.frame_id, 1), 2))
        self.peer.send(frame(p.UserAction(old.frame_id, p.ACTION_OPEN_EMOJI), 3))
        self.peer.send(frame(p.UserAction(cur.frame_id, p.ACTION_OPEN_PREFERENCES), 4))
        pump(lambda: self.listener.actions)
        self.assertEqual(self.listener.selected, [1], "旧帧的点选必须丢弃")
        self.assertEqual(self.listener.paged, [1])
        self.assertEqual(self.listener.actions, [p.ACTION_OPEN_PREFERENCES])

    def test_selection_after_hide_is_dropped(self) -> None:
        self.client.attach(self.mine)
        show = _show(self.client)
        self.client.show(show, self.listener)
        self.client.hide(self.listener)
        self.peer.send(frame(p.UserSelect(show.frame_id, 0)))
        pump(timeout=0.1)
        self.assertEqual(self.listener.selected, [])

    def test_hide_only_by_owner(self) -> None:
        self.client.attach(self.mine)
        self.client.show(_show(self.client), self.listener)
        drain(self.peer)
        self.client.hide(_Listener())
        self.assertEqual(drain(self.peer), [])
        self.client.hide(self.listener)
        self.assertEqual(drain(self.peer), [p.Hide(1)])

    def test_show_cancels_idle_exit_timer(self) -> None:
        self.client._idle_exit_ms = 50
        self.client.attach(self.mine)
        self.client.show(_show(self.client), self.listener)
        self.client.hide(self.listener)
        self.assertIsNotNone(self.client._idle_id)
        self.client.show(_show(self.client), self.listener)
        self.assertIsNone(self.client._idle_id)
        self.assertTrue(self.client.connected)

    def test_symbol_pad_keeps_heartbeat(self) -> None:
        """ShowSymbolPad 也算可见，否则无心跳 → 面板 2s 活性超时自隐。"""
        self.client.attach(self.mine)
        drain(self.peer)
        pad = p.ShowSymbolPad(
            session_id=1,
            frame_id=1,
            active_category=p.SYMBOL_CAT_EMOJI,
            categories=(p.SymbolCategoryTab(p.SYMBOL_CAT_EMOJI, "表情"),),
            recent=(),
            page_items=("😀",),
            page=0,
            page_count=1,
        )
        self.client.show_symbol_pad(pad, self.listener)
        drain(self.peer)
        self.assertIsNotNone(self.client._heartbeat_id)
        # 手动触发一次心跳回调，确认不会因 ShowSymbolPad 卸掉定时器。
        cont = self.client._on_heartbeat()
        self.assertEqual(cont, GLib.SOURCE_CONTINUE)
        self.assertIsNotNone(self.client._heartbeat_id)
        msgs = drain(self.peer)
        self.assertTrue(any(isinstance(m, p.Heartbeat) for m in msgs))

    def test_empty_symbol_ack_rolls_back_owner(self) -> None:
        """画出失败也会 Ack 0×0：Bridge 须收回 visible，避免下次快捷键空关。"""
        self.client.attach(self.mine)
        drain(self.peer)
        pad = p.ShowSymbolPad(
            session_id=3,
            frame_id=9,
            active_category=p.SYMBOL_CAT_EMOJI,
            categories=(p.SymbolCategoryTab(p.SYMBOL_CAT_EMOJI, "表情"),),
            recent=(),
            page_items=("😀",),
            page=0,
            page_count=1,
        )
        self.client.show_symbol_pad(pad, self.listener)
        self.assertIsInstance(self.client._vis, p.ShowSymbolPad)
        self.peer.send(frame(p.Ack(9, 0, 0)))
        pump(lambda: self.listener.symbol_failed > 0)
        self.assertEqual(self.listener.symbol_failed, 1)
        vis = self.client._vis
        assert isinstance(vis, p.HideSymbolPad)
        self.assertEqual(vis.session_id, 3)
        self.assertFalse(self.client.symbol_show_pending())

    def test_idle_exit_parks_panel(self) -> None:
        self.client._idle_exit_ms = 40
        self.client.attach(self.mine)
        self.client.show(_show(self.client), self.listener)
        self.client.hide(self.listener)
        drain(self.peer)
        pump(lambda: self.client._parked, timeout=1.0)
        self.assertTrue(self.client._parked)
        self.assertFalse(self.client.connected)
        self.assertTrue(
            any(isinstance(m, p.Shutdown) for m in drain(self.peer)),
            "空闲退出须发送 Shutdown",
        )

    def test_teardown_cancels_idle_timer(self) -> None:
        """隐藏后若连接丢失，不得让空闲定时器再把客户端标成 parked。"""
        self.client._idle_exit_ms = 60_000
        self.client.attach(self.mine)
        self.client.show(_show(self.client), self.listener)
        self.client.hide(self.listener)
        self.assertIsNotNone(self.client._idle_id)
        self.client._teardown()
        self.assertIsNone(self.client._idle_id)
        self.assertFalse(self.client._parked)

    def test_peer_eof_marks_disconnected(self) -> None:
        self.client.attach(self.mine)
        self.peer.close()
        pump(lambda: not self.client.connected)
        self.assertFalse(self.client.connected)

    def test_full_socket_keeps_only_latest_frame_per_slot(self) -> None:
        self.mine.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        self.client.attach(self.mine)
        drain(self.peer)
        # 面板不读：灌满发送缓冲。
        sent = 0
        while not self.client._pending and sent < 10_000:
            self.client.show(_show(self.client, text="候" * 200), self.listener)
            sent += 1
        self.assertTrue(self.client._pending, "缓冲已满应进入待发槽")
        for _ in range(5):
            last = _show(self.client, text="最新")
            self.client.show(last, self.listener)
        anchor = p.SetAnchor(
            9, p.Rect(1, 2, 3, 4), 1.0, p.COORD_X11_ROOT, p.QUALITY_CARET
        )
        self.client.set_anchor(anchor)
        self.assertEqual(set(self.client._pending), {"vis", "anchor"})
        received: list[p.Msg] = []

        def drained() -> bool:
            received.extend(drain(self.peer))
            return not self.client._pending

        pump(drained, timeout=2.0)
        received.extend(drain(self.peer))
        shows = [m for m in received if isinstance(m, p.Show)]
        self.assertEqual(shows[-1], last, "只补发最新一帧")
        self.assertEqual([m for m in received if isinstance(m, p.SetAnchor)], [anchor])
        idx_anchor = received.index(anchor)
        self.assertLess(idx_anchor, received.index(last), "锚点先于显隐冲刷")


if __name__ == "__main__":
    unittest.main()
