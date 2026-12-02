"""platform_mapping.py — IBus representation ↔ Auri representation (pure helpers)."""

from __future__ import annotations

from gi.repository import IBus  # type: ignore[attr-defined]

from auri.abi import types as ffi_safe
from auri.abi.types import (
    AURI_DIR_AUTO,
    AURI_HINT_NONE,
    AURI_MOD_ALT,
    AURI_MOD_CAPS_LOCK,
    AURI_MOD_CONTROL,
    AURI_MOD_META,
    AURI_MOD_NONE,
    AURI_MOD_NUM_LOCK,
    AURI_MOD_SHIFT,
    AURI_PURPOSE_NORMAL,
)


# =============================================================================
# IBus 修饰键映射
# =============================================================================


def map_modifiers(state: int) -> int:
    """IBus.ModifierType → AURI_MOD_* 位掩码。"""
    mods = AURI_MOD_NONE
    if state & IBus.ModifierType.SHIFT_MASK:
        mods |= AURI_MOD_SHIFT
    if state & IBus.ModifierType.CONTROL_MASK:
        mods |= AURI_MOD_CONTROL
    if state & IBus.ModifierType.MOD1_MASK:  # Alt
        mods |= AURI_MOD_ALT
    if state & IBus.ModifierType.MOD4_MASK:  # Super/Win
        mods |= AURI_MOD_META
    if state & IBus.ModifierType.LOCK_MASK:  # Caps Lock
        mods |= AURI_MOD_CAPS_LOCK
    if state & IBus.ModifierType.MOD2_MASK:  # Num Lock
        mods |= AURI_MOD_NUM_LOCK
    return mods


# =============================================================================
# IBus 平台能力矩阵（对齐 capability-degradation-encoding.md §2 ibus 列）
# =============================================================================


def is_secret_purpose(purpose: int) -> bool:
    """PASSWORD / PIN 输入框不显示候选面板（ui-native-panel.md §6.1）。

    IBus 的 PRIVATE 是 InputHints 位，由调用方与 purpose 一起判为 secret。
    """
    purpose_enum = getattr(IBus, "InputPurpose", None)
    names = (("PASSWORD", 8), ("PIN", 9))
    return any(
        purpose == (int(getattr(purpose_enum, n, v)) if purpose_enum else v) for n, v in names
    )


def map_ibus_content_type(purpose: int, hints: int) -> tuple[int, int, int]:
    """IBus InputPurpose/InputHints → (auri_hint, auri_purpose, auri_dir)。

    IBus 没有游戏/全屏独占捕获的宿主事实。不得把 TERMINAL、INHIBIT_OSK
    或空组合映射成 AURI_HINT_EXCLUSIVE。
    """
    hint = AURI_HINT_NONE
    auri_purpose = AURI_PURPOSE_NORMAL

    purpose_enum = getattr(IBus, "InputPurpose", None)

    def _p(name: str, fallback: int) -> int:
        return int(getattr(purpose_enum, name, fallback)) if purpose_enum else fallback

    if purpose == _p("PASSWORD", 8) or purpose == _p("PIN", 9):
        hint |= ffi_safe.AURI_HINT_PASSWORD
        if purpose == _p("PIN", 9):
            hint |= ffi_safe.AURI_HINT_NUMBER
    elif purpose == _p("EMAIL", 6):
        hint |= ffi_safe.AURI_HINT_EMAIL
    elif purpose in (_p("DIGITS", 2), _p("NUMBER", 3)):
        hint |= ffi_safe.AURI_HINT_NUMBER
    elif purpose == _p("URL", 5):
        hint |= ffi_safe.AURI_HINT_URL
    elif purpose == _p("PHONE", 4):
        hint |= ffi_safe.AURI_HINT_PHONE
    elif purpose == _p("TERMINAL", 10):
        auri_purpose = ffi_safe.AURI_PURPOSE_TERMINAL

    hints_enum = getattr(IBus, "InputHints", None)
    private = int(getattr(hints_enum, "PRIVATE", 1 << 11)) if hints_enum else (1 << 11)
    if hints & private:
        hint |= ffi_safe.AURI_HINT_PASSWORD
    return hint, auri_purpose, AURI_DIR_AUTO


def ibus_default_capability_levels():
    """返回 ibus 平台的 12 域能力级别数组（32 槽）。

    Rust 侧 `IBUS_DEFAULT_LEVELS` 常量保持同步。
    """
    levels = [ffi_safe.AURI_CAP_UNKNOWN] * ffi_safe.AURI_CAP_MAX_DOMAINS
    levels[0] = ffi_safe.AURI_CAP_FULL  # COMMIT
    levels[1] = ffi_safe.AURI_CAP_PARTIAL  # SURROUNDING_TEXT (ibus 不支持主动请求)
    levels[2] = ffi_safe.AURI_CAP_FULL  # CARET
    levels[3] = ffi_safe.AURI_CAP_FULL  # SELECTION
    levels[4] = ffi_safe.AURI_CAP_UNSUPPORTED  # RECONVERSION
    levels[5] = ffi_safe.AURI_CAP_FULL  # ACK
    levels[6] = ffi_safe.AURI_CAP_FULL  # TRANSACTION
    levels[7] = ffi_safe.AURI_CAP_FULL  # CONTENT_TYPE
    levels[8] = ffi_safe.AURI_CAP_FULL  # REPEAT_INFO
    levels[9] = ffi_safe.AURI_CAP_FULL  # CHANGE_CAUSE
    levels[10] = ffi_safe.AURI_CAP_FULL  # AVAILABILITY
    levels[11] = ffi_safe.AURI_CAP_FULL  # CANDIDATE_POPUP
    levels[12] = ffi_safe.AURI_CAP_UNKNOWN  # PREEDIT (set from IBus.PREEDIT_TEXT)
    return levels
