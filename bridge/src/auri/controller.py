# auri/engine_controller.py
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any

from auri.adapters.config_monitor import IBusConfigMonitor
from auri.adapters.mode_policy import ModePolicyMonitor
from auri.adapters.frame_renderer import IBusFrameRenderer
from auri.adapters.property.action import PropertyAction
from auri.abi.types import AURI_MODE_DIRECT, AURI_MODE_FULL_WIDTH, safe_auri_output
from auri.adapters.host_adapter import IBusHostAdapter, create_host_callbacks
from auri.adapters.input_adapter import IBusInputAdapter
from auri.adapters.lifecycle import IBusLifecycle
from auri.adapters.property.ui import IBusPropertyUI
from auri.domain.session import Session
from auri.domain.protocols import EngineInputPort, RuntimeHostPort
from auri.panel.protocol import ACTION_OPEN_EMOJI, ACTION_OPEN_PREFERENCES

if TYPE_CHECKING:
    from gi.repository import IBus  # type: ignore[attr-defined]

logger = logging.getLogger(__name__)

TRAY_OPEN_DELAY_MS = 150


class EngineController(EngineInputPort, RuntimeHostPort):
    """引擎控制器：充当 IBus 与核心领域（Session）之间的全功能双向通信桥。

    作为 Composition Root，持有并协调：
      - Inbound: InputAdapter (接收按键、焦点等) — 实现 EngineInputPort
      - Outbound: HostAdapter, FrameRenderer, PropertyUI (输出文字、候选框等) — 实现 RuntimeHostPort
      - Core: Session, CoreState
      - Services: Lifecycle, ConfigMonitor
    """

    def __init__(
        self,
        engine: IBus.Engine,
        frontend_id: int,
    ) -> None:
        # 1. 采用弱引用持有宿主外设，彻底杜绝与 Engine 的循环强引用
        self._engine_ref = weakref.ref(engine)
        self._frontend_id = frontend_id

        # 2. Host 端口与 Renderer
        self._renderer: IBusFrameRenderer | None = IBusFrameRenderer(engine)
        self._host: IBusHostAdapter | None = IBusHostAdapter(engine, self._renderer)

        # 3. C-ABI Session 绑定
        self._callbacks, self._callback_keepalive = create_host_callbacks()
        self._session: Session | None = Session(
            callbacks=self._callbacks,
            ctx=id(self),
            caps=self._host.capabilities,
            frontend_instance_id=frontend_id,
            schema=engine.get_input_schema(),
        )
        self._session.set_wakeup(self._renderer.schedule_ready_drain)

        # 4. Property / 生命周期 / 配置监视
        self._properties: IBusPropertyUI | None = IBusPropertyUI(engine)

        # 5. 注入 Renderer → Session（FrameRenderer 仍需 session 做 accept_sync_frame 等）
        self._renderer._session = self._session

        # 5b. 注入 FrameRenderer → Controller frame hook（FrameReady 增强帧扇出到 PropertyUI）
        self._renderer.set_frame_hook(lambda copied: self._present_frame(copied))

        # 6. Inbound 输入适配
        self._input: IBusInputAdapter | None = IBusInputAdapter(
            session=self._session,
            renderer=self._renderer,
            host=self._host,
            property_ui=self._properties,
            engine=engine,
        )
        self._renderer.set_candidate_actions(
            self._input.candidate_clicked, self._input.panel_page
        )
        self._renderer.set_suggestion_action(self._input.suggestion_clicked)
        self._renderer.set_utility_action(self._execute_panel_action)
        self._lifecycle: IBusLifecycle | None = IBusLifecycle(
            engine=engine,
            session=self._session,
            renderer=self._renderer,
            config=None,
        )
        self._config: IBusConfigMonitor | None = IBusConfigMonitor(
            engine=engine,
            session=self._session,
            renderer=self._renderer,
        )
        self._lifecycle.set_config(self._config)
        self._mode_policy: ModePolicyMonitor | None = ModePolicyMonitor(
            self._session, self._renderer, self._properties
        )

        logger.info(
            "EngineController (Bridge) ready: schema=%s frontend_id=%d sid=%d",
            engine.get_input_schema(),
            frontend_id,
            self._session.sid,
        )

    # ── EngineInputPort 接口的具体实现（Inbound 协议转换与防御屏障） ──

    def process_key_event(self, keyval: int, keycode: int, state: int) -> bool:
        if self._input is None:
            return False  # 已析构：放行按键
        return self._input.process_key(keyval, keycode, state)

    def focus_in(self, client: str = "", object_path: str = "") -> None:
        if self._properties is not None:
            self._properties.schedule_push_properties()
        if self._input is not None:
            self._input.focus_in(client, object_path)
        # 相对光标只到 Panel；按 IC 路径窃听（ADR-0002 P1）。
        # IBus 会夹杂 client='' / 'fake' 的 focus，不得拆掉真实 IC 的窃听绑定。
        from auri.adapters.relative_caret import get_relative_caret_monitor

        path = (object_path or "").strip()
        name = (client or "").strip().lower()
        if path and name not in ("", "fake"):
            mon = get_relative_caret_monitor()
            mon.bind(
                path,
                self.set_cursor_location_relative,
                self.set_cursor_location,
                client=client,
            )

    def focus_out(self) -> None:
        # 不在 focus_out 清相对绑定：随后常紧跟 fake focus，会丢 VTE 的 relative。
        if self._input is not None:
            self._input.focus_out()

    def reset(self) -> None:
        if self._input is not None:
            self._input.reset()

    def enable(self) -> None:
        if self._properties is not None:
            self._properties.push_properties()
        if self._lifecycle is not None:
            self._lifecycle.enable()

    def disable(self) -> None:
        if self._lifecycle is not None:
            self._lifecycle.disable()

    def set_cursor_location(self, x: int, y: int, w: int, h: int) -> None:
        if self._input is not None:
            self._input.set_cursor_location(x, y, w, h)

    def set_cursor_location_relative(self, x: int, y: int, w: int, h: int) -> None:
        if self._input is not None:
            self._input.set_cursor_location_relative(x, y, w, h)

    def set_surrounding_text(self, text: Any, cursor_pos: int, anchor_pos: int) -> None:
        if self._input is not None:
            self._input.set_surrounding_text(text, cursor_pos, anchor_pos)

    def set_content_type(self, purpose: int, hints: int) -> None:
        if self._input is not None:
            self._input.set_content_type(purpose, hints)

    def set_capabilities(self, caps: int) -> None:
        if self._input is not None:
            self._input.set_capabilities(caps)

    def candidate_clicked(self, index: int) -> None:
        if self._input is not None:
            self._input.candidate_clicked(index)

    def page(self, direction: int) -> None:
        if self._input is not None:
            self._input.page(direction)

    def property_activate(self, prop_name: str, prop_state: int) -> None:
        if self._properties is None:
            return
        action = self._properties.activate(prop_name, prop_state)
        if action is not None:
            self._execute_property_action(action)

    def destroy(self) -> None:
        """拆毁桥接线路：主动将所有协作对象解引用，确保无任何内存滞留。"""
        logger.debug("Destroying EngineController frontend_id=%d", self._frontend_id)
        try:
            from auri.adapters.relative_caret import get_relative_caret_monitor

            get_relative_caret_monitor().bind(None, None)
            if self._input is not None:
                self._input.detach_focus_listener()
            if self._renderer is not None:
                self._renderer.presenter.hide()
                self._renderer.presenter.dispose()
            if self._lifecycle is not None:
                self._lifecycle.destroy()
        except Exception:
            logger.exception("Error during lifecycle destruction")
        finally:
            if self._mode_policy is not None:
                try:
                    self._mode_policy.cancel()
                except Exception:
                    logger.exception("Error during mode-policy shutdown")
            # 彻底打断所有依赖，触发垃圾回收
            self._callback_keepalive = None
            self._callbacks = None
            self._session = None
            self._input = None
            self._host = None
            self._renderer = None
            self._properties = None
            self._config = None
            self._mode_policy = None
            self._lifecycle = None
            self._engine_ref = lambda: None

    # ── Property Action 执行（Controller 作为 coordinator） ──

    def _execute_property_action(self, action: PropertyAction) -> None:
        if action == PropertyAction.TOGGLE_INPUT_MODE:
            self._toggle_input_mode()
        elif action == PropertyAction.TOGGLE_OUTPUT_SCRIPT:
            self._toggle_output_script()
        elif action == PropertyAction.TOGGLE_PUNCT_WIDTH:
            self._toggle_punct_width()
        elif action == PropertyAction.OPEN_PREFERENCES:
            self._open_preferences()
        elif action == PropertyAction.OPEN_SYMBOL_PAD:
            from gi.repository import GLib  # type: ignore[attr-defined]

            # 托盘菜单收起、焦点回到应用之后再开，免得随后的 FocusOut 立刻把面板关掉。
            GLib.timeout_add(TRAY_OPEN_DELAY_MS, self._open_symbol_pad_from_tray)

    def _open_symbol_pad_from_tray(self) -> bool:
        if self._renderer is not None:
            self._renderer.request_symbol_pad()
        return False

    def _present_frame(self, frame) -> None:
        """Controller 扇出 frame → PropertyUI（单向 fan-out）。"""
        if self._properties is not None:
            self._properties.render(
                frame.mode,
                getattr(frame, "lock_obs", 0),
            )

    def _toggle_input_mode(self):
        """面板点击 → ToggleInputMode + punct_width sync（Native↔全角, Direct↔半角）。"""
        if self._session is None or self._renderer is None:
            return
        with self._session.process_lock("mode_toggle"):
            self._session.clear_callback_refs()
            out = self._session.toggle_input_mode_raw()
            with safe_auri_output(out) as frame:
                self._renderer.apply_input_frame(frame.contents)
                self._present_frame(frame.contents)
                # Sync punct_width: Native → Full, Direct → Half
                mode = int(frame.contents.mode)
                is_direct = bool(mode & AURI_MODE_DIRECT)
                is_full = bool(mode & AURI_MODE_FULL_WIDTH)
                want_full = not is_direct  # Native → 全角
                if is_full != want_full:
                    self._sync_punct_width(frame.contents)

    def _sync_punct_width(self, _after_mode_switch):
        """Toggle punct_width inline（复用同一 process_lock 持有期）。

        契约：调用方必须已持有 process_lock，且 session / renderer 均已就绪。
        """
        if self._session is None or self._renderer is None:
            return

        out2 = self._session.toggle_punct_width_raw()
        with safe_auri_output(out2) as frame:
            self._renderer.apply_input_frame(frame.contents)
            self._present_frame(frame.contents)

    def _toggle_output_script(self):
        """面板点击 → CommandEvent::ToggleOutputScript（简/繁）。"""
        if self._session is None or self._renderer is None:
            return
        with self._session.process_lock("script_toggle"):
            self._session.clear_callback_refs()
            out = self._session.toggle_output_script_raw()
            with safe_auri_output(out) as frame:
                self._renderer.apply_input_frame(frame.contents)
                self._present_frame(frame.contents)

    def _toggle_punct_width(self):
        """面板点击 → CommandEvent::TogglePunctWidth（Direct ASCII 宽度）。"""
        if self._session is None or self._renderer is None:
            return
        with self._session.process_lock("width_toggle"):
            self._session.clear_callback_refs()
            out = self._session.toggle_punct_width_raw()
            with safe_auri_output(out) as frame:
                self._renderer.apply_input_frame(frame.contents)
                self._present_frame(frame.contents)

    def _open_preferences(self):
        argv = self._setup_command()
        if not argv:
            logger.warning("偏好设置启动器不存在")
            return
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
        except OSError:
            logger.exception("启动偏好设置失败")
            return
        threading.Thread(
            target=proc.wait,
            name=f"auri-reap-setup-{proc.pid}",
            daemon=True,
        ).start()

    def _execute_panel_action(self, action: int) -> None:
        if action == ACTION_OPEN_EMOJI:
            # 新面板已不在组合行放入口；旧面板仍可能在组合中发来，按同样条件拒绝。
            if self._renderer is not None:
                self._renderer.request_symbol_pad()
        elif action == ACTION_OPEN_PREFERENCES:
            self._open_preferences()

    def _setup_command(self) -> list[str] | None:
        """Prefer the engine-specific setup launcher; fall back to the GTK script."""
        here = Path(__file__).resolve().parent
        engine = self._engine_ref()
        schema = engine.get_input_schema() if engine is not None else "pinyin"
        if schema == "wubi":
            for candidate in (
                Path("/usr/bin/auritype-setup"),
                here / "bin" / "auritype-setup",
            ):
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return [str(candidate), "--page", "wubi"]
        else:
            for candidate in (
                Path("/usr/bin/auritype-pinyin-setup"),
                here / "bin" / "auritype-pinyin-setup",
            ):
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return [str(candidate)]
        script = EngineController._setup_script_path()
        if not script:
            return None
        python = shutil.which("python3") or sys.executable or "/usr/bin/python3"
        return [python, script, "--page", schema]

    @staticmethod
    def _setup_script_path() -> str | None:
        here = Path(__file__).resolve().parent
        for candidate in (
            Path("/usr/share/auritype/python/auri/pinyin_setup_main.py"),
            here / "pinyin_setup_main.py",
        ):
            if candidate.is_file():
                return str(candidate)
        return None

    ## ======
    # ── RuntimeHostPort 接口：H/Q 委托给 IBusHostAdapter ──

    def frame_ready(self, borrowed_frame: Any) -> None:
        """FrameReady 回调入口：copy-out + 入队，禁止 IBus / 编辑会话 API。"""
        if self._session is None:
            return
        copied = self._session.copy_ready_frame(borrowed_frame)
        self._session.enqueue_ready_frame(copied)

    def host_delete_surrounding(self, before_chars: int, after_chars: int) -> int:
        if self._host is None:
            return -1
        return self._host.delete_surrounding(before_chars, after_chars)

    def note_host_submitted(self, serial: int) -> bool:
        """H callback SUCCESS = Submitted。跨平台 C-ABI 协议语义，不与具体 H 操作耦合。"""
        if self._session is None:
            return False
        return self._session.note_host_submitted(serial)

    @property
    def _current_callback_refs(self) -> list:
        """回调借用视图 keep-alive 锚点（供 callbacks.py 使用）。"""
        if self._session is not None:
            return self._session._current_callback_refs
        return []

    def host_set_selection(self, start: int, end: int) -> int:
        if self._host is None:
            return -1
        return self._host.set_selection(start, end)

    def host_set_composing_region(self, start: int, end: int) -> int:
        if self._host is None:
            return -1
        return self._host.set_composing_region(start, end)

    def host_set_candidate_window(
        self, show: bool, x: int, y: int, width: int, height: int
    ) -> int:
        if self._host is None:
            return -1
        return self._host.set_candidate_window(show, x, y, width, height)

    # ── Q: 宿主状态查询 ──

    def host_get_surrounding_text(self):
        if self._host is None:
            return None
        return self._host.get_surrounding_text()

    def host_get_text_range(self):
        if self._host is None:
            return None
        return self._host.get_text_range()

    def host_get_caret_bounds(self):
        if self._host is None:
            return None
        return self._host.get_caret_bounds()

    def host_get_selection(self):
        if self._host is None:
            return None
        return self._host.get_selection()

    def host_get_content_type(self):
        if self._host is None:
            return None
        return self._host.get_content_type()

    def host_get_capability(self):
        if self._host is None:
            return None
        return self._host.get_capability()

    def host_is_candidate_popup_open(self) -> bool:
        if self._host is None:
            return False
        return self._host.is_candidate_popup_open()
