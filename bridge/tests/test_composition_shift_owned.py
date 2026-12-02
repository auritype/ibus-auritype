#!/usr/bin/env python3
"""组合期间的 Shift 由 IME 吞噬。

现场：VS Code integrated terminal（xterm.js）里 `nihao：`/`nihao！` 文字与标点都不上屏，
而同样走提交路径、只是不带 Shift 的 `nihao，` 正常。宿主先收到 Shift↓ 时，紧跟着的
IME 提交会被整条丢掉。修法：组合期间的 Shift 按归 IME 处理（不改变送 Runtime 的事件）。
"""

from __future__ import annotations

import unittest

from auri.adapters.input_adapter import IBusInputAdapter


def _adapter(preedit_len: int) -> IBusInputAdapter:
    adapter = IBusInputAdapter.__new__(IBusInputAdapter)
    adapter._preedit_len_before = preedit_len
    adapter._swallow_shift = False
    return adapter


class CompositionShiftOwnedTests(unittest.TestCase):
    def test_shift_press_is_consumed_while_composing(self) -> None:
        adapter = _adapter(preedit_len=6)
        self.assertTrue(adapter._compose_shift_owned(0xFFE1, True, False))
        self.assertTrue(
            adapter._compose_shift_owned(0xFFE1, False, False),
            "按下被吞了，配对的释放也要吞",
        )
        self.assertFalse(adapter._swallow_shift, "释放后不得继续吞下一次 Shift")

    def test_shift_passes_through_when_idle(self) -> None:
        adapter = _adapter(preedit_len=0)
        self.assertFalse(adapter._compose_shift_owned(0xFFE2, True, False))
        self.assertFalse(adapter._compose_shift_owned(0xFFE2, False, False))

    def test_other_keys_keep_runtime_decision(self) -> None:
        adapter = _adapter(preedit_len=6)
        self.assertFalse(adapter._compose_shift_owned(0x003A, True, False))
        self.assertTrue(adapter._compose_shift_owned(0x003A, True, True))

    def test_runtime_consumed_stays_consumed(self) -> None:
        adapter = _adapter(preedit_len=6)
        self.assertTrue(adapter._compose_shift_owned(0xFFE1, True, True))


if __name__ == "__main__":
    unittest.main()
