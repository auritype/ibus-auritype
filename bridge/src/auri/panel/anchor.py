"""锚点来源：caret 矩形有效性与坐标空间（docs/architecture/ui-native-panel.md §5、§6.1）。

坐标系标注遵循 RFC snap-host-candidate-anchor §7.2 三类规则：
已验证路径 / 文档化兼容规则+测试 / 未知（不得静默标为 L/X）。
"""

from __future__ import annotations

import logging
import os
from typing import Final

from auri.panel import protocol as p

logger = logging.getLogger(__name__)

COORD_MIN = -32768
COORD_MAX = 32767

CARET_NONE = 0
CARET_ABSOLUTE = 1
CARET_RELATIVE = 2

# ── 已验证 / 兼容规则（须有测试；会话类型不得单独充当充分依据）──────────────

# IBus client：GNOME Shell 转发 zwp_text_input → 合成器逻辑坐标 L。
_LOGICAL_EXACT: Final = frozenset({"gnome-shell"})

# im-module / XIM / Qt IBus 插件：历史上报 X11 根坐标（含 XWayland）。
# 前缀匹配：gtk3-im:…、gtk4-im:…、xim、QIBusInputContext、qt…
_X11_PREFIXES: Final = ("gtk", "xim", "qt", "qibus")

ATSPI_ANCHOR_Y_NUDGE = 10


def valid_caret(x: int, y: int, w: int, h: int) -> bool:
    """``(0,0,0,0)`` 是宿主未上报 caret 的占位值；负尺寸与越出 X11 坐标范围的矩形无效。"""
    if w < 0 or h < 0 or w > COORD_MAX or h > COORD_MAX:
        return False
    if not (COORD_MIN <= x <= COORD_MAX and COORD_MIN <= y <= COORD_MAX):
        return False
    return not (x == 0 and y == 0 and w == 0 and h == 0)


def as_preedit_anchor(x: int, y: int, w: int, h: int) -> tuple[int, int, int, int]:
    """供面板「排在 preedit 行下方」的锚点：保留字高以清出行，并抵消约 10px 下偏。"""
    if h > 8:
        y -= ATSPI_ANCHOR_Y_NUDGE
    return x, y, max(w, 0), max(h, 0)


def coord_space_for_client(client: str, session_type: str | None = None) -> int | None:
    """按 ``focus_in_id`` 判定绝对 caret 的协议 ``coord_space``。

    返回 ``COORD_LOGICAL`` / ``COORD_X11_ROOT``，或 ``None``（未知：不得发为有效根锚点）。

    ``session_type`` 仅用于诊断日志，**不得**单独决定坐标系（RFC §7.2）。
    """
    del session_type  # 保留参数以兼容旧调用；不再用于推断。
    name = (client or "").strip().lower()
    if name in _LOGICAL_EXACT or name.startswith("gnome-shell"):
        return p.COORD_LOGICAL
    if any(name.startswith(prefix) for prefix in _X11_PREFIXES):
        return p.COORD_X11_ROOT
    session = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
    logger.info(
        "unknown input client %r; coord_space unresolved (session %r is diagnostic only)",
        client,
        session,
    )
    return None
