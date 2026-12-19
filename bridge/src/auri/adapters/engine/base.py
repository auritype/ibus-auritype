# auri_engine.py
from __future__ import annotations

import logging
from typing import Callable, TypeVar, Any, overload


from gi.repository import IBus


from auri.domain.protocols import EngineInputPort

logger = logging.getLogger(__name__)

T = TypeVar("T")


class AuriBaseEngine(IBus.Engine):
    """IBus Engine Facade 基类：薄委托 + 异常安全屏障。

    Composition Root 在 EngineController；本类只承担 GObject/IBus 协议边界。
    """

    __gtype_name__ = "AuriBaseEngine"

    def __init__(self, **kwargs: Any) -> None:
        # 让 ibus-daemon 改发 FocusInId/FocusOutId：client 名决定 caret 坐标空间。
        kwargs.setdefault("has_focus_id", True)
        super().__init__(**kwargs)
        self._bridge: EngineInputPort | None = None

    def get_input_schema(self) -> str:
        """子类扩展点，例如 'pinyin', 'wubi'。"""
        raise NotImplementedError

    def connect_bridge(self, bridge: EngineInputPort) -> None:
        """插上通信缆线（注入桥）。"""
        self._bridge = bridge

    @overload
    def _call_bridge(self, action: Callable[[EngineInputPort], T]) -> T | None: ...

    @overload
    def _call_bridge(self, action: Callable[[EngineInputPort], T], default: T) -> T: ...

    def _call_bridge(
        self, action: Callable[[EngineInputPort], T], default: T | None = None
    ) -> T | None:
        """异常屏障：桥未连接或内部崩溃时安全降级。"""
        if self._bridge is None:
            return default
        try:
            return action(self._bridge)
        except Exception:
            logger.exception("Error executing bridge action")
            return default

    # ── IBus 虚函数：薄转发 ────────────────────────────────

    def do_process_key_event(self, keyval: int, keycode: int, state: int) -> bool:
        # 异常或已销毁：放行按键（False）
        return self._call_bridge(
            lambda b: b.process_key_event(keyval, keycode, state), default=False
        )

    def do_focus_in(self) -> None:
        self._call_bridge(lambda b: b.focus_in())

    def do_focus_out(self) -> None:
        self._call_bridge(lambda b: b.focus_out())

    def do_focus_in_id(self, object_path: str, client: str) -> None:
        # object_path 用于窃听 InputContext.SetCursorLocationRelative（ADR-0002 P1）。
        self._call_bridge(lambda b: b.focus_in(client or "", object_path or ""))

    def do_focus_out_id(self, object_path: str) -> None:
        self._call_bridge(lambda b: b.focus_out())

    def do_reset(self) -> None:
        self._call_bridge(lambda b: b.reset())

    def do_enable(self) -> None:
        self._call_bridge(lambda b: b.enable())

    def do_disable(self) -> None:
        self._call_bridge(lambda b: b.disable())

    def emergency_flush(self) -> None:
        """服务/引擎退出前冲刷：deferred commit 上屏 + 清宿主 preedit。"""
        self._call_bridge(lambda b: b.disable())

    def do_destroy(self) -> None:
        try:
            if self._bridge is not None:
                # disable 在 destroy 前再跑一次：SIGTERM 时常跳过 do_disable。
                try:
                    self._bridge.disable()
                except Exception:
                    logger.exception("emergency disable before destroy failed")
                self._bridge.destroy()
        except Exception:
            logger.exception("Error during controller destroy")
        finally:
            self._bridge = None
            # IBus.Object.do_destroy 在 PyGObject 中被映射回 destroy()
            # 实例方法，不能以 do_destroy(self) 形式调用。GObject 的
            # destroy() 已在 C 层完成清理，无需显式调用父类 do_destroy。

    def do_set_cursor_location(self, x: int, y: int, w: int, h: int) -> None:
        parent = getattr(IBus.Engine, "do_set_cursor_location", None)
        if parent:
            parent(self, x, y, w, h)
        self._call_bridge(lambda b: b.set_cursor_location(x, y, w, h))

    # IBus Engine 无相对光标 vfunc；相对矩形见 adapters.relative_caret。

    def do_set_surrounding_text(
        self, text: object, cursor_pos: int, anchor_pos: int
    ) -> None:
        parent = getattr(IBus.Engine, "do_set_surrounding_text", None)
        if parent:
            parent(self, text, cursor_pos, anchor_pos)
        self._call_bridge(
            lambda b: b.set_surrounding_text(text, cursor_pos, anchor_pos)
        )

    def do_set_content_type(self, purpose: int, hints: int) -> None:
        parent = getattr(IBus.Engine, "do_set_content_type", None)
        if parent:
            parent(self, purpose, hints)
        self._call_bridge(lambda b: b.set_content_type(purpose, hints))

    def do_set_capabilities(self, caps: int) -> None:
        parent = getattr(IBus.Engine, "do_set_capabilities", None)
        if parent:
            parent(self, caps)
        self._call_bridge(lambda b: b.set_capabilities(caps))

    def do_candidate_clicked(self, index: int, button: int, state: int) -> None:
        self._call_bridge(lambda b: b.candidate_clicked(index))

    def do_page_up(self) -> None:
        self._call_bridge(lambda b: b.page(-1))

    def do_page_down(self) -> None:
        self._call_bridge(lambda b: b.page(1))

    def do_property_activate(self, prop_name: str, prop_state: int) -> None:
        self._call_bridge(lambda b: b.property_activate(prop_name, prop_state))
