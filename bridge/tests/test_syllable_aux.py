#!/usr/bin/env python3
"""辅助区音节切分：须与整词读音的码元边界一致（非纯贪心最长）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from auri.domain.syllables import format_auxiliary_text, split_raw_syllables


class TestHunanAmbiguity(unittest.TestCase):
    def test_greedy_alone_picks_hun_an(self):
        # 无读音时仍可走贪心；有读音时必须纠正
        self.assertEqual(split_raw_syllables("hunan"), ["hun", "an"])

    def test_hunan_with_hunan_reading_is_hu_nan(self):
        # 「湖南」reading=húnán（nan 不以 a/o/e 起头，无隔音符）⇒ hu'nan
        self.assertEqual(
            format_auxiliary_text("hunan", preferred_reading="húnán"),
            "hu'nan",
        )

    def test_hunan_with_hun_an_reading_keeps_hun_an(self):
        # 「昏暗」reading 含隔音（an 以 a 起）⇒ hun'an
        self.assertEqual(
            format_auxiliary_text("hunan", preferred_reading="hūn'àn"),
            "hun'an",
        )

    def test_xian_single_syllable_unchanged(self):
        self.assertEqual(format_auxiliary_text("xian"), "xian")
        self.assertEqual(
            format_auxiliary_text("xian", preferred_reading="xiān"),
            "xian",
        )

    def test_xian_with_xi_an_reading(self):
        self.assertEqual(
            format_auxiliary_text("xian", preferred_reading="xī'ān"),
            "xi'an",
        )

    def test_spaced_and_parenthesized_reading_alignment(self):
        self.assertEqual(
            format_auxiliary_text("hunan", preferred_reading="hūn àn"),
            "hun'an",
        )
        self.assertEqual(
            format_auxiliary_text(
                "shurufahouxuanci",
                preferred_reading="输入法后续按次(shū rù fǎ hòu xù àn cì)",
            ),
            "shu'ru'fa'hou'xu'an'ci",
        )


if __name__ == "__main__":
    unittest.main()
