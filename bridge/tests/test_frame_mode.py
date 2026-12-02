#!/usr/bin/env python3
"""IBus 英/中 indicator: PASSTHROUGH is not Chinese."""

from __future__ import annotations

import unittest


from auri.abi.utils import (
    frame_mode_is_direct,
    frame_mode_is_full_width,
    frame_mode_is_traditional,
    frame_mode_width_enabled,
)
from auri.abi.types import (
    AURI_MODE_DIRECT,
    AURI_MODE_FULL_WIDTH,
    AURI_MODE_NATIVE,
    AURI_MODE_PASSTHROUGH,
    AURI_MODE_TRADITIONAL,
)


class FrameModeTests(unittest.TestCase):
    def test_passthrough_does_not_mean_chinese(self) -> None:
        self.assertIsNone(frame_mode_is_direct(AURI_MODE_PASSTHROUGH))
        self.assertIsNone(frame_mode_is_full_width(AURI_MODE_PASSTHROUGH))

    def test_direct_paints_english_indicator(self) -> None:
        self.assertTrue(frame_mode_is_direct(AURI_MODE_DIRECT))

    def test_native_paints_chinese_indicator(self) -> None:
        self.assertFalse(frame_mode_is_direct(AURI_MODE_NATIVE))

    def test_full_width_bit_is_not_input_mode(self) -> None:
        self.assertFalse(frame_mode_is_direct(AURI_MODE_NATIVE | AURI_MODE_FULL_WIDTH))
        self.assertTrue(frame_mode_is_direct(AURI_MODE_DIRECT | AURI_MODE_FULL_WIDTH))
        self.assertTrue(
            frame_mode_is_full_width(AURI_MODE_NATIVE | AURI_MODE_FULL_WIDTH)
        )
        self.assertFalse(frame_mode_is_full_width(AURI_MODE_NATIVE))

    def test_width_toggle_enabled_in_native_and_direct(self) -> None:
        self.assertIsNone(frame_mode_width_enabled(AURI_MODE_PASSTHROUGH))
        self.assertTrue(frame_mode_width_enabled(AURI_MODE_NATIVE))
        self.assertTrue(
            frame_mode_width_enabled(AURI_MODE_NATIVE | AURI_MODE_FULL_WIDTH)
        )
        self.assertFalse(frame_mode_width_enabled(AURI_MODE_DIRECT))
        self.assertFalse(
            frame_mode_width_enabled(AURI_MODE_DIRECT | AURI_MODE_FULL_WIDTH)
        )

    def test_traditional_bit_is_not_input_mode(self) -> None:
        self.assertIsNone(frame_mode_is_traditional(AURI_MODE_PASSTHROUGH))
        self.assertFalse(frame_mode_is_direct(AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL))
        self.assertTrue(
            frame_mode_is_traditional(AURI_MODE_NATIVE | AURI_MODE_TRADITIONAL)
        )
        self.assertFalse(frame_mode_is_traditional(AURI_MODE_NATIVE))


if __name__ == "__main__":
    unittest.main()
