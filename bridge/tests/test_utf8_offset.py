#!/usr/bin/env python3
"""Negative / golden tests for ABI-CONV-01 Utf8Offset conversion."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

# Allow `python ibus/tests/test_utf8_offset.py` from repo root or cwd.
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from auri.domain.utf8_offset import (
    OffsetError,
    ensure_utf8_codepoint_boundary,
    unicode_index_to_utf8_byte,
    utf8_byte_to_unicode_index,
    utf8_byte_to_utf16_index,
    utf16_index_to_utf8_byte,
)
from auri.domain.utf8_window import byte_to_char_offset_clamped


class TestUnicodeToUtf8(unittest.TestCase):
    def test_ascii(self):
        self.assertEqual(unicode_index_to_utf8_byte("abc", 2), 2)

    def test_cjk(self):
        # 你 = 3 bytes UTF-8
        self.assertEqual(unicode_index_to_utf8_byte("你好", 1), 3)
        self.assertEqual(unicode_index_to_utf8_byte("你好", 2), 6)

    def test_emoji(self):
        # 😀 = U+1F600 → 4 UTF-8 bytes, 2 UTF-16 units
        text = "a😀b"
        self.assertEqual(unicode_index_to_utf8_byte(text, 1), 1)
        self.assertEqual(unicode_index_to_utf8_byte(text, 2), 5)
        self.assertEqual(unicode_index_to_utf8_byte(text, 3), 6)

    def test_out_of_range(self):
        with self.assertRaises(OffsetError):
            unicode_index_to_utf8_byte("ab", 3)


class TestUtf8Boundary(unittest.TestCase):
    def test_mid_codepoint_rejected(self):
        data = "你".encode()  # e4 bd a0
        ensure_utf8_codepoint_boundary(data, 0)
        ensure_utf8_codepoint_boundary(data, 3)
        with self.assertRaises(OffsetError):
            ensure_utf8_codepoint_boundary(data, 1)
        with self.assertRaises(OffsetError):
            utf8_byte_to_unicode_index("你", 1)

    def test_roundtrip(self):
        text = "ni好😀"
        for i in range(len(text) + 1):
            b = unicode_index_to_utf8_byte(text, i)
            self.assertEqual(utf8_byte_to_unicode_index(text, b), i)


class TestUtf16Bridge(unittest.TestCase):
    def test_bmp(self):
        text = "你好"
        self.assertEqual(utf16_index_to_utf8_byte(text, 1), 3)
        self.assertEqual(utf8_byte_to_utf16_index(text, 3), 1)

    def test_supplementary(self):
        text = "a😀b"
        # indices: a=0, 😀 starts at utf16=1 (2 units), b at utf16=3
        self.assertEqual(utf16_index_to_utf8_byte(text, 0), 0)
        self.assertEqual(utf16_index_to_utf8_byte(text, 1), 1)
        self.assertEqual(utf16_index_to_utf8_byte(text, 3), 5)
        with self.assertRaises(OffsetError):
            utf16_index_to_utf8_byte(text, 2)  # mid-surrogate


class TestClampedCursor(unittest.TestCase):
    def test_valid_boundary(self):
        self.assertEqual(byte_to_char_offset_clamped("输ur", 3), 1)

    def test_mid_han_does_not_raise(self):
        # 历史 bug：cursor=1 切在「输」中间 → 绘制中止、候选停在 shu
        self.assertEqual(byte_to_char_offset_clamped("输ur", 1), 1)


if __name__ == "__main__":
    unittest.main()
