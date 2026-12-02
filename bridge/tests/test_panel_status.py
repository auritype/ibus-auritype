#!/usr/bin/env python3
"""Single chrome panel status ladder: grab > caps > english > simp/trad."""

from __future__ import annotations

import unittest


from auri.abi.utils import PanelStatusKind, panel_status_from_frame
from auri.abi.types import (
    AURI_LOCK_OBS_CAPS,
    AURI_MODE_DIRECT,
    AURI_MODE_NATIVE,
    AURI_MODE_PASSTHROUGH,
    AURI_MODE_TRADITIONAL,
)


class PanelStatusLadderTests(unittest.TestCase):
    def test_passthrough_keeps_last_paint(self) -> None:
        self.assertIsNone(panel_status_from_frame(AURI_MODE_PASSTHROUGH, 0))
        self.assertIsNone(
            panel_status_from_frame(AURI_MODE_PASSTHROUGH, AURI_LOCK_OBS_CAPS)
        )

    def test_not_engaged_beats_caps_and_language(self) -> None:
        paint = panel_status_from_frame(
            AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL,
            AURI_LOCK_OBS_CAPS,
            ime_engaged=False,
        )
        self.assertIsNotNone(paint)
        assert paint is not None
        self.assertEqual(paint.kind, PanelStatusKind.GRAB)
        self.assertEqual(paint.symbol, "⌨")

    def test_caps_beats_direct_and_native(self) -> None:
        for mode in (
            AURI_MODE_DIRECT,
            AURI_MODE_NATIVE,
            AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL,
        ):
            paint = panel_status_from_frame(mode, AURI_LOCK_OBS_CAPS)
            self.assertIsNotNone(paint)
            assert paint is not None
            self.assertEqual(paint.kind, PanelStatusKind.CAPS)
            self.assertEqual(paint.symbol, "A")
            self.assertIn("大写", paint.tooltip)

    def test_direct_shows_lowercase_a(self) -> None:
        paint = panel_status_from_frame(AURI_MODE_DIRECT, 0)
        self.assertIsNotNone(paint)
        assert paint is not None
        self.assertEqual(paint.kind, PanelStatusKind.DIRECT)
        self.assertEqual(paint.symbol, "En")
        self.assertIn("英语", paint.tooltip)

    def test_native_simp_and_trad_from_output_policy(self) -> None:
        simp = panel_status_from_frame(AURI_MODE_NATIVE, 0)
        self.assertIsNotNone(simp)
        assert simp is not None
        self.assertEqual(simp.kind, PanelStatusKind.SIMP)
        self.assertEqual(simp.symbol, "简")

        trad = panel_status_from_frame(AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL, 0)
        self.assertIsNotNone(trad)
        assert trad is not None
        self.assertEqual(trad.kind, PanelStatusKind.TRAD)
        self.assertEqual(trad.symbol, "繁")

    def test_traditional_bit_ignored_while_direct(self) -> None:
        """简/繁 only paint when Native wins; Direct stays「En」."""
        paint = panel_status_from_frame(AURI_MODE_DIRECT | AURI_MODE_TRADITIONAL, 0)
        self.assertIsNotNone(paint)
        assert paint is not None
        self.assertEqual(paint.kind, PanelStatusKind.DIRECT)
        self.assertEqual(paint.symbol, "En")

    def test_priority_order_without_grab(self) -> None:
        """caps > english > simp/trad when grab signal is absent."""
        self.assertEqual(
            panel_status_from_frame(AURI_MODE_DIRECT, AURI_LOCK_OBS_CAPS).kind,
            PanelStatusKind.CAPS,
        )
        self.assertEqual(
            panel_status_from_frame(AURI_MODE_DIRECT, 0).kind,
            PanelStatusKind.DIRECT,
        )
        self.assertEqual(
            panel_status_from_frame(AURI_MODE_NATIVE, 0).kind,
            PanelStatusKind.SIMP,
        )
        self.assertEqual(
            panel_status_from_frame(AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL, 0).kind,
            PanelStatusKind.TRAD,
        )


if __name__ == "__main__":
    unittest.main()


class WubiPanelStatusTests(unittest.TestCase):
    def test_wubi_native_symbols(self) -> None:
        simp = panel_status_from_frame(AURI_MODE_NATIVE, 0, schema="wubi")
        self.assertIsNotNone(simp)
        assert simp is not None
        self.assertEqual(simp.kind, PanelStatusKind.SIMP)
        self.assertEqual(simp.symbol, "五")
        self.assertIn("五笔", simp.tooltip)

        trad = panel_status_from_frame(
            AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL, 0, schema="wubi"
        )
        self.assertIsNotNone(trad)
        assert trad is not None
        self.assertEqual(trad.kind, PanelStatusKind.TRAD)
        self.assertEqual(trad.symbol, "繁")
        self.assertIn("五笔", trad.tooltip)

    def test_wubi_direct_and_caps_keep_global_symbols(self) -> None:
        direct = panel_status_from_frame(AURI_MODE_DIRECT, 0, schema="wubi")
        self.assertIsNotNone(direct)
        assert direct is not None
        self.assertEqual(direct.symbol, "En")
        caps = panel_status_from_frame(
            AURI_MODE_NATIVE, AURI_LOCK_OBS_CAPS, schema="wubi"
        )
        self.assertIsNotNone(caps)
        assert caps is not None
        self.assertEqual(caps.symbol, "A")


class ShuangpinPanelStatusTests(unittest.TestCase):
    def test_shuangpin_native_symbols(self) -> None:
        simp = panel_status_from_frame(
            AURI_MODE_NATIVE, 0, pinyin_scheme="shuangpin"
        )
        self.assertIsNotNone(simp)
        assert simp is not None
        self.assertEqual(simp.kind, PanelStatusKind.SIMP)
        self.assertEqual(simp.symbol, "双")
        self.assertIn("双拼", simp.tooltip)

        trad = panel_status_from_frame(
            AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL,
            0,
            pinyin_scheme="shuangpin",
        )
        self.assertIsNotNone(trad)
        assert trad is not None
        self.assertEqual(trad.kind, PanelStatusKind.TRAD)
        self.assertEqual(trad.symbol, "雙")
        self.assertIn("双拼", trad.tooltip)

    def test_full_pinyin_keeps_jian_fan(self) -> None:
        simp = panel_status_from_frame(AURI_MODE_NATIVE, 0, pinyin_scheme="full")
        self.assertIsNotNone(simp)
        assert simp is not None
        self.assertEqual(simp.symbol, "简")
        trad = panel_status_from_frame(
            AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL, 0, pinyin_scheme="full"
        )
        self.assertIsNotNone(trad)
        assert trad is not None
        self.assertEqual(trad.symbol, "繁")

    def test_wubi_ignores_pinyin_scheme(self) -> None:
        paint = panel_status_from_frame(
            AURI_MODE_NATIVE, 0, schema="wubi", pinyin_scheme="shuangpin"
        )
        self.assertIsNotNone(paint)
        assert paint is not None
        self.assertEqual(paint.symbol, "五")
