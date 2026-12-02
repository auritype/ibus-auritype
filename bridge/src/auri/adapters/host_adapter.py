"""host_adapter.py — Runtime Host callbacks → IBus (composition)."""

from __future__ import annotations

import ctypes


from auri.infra.logger import get_logger

from auri.abi.types import (
    AURI_CAP_FULL,
    AURI_CAP_PARTIAL,
    AURI_CAP_PREEDIT,
    AURI_CAP_SURROUNDING_TEXT,
    AURI_CAP_UNSUPPORTED,
    AURI_DIR_AUTO,
    AURI_ERR_INTERNAL,
    AURI_ERR_UNSUPPORTED,
    AURI_HINT_NONE,
    AURI_PURPOSE_NORMAL,
    AURI_SUCCESS,
    auri_caps_t,
)
from auri.adapters.platform_mapping import ibus_default_capability_levels

logger = get_logger(__name__)


def create_host_callbacks():
    """Build H/Q callback table; returns (callbacks, keepalive)."""
    from auri.abi.callbacks import create_host_callbacks as _create

    return _create()


class IBusHostAdapter:
    """Host protocol implementation for callbacks.py (H/Q).

    Owns capability matrix and content-type host facts. Uses the engine for
    IBus primitives and the frame renderer for popup-open mirror state.
    Never calls auri_*.
    """

    def __init__(self, engine, frame_renderer):
        self._engine = engine
        self._renderer = frame_renderer

        # 能力域：ibus 平台真实能力矩阵
        # 对齐 docs/platform-semantic/abi/capability-degradation-encoding.md §2 ibus 列
        # 以及 capabilities crate IBUS_DEFAULT_LEVELS 常量
        self._caps_levels = ibus_default_capability_levels()
        self._caps = auri_caps_t()
        self._caps.size = ctypes.sizeof(auri_caps_t)
        for i, lv in enumerate(self._caps_levels):
            self._caps.levels[i] = lv

        # Host facts for Q / content_type E。不是 DocumentContext / InputState。
        self._hint = AURI_HINT_NONE
        self._purpose = AURI_PURPOSE_NORMAL
        self._dir = AURI_DIR_AUTO

    @property
    def capabilities(self):
        return self._caps

    @property
    def caps_levels(self):
        return self._caps_levels

    # ── 宿主事实更新（由 input_adapter 调用，不直接暴露内部字段） ──

    def update_content_type(self, hint: int, purpose: int, direction: int) -> None:
        """更新 IBus InputPurpose/InputHints → host facts mirror。"""
        self._hint = hint
        self._purpose = purpose
        self._dir = direction

    def update_preedit_capability(self, visible: bool) -> None:
        """IBus.Capabilite.PREEDIT_TEXT → AURI_CAP_PREEDIT。未知/不支持即 fail closed。"""
        level = AURI_CAP_FULL if visible else AURI_CAP_UNSUPPORTED
        self._caps_levels[AURI_CAP_PREEDIT] = level
        self._caps.levels[AURI_CAP_PREEDIT] = level

    def update_surrounding_capability(self, surrounding: bool) -> None:
        """根据 IBus Capabilite.SURROUNDING_TEXT 更新能力矩阵。"""
        level = AURI_CAP_PARTIAL if surrounding else AURI_CAP_UNSUPPORTED
        self._caps_levels[AURI_CAP_SURROUNDING_TEXT] = level
        self._caps.levels[AURI_CAP_SURROUNDING_TEXT] = level

    # ── 宿主协议（供 callbacks.py 的 H/Q 回调调用）──────────────────────────
    # 类名 IBusHostAdapter 即命名空间；方法不再前缀 host_。

    def delete_surrounding(self, before_chars: int, after_chars: int) -> int:
        """H: delete_surrounding（字符计数，callbacks 已完成 byte→char）。"""
        try:
            self._engine.delete_surrounding_text(
                -before_chars, before_chars + after_chars
            )
            return AURI_SUCCESS
        except Exception:
            logger.exception("delete_surrounding_text failed")
            return AURI_ERR_INTERNAL

    def set_selection(self, start: int, end: int) -> int:
        # IBus.Engine 无宿主 selection 突变原语
        return AURI_ERR_UNSUPPORTED

    def set_composing_region(self, start: int, end: int) -> int:
        # IBus.Engine 无宿主 composing-region 突变原语
        return AURI_ERR_UNSUPPORTED

    def set_candidate_window(self, show: bool, x: int, y: int, w: int, h: int) -> int:
        """presentation-only fire-and-forget：无 serial、无 Outcome。

        关窗只走投影绘制（提交/清空帧）。H 的 show=False 表示本拍无新投影，
        不是关窗；否则 presented 回执会把刚画上的第二页立刻藏掉。
        矩形是 Runtime 回显的宿主 caret；面板锚点直接取自 IBus
        `set_cursor_location`（组合起点状态机），这里只维护打开镜像。
        """
        if show:
            self._renderer._popup_open = True
        return AURI_SUCCESS

    def get_surrounding_text(self):
        """Q: 返回 (text, cursor_char, anchor_char) 或 None。"""
        try:
            text = self._engine.get_surrounding_text()
            if not text:
                return None
            s = text.get_text()
            cursor = text.get_cursor_pos()
            anchor = getattr(text, "get_anchor_pos", lambda: cursor)()
            return (s, cursor, anchor)
        except Exception:
            logger.exception("get_surrounding_text failed")
            return None

    def get_text_range(self):
        return None  # IBus.Engine 不暴露

    def get_caret_bounds(self):
        return None  # IBus.Engine 不暴露

    def get_selection(self):
        return None  # IBus.Engine 不暴露

    def get_content_type(self):
        return (self._hint, self._purpose, self._dir)

    def get_capability(self):
        return self._caps_levels

    def is_candidate_popup_open(self) -> bool:
        return bool(self._renderer._popup_open)
