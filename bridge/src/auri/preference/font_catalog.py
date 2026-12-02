"""候选字体家族选项：默认内置字体，外加系统里能写中文的家族。"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
from collections.abc import Iterable

logger = logging.getLogger(__name__)

# 与面板 bundled_font::FAMILY 一致。只注册在面板进程里，系统字体列表看不到。
BUNDLED_FAMILY = "Alibaba PuHuiTi 3.0"
DEFAULT_FAMILY_ID = "auritype-default"
DEFAULT_FAMILY_LABEL = "默认（阿里巴巴普惠体 3.0）"

_FC_RESULT_MATCH = 0
_FC_LIB: ctypes.CDLL | None = None
_CACHED_FAMILIES: tuple[str, ...] | None = None


def family_from_widget(active_id: str | None, text: str) -> str:
    """把下拉框当前项还原成配置里的 ``family``。空字符串表示用内置字体。"""
    if active_id == DEFAULT_FAMILY_ID:
        return ""
    if active_id:
        return active_id.strip()
    typed = text.strip()
    if not typed or typed == DEFAULT_FAMILY_LABEL:
        return ""
    return typed


def normalize_family_names(names: Iterable[str]) -> list[str]:
    """去空白、去重，并去掉与默认项重复的内置家族名。"""
    seen: set[str] = set()
    out: list[str] = []
    for raw in names:
        name = raw.strip()
        if not name or name.casefold() == BUNDLED_FAMILY.casefold():
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
    out.sort(key=str.casefold)
    return out


def list_cjk_families(*, refresh: bool = False) -> list[str]:
    """Fontconfig ``lang=zh`` 的家族名（带进程级缓存）。库不可用时返回空列表，下拉框仍可手填。"""
    global _CACHED_FAMILIES
    if _CACHED_FAMILIES is not None and not refresh:
        return list(_CACHED_FAMILIES)
    try:
        raw = _query_fontconfig()
    except (OSError, AttributeError):
        logger.warning("fontconfig query failed", exc_info=True)
        return []
    normalized = normalize_family_names(raw)
    _CACHED_FAMILIES = tuple(normalized)
    return normalized


class _FcFontSet(ctypes.Structure):
    _fields_ = (
        ("nfont", ctypes.c_int),
        ("sfont", ctypes.c_int),
        ("fonts", ctypes.POINTER(ctypes.c_void_p)),
    )


def _fontconfig() -> ctypes.CDLL | None:
    global _FC_LIB
    if _FC_LIB is not None:
        return _FC_LIB
    candidates = [ctypes.util.find_library("fontconfig"), "libfontconfig.so.1"]
    for name in candidates:
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            continue
        lib.FcInit.restype = ctypes.c_int
        lib.FcPatternCreate.restype = ctypes.c_void_p
        lib.FcPatternDestroy.argtypes = [ctypes.c_void_p]
        lib.FcPatternAddString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
        ]
        lib.FcPatternAddString.restype = ctypes.c_int
        lib.FcObjectSetCreate.restype = ctypes.c_void_p
        lib.FcObjectSetAdd.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.FcObjectSetAdd.restype = ctypes.c_int
        lib.FcObjectSetDestroy.argtypes = [ctypes.c_void_p]
        lib.FcFontList.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        lib.FcFontList.restype = ctypes.POINTER(_FcFontSet)
        lib.FcPatternGetString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_char_p),
        ]
        lib.FcPatternGetString.restype = ctypes.c_int
        lib.FcFontSetDestroy.argtypes = [ctypes.POINTER(_FcFontSet)]
        _FC_LIB = lib
        return _FC_LIB
    logger.warning("libfontconfig not found; font family list is empty")
    return None


def _query_fontconfig() -> list[str]:
    lib = _fontconfig()
    if lib is None:
        return []
    if not lib.FcInit():
        logger.warning("FcInit failed; font family list is empty")
        return []

    pattern = lib.FcPatternCreate()
    object_set = lib.FcObjectSetCreate()
    font_set = None
    try:
        if not pattern or not object_set:
            return []
        lib.FcPatternAddString(pattern, b"lang", b"zh")
        lib.FcObjectSetAdd(object_set, b"family")
        font_set = lib.FcFontList(None, pattern, object_set)
        if not font_set:
            return []
        names: list[str] = []
        count = int(font_set.contents.nfont)
        for index in range(count):
            font = font_set.contents.fonts[index]
            slot = 0
            while True:
                value = ctypes.c_char_p()
                result = lib.FcPatternGetString(
                    font, b"family", slot, ctypes.byref(value)
                )
                if result != _FC_RESULT_MATCH or not value.value:
                    break
                names.append(value.value.decode("utf-8", "replace"))
                slot += 1
        return names
    finally:
        if font_set:
            lib.FcFontSetDestroy(font_set)
        if pattern:
            lib.FcPatternDestroy(pattern)
        if object_set:
            lib.FcObjectSetDestroy(object_set)
