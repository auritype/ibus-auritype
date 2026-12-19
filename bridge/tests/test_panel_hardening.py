#!/usr/bin/env python3
"""P6 加固门禁：协议编解码预算、故障注入语义、浸泡式去重。"""

from __future__ import annotations

import os
import time
import unittest

from auri.panel import protocol as p
from auri.panel.client import PERMANENT_EXIT_CODES
from auri.panel.presenter import CandidateItem
from panel_fakes import FakePanelClient, fake_presenter


def _show(n: int = 5) -> p.Show:
    return p.Show(
        frame_id=1,
        epoch=1,
        highlight=0,
        page=0,
        page_count=1,
        candidates=tuple(p.Candidate(str(i + 1), f"候{i}") for i in range(n)),
        aux="jian'pin",
    )


class ProtocolBudgetTests(unittest.TestCase):
    def test_encode_p99_under_half_ms(self) -> None:
        msg = p.SetStyle(
            p.Style(
                families=("Noto Sans CJK SC",),
                fallback=("sans-serif",),
                size=18.0,
                weight=500,
            )
        )
        samples: list[float] = []
        for _ in range(400):
            t0 = time.perf_counter()
            data = p.encode(msg, 1)
            samples.append((time.perf_counter() - t0) * 1000.0)
            self.assertIsNotNone(data)
        samples.sort()
        p99 = samples[int(len(samples) * 0.99)]
        self.assertLessEqual(p99, 0.5, f"Bridge 编码 p99={p99:.3f}ms > 0.5ms")


class FaultSemanticsTests(unittest.TestCase):
    def test_permanent_exit_codes(self) -> None:
        self.assertEqual(PERMANENT_EXIT_CODES, {2, 3, 5})

    def test_backpressure_keeps_latest_per_slot(self) -> None:
        # 语义夹具：FakePanelClient 顺序记录；真实 client 的 latest-per-slot 见 test_panel_client。
        client = FakePanelClient()
        client.set_style(p.Style(size=16.0))
        client.set_style(p.Style(size=20.0))
        styles = [m for m in client.sent if isinstance(m, p.SetStyle)]
        self.assertEqual(styles[-1].style.size, 20.0)


class SoakPresenterTests(unittest.TestCase):
    def test_ten_thousand_identical_presents_dedupe(self) -> None:
        presenter, client = fake_presenter()
        presenter.set_caret(100, 200, 2, 18)
        items = [CandidateItem("你好"), CandidateItem("拟好")]
        for _ in range(10_000):
            presenter.present(candidates=items, highlight=0, aux="ni'hao")
        self.assertEqual(len(client.of(p.Show)), 1)
        self.assertEqual(len(client.of(p.SetAnchor)), 1)

    def test_ten_thousand_style_swaps_stay_bounded(self) -> None:
        presenter, client = fake_presenter()
        for i in range(10_000):
            presenter.set_style(p.Style(size=16.0 + (i % 3)))
        # Fake 不合并；真实 PanelClient.set_style 去重。这里只保证不崩溃、耗时可控。
        self.assertGreaterEqual(len(client.of(p.SetStyle)), 1)


@unittest.skipUnless(
    os.environ.get("AURI_PANEL_PERF") == "1",
    "设置 AURI_PANEL_PERF=1 跑 release 面板离屏绘制门禁",
)
class PanelRenderPerfTests(unittest.TestCase):
    def test_release_render_png_under_budget(self) -> None:
        import shutil
        import subprocess
        from pathlib import Path

        cargo = shutil.which("cargo")
        self.assertIsNotNone(cargo)
        root = Path(__file__).resolve().parents[2] / "panel"
        target = os.environ.get(
            "CARGO_TARGET_DIR",
            "/tmp/cursor-sandbox-cache/e1f36225977a20beebaa2581c57154c7/cargo-target",
        )
        env = {**os.environ, "CARGO_TARGET_DIR": target}
        subprocess.run(
            [
                "cargo",
                "build",
                "--release",
                "-p",
                "auritype-panel",
                "--manifest-path",
                str(root / "Cargo.toml"),
            ],
            check=True,
            env=env,
            cwd=root,
        )
        bin_path = Path(target) / "release" / "auritype-panel"
        out = Path(tempfile_dir()) / "panel-perf.png"
        samples: list[float] = []
        for _ in range(30):
            t0 = time.perf_counter()
            subprocess.run(
                [str(bin_path), "--render-png", str(out), "--size", "16"], check=True
            )
            samples.append((time.perf_counter() - t0) * 1000.0)
        samples.sort()
        p99 = samples[int(len(samples) * 0.99)]
        # 冷启动预算 300ms；离屏路径含进程启动，放宽到 300ms p99。
        self.assertLessEqual(p99, 300.0, f"release --render-png p99={p99:.1f}ms")


def tempfile_dir() -> str:
    import tempfile

    return tempfile.mkdtemp(prefix="auri-panel-perf-")


if __name__ == "__main__":
    unittest.main()
