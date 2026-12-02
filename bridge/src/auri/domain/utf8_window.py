"""utf8_window.py — UTF-8 字节↔字符偏移换算与 surrounding-text 窗口化。

本模块提供两类原语：
  1. 基础换算：char_to_byte_offset / byte_to_char_offset（委托 utf8_offset 库）
  2. 窗口化工具：围绕 ABI surrounding-text 回调的 UTF-8 边界安全切片、
     借用视图填充（_fill_bytes_view）、以及 delete_surrounding 的 byte→char 换算。

不走 gi / IBus，可被 callbacks.py 和单测独立引入。
"""

from __future__ import annotations

import ctypes

from auri.abi.types import auri_string_t
from auri.domain.utf8_offset import (
    OffsetError,
    unicode_index_to_utf8_byte,
    utf8_byte_to_unicode_index,
)

__all__ = [
    "OffsetError",
    "byte_to_char_offset",
    "byte_to_char_offset_clamped",
    "char_to_byte_offset",
    "_advance_to_boundary",
    "_delete_byte_span_to_chars",
    "_fill_bytes_view",
    "_retreat_to_boundary",
    "_window_utf8",
]


# =============================================================================
# 基础换算（直接委托 utf8_offset）
# =============================================================================


def char_to_byte_offset(text: str, char_index: int) -> int:
    """Python/IBus 字符索引 → UTF-8 字节偏移。"""
    return unicode_index_to_utf8_byte(text, char_index)


def byte_to_char_offset(text: str, byte_off: int) -> int:
    """UTF-8 字节偏移 → Python/IBus 字符索引。中码点偏移抛 OffsetError。"""
    return utf8_byte_to_unicode_index(text, byte_off)


def byte_to_char_offset_clamped(text: str, byte_off: int) -> int:
    """同 byte_to_char_offset，但非法/中码点偏移时钳制到 [0, len(text)]。

    用于绘制路径：历史 Runtime 曾把 raw 字符下标误当作 UTF-8 字节下发，
    汉字 preedit 上会 OffsetError；不得因此中断候选窗更新。
    """
    try:
        return byte_to_char_offset(text, int(byte_off))
    except Exception:
        return max(0, min(int(byte_off), len(text)))


# =============================================================================
# UTF-8 边界工具（原 callbacks.py，ABI-CONV-01）
# =============================================================================


def _advance_to_boundary(b: bytes, i: int) -> int:
    """向前推进 i，直到落在字符起始（跳过 0b10xxxxxx 连续字节）。"""
    while i < len(b) and (b[i] & 0xC0) == 0x80:
        i += 1
    return i


def _retreat_to_boundary(b: bytes, i: int) -> int:
    """回退切片右界 i，直到落在字符起始（保证切片不截断多字节字符）。

    位置 i 是合法右界 ⟺ i == len(b)（串尾）或 b[i] 不是连续字节（0b10xxxxxx）。
    """
    i = min(i, len(b))
    while i > 0 and i < len(b) and (b[i] & 0xC0) == 0x80:
        i -= 1
    return i


def _fill_bytes_view(out: auri_string_t, data: bytes, keep: list) -> None:
    """把 UTF-8 bytes 以借用语义写入现有 auri_string_t（只填 payload，不动 size）。

    ``_reserved0`` 保持 0；所有权由「宿主分配 → 宿主持有至回调返回」位置约定决定。
    """
    buf = ctypes.create_string_buffer(data)  # 独立 C 缓冲区，避免野指针
    out.data = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint8))
    out.len = len(data)
    keep.append(buf)  # 锚定：回调返回前 buffer 存活


def _window_utf8(
    text: str, cursor_char: int, anchor_char: int, before_bytes: int, after_bytes: int
):
    """把 surrounding text 切成以 cursor 为中心的字节窗口，返回 (bytes, cursor_b, anchor_b)。

    cursor_b / anchor_b 为相对窗口首字节的**局部**字节偏移（§10.1 坐标系），
    anchor_b 夹到 [0, len]。窗口边界收敛到字符起始，绝不切断多字节字符。
    """
    b = text.encode("utf-8")
    cur_b = char_to_byte_offset(text, cursor_char)
    anc_b = char_to_byte_offset(text, anchor_char)

    start_b = _advance_to_boundary(b, max(0, cur_b - before_bytes))
    end_b = _retreat_to_boundary(b, min(len(b), cur_b + after_bytes))

    window = b[start_b:end_b]
    cursor_b = cur_b - start_b
    anchor_b = max(0, min(len(window), anc_b - start_b))
    return window, cursor_b, anchor_b


def _delete_byte_span_to_chars(
    text: str, cursor_char: int, before_bytes: int, after_bytes: int
):
    """把 delete_surrounding 的 before/after 字节区间换算为字符计数。"""
    b = text.encode("utf-8")
    cur_b = char_to_byte_offset(text, cursor_char)
    start_b = _advance_to_boundary(b, max(0, cur_b - before_bytes))
    end_b = _retreat_to_boundary(b, min(len(b), cur_b + after_bytes))
    before_chars = len(b[start_b:cur_b].decode("utf-8"))
    after_chars = len(b[cur_b:end_b].decode("utf-8"))
    return before_chars, after_chars
