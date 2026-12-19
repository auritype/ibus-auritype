"""ADR-0002 P2/P3：AT-SPI 原点、副屏全局化与插入符换算。"""

from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from auri.adapters import atspi_geometry as ag
from auri.panel import protocol as p
from auri.panel.anchor import CARET_RELATIVE
from auri.panel.presenter import CandidateItem, CandidatePresenter
from panel_fakes import FakePanelClient


class ClientAppHintTests(unittest.TestCase):
    def test_strips_im_prefix(self) -> None:
        self.assertEqual(
            ag.client_app_hint("gtk3-im:gnome-terminal-server"), "gnome-terminal-server"
        )
        self.assertEqual(
            ag.client_app_hint("gtk4-im:org.gnome.TextEditor"), "org.gnome.TextEditor"
        )

    def test_skips_shell_and_fake(self) -> None:
        self.assertIsNone(ag.client_app_hint("gnome-shell"))
        self.assertIsNone(ag.client_app_hint("fake"))
        self.assertIsNone(ag.client_app_hint(""))


class GlobalizeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]

    def test_secondary_frame_maps_local_caret_to_root(self) -> None:
        # AT-SPI 副屏终端 frame≈1366x768，字符 extents 为屏内 (280,47)
        gx, gy = ag.globalize_xy(280, 47, frame_w=1366, frame_h=768, monitors=self.mons)
        self.assertEqual((gx, gy), (1920 + 280, 232 + 47))

    def test_pointer_breaks_size_tie(self) -> None:
        twin = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 0, 1920, 1080, primary=False),
        ]
        gx, gy = ag.globalize_xy(
            10, 20, frame_w=1920, frame_h=1080, monitors=twin, pointer=(2000, 100)
        )
        self.assertEqual((gx, gy), (1920 + 10, 0 + 20))

    def test_infer_monitor_by_frame_size(self) -> None:
        m = ag.infer_monitor(1366, 768, self.mons)
        assert m is not None
        self.assertEqual((m.x, m.y), (1920, 232))

    def test_unmatched_window_stays_put_even_if_pointer_is_elsewhere(self) -> None:
        """对不上任何一块屏时保持原坐标。指针在另一块屏上也不平移。"""
        gx, gy = ag.globalize_xy(
            40,
            50,
            frame_w=800,
            frame_h=600,
            monitors=self.mons,
            pointer=(2000, 300),
        )
        self.assertEqual((gx, gy), (40, 50))

    def test_secondary_size_ignores_pointer_on_the_primary(self) -> None:
        """窗口铺满次屏。鼠标留在 HDMI 主屏时，原点仍要加到次屏，不能被指针拉回去。"""
        self.assertEqual(
            ag.globalize_xy(
                0,
                0,
                frame_w=1366,
                frame_h=768,
                monitors=self.mons,
                pointer=(378, 963),
            ),
            (1920, 232),
        )

    def test_size_match_stands_when_pointer_is_on_that_screen(self) -> None:
        self.assertEqual(
            ag.globalize_xy(
                0,
                0,
                frame_w=1366,
                frame_h=768,
                monitors=self.mons,
                pointer=(2000, 400),
            ),
            (1920, 232),
        )

    def test_window_larger_than_secondary_is_not_shifted_there(self) -> None:
        """1398×810 比 1366×768 大出一截，不是副屏窗口。留在上报坐标。"""
        self.assertIsNone(ag.infer_monitor(1398, 810, self.mons))
        self.assertEqual(
            ag.globalize_xy(0, 0, frame_w=1398, frame_h=810, monitors=self.mons),
            (0, 0),
        )

    def test_wayland_zero_pointer_is_not_usable(self) -> None:
        self.assertIsNone(ag._usable_pointer(None))
        self.assertIsNone(ag._usable_pointer((0, 0)))
        self.assertEqual(ag._usable_pointer((1920, 400)), (1920, 400))

    def test_desktop_span_is_not_shifted_onto_secondary(self) -> None:
        # 1920+1366=3286，高 1080：整张桌面，不是 Firefox 窗口。
        self.assertTrue(ag.spans_desktop(3286, 1080, self.mons))
        self.assertIsNone(ag.infer_monitor(3286, 1080, self.mons))
        self.assertEqual(
            ag.globalize_xy(0, 0, frame_w=3286, frame_h=1080, monitors=self.mons),
            (0, 0),
        )


