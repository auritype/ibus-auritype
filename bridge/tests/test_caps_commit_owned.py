#!/usr/bin/env python3
"""组合中 Caps 带确认前缀 Commit：吞噬本拍并 idle forward，避免宿主丢掉上屏。

现场：Caps 帧已有 ``commit=你好``（Runtime ``reduce_caps_flush``），但 disposition
仍是 PassThrough（INV-24 灯须翻转）。同拍 ``process_key`` 返回 False 时，部分宿主
（xterm.js / VS Code 终端）丢掉刚发的 CommitText，组合窗却已 Clear——表现为
「已组合的文字没有上屏」。修法对齐组合中 Shift：本拍吞噬，idle 再 forward Caps。
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from auri.adapters.input_adapter import CAPS_LOCK_KEYVAL, IBusInputAdapter


def _adapter() -> IBusInputAdapter:
    adapter = IBusInputAdapter.__new__(IBusInputAdapter)
    adapter._engine = MagicMock()
    adapter._caps_commit_forward_armed = False
    adapter._scheduled: list[tuple[int, int, int]] = []

    def _schedule(keyval: int, keycode: int, state: int) -> None:
        adapter._scheduled.append((keyval, keycode, state))

    adapter._schedule_caps_forward = _schedule  # type: ignore[method-assign]
    return adapter


class CapsCommitOwnedTests(unittest.TestCase):
    def test_caps_press_with_commit_is_consumed_and_forward_armed(self) -> None:
        adapter = _adapter()
        self.assertTrue(
            adapter._compose_caps_commit_owned(
                is_press=True,
                keyval=CAPS_LOCK_KEYVAL,
                keycode=66,
                state=0,
                commit_chars=6,
                consumed=False,
            )
        )
        self.assertTrue(adapter._caps_commit_forward_armed)
        self.assertEqual(adapter._scheduled, [(CAPS_LOCK_KEYVAL, 66, 0)])

    def test_caps_press_without_commit_stays_passthrough(self) -> None:
        adapter = _adapter()
        self.assertFalse(
            adapter._compose_caps_commit_owned(
                is_press=True,
                keyval=CAPS_LOCK_KEYVAL,
                keycode=66,
                state=0,
                commit_chars=0,
                consumed=False,
            )
        )
        self.assertFalse(adapter._caps_commit_forward_armed)
        self.assertEqual(adapter._scheduled, [])

    def test_caps_release_paired_with_commit_press_is_forwarded(self) -> None:
        adapter = _adapter()
        adapter._compose_caps_commit_owned(
            is_press=True,
            keyval=CAPS_LOCK_KEYVAL,
            keycode=66,
            state=0,
            commit_chars=6,
            consumed=False,
        )
        release_state = 1 << 30  # IBus RELEASE_MASK stand-in
        self.assertTrue(
            adapter._compose_caps_commit_owned(
                is_press=False,
                keyval=CAPS_LOCK_KEYVAL,
                keycode=66,
                state=release_state,
                commit_chars=0,
                consumed=False,
            )
        )
        self.assertFalse(adapter._caps_commit_forward_armed)
        self.assertEqual(
            adapter._scheduled,
            [(CAPS_LOCK_KEYVAL, 66, 0), (CAPS_LOCK_KEYVAL, 66, release_state)],
        )

    def test_idle_caps_release_keeps_runtime_decision(self) -> None:
        adapter = _adapter()
        self.assertFalse(
            adapter._compose_caps_commit_owned(
                is_press=False,
                keyval=CAPS_LOCK_KEYVAL,
                keycode=66,
                state=1 << 30,
                commit_chars=0,
                consumed=False,
            )
        )
        self.assertEqual(adapter._scheduled, [])


if __name__ == "__main__":
    unittest.main()
