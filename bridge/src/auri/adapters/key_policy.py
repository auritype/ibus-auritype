"""key_policy.py — IBus physical-key behavioral rules."""

from __future__ import annotations

from auri.abi.types import AURI_MOD_ALT, AURI_MOD_CONTROL, AURI_MOD_META, AURI_MOD_SHIFT
from auri.adapters.config_monitor import cached_prefs

# PageUp/PageDown / keypad / default `-` `=` — IBus panel may also emit
# do_page_up/down for the same physical key. Runtime already flipped.
# Extra pairs (`,` `.`, `[` `]`) are only suppressed when the user enabled them.
_BUILTIN_PAGE_KEYVALS = {
    0xFF55,
    0xFF56,  # Prior / Next
    0xFF9A,
    0xFF9B,  # KP_Prior / KP_Next
    0xFFAD,
    0xFFBD,  # KP_Subtract / KP_Equal
    0x002D,
    0x003D,  # minus / equal
}
_OPTIONAL_PAGE_KEYVALS = {
    0x002C: ",",  # comma
    0x002E: ".",  # period
    0x005B: "[",  # bracketleft
    0x005D: "]",  # bracketright
}


# 与 runtime `page_turn_delta` 一致：方向键和 PageUp/PageDown 始终翻页。
_ALWAYS_PREV = {0xFF55, 0xFF9A, 0xFF52}  # Prior, KP_Prior, Up
_ALWAYS_NEXT = {0xFF56, 0xFF9B, 0xFF54}  # Next, KP_Next, Down
# 与 runtime `intercept_candidate_focus` 一致：无修饰左右键移动候选焦点。
_FOCUS_PREV = {0xFF51, 0xFF96}  # Left, KP_Left
_FOCUS_NEXT = {0xFF53, 0xFF98}  # Right, KP_Right
_CONFIGURED_KEYVALS = {
    0x002D,
    0x003D,
    0xFFAD,
    0xFFBD,  # minus / equal，含小键盘
    0x002C,
    0x002E,  # comma / period
    0x005B,
    0x005D,  # brackets
}


def page_turn_direction(keyval: int, prev_keys, next_keys) -> int | None:
    """``-1`` 上一页，``+1`` 下一页。不是翻页键时为 ``None``。

    键表与内核 ``ingress::page_turn_delta`` 对齐。先认内建上一页，再认配置的上一页。
    """
    kv = int(keyval)
    if kv in _ALWAYS_PREV or _matches_page_keys(kv, prev_keys):
        return -1
    if kv in _ALWAYS_NEXT or _matches_page_keys(kv, next_keys):
        return 1
    return None


def focus_direction_for_key(keyval: int) -> int | None:
    """``-1`` 上一个候选，``+1`` 下一个候选。不是左右方向键时为 ``None``。"""
    kv = int(keyval)
    if kv in _FOCUS_PREV:
        return -1
    if kv in _FOCUS_NEXT:
        return 1
    return None


def page_direction_for_key(keyval: int) -> int | None:
    """读用户翻页键配置后给出方向。内建 PageUp/Up 不读配置。"""
    kv = int(keyval)
    if kv in _ALWAYS_PREV:
        return -1
    if kv in _ALWAYS_NEXT:
        return 1
    if kv not in _CONFIGURED_KEYVALS:
        return None
    try:
        prefs = cached_prefs()
    except Exception:
        return None
    return page_turn_direction(kv, prefs.page_prev_keys, prefs.page_next_keys)


_HOTKEY_KEYVALS = {
    "space": (0x0020,),
    "period": (0x002E, 0xFFAE),
    "comma": (0x002C, 0xFFAC),
    "semicolon": (0x003B,),
    "minus": (0x002D, 0xFFAD),
    "equal": (0x003D, 0xFFBD),
    "slash": (0x002F, 0xFFAF),
}
_HOTKEY_MODS = {
    "ctrl": AURI_MOD_CONTROL,
    "alt": AURI_MOD_ALT,
    "shift": AURI_MOD_SHIFT,
    "super": AURI_MOD_META,
}
_HOTKEY_MOD_MASK = AURI_MOD_CONTROL | AURI_MOD_ALT | AURI_MOD_SHIFT | AURI_MOD_META


def hotkey_matches(spec: str, keyval: int, modifiers: int) -> bool:
    """规范形 ``ctrl+semicolon`` 与按键是否一致（与内核 ``hotkey_matches`` 同规则）。

    修饰位必须完全相同；Caps / Num Lock 不算修饰。空串或非法串永不匹配。
    """
    parts = [p for p in str(spec or "").strip().lower().split("+") if p]
    if not parts:
        return False
    want = 0
    for part in parts[:-1]:
        bit = _HOTKEY_MODS.get(part)
        if bit is None:
            return False
        want |= bit
    if int(modifiers) & _HOTKEY_MOD_MASK != want:
        return False
    key = parts[-1]
    kv = int(keyval)
    if key in _HOTKEY_KEYVALS:
        return kv in _HOTKEY_KEYVALS[key]
    if len(key) == 1 and key.isascii() and key.isalnum():
        return 0x20 <= kv < 0x7F and chr(kv).lower() == key
    return False


def symbol_pad_hotkey_matches(keyval: int, modifiers: int) -> bool:
    """用户配置的符号面板快捷键。读配置失败时不拦截任何键。"""
    mods = int(modifiers)
    plain_space = int(keyval) == 0x0020 and mods & _HOTKEY_MOD_MASK == AURI_MOD_SHIFT
    if not (mods & (AURI_MOD_CONTROL | AURI_MOD_ALT | AURI_MOD_META) or plain_space):
        return False
    try:
        spec = cached_prefs().hotkey_symbol_pad
    except Exception:
        return False
    return hotkey_matches(spec, keyval, modifiers)


def _matches_page_keys(keyval: int, keys) -> bool:
    return any(_matches_page_key(keyval, raw) for raw in keys)


def _matches_page_key(keyval: int, raw: str) -> bool:
    key = str(raw).strip()
    if not key:
        return False
    if len(key) == 1:
        ch = key
        if keyval == ord(ch):
            return True
        if ch == "-" and keyval in (0x002D, 0xFFAD):
            return True
        if ch == "=" and keyval in (0x003D, 0xFFBD):
            return True
        return False
    name = key.lower()
    if name in ("page_up", "pageup", "prior"):
        return keyval in _ALWAYS_PREV
    if name in ("page_down", "pagedown", "next"):
        return keyval in _ALWAYS_NEXT
    if name in ("minus", "hyphen"):
        return keyval in (0x002D, 0xFFAD)
    if name in ("equal", "equals"):
        return keyval in (0x003D, 0xFFBD)
    if name == "comma":
        return keyval == 0x002C
    if name == "period":
        return keyval == 0x002E
    if name in ("bracketleft", "bracket_left"):
        return keyval == 0x005B
    if name in ("bracketright", "bracket_right"):
        return keyval == 0x005D
    return False


def is_candidate_page_keyval(keyval: int) -> bool:
    kv = int(keyval)
    if kv in _BUILTIN_PAGE_KEYVALS:
        return True
    token = _OPTIONAL_PAGE_KEYVALS.get(kv)
    if token is None:
        return False
    try:
        prefs = cached_prefs()
        return token in prefs.page_prev_keys or token in prefs.page_next_keys
    except Exception:
        return False