class RelativeToRootTests(unittest.TestCase):
    def test_adds_origin(self) -> None:
        self.assertEqual(
            ag.relative_to_root(6, 3, 0, 22, (1946, 302)), (1952, 305, 0, 22)
        )


class _Rect:
    def __init__(self, x: int, y: int, w: int, h: int) -> None:
        self.x, self.y, self.width, self.height = x, y, w, h


class _App:
    def __init__(self, name: str, children: list) -> None:
        self._name = name
        self._children = children

    def get_name(self) -> str:
        return self._name

    def get_child_count(self) -> int:
        return len(self._children)

    def get_child_at_index(self, index: int):
        return self._children[index]


class _States:
    def contains(self, _bit: object) -> bool:
        return False


class _FakeAtspi:
    def __init__(self, desktop: _App) -> None:
        self._desktop = desktop
        self.CoordType = type("C", (), {"SCREEN": 0})()
        self.StateType = type("S", (), {"ACTIVE": 1, "FOCUSED": 2})()

    def get_desktop(self, _index: int) -> _App:
        return self._desktop


class _Node:
    def __init__(
        self,
        role: str,
        extents: _Rect,
        parent: "_Node | None" = None,
        *,
        application: object | None = None,
    ) -> None:
        self._role = role
        self._extents = extents
        self._parent = parent
        self._application = application
        self.extent_reads = 0
        self.child_reads = 0

    def get_role_name(self) -> str:
        return self._role

    def get_parent(self) -> "_Node | None":
        return self._parent

    def get_application(self):
        return self._application

    def get_state_set(self) -> _States:
        return _States()

    def get_extents(self, _coord: object) -> _Rect:
        self.extent_reads += 1
        return self._extents

    def get_child_count(self) -> int:
        self.child_reads += 1
        raise AssertionError("AT-SPI child walk")

    def get_accessible_id(self) -> str:
        return self._role


