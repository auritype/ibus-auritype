"""Auri Session，跨平台 C-ABI v5 会话管理器。

职责:
- C-ABI 生命周期：auri_create → create_session_ex → activate → destroy
- 重入隔离：ReentrancyGuard 只暂存观察类 E，不暂存按键
- EventId / ContextGeneration / 帧适用性
- INV-22 PlatformProtocolBinding（非语义 frame/serial ↔ cookie）
- FrameReady 有界 copy-out 队列（latest-applicable-wins，容量 2）
- PresentedFrame / HostOutcome 入站

本模块不依赖 gi / IBus。
"""

from __future__ import annotations

import collections
import ctypes
import logging
import os
import zlib
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Callable, Literal

# 采用标准包内绝对导入，确保安装为包后无路径异常
from auri.abi import types as ffi_safe
from auri.abi.types import (
    AURI_INPUT_METHOD_PINYIN,
    AURI_INPUT_METHOD_WUBI,
    AURI_SUCCESS,
    auri_caps_t,
    auri_event_meta_t,
    auri_host_outcome_t,
    auri_presented_frame_t,
    auri_session_params_t,
    lib,
)
from auri.abi.utils import CopiedProjection, copy_projection
from auri.domain.utf8_window import char_to_byte_offset
from auri.abi.protocol_binding import ProtocolBindingTable
from auri.domain.stash import ReentrancyGuard

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)

READY_QUEUE_LIMIT = 2

_INPUT_METHOD_BY_SCHEMA = {
    "pinyin": AURI_INPUT_METHOD_PINYIN,
    "wubi": AURI_INPUT_METHOD_WUBI,
}


def input_method_for_schema(schema: str) -> int:
    """Explicit schema → ABI input_method; unknown schema is a hard error."""
    try:
        return _INPUT_METHOD_BY_SCHEMA[schema]
    except KeyError as exc:
        raise ValueError(f"unknown input schema: {schema!r}") from exc


def _seat_or_display_id() -> int:
    """计算确定性的 Seat/Display 64位无符号整型哈希。

    避免使用内置 hash()，防止 PYTHONHASHSEED 导致跨进程/重启哈希值漂移。
    """
    raw = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY") or ""
    return zlib.crc32(raw.encode("utf-8")) & 0xFFFF_FFFF


