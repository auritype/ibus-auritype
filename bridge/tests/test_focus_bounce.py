"""Wayland IBus 焦点回弹：fake / 同一 client 不得拆掉已锁定锚点。"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from auri.adapters.input_adapter import IBusInputAdapter, focus_bounce_action


class FocusBounceActionTests(unittest.TestCase):
    def test_fake_during_pending_leave_is_ignored(self) -> None:
        self.assertEqual(
            focus_bounce_action("fake", held_client="gnome-shell", leave_pending=True),
            "ignore",
        )

    def test_same_client_after_pending_leave_is_same(self) -> None:
        self.assertEqual(
            focus_bounce_action(
                "gnome-shell", held_client="gnome-shell", leave_pending=True
            ),
            "same",
        )

    def test_other_client_switches(self) -> None:
        self.assertEqual(
            focus_bounce_action(
                "gtk4-im:gnome-text-editor",
                held_client="gnome-shell",
                leave_pending=True,
            ),
            "switch",
        )

    def test_first_fake_without_hold_switches(self) -> None:
        self.assertEqual(
            focus_bounce_action("fake", held_client="", leave_pending=False),
            "switch",
        )

    def test_same_client_different_path_switches(self) -> None:
        self.assertEqual(
            focus_bounce_action(
                "gtk3-im:term",
                "/org/freedesktop/IBus/InputContext_13",
                held_client="gtk3-im:term",
                held_path="/org/freedesktop/IBus/InputContext_6",
                leave_pending=True,
            ),
            "switch",
        )

    def test_same_client_same_path_pending_is_same(self) -> None:
        self.assertEqual(
            focus_bounce_action(
                "gtk3-im:term",
                "/org/freedesktop/IBus/InputContext_13",
                held_client="gtk3-im:term",
                held_path="/org/freedesktop/IBus/InputContext_13",
                leave_pending=True,
            ),
            "same",
        )


class AdapterFocusBounceTests(unittest.TestCase):
    def _adapter(self) -> tuple[IBusInputAdapter, list]:
        timers: list = []

        def timeout_add(_ms: int, cb) -> int:
            timers.append(cb)
            return 7

        session = MagicMock()
        renderer = MagicMock()
        props = MagicMock()
        with patch("auri.adapters.input_adapter.GLib.timeout_add", timeout_add):
            adapter = IBusInputAdapter(session, renderer, MagicMock(), props)
            adapter.focus_in("gnome-shell")
        renderer.set_focus_client.reset_mock()
        session.queue_or_execute.reset_mock()
        self._timeout_add = timeout_add
        self._timers = timers
        return adapter, timers

    def test_fake_cancels_leave_and_keeps_client(self) -> None:
        adapter, timers = self._adapter()
        adapter._renderer.symbol_pad_visible = False
        with (
            patch("auri.adapters.input_adapter.GLib.timeout_add", self._timeout_add),
            patch("auri.adapters.input_adapter.GLib.source_remove"),
        ):
            adapter.focus_out()
            self.assertEqual(len(timers), 1)
            adapter.focus_in("fake")
        adapter._renderer.set_focus_client.assert_not_called()
        adapter._session.queue_or_execute.assert_not_called()
        self.assertEqual(adapter._held_focus_client, "gnome-shell")
        # 被取消的 timer 即使触发也不 Leave。
        self.assertFalse(timers[0]())

    def test_fake_with_symbol_pad_rearms_leave(self) -> None:
        """Pad 打开时 fake 不得把离开永久取消，否则切应用后面板会僵死。"""
        adapter, timers = self._adapter()
        adapter._renderer.symbol_pad_visible = True
        with (
            patch("auri.adapters.input_adapter.GLib.timeout_add", self._timeout_add),
            patch("auri.adapters.input_adapter.GLib.source_remove"),
        ):
            adapter.focus_out()
            adapter.focus_in("fake")
        self.assertEqual(len(timers), 2)
        self.assertEqual(adapter._held_focus_client, "gnome-shell")
        self.assertFalse(timers[0]())
        self.assertFalse(timers[1]())
        self.assertEqual(adapter._held_focus_client, "")

    def test_same_client_after_fake_keeps_symbol_pad_leave_cancelled(self) -> None:
        """假回弹后同一 client 回来：应取消离开，Pad 可继续用。"""
        adapter, timers = self._adapter()
        adapter._renderer.symbol_pad_visible = True
        with (
            patch("auri.adapters.input_adapter.GLib.timeout_add", self._timeout_add),
            patch("auri.adapters.input_adapter.GLib.source_remove"),
        ):
            adapter.focus_out()
            adapter.focus_in("fake")
            adapter.focus_in("gnome-shell")
        self.assertEqual(adapter._held_focus_client, "gnome-shell")
        self.assertIsNone(adapter._focus_leave_id)
        self.assertFalse(timers[0]())
        self.assertFalse(timers[1]())
        adapter._session.queue_or_execute.assert_not_called()

    def test_clause_echo_reset_keeps_the_session(self) -> None:
        adapter, _timers = self._adapter()
        adapter._renderer.clause_residual_armed.return_value = True
        adapter.reset()
        adapter._session.queue_or_execute.assert_not_called()
        adapter._renderer.disarm_clause_residual.assert_called_once()

    def test_reset_while_leaving_focus_still_clears(self) -> None:
        adapter, _timers = self._adapter()
        adapter._renderer.clause_residual_armed.return_value = True
        adapter._focus_leave_id = 7
        adapter.reset()
        adapter._session.queue_or_execute.assert_called()

    def test_same_client_return_does_not_reset_anchor_client(self) -> None:
        adapter, timers = self._adapter()
        with (
            patch("auri.adapters.input_adapter.GLib.timeout_add", self._timeout_add),
            patch("auri.adapters.input_adapter.GLib.source_remove"),
        ):
            adapter.focus_out()
            adapter.focus_in("gnome-shell")
        adapter._renderer.set_focus_client.assert_not_called()
        self.assertEqual(len(timers), 1)

    def test_unbounced_leave_commits(self) -> None:
        adapter, timers = self._adapter()
        with patch("auri.adapters.input_adapter.GLib.timeout_add", self._timeout_add):
            adapter.focus_out()
        self.assertTrue(timers)
        # 模拟定时器到期：id 仍在。
        self.assertFalse(timers[0]())
        adapter._session.queue_or_execute.assert_called()
        self.assertEqual(adapter._held_focus_client, "")