class FocusSniffTests(unittest.TestCase):
    def setUp(self) -> None:
        ag.clear_origin_cache()
        ag._last_origin = None
        ag._origin_mono = 0.0
        ag._last_frame_key = None
        ag._bound_client = ""
        ag._on_origin = None
        ag._atspi = type("Atspi", (), {"CoordType": type("C", (), {"SCREEN": 0})})()

    def tearDown(self) -> None:
        ag.clear_origin_cache()
        ag._atspi = None
        ag._last_origin = None
        ag._on_origin = None

    def test_parent_chain_extents_skip_children_and_cache(self) -> None:
        frame = _Node("frame", _Rect(0, 40, 1366, 768))
        entry = _Node("entry", _Rect(10, 20, 8, 18), frame)
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        got: list[tuple[str, tuple[int, int]]] = []
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=None),
        ):
            ag.note_focus("gtk3-im:firefox_firefox", lambda c, o: got.append((c, o)))
            ag._queued_source = entry
            self.assertFalse(ag._flush_source())
        self.assertEqual(entry.child_reads, 0)
        self.assertEqual(frame.child_reads, 0)
        self.assertEqual(frame.extent_reads, 1)
        self.assertEqual(got, [("gtk3-im:firefox_firefox", (1920, 232 + 40))])
        self.assertEqual(
            ag.resolve_surface_origin("gtk3-im:firefox_firefox"), (1920, 272)
        )
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=None),
        ):
            ag._queued_source = entry
            ag._flush_source()
        # 同一 frame 再次聚焦也要重读：窗口可能已经拖到另一块屏。
        self.assertEqual(frame.extent_reads, 2)

    def test_desktop_sized_frame_is_not_cached(self) -> None:
        frame = _Node("frame", _Rect(0, 0, 3286, 1080))
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        got: list[tuple[int, int]] = []
        with patch.object(ag, "list_monitors", return_value=mons):
            ag.note_focus("gtk3-im:firefox_firefox", lambda _c, o: got.append(o))
            ag._queued_source = frame
            ag._flush_source()
        self.assertEqual(got, [])
        self.assertIsNone(ag.resolve_surface_origin("gtk3-im:firefox_firefox"))

    def test_lookup_reads_toplevel_frame_only(self) -> None:
        frame = _Node("frame", _Rect(0, 0, 1366, 768))
        app = _App("gnome-terminal-server", [frame])
        desk = _App("desktop", [app])
        ag._atspi = _FakeAtspi(desk)
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=None),
        ):
            origin = ag.lookup_app_window_origin("gtk3-im:gnome-terminal-server")
        self.assertEqual(origin, (1920, 232))
        self.assertEqual(frame.child_reads, 0)
        with patch.object(ag, "list_monitors", return_value=mons):
            self.assertIsNone(ag.lookup_app_window_origin("gtk3-im:firefox_firefox"))

    def test_lookup_prefers_largest_frame_over_tiny_dialog(self) -> None:
        tiny = _Node("dialog", _Rect(0, 0, 400, 200))
        main = _Node("frame", _Rect(100, 80, 1366, 768))
        app = _App("gnome-text-editor", [tiny, main])
        desk = _App("desktop", [app])
        ag._atspi = _FakeAtspi(desk)
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=None),
        ):
            origin = ag.lookup_app_window_origin("gtk4-im:gnome-text-editor")
        # 主窗匹配副屏尺寸 → 全局化到副屏；不得锁在小对话框 (0,0)。
        self.assertEqual(origin, (1920 + 100, 232 + 80))

    def test_focus_undersized_frame_upgrades_to_largest_toplevel(self) -> None:
        tiny = _Node("dialog", _Rect(0, 0, 400, 200))
        main = _Node("frame", _Rect(120, 90, 1366, 768))
        app = _App("gnome-text-editor", [tiny, main])
        entry = _Node("entry", _Rect(10, 20, 8, 18), tiny, application=app)
        ag._atspi = _FakeAtspi(_App("desktop", []))
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=None),
        ):
            origin = ag.read_frame_origin(entry)
        self.assertEqual(origin, (1920 + 120, 232 + 90))

    def test_atspi_origin_is_not_replaced_by_a_frame_rect(self) -> None:
        """(0,0 485×206) 保持 AT-SPI 原点。窗口被挪走后的根坐标由 CaretRoot 提供。"""
        frame = _Node("frame", _Rect(0, 0, 485, 206))
        entry = _Node("entry", _Rect(4, 8, 2, 18), frame)
        ag._atspi = _FakeAtspi(_App("desktop", []))
        ag._bound_client = "gtk4-im:gnome-text-editor"
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=(337, 177)),
        ):
            self.assertEqual(ag.read_frame_origin(entry), (0, 0))

    def test_wayland_small_toplevel_stays_on_its_reported_origin(self) -> None:
        """尺寸对不上屏时不改坐标。文本编辑器 (0,0 485×206) 仍是原点，不跟指针换屏。"""
        frame = _Node("frame", _Rect(0, 0, 485, 206))
        entry = _Node("entry", _Rect(4, 8, 2, 18), frame)
        ag._atspi = _FakeAtspi(_App("desktop", []))
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=(2200, 400)),
        ):
            self.assertEqual(ag.read_frame_origin(entry), (0, 0))

    def test_edge_strip_is_not_a_window_origin(self) -> None:
        """主屏右缘 340×41 气泡不是窗口。拿它当原点，相对光标会跨进旁边那块屏。"""
        frame = _Node("frame", _Rect(1543, 937, 340, 41))
        entry = _Node("entry", _Rect(1, 1, 2, 18), frame)
        ag._atspi = _FakeAtspi(_App("desktop", []))
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=(1538, 515)),
        ):
            self.assertIsNone(ag.read_frame_origin(entry))

    def test_edge_strip_yields_to_the_real_window(self) -> None:
        strip = _Node("frame", _Rect(1543, 937, 340, 41))
        main = _Node("frame", _Rect(0, 0, 866, 725))
        app = _App("gnome-terminal-server", [strip, main])
        entry = _Node("entry", _Rect(1, 1, 2, 18), strip, application=app)
        ag._atspi = _FakeAtspi(_App("desktop", []))
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=(1538, 515)),
        ):
            self.assertEqual(ag.read_frame_origin(entry), (0, 0))

    def test_resolve_never_loads_bus_on_cache_miss(self) -> None:
        with patch.object(ag, "_load_atspi", side_effect=AssertionError("bus")):
            self.assertIsNone(ag.resolve_surface_origin("gtk3-im:firefox_firefox"))

    def test_schedule_app_sniff_loads_atspi_in_idle(self) -> None:
        """FocusIn 早于 warmup 时不得直接放弃 sniff。"""
        frame = _Node("frame", _Rect(0, 0, 800, 600))
        app = _App("gedit", [frame])
        desk = _App("desktop", [app])
        fake = _FakeAtspi(desk)
        ag._atspi = None
        scheduled: list = []

        def idle_add(cb, priority=0):
            del priority
            scheduled.append(cb)
            return 1

        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with (
            patch.object(ag, "_load_atspi", return_value=fake),
            patch.object(ag, "list_monitors", return_value=mons),
            patch("gi.repository.GLib.idle_add", idle_add),
        ):
            ag._bound_client = "gtk3-im:gedit"
            ag._schedule_app_sniff()
            self.assertEqual(len(scheduled), 1)
            self.assertFalse(scheduled[0]())
        self.assertEqual(ag.resolve_surface_origin("gtk3-im:gedit"), (0, 0))