class Session:
    """跨平台 C-ABI 会话。

    PR-UNIQUE-CORESTATE：此处只持有 EventId / 代次 / 帧适用性 / INV-22 绑定 /
    Stash / FrameReady 队列。不得缓存 preedit、候选或语义页。
    """

    def __init__(
        self,
        callbacks: Any,
        ctx: Any,
        caps: auri_caps_t,
        frontend_instance_id: int,
        schema: str,
    ) -> None:
        self._guard = ReentrancyGuard()
        self._current_callback_refs: list[Any] = []
        self._event_counter = 0
        self._context_generation = 0
        self._platform_object_generation = 1
        self._last_accepted_frame_id = 0
        self._last_accepted_mono = -1
        self._event_gap = False
        self._ready_queue: collections.deque[CopiedProjection] = collections.deque()
        self._wakeup: Callable[[], None] | None = None
        self.frontend_instance_id = int(frontend_instance_id) or 1
        self.seat_or_display_id = _seat_or_display_id()
        self._caps = caps

        # 核心防段错误：必须持久化保存 callbacks 引用，防止其 CFUNCTYPE 闭包被 Python GC
        self._callbacks = callbacks

        # 1. 创建底层运行时 (auri_create)
        self._rt = ctypes.c_void_p()
        st = lib.auri_create(
            ctypes.byref(callbacks),
            ctypes.c_void_p(ctx) if ctx is not None else None,
            ctypes.byref(self._rt),
        )
        if st != AURI_SUCCESS or not self._rt:
            raise RuntimeError(f"auri_create failed: {st}")

        # 2. 建立新会话 (create_session_ex)
        self._sid = ctypes.c_uint64(0)
        params = auri_session_params_t()
        params.size = ctypes.sizeof(auri_session_params_t)
        params.input_method = input_method_for_schema(schema)
        params.frontend_instance_id = self.frontend_instance_id
        params.seat_or_display_id = self.seat_or_display_id
        st = lib.auri_create_session_ex(
            self._rt, ctypes.byref(params), ctypes.byref(self._sid)
        )
        if st != AURI_SUCCESS:
            lib.auri_destroy(self._rt)
            self._rt = ctypes.c_void_p()
            raise RuntimeError(f"auri_create_session_ex failed: {st}")

        # 3. 初始化协议绑定表
        self._bindings = ProtocolBindingTable(self._sid.value)

        # 4. 激活会话
        lib.auri_activate(self._rt, self._sid.value, ctypes.byref(self._caps))
        log.info(
            "Session ready: sid=%d frontend=%d seat=%d",
            self._sid.value,
            self.frontend_instance_id,
            self.seat_or_display_id,
        )

    def __del__(self) -> None:
        """兜底防护：当 Python 对象被析构时确保 C 端资源彻底释放。"""
        try:
            self.destroy()
        except Exception:
            # 解释器关闭时，避免对已回收的全局变量抛出二次异常
            pass

    @property
    def rt(self) -> ctypes.c_void_p:
        return self._rt

    @property
    def sid(self) -> int:
        return self._sid.value

    @property
    def is_alive(self) -> bool:
        """C-ABI runtime/session 仍有效（destroy 之后为 False）。"""
        rt = getattr(self, "_rt", None)
        return bool(rt is not None and getattr(rt, "value", None) and self.sid)

    @property
    def is_processing(self) -> bool:
        return self._guard.is_processing

    @property
    def pending(self) -> int:
        return self._guard.pending

    @property
    def context_generation(self) -> int:
        return self._context_generation

    @property
    def event_gap(self) -> bool:
        return self._event_gap or self._guard.overflowed

    def set_wakeup(self, fn: Callable[[], None] | None) -> None:
        """FrameReady copy-out 之后的平台唤醒（例如 GLib.idle_add）。"""
        self._wakeup = fn

    def next_event_id(self) -> int:
        self._event_counter += 1
        return self._event_counter

    def bump_context_generation(self) -> int:
        """硬焦点/字段边界：Wrapper 签发单调 ContextGeneration。"""
        self._context_generation += 1
        return self._context_generation

    def clear_callback_refs(self) -> None:
        self._current_callback_refs.clear()

    def _event_meta(self, event_id: int | None = None) -> auri_event_meta_t:
        meta = auri_event_meta_t()
        meta.size = ctypes.sizeof(auri_event_meta_t)
        meta._reserved0 = 0
        meta.event_id = event_id if event_id is not None else self.next_event_id()
        meta.context_generation = self._context_generation
        meta.platform_object_generation = self._platform_object_generation
        return meta

    @contextmanager
    def process_lock(self, what: str = "runtime-call"):
        with self._guard.process_lock(what):
            yield

    def queue_or_execute(
        self, fn: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> bool:
        if self._guard.overflowed:
            self._event_gap = True
        return self._guard.queue_or_execute(fn, *args, **kwargs)

    def process_key_raw(self, keyval: int, modifiers: int, is_press: bool) -> Any:
        return lib.auri_process_key(
            self._rt,
            self._sid.value,
            self.next_event_id(),
            keyval,
            modifiers,
            1 if is_press else 0,
        )

    def reset_raw(self) -> Any:
        frame = lib.auri_reset(self._rt, self._sid.value)
        self._bindings.clear()
        return frame

    def activate_raw(self) -> None:
        """Re-publish caps. Does not reset session-local InputMode."""
        lib.auri_activate(self._rt, self._sid.value, ctypes.byref(self._caps))

    def toggle_punct_width_raw(self) -> Any:
        return lib.auri_toggle_punct_width(self._rt, self._sid.value)

    def toggle_output_script_raw(self) -> Any:
        return lib.auri_toggle_output_script(self._rt, self._sid.value)

    def toggle_input_mode_raw(self) -> Any:
        return lib.auri_toggle_input_mode(self._rt, self._sid.value)

    def reload_config_raw(self) -> Any:
        return lib.auri_reload_config(self._rt, self._sid.value)

    def advance_raw(self, now_ms: int) -> Any:
        return lib.auri_advance(self._rt, self._sid.value, now_ms)

    def set_app_identity_raw(
        self,
        app_id: str | None = None,
        process_name: str | None = None,
        wm_class: str | None = None,
        appimage: str | None = None,
    ) -> None:
        fn = getattr(lib, "auri_set_app_identity", None)
        if fn is None:
            return
        views = [
            ffi_safe.py_to_string_view(text) if text else None
            for text in (app_id, process_name, wm_class, appimage)
        ]
        pointers = [ctypes.byref(view) if view is not None else None for view in views]
        fn(self._rt, self._sid.value, *pointers)

    def set_mode_scope_raw(self, scope: int) -> Any:
        fn = getattr(lib, "auri_set_mode_scope", None)
        if fn is None:
            return None
        return fn(self._rt, self._sid.value, int(scope))

    def reload_app_identity_raw(self) -> None:
        fn = getattr(lib, "auri_reload_app_identity", None)
        if fn is None:
            return
        fn(self._rt, self._sid.value)

    def focus_raw(self, focused: bool, reason: int) -> Any:
        self.bump_context_generation()
        meta = self._event_meta()
        frame = lib.auri_e_focus_ex(
            self._rt,
            self._sid.value,
            ctypes.byref(meta),
            1 if focused else 0,
            reason,
        )
        if not focused:
            self._bindings.clear()
        return frame

    def content_type_changed_ex_raw(
        self, hint: int, purpose: int, direction: int
    ) -> Any:
        self.bump_context_generation()
        meta = self._event_meta()
        return lib.auri_e_content_type_changed_ex(
            self._rt,
            self._sid.value,
            ctypes.byref(meta),
            hint,
            purpose,
            direction,
        )

    def candidate_selected_raw(self, index: int) -> Any:
        return lib.auri_e_candidate_selected(
            self._rt,
            self._sid.value,
            self.next_event_id(),
            index,
        )

    def suggestion_selected_raw(self, slot_index: int) -> Any:
        fn = getattr(lib, "auri_e_suggestion_selected", None)
        if fn is None:
            raise RuntimeError(
                "auri_e_suggestion_selected unavailable; rebuild libauri"
            )
        return fn(
            self._rt,
            self._sid.value,
            self.next_event_id(),
            slot_index,
        )

    def candidate_page_raw(self, direction: int) -> Any:
        return lib.auri_e_candidate_page(
            self._rt,
            self._sid.value,
            self.next_event_id(),
            direction,
        )

    def surrounding_text_raw(
        self, text: str, cursor_char: int, anchor_char: int
    ) -> Any:
        # 保持局部强引用，确保指针在调用期绝对存活
        encoded_bytes = text.encode("utf-8")
        view = ffi_safe.py_to_string_view(text)
        cursor_b = char_to_byte_offset(text, max(0, cursor_char))
        anchor_b = char_to_byte_offset(text, max(0, anchor_char))
        res = lib.auri_e_surrounding_text(
            self._rt,
            self._sid.value,
            self.next_event_id(),
            ctypes.byref(view),
            cursor_b,
            anchor_b,
        )
        _ = encoded_bytes  # 延长存活期
        return res

    def caret_bounds_raw(
        self, x: int, y: int, w: int, h: int, scale: float = 1.0
    ) -> Any:
        rect = ffi_safe.auri_rect_t()
        rect.size = ctypes.sizeof(ffi_safe.auri_rect_t)
        rect.x = int(x)
        rect.y = int(y)
        rect.width = int(w)
        rect.height = int(h)
        rect.scale = float(scale)
        return lib.auri_e_caret_bounds(
            self._rt,
            self._sid.value,
            self.next_event_id(),
            ctypes.byref(rect),
        )

    def capability_changed_raw(self, caps: auri_caps_t) -> Any:
        return lib.auri_e_capability_changed(
            self._rt,
            self._sid.value,
            self.next_event_id(),
            ctypes.byref(caps),
        )

    def continuation_diag_raw(self) -> int:
        bits = ctypes.c_uint64(0)
        try:
            lib.auri_continuation_diag(self._rt, self._sid.value, ctypes.byref(bits))
        except Exception:
            return 0
        return int(bits.value)

    def pump_async_raw(self, now_ms: int) -> Any:
        """RFC R1: input-free async pump (host timer)."""
        return lib.auri_pump_async(self._rt, self._sid.value, int(now_ms))

    def accept_sync_frame(self, o: Any) -> bool:
        """同步帧适用性：代次不回退，frame_id 更新。"""
        if getattr(o, "epoch", None):
            ep = o.epoch.contents
            if (
                int(ep.context_generation) < self._context_generation
                and self._context_generation
            ):
                return False
        fid = int(getattr(o, "frame_id", 0) or 0)
        if fid and fid <= self._last_accepted_frame_id:
            return False
        if fid:
            self._last_accepted_frame_id = fid
            self._bindings.bind(
                "frame",
                fid,
                self._platform_object_generation,
            )
        if getattr(o, "epoch", None):
            self._last_accepted_mono = int(o.epoch.contents.monotonic_seq)
        return True

    def copy_ready_frame(self, o: Any) -> CopiedProjection:
        return copy_projection(self.sid, o)

    def enqueue_ready_frame(self, copied: CopiedProjection) -> None:
        """FrameReady：有界队列，latest-applicable-wins。不得保留借用指针。"""
        # 优化：如果帧代次已落后于当前硬焦点代次，视为已过期帧，直接丢弃避免挤占新帧
        if (
            copied.context_generation
            and copied.context_generation < self._context_generation
        ):
            return

        while len(self._ready_queue) >= READY_QUEUE_LIMIT:
            self._ready_queue.popleft()
        self._ready_queue.append(copied)

        if copied.frame_id:
            self._bindings.bind(
                "frame",
                copied.frame_id,
                self._platform_object_generation,
            )
        if self._wakeup is not None:
            self._wakeup()

    def take_ready_frames(self) -> list[CopiedProjection]:
        out = list(self._ready_queue)
        self._ready_queue.clear()
        return out

    def frame_is_applicable(self, copied: CopiedProjection) -> bool:
        if (
            copied.context_generation
            and copied.context_generation < self._context_generation
        ):
            return False
        if copied.frame_id and copied.frame_id <= self._last_accepted_frame_id:
            return False
        if copied.frame_id:
            self._last_accepted_frame_id = copied.frame_id
            self._bindings.bind(
                "frame",
                copied.frame_id,
                self._platform_object_generation,
            )
        return True

    def presented_frame_raw(
        self, copied: CopiedProjection, evidence: int = AURI_SUCCESS
    ) -> Any:
        obs = auri_presented_frame_t()
        obs.size = ctypes.sizeof(auri_presented_frame_t)
        obs._reserved0 = 0
        obs.event_id = self.next_event_id()
        obs.frame_id = copied.frame_id
        obs.context_generation = copied.context_generation or self._context_generation
        obs.platform_object_generation = self._platform_object_generation
        obs.evidence = evidence
        obs._pad = 0
        out = lib.auri_e_presented_frame(self._rt, self._sid.value, ctypes.byref(obs))
        # PresentedFrameObservation is not Host Observed (INV-16).
        self._bindings.advance_evidence(
            "frame", copied.frame_id, "observed", terminal=True
        )
        return out

    def host_outcome_raw(
        self,
        serial: int,
        state: int,
        reason: int = AURI_SUCCESS,
        expected_composition_generation: int = 0,
    ) -> int:
        outcome = auri_host_outcome_t()
        outcome.size = ctypes.sizeof(auri_host_outcome_t)
        outcome._reserved0 = 0
        outcome.event_id = self.next_event_id()
        outcome.serial = serial
        outcome._reserved1 = 0
        outcome.expected_composition_generation = expected_composition_generation
        outcome.platform_object_generation = self._platform_object_generation
        outcome.state = state
        outcome.reason = reason
        st = lib.auri_e_host_outcome(self._rt, self._sid.value, ctypes.byref(outcome))
        evidence: Literal["submitted", "observed", "rejected", "unknown"] = "unknown"
        if state == ffi_safe.AURI_HOST_OP_OBSERVED:
            evidence = "observed"
        elif state == ffi_safe.AURI_HOST_OP_REJECTED:
            evidence = "rejected"
        self._bindings.advance_evidence(
            "host",
            int(serial),
            evidence,
            terminal=evidence != "unknown",
        )
        return int(st)

    def note_host_submitted(self, serial: int) -> bool:
        """H callback SUCCESS = Submitted. Never Observed (SEM-ACK-01)."""
        return self._bindings.bind(
            "host",
            int(serial),
            self._platform_object_generation,
            evidence="submitted",
        )

    def destroy(self) -> None:
        if getattr(self, "_rt", None) and self._rt.value is not None:
            try:
                lib.auri_destroy_session(self._rt, self._sid.value)
                lib.auri_destroy(self._rt)
            except (AttributeError, TypeError):
                # 解释器关闭阶段容错
                pass
            self._rt = ctypes.c_void_p()
            self._sid = ctypes.c_uint64(0)
            try:
                log.info("Session destroyed cleanly")
            except Exception:  # noqa: BLE001, S110 - 析构/清理阶段日志模块可能已被卸载，保证清理绝对幂等
                pass

        if hasattr(self, "_callbacks"):
            self._callbacks = None
        if hasattr(self, "_bindings"):
            self._bindings.clear()
        if hasattr(self, "_guard"):
            self._guard.reset()
        if hasattr(self, "_ready_queue"):
            self._ready_queue.clear()
