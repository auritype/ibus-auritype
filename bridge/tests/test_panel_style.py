#!/usr/bin/env python3
"""panel_style_pref：从 [candidate.font] 组装 SetStyle（不进 CoreConfig）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from auri.adapters.config_monitor import panel_style_pref
from auri.panel import protocol as p
from auri.preference.user_config import FONT_SECTION


class PanelStylePrefTests(unittest.TestCase):
    def test_reads_font_section(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[ui]\ncandidate_orientation = 1\n\n"
                f"[{FONT_SECTION}]\n"
                'family = "Source Han Sans SC"\n'
                "size = 18\n"
                "weight = 500\n"
                "italic = true\n"
                "lineHeight = 1.4\n"
                "letterSpacing = 0.25\n"
                'color = "#112233FF"\n'
                'fallback = ["Noto Sans CJK SC"]\n'
                "scaleWithSystem = false\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"AURI_CONFIG_PATH": str(path)}):
                style = panel_style_pref()
            self.assertEqual(style.families, ("Source Han Sans SC",))
            self.assertEqual(style.fallback, ("Noto Sans CJK SC",))
            self.assertEqual(style.size, 18.0)
            self.assertEqual(style.weight, 500)
            self.assertTrue(style.italic)
            self.assertEqual(style.line_height, 1.4)
            self.assertEqual(style.letter_spacing, 0.25)
            self.assertEqual(style.color, 0x112233FF)
            self.assertFalse(style.scale_with_system)
            self.assertEqual(style.orientation, p.ORIENT_HORIZONTAL)

    def test_defaults_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.toml"
            with mock.patch.dict(os.environ, {"AURI_CONFIG_PATH": str(path)}):
                style = panel_style_pref()
            self.assertEqual(style, p.Style())


if __name__ == "__main__":
    unittest.main()