class ResolveSurfaceOriginTests(unittest.TestCase):
    def setUp(self) -> None:
        ag.clear_origin_cache()

    def tearDown(self) -> None:
        ag.clear_origin_cache()

    def test_returns_none_without_atspi(self) -> None:
        with patch.object(ag, "_load_atspi", return_value=None):
            self.assertIsNone(
                ag.resolve_surface_origin("gtk3-im:gnome-terminal-server")
            )


class RememberOriginTests(unittest.TestCase):
    def setUp(self) -> None:
        ag.clear_origin_cache()
        ag._last_origin = None
        ag._last_origin_hint = None
        ag._origin_mono = 0.0
        ag._bound_client = "gtk3-im:gnome-terminal-server"
        ag._on_origin = None

    def tearDown(self) -> None:
        ag.clear_origin_cache()
        ag._last_origin = None
        ag._last_origin_hint = None
        ag._bound_client = ""
        ag._on_origin = None

    def test_real_window_origin_replaces_stale_edge(self) -> None:
        """主窗 (0,0) 必须盖掉右缘气泡留下的原点，否则面板会跨到另一块屏。"""
        got: list[tuple[int, int]] = []
        ag._on_origin = lambda _c, o: got.append(o)
        ag._remember((1543, 937))
        self.assertEqual(
            ag.resolve_surface_origin("gtk3-im:gnome-terminal-server"), (1543, 937)
        )
        ag._remember((0, 0))
        self.assertEqual(
            ag.resolve_surface_origin("gtk3-im:gnome-terminal-server"), (0, 0)
        )
        self.assertEqual(got[-1], (0, 0))

    def test_zero_upgrade_to_nonzero_allowed(self) -> None:
        ag._remember((0, 0))
        self.assertEqual(
            ag.resolve_surface_origin("gtk3-im:gnome-terminal-server"), (0, 0)
        )
        ag._remember((1920, 232))
        self.assertEqual(
            ag.resolve_surface_origin("gtk3-im:gnome-terminal-server"), (1920, 232)
        )

    def test_other_hint_may_start_at_zero(self) -> None:
        ag._remember((1920, 232))
        ag._bound_client = "gtk4-im:gnome-text-editor"
        ag.clear_origin_cache()
        ag._remember((0, 0))
        self.assertEqual(ag.resolve_surface_origin("gtk4-im:gnome-text-editor"), (0, 0))


