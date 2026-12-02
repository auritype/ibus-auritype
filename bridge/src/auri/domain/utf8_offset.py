"""UTF-8 byte offset conversion for Adapter → C-ABI (ABI-CONV-01 / Amendment 0003 D1).

C-ABI is monomorphic Utf8Offset. Platform-native spaces (Python/Unicode scalar,
UTF-16 code units, UCS4) MUST convert here before crossing the boundary.
Cutting a multi-byte UTF-8 sequence is rejected — never silently truncated.
"""

from __future__ import annotations


class OffsetError(ValueError):
    """Invalid coordinate conversion (mid-codepoint, out of range, wrong space)."""


def is_utf8_continuation(byte: int) -> bool:
    return (byte & 0xC0) == 0x80


def ensure_utf8_codepoint_boundary(data: bytes, offset: int) -> None:
    """Reject offsets that land inside a multi-byte UTF-8 sequence."""
    if offset < 0 or offset > len(data):
        raise OffsetError(f"utf8 offset {offset} out of range [0, {len(data)}]")
    if offset < len(data) and is_utf8_continuation(data[offset]):
        raise OffsetError(f"utf8 offset {offset} cuts mid-codepoint")


def unicode_index_to_utf8_byte(text: str, unicode_index: int) -> int:
    """Python/IBus Unicode scalar index → UTF-8 byte offset.

    Python ``str`` indices are Unicode scalar values (UCS4-like), matching IBus
    surrounding-text character counts. Surrogate pairs are not used in ``str``.
    """
    if unicode_index < 0 or unicode_index > len(text):
        raise OffsetError(
            f"unicode index {unicode_index} out of range [0, {len(text)}]"
        )
    return len(text[:unicode_index].encode("utf-8"))


def utf8_byte_to_unicode_index(text: str, byte_off: int) -> int:
    """UTF-8 byte offset → Unicode scalar index. Mid-codepoint → OffsetError."""
    data = text.encode("utf-8")
    ensure_utf8_codepoint_boundary(data, byte_off)
    return len(data[:byte_off].decode("utf-8"))


def utf16_index_to_utf8_byte(text: str, utf16_index: int) -> int:
    """UTF-16 code-unit index (TSF / IMK / Android) → UTF-8 byte offset."""
    if utf16_index < 0:
        raise OffsetError("utf16 index must be >= 0")
    units = 0
    for i, ch in enumerate(text):
        if units == utf16_index:
            return len(text[:i].encode("utf-8"))
        # BMP = 1 UTF-16 unit; supplementary = 2 (surrogate pair)
        units += 2 if ord(ch) > 0xFFFF else 1
        if units > utf16_index:
            raise OffsetError(f"utf16 index {utf16_index} cuts mid-surrogate-pair")
    if units == utf16_index:
        return len(text.encode("utf-8"))
    raise OffsetError(f"utf16 index {utf16_index} out of range [0, {units}]")


def utf8_byte_to_utf16_index(text: str, byte_off: int) -> int:
    """UTF-8 byte offset → UTF-16 code-unit index."""
    uni = utf8_byte_to_unicode_index(text, byte_off)
    units = 0
    for ch in text[:uni]:
        units += 2 if ord(ch) > 0xFFFF else 1
    return units
