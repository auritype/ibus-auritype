"""property_ui.py — IBus Property UI (pure View Adapter)."""

from __future__ import annotations

import logging
from typing import Final, Any

from gi.repository import GLib, IBus  # type: ignore[attr-defined]

from auri.adapters.property.action import PropertyAction
from auri.abi.types import AURI_MODE_NATIVE
from auri.abi.utils import (
    PanelStatusKind,
    PanelStatusPaint,
    frame_mode_is_full_width,
    frame_mode_width_enabled,
    panel_status_from_frame,
)
from auri.preference.user_config import SCHEME_SHUANGPIN

logger: Final = logging.getLogger(__name__)


def _make_text(text: str) -> Any:
    """快捷创建 IBus.Text 描述符。"""
    return IBus.Text.new_from_string(text) if text else IBus.Text.new_from_string("")


def _pinyin_scheme_from_prefs() -> str:
    """Read live prefs: full pinyin (incl. 简拼) vs shuangpin for the panel badge."""
    try:
        from auri.adapters.config_monitor import cached_prefs

        prefs = cached_prefs()
        if int(getattr(prefs, "input_scheme", 0)) == SCHEME_SHUANGPIN:
            return "shuangpin"
    except Exception:
        pass
    return "full"


class IBusPropertyUI:
    """IBus Property construction, push, sync, activate, setup launch."""

    PROP_KEY_STATUS: Final = "InputMode"
    PROP_KEY_WIDTH: Final = "FullWidth"
    PROP_KEY_SETUP: Final = "Setup"
    PROP_KEY_SYMBOL_PAD: Final = "SymbolPad"

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        schema_getter = getattr(engine, "get_input_schema", None)
        self._schema = schema_getter() if callable(schema_getter) else "pinyin"
        scheme = (
            "full"
            if self._schema == "wubi"
            else _pinyin_scheme_from_prefs()
        )
        placeholder = panel_status_from_frame(
            AURI_MODE_NATIVE,
            0,
            schema=self._schema,
            pinyin_scheme=scheme,
        )
        init_symbol = (
            placeholder.symbol
            if placeholder is not None
            else ("五" if self._schema == "wubi" else "简")
        )

        # 缓存状态，防止 UI 深度重绘
        self._prop_status: PanelStatusPaint | None = None
        self._prop_is_full_width: bool | None = None
        self._prop_width_enabled: bool | None = None

        # 1. 主状态指示器
        self._status_prop = IBus.Property(
            key=self.PROP_KEY_STATUS,
            prop_type=IBus.PropType.NORMAL,
            label=_make_text(init_symbol),
            icon="",
            tooltip=_make_text("点击切换中/繁体或输入模式"),
            sensitive=True,
            visible=True,
            state=IBus.PropState.CHECKED,
            symbol=_make_text(init_symbol),
            sub_props=IBus.PropList.new(),
        )

        # 2. 全/半角指示器
        self._width_prop = IBus.Property(
            key=self.PROP_KEY_WIDTH,
            prop_type=IBus.PropType.TOGGLE,
            label=_make_text("全"),
            icon="",
            tooltip=_make_text("切换全角/半角"),
            sensitive=True,
            visible=True,
            state=IBus.PropState.CHECKED,
            sub_props=IBus.PropList.new(),
        )

        # 3. 符号与表情面板（没有拼音在组合时才会打开）
        self._symbol_prop = IBus.Property(
            key=self.PROP_KEY_SYMBOL_PAD,
            prop_type=IBus.PropType.NORMAL,
            label=_make_text("符号与表情"),
            icon="",
            tooltip=_make_text("打开符号与表情面板"),
            sensitive=True,
            visible=True,
            state=IBus.PropState.UNCHECKED,
            sub_props=IBus.PropList.new(),
        )

        # 4. 设置入口指示器
        self._setup_prop = IBus.Property(
            key=self.PROP_KEY_SETUP,
            prop_type=IBus.PropType.NORMAL,
            label=_make_text("首选设置"),
            icon="",
            tooltip=_make_text("首选设置"),
            sensitive=True,
            visible=True,
            state=IBus.PropState.CHECKED,
            sub_props=IBus.PropList.new(),
        )

    def schedule_push_properties(self) -> None:
        """主线程 Idle 任务提交。"""
        GLib.idle_add(self.push_properties)

    def push_properties(self) -> bool:
        """注册 IBus Property 树结构：平铺展开，方便直接点击。"""
        props = IBus.PropList.new()
        props.append(self._status_prop)  # 状态（中/英/简/繁）
        props.append(self._width_prop)  # 全/半角
        props.append(self._symbol_prop)  # 符号与表情
        props.append(self._setup_prop)  # 设置

        self._engine.register_properties(props)
        logger.info("Registered IBus properties as flat list.")
        return GLib.SOURCE_REMOVE

    def render(self, mode: int, lock_obs: int = 0, *, ime_engaged: bool = True) -> None:
        """根据 Runtime 状态帧增量更新面板 UI。

        ``ime_engaged`` 为 Wrapper 层 IME engagement 状态：Focus-Out / password / Secret
        等场景传入 ``False`` 以显示 GRAB ⌨ 图标。该值直接透传给
        ``panel_status_from_frame``，不在 PropertyUI 内部做本地缓存。
        """
        self.last_mode = mode
        paint = panel_status_from_frame(
            mode,
            lock_obs,
            ime_engaged=ime_engaged,
            schema=self._schema,
            pinyin_scheme=(
                "full"
                if self._schema == "wubi"
                else _pinyin_scheme_from_prefs()
            ),
        )
        if paint is None:
            logger.debug("[shift-debug] render: paint=None (PASSTHROUGH) — skipping")
        elif self._prop_status is None:
            logger.debug("[shift-debug] render: first paint → %s", paint.kind)
            self._prop_status = paint

            self._status_prop.set_symbol(_make_text(paint.symbol))
            self._status_prop.set_label(_make_text(paint.symbol))
            self._status_prop.set_tooltip(_make_text(paint.tooltip))

            is_checked = paint.kind in (PanelStatusKind.DIRECT, PanelStatusKind.CAPS)
            self._status_prop.set_state(
                IBus.PropState.CHECKED if is_checked else IBus.PropState.UNCHECKED
            )

            # 所有非 GRAB 状态下主状态图标必须始终保持 sensitive=True，否则 GNOME 会冻结指示器刷新
            self._status_prop.set_sensitive(True)

            self._engine.update_property(self._status_prop)
        elif (
            paint.kind != self._prop_status.kind
            or paint.symbol != self._prop_status.symbol
            or paint.tooltip != self._prop_status.tooltip
        ):
            logger.debug(
                "[shift-debug] render: %s→%s (symbol=%s→%s) — update_property",
                self._prop_status.kind, paint.kind,
                self._prop_status.symbol, paint.symbol,
            )
            self._prop_status = paint

            self._status_prop.set_symbol(_make_text(paint.symbol))
            self._status_prop.set_label(_make_text(paint.symbol))
            self._status_prop.set_tooltip(_make_text(paint.tooltip))

            is_checked = paint.kind in (PanelStatusKind.DIRECT, PanelStatusKind.CAPS)
            self._status_prop.set_state(
                IBus.PropState.CHECKED if is_checked else IBus.PropState.UNCHECKED
            )

            # 所有非 GRAB 状态下主状态图标必须始终保持 sensitive=True，否则 GNOME 会冻结指示器刷新
            self._status_prop.set_sensitive(True)

            self._engine.update_property(self._status_prop)
        else:
            logger.debug("[shift-debug] render: paint unchanged (%s) — skipping", paint.kind)

        self._sync_width_prop(mode)

    def _sync_width_prop(self, mode: int) -> None:
        """更新全/半角状态 UI。"""
        is_full = frame_mode_is_full_width(mode)
        enabled = frame_mode_width_enabled(mode)

        if is_full is None and enabled is None:
            return

        target_is_full = (
            is_full if is_full is not None else self._prop_is_full_width
        )
        target_enabled = (
            enabled if enabled is not None else self._prop_width_enabled
        )

        if (
            target_is_full == self._prop_is_full_width
            and target_enabled == self._prop_width_enabled
        ):
            return

        self._prop_is_full_width = target_is_full
        self._prop_width_enabled = target_enabled

        symbol_str = "全" if target_is_full else "半"
        text = _make_text(symbol_str)

        self._width_prop.set_symbol(text)
        self._width_prop.set_label(text)
        self._width_prop.set_state(
            IBus.PropState.CHECKED if target_is_full else IBus.PropState.UNCHECKED
        )

        tooltip = (
            "切换中/英文标点与全半角形状"
            if target_enabled
            else "当前状态下不可切换全/半角"
        )

        self._width_prop.set_tooltip(_make_text(tooltip))
        self._width_prop.set_sensitive(target_enabled)

        self._engine.update_property(self._width_prop)

    def activate(
        self, prop_name: str | bytes, prop_state: int
    ) -> PropertyAction | None:
        """处理来自 IBus Panel 的点击激活回调。"""
        if isinstance(prop_name, (bytes, bytearray)):
            prop_name = prop_name.decode("utf-8", "replace")

        if prop_name == self.PROP_KEY_STATUS:
            kind = self._prop_status.kind if self._prop_status else None
            # 点击主状态图标时，若为英文/大写状态则切回中文，中文状态则响应模式或简繁切换
            if kind in (PanelStatusKind.SIMP, PanelStatusKind.TRAD):
                return PropertyAction.TOGGLE_OUTPUT_SCRIPT
            if kind in (PanelStatusKind.DIRECT, PanelStatusKind.CAPS):
                return PropertyAction.TOGGLE_INPUT_MODE
            self._engine.update_property(self._status_prop)
            return None

        if prop_name == self.PROP_KEY_WIDTH:
            if not self._prop_width_enabled:
                self._engine.update_property(self._width_prop)
                return None
            return PropertyAction.TOGGLE_PUNCT_WIDTH

        if prop_name == self.PROP_KEY_SETUP:
            return PropertyAction.OPEN_PREFERENCES

        if prop_name == self.PROP_KEY_SYMBOL_PAD:
            return PropertyAction.OPEN_SYMBOL_PAD

        return None