class RefreshFocusOriginTests(unittest.TestCase):
    def setUp(self) -> None:
        ag.clear_origin_cache()
        ag._last_focus_source = None
        ag._last_origin = None
        ag._last_origin_hint = None
        ag._bound_client = ""
        ag._on_origin = None
        ag._atspi = type("Atspi", (), {"CoordType": type("C", (), {"SCREEN": 0})})()

    def tearDown(self) -> None:
        ag.clear_origin_cache()
        ag._last_focus_source = None
        ag._last_origin = None
        ag._last_origin_hint = None
        ag._bound_client = ""
        ag._on_origin = None
        ag._atspi = None

    def test_refresh_upgrades_from_junk_to_largest_toplevel(self) -> None:
        """W0 内：缓存空时重读焦点，从小弹层升到主窗 Origin。"""
        tiny = _Node("dialog", _Rect(0, 0, 485, 206))
        main = _Node("frame", _Rect(0, 0, 1920, 1048))
        app = _App("gnome-text-editor", [tiny, main])
        entry = _Node("entry", _Rect(10, 20, 8, 18), tiny, application=app)
        ag._atspi = _FakeAtspi(_App("desktop", []))
        ag._last_focus_source = entry
        ag._bound_client = "gtk4-im:gnome-text-editor"
        ag._last_refresh_mono = 0.0
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=None),
        ):
            self.assertIsNone(ag.resolve_surface_origin("gtk4-im:gnome-text-editor"))
            origin = ag.refresh_focus_origin("gtk4-im:gnome-text-editor")
        self.assertEqual(origin, (0, 0))
        self.assertEqual(ag.resolve_surface_origin("gtk4-im:gnome-text-editor"), (0, 0))

    def test_refresh_rereads_after_window_moves_to_secondary(self) -> None:
        """主屏上记过 (0,0) 之后，窗口铺满次屏再输入，必须重读而不是交回旧原点。"""
        frame = _Node("frame", _Rect(0, 0, 1366, 768))
        entry = _Node("entry", _Rect(4, 8, 2, 18), frame)
        ag._atspi = _FakeAtspi(_App("desktop", []))
        ag._last_focus_source = entry
        ag._bound_client = "gtk4-im:gnome-text-editor"
        ag._last_refresh_mono = 0.0
        ag._cache_hint = "gnome-text-editor"
        ag._cache_origin = (0, 0)
        mons = [
            ag.MonitorGeom(0, 0, 1920, 1080, primary=True),
            ag.MonitorGeom(1920, 232, 1366, 768, primary=False),
        ]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(ag, "_pointer_root", return_value=(380, 980)),
        ):
            origin = ag.refresh_focus_origin("gtk4-im:gnome-text-editor")
        self.assertEqual(origin, (1920, 232))

    def test_refresh_cold_looks_up_when_no_focus_source(self) -> None:
        """首次 FocusIn 还没有 focus source 时，focus warm 要同步找到终端窗口。"""
        frame = _Node("frame", _Rect(100, 80, 800, 600))
        app = _App("gnome-terminal-server", [frame])
        ag._atspi = _FakeAtspi(_App("desktop", [app]))
        ag._bound_client = "gtk3-im:gnome-terminal-server"
        ag._last_focus_source = None
        ag._last_refresh_mono = 0.0
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with patch.object(ag, "list_monitors", return_value=mons):
            origin = ag.refresh_focus_origin("gtk3-im:gnome-terminal-server")
        self.assertEqual(origin, (100, 80))
        self.assertEqual(
            ag.resolve_surface_origin("gtk3-im:gnome-terminal-server"),
            (100, 80),
        )

    def test_refresh_ignores_stale_focus_source_from_other_app(self) -> None:
        """切到终端时旧应用 focus source 不能把面板锁到旧窗口。"""
        old_frame = _Node("frame", _Rect(0, 0, 800, 600))
        old_app = _App("org.gnome.TextEditor", [old_frame])
        old_entry = _Node("entry", _Rect(1, 2, 8, 18), old_frame, application=old_app)
        frame = _Node("frame", _Rect(100, 80, 800, 600))
        app = _App("gnome-terminal-server", [frame])
        ag._atspi = _FakeAtspi(_App("desktop", [app]))
        ag._bound_client = "gtk3-im:gnome-terminal-server"
        ag._last_focus_source = old_entry
        ag._last_refresh_mono = 0.0
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with patch.object(ag, "list_monitors", return_value=mons):
            origin = ag.refresh_focus_origin("gtk3-im:gnome-terminal-server")
        self.assertEqual(origin, (100, 80))

    def test_refresh_rate_limited_on_cache_miss(self) -> None:
        """连发 refresh 不得每次打 AT-SPI（避免拖死 W0 deadline）。"""
        tiny = _Node("dialog", _Rect(0, 0, 485, 206))
        ag._last_focus_source = tiny
        ag._bound_client = "gtk4-im:gnome-text-editor"
        ag._last_refresh_mono = time.monotonic()
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with (
            patch.object(ag, "list_monitors", return_value=mons),
            patch.object(
                ag, "read_frame_origin", side_effect=AssertionError("atspi")
            ) as read,
        ):
            self.assertIsNone(ag.refresh_focus_origin("gtk4-im:gnome-text-editor"))
            read.assert_not_called()

    def test_caret_bus_skips_atspi_during_focus(self) -> None:
        """CaretRoot 有 owner 时，焦点事件和 refresh 不再打 AT-SPI。"""
        from auri.adapters.caret_root import set_owned_for_tests

        class _Boom:
            def get_application(self):
                raise AssertionError("atspi")

            def get_role_name(self):
                raise AssertionError("atspi")

        set_owned_for_tests(True)
        try:
            ag._on_focus_event(
                type(
                    "E",
                    (),
                    {"type": "window:activate", "detail1": 1, "source": _Boom()},
                )()
            )
            ag._queued_source = _Boom()
            self.assertFalse(ag._flush_source())
            with patch.object(
                ag, "read_frame_origin", side_effect=AssertionError("atspi")
            ):
                ag._cache_hint = "gnome-text-editor"
                ag._cache_origin = (12, 40)
                self.assertEqual(
                    ag.refresh_focus_origin("gtk4-im:gnome-text-editor"),
                    (12, 40),
                )
        finally:
            set_owned_for_tests(None)
            ag._queued_source = None
            ag._cache_hint = None
            ag._cache_origin = None

    def test_refresh_skips_wrong_client_hint(self) -> None:
        entry = _Node("entry", _Rect(10, 20, 8, 18))
        ag._last_focus_source = entry
        ag._bound_client = "gtk4-im:gnome-text-editor"
        self.assertIsNone(ag.refresh_focus_origin("gtk3-im:gedit"))


