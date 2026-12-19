"""ADR-0002 P1：相对光标 D-Bus 解析与路径路由（不连真总线）。"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from auri.adapters.relative_caret import (
    IC_IFACE,
    RELATIVE_MEMBER,
    RelativeCaretMonitor,
    parse_relative_body,
)
from auri.panel import protocol as p
from auri.panel.anchor import CARET_RELATIVE
from auri.panel.presenter import CandidateItem, CandidatePresenter

from typing import Any

from panel_fakes import FakePanelClient


class ParseRelativeBodyTests(unittest.TestCase):
    def test_variant_iiii(self) -> None:
        body = MagicMock()
        body.unpack.return_value = (6, -582, 0, 22)
        self.assertEqual(parse_relative_body(body), (6, -582, 0, 22))

    def test_rejects_bad_shape(self) -> None:
        self.assertIsNone(parse_relative_body((1, 2, 3)))
        self.assertIsNone(parse_relative_body(None))
        bad = MagicMock()
        bad.unpack.side_effect = ValueError("x")
        self.assertIsNone(parse_relative_body(bad))


class RelativeCaretMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mon = RelativeCaretMonitor()
        self.got: list[tuple[int, int, int, int]] = []
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_17",
            relative_cb=lambda *a: self.got.append(a),
        )

    def _msg(
        self,
        *,
        path: str = "/org/freedesktop/IBus/InputContext_17",
        iface: str = IC_IFACE,
        member: str = RELATIVE_MEMBER,
        body: tuple = (6, 3, 0, 22),
        incoming: bool = True,
        mtype: object | None = None,
    ) -> MagicMock:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio

        msg = MagicMock()
        msg.get_message_type.return_value = mtype or Gio.DBusMessageType.METHOD_CALL
        msg.get_interface.return_value = iface
        msg.get_member.return_value = member
        msg.get_path.return_value = path
        body_m = MagicMock()
        body_m.unpack.return_value = body
        msg.get_body.return_value = body_m
        return msg

    def test_delivers_via_main_context_when_attached(self) -> None:
        """生产环境：过滤线程经 idle_add 回投主线程，不直接跨线程改写 presenter。"""
        from unittest.mock import patch

        from auri.adapters import relative_caret as rc

        self.mon._conn = MagicMock()
        with patch.object(rc.GLib, "idle_add") as idle:
            self.mon._on_message(MagicMock(), self._msg(), True)
        idle.assert_called_once()
        args = idle.call_args.args
        # idle_add(function, cb, x, y, w, h)
        func, cb, x, y, w, h = args
        # 模拟主线程执行 idle 回调。
        func(cb, x, y, w, h)
        self.assertEqual(self.got, [(6, 3, 0, 22)])

    def test_delivers_matching_incoming_ic_call(self) -> None:
        msg = self._msg()
        out = self.mon._on_message(MagicMock(), msg, True)
        self.assertIs(out, msg)
        self.assertEqual(self.got, [(6, 3, 0, 22)])

    def test_delivers_absolute_set_cursor_location(self) -> None:
        abs_got: list[tuple[int, int, int, int]] = []
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_17",
            absolute_cb=lambda *a: abs_got.append(a),
        )
        msg = self._msg(member="SetCursorLocation", body=(100, 200, 2, 18))
        self.mon._on_message(MagicMock(), msg, True)
        self.assertEqual(abs_got, [(100, 200, 2, 18)])

    def test_ignores_wrong_path(self) -> None:
        self.mon._on_message(
            MagicMock(), self._msg(path="/org/freedesktop/IBus/InputContext_99"), True
        )
        self.assertEqual(self.got, [])

    def test_ignores_outgoing_and_panel_iface(self) -> None:
        self.mon._on_message(MagicMock(), self._msg(), False)
        self.mon._on_message(
            MagicMock(),
            self._msg(
                iface="org.freedesktop.IBus.Panel", path="/org/freedesktop/IBus/Panel"
            ),
            True,
        )
        self.assertEqual(self.got, [])

    def test_unbind_stops_delivery(self) -> None:
        self.mon.bind(None)
        self.mon._on_message(MagicMock(), self._msg(), True)
        self.assertEqual(self.got, [])

    def test_detach_clears_recent_buffer(self) -> None:
        """Factory detach 释放 _recent，避免进程内常驻残留。"""
        self.mon.bind(None)
        self.mon._on_message(
            MagicMock(),
            self._msg(path="/org/freedesktop/IBus/InputContext_13", body=(1, 2, 3, 4)),
            True,
        )
        self.assertTrue(self.mon._recent)
        self.mon.detach()
        self.assertEqual(self.mon._recent, {})

    def test_skips_zero_size_caret_on_direct_delivery(self) -> None:
        """已绑定路径上的零尺寸上报也不得投递（与回放路径一致）。"""
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_17", body=(25, 69, 0, 0)
            ),
            True,
        )
        self.assertEqual(self.got, [])

    def test_skips_zero_size_caret_on_replay(self) -> None:
        """(x,y,0,0) 是无光标框的占位上报，不得回放成零尺寸锚点。"""
        self.mon.bind(None)
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_13", body=(25, 69, 0, 0)
            ),
            True,
        )
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_13",
            relative_cb=lambda *a: self.got.append(a),
        )
        self.assertEqual(self.got, [])

    def test_replay_callback_exception_is_caught(self) -> None:
        """回放回调抛异常不得打断 focus_in 的 bind。"""

        def boom(*_a):
            raise RuntimeError("boom")

        self.mon.bind(None)
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_13", body=(211, 48, 10, 26)
            ),
            True,
        )
        self.mon.bind("/org/freedesktop/IBus/InputContext_13", relative_cb=boom)

    def test_remembers_caret_per_path_for_multi_window(self) -> None:
        """两个同 client 的窗口用不同 IC 路径，各自记住并在 bind 时回放。"""
        self.mon.bind(None)
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_13", body=(211, 48, 10, 26)
            ),
            True,
        )
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_11", body=(511, 300, 10, 26)
            ),
            True,
        )
        got13: list[tuple[int, int, int, int]] = []
        got11: list[tuple[int, int, int, int]] = []
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_13",
            relative_cb=lambda *a: got13.append(a),
        )
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_11",
            relative_cb=lambda *a: got11.append(a),
        )
        self.assertEqual(got13, [(211, 48, 10, 26)])
        self.assertEqual(got11, [(511, 300, 10, 26)])

    def test_flushes_recent_caret_when_bind_lags(self) -> None:
        """focus_in_id 的 bind 晚于终端光标上报：bind 到匹配路径时回放最近一条。"""
        self.mon.bind(None)
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_13", body=(211, 48, 10, 26)
            ),
            True,
        )
        self.assertEqual(self.got, [])
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_13",
            relative_cb=lambda *a: self.got.append(a),
            client="gtk3-im:term",
        )
        self.assertEqual(self.got, [(211, 48, 10, 26)])
        # 回放后即消费，不会重复投递。
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_13", body=(999, 999, 10, 26)
            ),
            True,
        )
        self.assertEqual(self.got, [(211, 48, 10, 26), (999, 999, 10, 26)])

    def test_same_client_replay_after_unbind(self) -> None:
        """bind(None) 不清 _recent；同 client 重 bind 仍可抢跑回放。"""
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_13",
            relative_cb=lambda *a: None,
            client="gtk3-im:term",
        )
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_13", body=(211, 48, 10, 26)
            ),
            True,
        )
        self.mon.bind(None)
        self.assertTrue(self.mon._recent)
        got: list[tuple[int, int, int, int]] = []
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_13",
            relative_cb=lambda *a: got.append(a),
            client="gtk3-im:term",
        )
        self.assertEqual(got, [(211, 48, 10, 26)])

    def test_cross_client_replay_dropped(self) -> None:
        """异 client 同 path 不得回放（path 复用串味）。"""
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_6",
            relative_cb=lambda *a: None,
            client="gtk3-im:term-a",
        )
        self.mon._on_message(
            MagicMock(),
            self._msg(
                path="/org/freedesktop/IBus/InputContext_6", body=(211, 48, 10, 26)
            ),
            True,
        )
        self.mon.bind(None)
        got: list[tuple[int, int, int, int]] = []
        self.mon.bind(
            "/org/freedesktop/IBus/InputContext_6",
            relative_cb=lambda *a: got.append(a),
            client="gtk3-im:term-b",
        )
        self.assertEqual(got, [])

    def test_relative_and_absolute_slots_independent(self) -> None:
        """(path, member) 分槽：相对与绝对互不覆盖。"""
        from auri.adapters.relative_caret import ABSOLUTE_MEMBER

        self.mon.bind(None)
        path = "/org/freedesktop/IBus/InputContext_13"
        self.mon._on_message(
            MagicMock(),
            self._msg(path=path, body=(1, 2, 3, 4)),
            True,
        )
        self.mon._on_message(
            MagicMock(),
            self._msg(path=path, member=ABSOLUTE_MEMBER, body=(10, 20, 30, 40)),
            True,
        )
        rel: list[tuple[int, int, int, int]] = []
        abs_: list[tuple[int, int, int, int]] = []
        self.mon.bind(
            path,
            relative_cb=lambda *a: rel.append(a),
            absolute_cb=lambda *a: abs_.append(a),
            client="gtk3-im:term",
        )
        self.assertEqual(rel, [(1, 2, 3, 4)])
        self.assertEqual(abs_, [(10, 20, 30, 40)])

    def test_expired_recent_not_replayed(self) -> None:
        """超过 TTL 不回放。"""
        from unittest.mock import patch

        from auri.adapters import relative_caret as rc

        self.mon.bind(None)
        with patch.object(rc.time, "monotonic", return_value=100.0):
            self.mon._on_message(
                MagicMock(),
                self._msg(
                    path="/org/freedesktop/IBus/InputContext_13", body=(211, 48, 10, 26)
                ),
                True,
            )
        got: list[tuple[int, int, int, int]] = []
        with patch.object(
            rc.time, "monotonic", return_value=100.0 + rc._RECENT_CARET_TTL_S + 0.1
        ):
            self.mon.bind(
                "/org/freedesktop/IBus/InputContext_13",
                relative_cb=lambda *a: got.append(a),
                client="gtk3-im:term",
            )
        self.assertEqual(got, [])


class RelativeThroughPresenterTests(unittest.TestCase):
    def test_bus_relative_becomes_quality_none_anchor(self) -> None:
        from unittest.mock import patch

        client: Any = FakePanelClient()
        selected: list[int] = []
        presenter = CandidatePresenter(
            client, selected.append, lambda _d: None, w0_wait_ms=0
        )
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        presenter.set_caret_relative(6, -94, 0, 22)
        self.assertEqual(presenter.caret_kind, CARET_RELATIVE)
        with patch(
            "auri.adapters.pointer_geometry.infer_surface_origin_from_pointer",
            return_value=None,
        ):
            presenter.present(candidates=[CandidateItem("你")])
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_NONE)
        self.assertEqual(anchor.rect, p.Rect())


if __name__ == "__main__":
    unittest.main()
