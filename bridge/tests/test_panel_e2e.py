#!/usr/bin/env python3
"""E2E：真实 PanelClient + auritype-panel + Xvfb（双屏布局与开发机一致）。

HDMI-1 1920×1080+0+0（顶栏 32）为主屏，DP-1 1366×768+1920+232，DP-1 下方是屏缝。
缺少 Xvfb / xdotool / 面板构建产物时跳过。
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
import unittest
from pathlib import Path

from gi.repository import GLib

from auri.panel import protocol as p
from typing import Any

from auri.panel.client import PanelClient

try:
    from PIL import ImageGrab
except ImportError:  # pragma: no cover - optional, only for the pixel check
    ImageGrab = None

HDMI = (0, 0, 1920, 1080)
DP = (1920, 232, 1366, 768)
GAP = 4


def _panel_binary() -> str | None:
    roots = [os.environ.get("CARGO_TARGET_DIR")]
    roots.append(str(Path(__file__).resolve().parents[2] / "panel" / "target"))
    candidates = [os.environ.get("AURITYPE_PANEL_BIN")]
    candidates += [
        str(Path(r) / prof / "auritype-panel")
        for r in roots
        if r
        for prof in ("debug", "release")
    ]
    for c in candidates:
        if c and os.access(c, os.X_OK):
            return c
    return None


PANEL = _panel_binary()
TOOLS = all(shutil.which(t) for t in ("Xvfb", "xrandr", "xprop", "xdotool", "xwininfo"))


def pump(until, timeout: float = 3.0) -> bool:
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while ctx.pending():
            ctx.iteration(False)
        if until():
            return True
        time.sleep(0.01)
    return False


class _Listener:
    def __init__(self) -> None:
        self.selected: list[int] = []
        self.paged: list[int] = []
        self.actions: list[int] = []

    def on_user_select(self, page_index: int) -> None:
        self.selected.append(page_index)

    def on_user_page(self, direction: int) -> None:
        self.paged.append(direction)

    def on_user_action(self, action: int) -> None:
        self.actions.append(action)


def _x(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


@unittest.skipUnless(PANEL and TOOLS, "需要 Xvfb、xdotool 与已构建的 auritype-panel")
class PanelE2ETests(unittest.TestCase):
    xvfb: subprocess.Popen | None = None
    saved_display: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        num = next(
            n for n in range(90, 200) if not Path(f"/tmp/.X11-unix/X{n}").exists()
        )
        display = f":{num}"
        w = DP[0] + DP[2]
        cls.xvfb = subprocess.Popen(
            [
                "Xvfb",
                display,
                "-screen",
                "0",
                f"{w}x1080x24",
                "-nolisten",
                "tcp",
                "-noreset",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5
        while (
            not Path(f"/tmp/.X11-unix/X{num}").exists() and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        cls.saved_display = os.environ.get("DISPLAY")
        os.environ["DISPLAY"] = display
        # 唯一输出归主屏，避免 RandR 自动生成覆盖整个根窗口的显示器。
        _x("xrandr", "--setmonitor", "*HDMI-1", "1920/508x1080/286+0+0", "screen")
        _x("xrandr", "--setmonitor", "DP-1", "1366/361x768/203+1920+232", "none")
        _x(
            "xprop",
            "-root",
            "-f",
            "_NET_WORKAREA",
            "32c",
            "-set",
            "_NET_WORKAREA",
            f"0,0,{w},1048",
        )
        _x(
            "xprop",
            "-root",
            "-f",
            "_GTK_WORKAREAS_D0",
            "32c",
            "-set",
            "_GTK_WORKAREAS_D0",
            "1920,232,1366,768,0,32,1920,1048",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.xvfb is not None:
            cls.xvfb.terminate()
            cls.xvfb.wait(5)
        if cls.saved_display is None:
            os.environ.pop("DISPLAY", None)
        else:
            os.environ["DISPLAY"] = cls.saved_display

    def setUp(self) -> None:
        assert PANEL is not None
        self.client = PanelClient(PANEL)
        self.listener: Any = _Listener()
        self.assertTrue(self.client.start())
        self.assertTrue(
            pump(lambda: self.client.surface is not None), "HelloAck 未到达"
        )
        self.epoch = 0

    def tearDown(self) -> None:
        pid = self.client._pid
        self.client.shutdown()
        if pid is not None:
            pump(lambda: self._exited(pid), timeout=2.0)

    @staticmethod
    def _exited(pid: int) -> bool:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return True
        return done == pid

    # ── helpers ──────────────────────────────────────────────────────────

    def show_at(
        self,
        x: int,
        y: int,
        *,
        new_cycle: bool = True,
        w: int = 2,
        h: int = 18,
        space: int = p.COORD_X11_ROOT,
        highlight: int = 0,
        words: tuple[str, ...] = ("江苏省", "江苏", "将", "讲", "姜"),
    ) -> p.Show:
        if new_cycle:
            self.epoch = self.client.new_epoch()
        self.client.set_anchor(
            p.SetAnchor(
                self.epoch, p.Rect(x, y, w, h), 1.0, space, p.QUALITY_COMPOSITION
            )
        )
        show = p.Show(
            frame_id=self.client.next_frame_id(),
            epoch=self.epoch,
            highlight=highlight,
            page=0,
            page_count=2,
            candidates=tuple(p.Candidate(str(i + 1), t) for i, t in enumerate(words)),
            aux="jiang'su'sheng",
        )
        self.client.show(show, self.listener)
        return show

    def geometry(self) -> tuple[int, int, int, int, bool] | None:
        try:
            wid = _x("xdotool", "search", "--classname", "auritype-panel").split()[0]
            info = _x("xwininfo", "-id", wid)
        except (subprocess.CalledProcessError, IndexError):
            return None

        def field(name: str) -> int:
            m = re.search(rf"{name}:\s+(-?\d+)", info)
            assert m is not None
            return int(m.group(1))

        return (
            field("Absolute upper-left X"),
            field("Absolute upper-left Y"),
            field("Width"),
            field("Height"),
            "IsViewable" in info,
        )

    def wait_visible(self, check=lambda g: True) -> tuple[int, int, int, int]:
        box: list[tuple[int, int, int, int]] = []

        def ok() -> bool:
            g = self.geometry()
            if g is not None and g[4] and check(g):
                box[:] = [g[:4]]
                return True
            return False

        self.assertTrue(pump(ok), f"面板未按预期出现：{self.geometry()}")
        return box[0]

    def wait_hidden(self, timeout: float = 3.0) -> None:
        self.assertTrue(
            pump(lambda: not (g := self.geometry()) or not g[4], timeout=timeout),
            "面板未隐藏",
        )

    def assertInside(
        self, g: tuple[int, int, int, int], area: tuple[int, int, int, int]
    ) -> None:
        x, y, w, h = g
        ax, ay, aw, ah = area
        self.assertTrue(
            ax <= x and ay <= y and x + w <= ax + aw and y + h <= ay + ah,
            f"{g} 越出 {area}",
        )

    # ── placement ────────────────────────────────────────────────────────

    def test_below_composition_start_on_primary(self) -> None:
        self.show_at(100, 200)
        x, y, w, h = self.wait_visible()
        self.assertEqual(y, 200 + 18 + GAP, "紧贴组合起点下方")
        self.assertTrue(100 - 40 <= x <= 100, f"首候选与组合起点对齐：x={x}")
        self.assertInside((x, y, w, h), (0, 32, 1920, 1048))

    def test_flips_above_near_workarea_bottom(self) -> None:
        self.show_at(100, 1050)
        x, y, w, h = self.wait_visible()
        self.assertEqual(y + h, 1050 - GAP, "下方放不下 → 翻到组合起点上方")

    def test_clamped_to_right_monitor_edge(self) -> None:
        self.show_at(3250, 500)
        g = self.wait_visible()
        self.assertEqual(g[0] + g[2], DP[0] + DP[2], "右溢出左移贴边")
        self.assertEqual(g[1], 500 + 18 + GAP)
        self.assertInside(g, DP)

    def test_never_spans_monitors(self) -> None:
        self.show_at(1900, 300)
        g = self.wait_visible()
        self.assertInside(g, HDMI)

    def test_anchor_in_screen_gap_uses_nearest_monitor(self) -> None:
        self.show_at(2500, 1040)
        g = self.wait_visible()
        self.assertInside(g, DP)

    def test_same_cycle_scroll_keeps_side(self) -> None:
        self.show_at(100, 1050)
        g1 = self.wait_visible()
        self.show_at(100, 600, new_cycle=False)
        g2 = self.wait_visible(lambda g: g[1] != g1[1])
        self.assertEqual(g2[1] + g2[3], 600 - GAP, "同一组合周期保持在上方")
        self.show_at(100, 600)
        g3 = self.wait_visible(lambda g: g[1] != g2[1])
        self.assertEqual(g3[1], 600 + 18 + GAP, "新周期重新优先下方")

    def test_logical_anchor_equals_root_without_native_scaling(self) -> None:
        self.show_at(100, 200, space=p.COORD_LOGICAL)
        x, y, _, _ = self.wait_visible()
        self.assertEqual(y, 200 + 18 + GAP)

    # 比最小宽度宽、但空白不到 6 字宽封顶：变窄要等停顿。
    WIDE = ("江苏省", "江苏", "将军", "讲话", "姜")

    def _grab(self, box: tuple[int, int, int, int]) -> bytes:
        x, y, w, h = box
        return ImageGrab.grab(
            bbox=(x, y, x + w, y + h), xdisplay=os.environ["DISPLAY"]
        ).tobytes()

    @unittest.skipUnless(ImageGrab, "需要 Pillow 截屏")
    def test_width_holds_while_typing_and_tightens_on_pause(self) -> None:
        _x("xdotool", "mousemove", "5", "5")
        self.show_at(100, 200, words=self.WIDE)
        g1 = self.wait_visible()
        before = self._grab(g1)
        self.show_at(100, 200, new_cycle=False, words=("绛",))
        self.assertTrue(pump(lambda: self._grab(g1) != before), "第二帧未绘制")
        self.assertEqual(
            self.wait_visible(), g1, "打字中候选变少：面板先不变窄、不挪位"
        )
        self.wait_visible(lambda g: g[2] < g1[2])
        # 收窄历时 150 ms；不要把第一帧的中间宽度误当成终点。
        pump(lambda: False, timeout=0.25)
        g2 = self.wait_visible()
        self.assertEqual(g2[:2], g1[:2], "停顿后只收右缘，左缘与纵向位置不动")
        self.show_at(100, 200, words=("绛",))
        pump(lambda: False, timeout=0.1)
        g3 = self.wait_visible(lambda g: g[:2] == g1[:2])
        self.assertEqual(g3[2], g2[2], "新的输入直接按内容定宽")

    @unittest.skipUnless(ImageGrab, "需要 Pillow 截屏")
    def test_pointer_on_panel_holds_width(self) -> None:
        _x("xdotool", "mousemove", "5", "5")
        self.show_at(100, 200, words=self.WIDE)
        x, y, w, h = g1 = self.wait_visible()
        _x("xdotool", "mousemove", str(x + 30), str(y + int(h * 0.72)))
        before = self._grab(g1)
        self.show_at(100, 200, new_cycle=False, words=("绛",))
        self.assertTrue(pump(lambda: self._grab(g1) != before), "第二帧未绘制")
        pump(lambda: False, timeout=1.0)
        self.assertEqual(self.wait_visible(), g1, "指针在面板上：不收窄")
        _x("xdotool", "mousemove", "5", "5")
        self.wait_visible(lambda g: g[2] < g1[2])

    # ── display changes ──────────────────────────────────────────────────

    def test_monitor_unplug_moves_panel_to_nearest(self) -> None:
        self.show_at(2500, 500)
        self.assertInside(self.wait_visible(), DP)
        self.addCleanup(
            _x, "xrandr", "--setmonitor", "DP-1", "1366/361x768/203+1920+232", "none"
        )
        _x("xrandr", "--delmonitor", "DP-1")
        g = self.wait_visible(lambda g: g[0] + g[2] <= HDMI[2])
        self.assertInside(g, HDMI)

    def test_xft_dpi_change_rescales_live(self) -> None:
        self.show_at(100, 200)
        _, _, w1, h1 = self.wait_visible()
        self.addCleanup(_x, "xprop", "-root", "-remove", "RESOURCE_MANAGER")
        _x(
            "xprop",
            "-root",
            "-f",
            "RESOURCE_MANAGER",
            "8s",
            "-set",
            "RESOURCE_MANAGER",
            "Xft.dpi:\t192\n",
        )
        _, y, w2, h2 = self.wait_visible(lambda g: g[2] > w1 * 1.5)
        self.assertLessEqual(abs(w2 - 2 * w1), 4, f"{w1}x{h1} → {w2}x{h2}")
        self.assertLessEqual(abs(h2 - 2 * h1), 4)
        self.assertEqual(y, 200 + 18 + 2 * GAP, "间距按设备像素缩放")

    # ── pointer ──────────────────────────────────────────────────────────

    def test_click_and_wheel_report_with_current_frame(self) -> None:
        self.show_at(100, 200)
        x, y, w, h = self.wait_visible()
        # 没有拼音时：候选在上，Ghost 在下。点候选行。
        row = y + int(h * 0.38)
        _x("xdotool", "mousemove", str(x + 30), str(row), "click", "1")
        self.assertTrue(pump(lambda: self.listener.selected), "点选未回传")
        self.assertEqual(self.listener.selected, [0])
        _x("xdotool", "click", "5")
        self.assertTrue(pump(lambda: self.listener.paged))
        self.assertEqual(self.listener.paged, [1])

    @unittest.skipUnless(ImageGrab, "需要 Pillow 截屏")
    def test_highlight_slides_and_settles_on_new_candidate(self) -> None:
        def pill_left(box: tuple[int, int, int, int]) -> int | None:
            x, y, w, h = box
            img = ImageGrab.grab(
                bbox=(x, y, x + w, y + h), xdisplay=os.environ["DISPLAY"]
            )
            best = None
            for row in range(int(h * 0.2), int(h * 0.55)):
                for col in range(w):
                    r, g, b = img.getpixel((col, row))[:3]
                    if b > 180 and b > r + 60:
                        best = col if best is None else min(best, col)
                        break
            return best

        self.show_at(100, 200)
        box = self.wait_visible()
        start = pill_left(box)
        self.assertIsNotNone(start, "选中块不可见")
        self.show_at(100, 200, new_cycle=False, highlight=2)
        settled: list[int | None] = []

        def _settled() -> bool:
            settled.append(pill_left(box))
            return (
                len(settled) > 2
                and settled[-1] == settled[-2]
                and settled[-1] not in (None, start)
            )

        self.assertTrue(
            pump(_settled),
            f"选中块没有停在新候选上：{settled}",
        )
        self.assertEqual(self.wait_visible(), box, "动效不改变窗口几何")

    @unittest.skipUnless(ImageGrab, "需要 Pillow 截屏")
    def test_hover_marks_target_without_selecting(self) -> None:
        def grab(box: tuple[int, int, int, int]) -> bytes:
            x, y, w, h = box
            return ImageGrab.grab(
                bbox=(x, y, x + w, y + h), xdisplay=os.environ["DISPLAY"]
            ).tobytes()

        _x("xdotool", "mousemove", "5", "5")
        self.show_at(100, 200)
        box = self.wait_visible()
        x, y, w, h = box
        idle = grab(box)
        # 首候选是选中块；指针移到行中段的另一个候选上。
        _x("xdotool", "mousemove", str(x + int(w * 0.55)), str(y + int(h * 0.38)))
        self.assertTrue(pump(lambda: grab(box) != idle), "悬停没有反馈")
        self.assertEqual(self.listener.selected, [], "悬停不得选词")
        _x("xdotool", "mousemove", "5", "5")
        self.assertTrue(pump(lambda: grab(box) == idle), "指针离开后悬停态未清除")

    # ── lifecycle ────────────────────────────────────────────────────────

    def test_hide_unmaps(self) -> None:
        self.show_at(100, 200)
        self.wait_visible()
        self.client.hide(self.listener)
        self.wait_hidden()

    def test_crash_is_restarted_with_current_frame(self) -> None:
        self.show_at(100, 200)
        before = self.wait_visible()
        old_pid = self.client._pid
        assert old_pid is not None
        os.kill(old_pid, signal.SIGKILL)
        self.assertTrue(
            pump(
                lambda: (
                    self.client._pid not in (None, old_pid)
                    and self.client.surface is not None
                )
            )
        )
        self.assertEqual(self.wait_visible(), before, "重启后以原锚点恢复当前候选")

    def test_panel_hides_when_bridge_goes_silent(self) -> None:
        self.client._arm_heartbeat = lambda: None  # type: ignore[method-assign]
        self.show_at(100, 200)
        self.wait_visible()
        self.wait_hidden(timeout=4.0)

    def test_shutdown_exits_cleanly(self) -> None:
        self.show_at(100, 200)
        self.wait_visible()
        self.client.shutdown()
        self.assertTrue(
            pump(lambda: self.client.last_exit_code is not None, timeout=2.0)
        )
        self.assertEqual(self.client.last_exit_code, 0)
        self.wait_hidden()


if __name__ == "__main__":
    unittest.main()