class ResolveCaretRectTests(unittest.TestCase):
    def setUp(self) -> None:
        ag.clear_origin_cache()
        ag._last_focus_source = None
        ag._atspi = type("Atspi", (), {"CoordType": type("C", (), {"SCREEN": 0})})()

    def tearDown(self) -> None:
        ag.clear_origin_cache()
        ag._last_focus_source = None
        ag._atspi = None

    def test_rejects_wayland_undersized_focus_box(self) -> None:
        """实机：gtk4 小弹层 (0,0 485x160) 不得当 caret 锁在左上角。"""
        entry = _Node("text", _Rect(0, 0, 485, 160))
        ag._last_focus_source = entry
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with patch.object(ag, "list_monitors", return_value=mons):
            self.assertIsNone(ag.resolve_caret_rect("gtk4-im:gnome-text-editor"))

    def test_rejects_document_sized_component(self) -> None:
        entry = _Node("text", _Rect(0, 0, 1920, 955))
        ag._last_focus_source = entry
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with patch.object(ag, "list_monitors", return_value=mons):
            self.assertIsNone(ag.resolve_caret_rect("gtk4-im:gnome-text-editor"))

    def test_accepts_character_extents(self) -> None:
        entry = _Node("entry", _Rect(0, 0, 800, 600))

        def get_caret_offset() -> int:
            return 3

        def get_character_extents(_off: int, _ct: object) -> _Rect:
            return _Rect(640, 480, 2, 18)

        entry.get_caret_offset = get_caret_offset  # type: ignore[attr-defined]
        entry.get_character_extents = get_character_extents  # type: ignore[attr-defined]
        ag._last_focus_source = entry
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with patch.object(ag, "list_monitors", return_value=mons):
            self.assertEqual(
                ag.resolve_caret_rect("gtk3-im:gedit"),
                (640, 480, 2, 18),
            )

    def test_accepts_caret_like_component_extents(self) -> None:
        entry = _Node("entry", _Rect(100, 200, 8, 18))
        ag._last_focus_source = entry
        mons = [ag.MonitorGeom(0, 0, 1920, 1080, primary=True)]
        with patch.object(ag, "list_monitors", return_value=mons):
            self.assertEqual(
                ag.resolve_caret_rect("gtk3-im:gedit"),
                (100, 200, 8, 18),
            )


