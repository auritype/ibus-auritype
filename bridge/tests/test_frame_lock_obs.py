"""Axis C Caps badge mapping from Frame.lock_obs."""

from __future__ import annotations

import unittest

from auri.abi.utils import frame_lock_caps_on
from auri.abi.types import (
    AURI_LOCK_OBS_CAPS,
    AURI_MODE_DIRECT,
    AURI_MODE_NATIVE,
    AURI_MODE_PASSTHROUGH,
)


class FrameLockObsTests(unittest.TestCase):
    def test_passthrough_keeps_last_badge(self) -> None:
        self.assertIsNone(frame_lock_caps_on(AURI_LOCK_OBS_CAPS, AURI_MODE_PASSTHROUGH))
        self.assertIsNone(frame_lock_caps_on(0, AURI_MODE_PASSTHROUGH))

    def test_known_true_shows_a(self) -> None:
        self.assertTrue(frame_lock_caps_on(AURI_LOCK_OBS_CAPS, AURI_MODE_NATIVE))
        self.assertTrue(frame_lock_caps_on(AURI_LOCK_OBS_CAPS, AURI_MODE_DIRECT))

    def test_unknown_or_off_hides_a(self) -> None:
        self.assertFalse(frame_lock_caps_on(0, AURI_MODE_NATIVE))
        self.assertFalse(frame_lock_caps_on(0, AURI_MODE_DIRECT))


if __name__ == "__main__":
    unittest.main()