class PresenterAtspiResolveTests(unittest.TestCase):
    def test_relative_plus_global_origin(self) -> None:
        client = FakePanelClient()
        presenter = CandidatePresenter(
            client,  # type: ignore[arg-type]
            lambda _i: None,
            lambda _d: None,
            resolve_surface_origin=lambda _c: (1946, 302),
            w0_wait_ms=0,
        )
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        presenter.set_caret_relative(6, 3, 0, 22)
        with patch.object(presenter, "_start_relative_poll"):
            presenter.present(candidates=[CandidateItem("你")])
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        # 22>8 → y 上移 ATSPI_ANCHOR_Y_NUDGE，字高保留
        self.assertEqual(anchor.rect, p.Rect(1952, 305 - 10, 0, 22))
        self.assertEqual(anchor.coord_space, p.COORD_X11_ROOT)

    def test_character_caret_when_no_relative(self) -> None:
        client = FakePanelClient()
        presenter = CandidatePresenter(
            client,  # type: ignore[arg-type]
            lambda _i: None,
            lambda _d: None,
            resolve_caret_rect=lambda _c: (2200, 269, 10, 26),
            w0_wait_ms=0,
        )
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        with patch.object(presenter, "_start_relative_poll"):
            presenter.present(candidates=[CandidateItem("你")])
            self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
            # 无 relative 时不 poll AT-SPI/xdotool，避免 Firefox 类客户端堆损坏。
            self.assertFalse(presenter.poll_relative_origin())

    def test_preedit_anchor_keeps_height_and_nudges_up(self) -> None:
        from auri.panel.anchor import as_preedit_anchor

        self.assertEqual(as_preedit_anchor(10, 20, 8, 26), (10, 10, 8, 26))
        self.assertEqual(as_preedit_anchor(10, 20, 8, 4), (10, 20, 8, 4))

    def test_relative_without_origin_falls_back_to_character_caret(self) -> None:
        client = FakePanelClient()
        presenter = CandidatePresenter(
            client,  # type: ignore[arg-type]
            lambda _i: None,
            lambda _d: None,
            resolve_surface_origin=lambda _c: None,
            resolve_caret_rect=lambda _c: (100, 200, 2, 18),
            w0_wait_ms=0,
        )
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        presenter.set_caret_relative(6, 3, 0, 22)
        self.assertEqual(presenter.caret_kind, CARET_RELATIVE)
        with (
            patch.object(presenter, "_start_relative_poll"),
            patch(
                "auri.adapters.pointer_geometry.infer_surface_origin_from_pointer",
                return_value=None,
            ),
        ):
            presenter.present(candidates=[CandidateItem("你")])
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(100, 200, 2, 18))

    def test_session_lock_does_not_translate_anchor(self) -> None:
        client = FakePanelClient()
        origin = {"xy": (1946, 302)}
        invalidated: list[int] = []
        presenter = CandidatePresenter(
            client,  # type: ignore[arg-type]
            lambda _i: None,
            lambda _d: None,
            resolve_surface_origin=lambda _c: origin["xy"],
            invalidate_origin_cache=lambda: invalidated.append(1),
            w0_wait_ms=0,
        )
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        presenter.set_caret_relative(6, 3, 0, 22)
        presenter.present(candidates=[CandidateItem("你")])
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(1952, 305 - 10, 0, 22))
        origin["xy"] = (2046, 352)
        presenter.set_caret_relative(40, 3, 0, 22)
        self.assertFalse(presenter.poll_relative_origin())
        self.assertEqual(invalidated, [])
        self.assertEqual(len(client.of(p.SetAnchor)), 1)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(1952, 305 - 10, 0, 22))


if __name__ == "__main__":
    unittest.main()
