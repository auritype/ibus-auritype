"""callbacks.py — 宿主回调实现（auri_host_callbacks_t 的 11 个 H/Q + FrameReady）。

职责
----
把 Rust Runtime 通过 `auri_host_callbacks_t` 函数表发起的 H（宿主文档突变命令）
与 Q（宿主状态查询）回调，桥接到 `AuriEngine` 实例（经 `ctx` 指针寻回），
并在此处完成 **UTF-8 字节 ↔ 字符边界换算** 与 **借用视图生命周期锚定**。

对齐 platform-semantic-abi.md §10.1 的三条硬契约（逐字）：
  1. Q out 参数：Runtime 传入前已把 `size` 预置为 `sizeof(*out)`；宿主 MUST
     按 `out->size` 判定可安全写入范围，只填 `data/len`，**绝不覆写 size**。
  2. 宿主借用视图：`out_text->data` 仅当前同步回调期内有效；宿主填
     `_reserved0 = 0`（所有权由「宿主分配 → 宿主持有至回调返回」位置约定决定）；
     Runtime 在返回前完成内部复制，ABI 层不释放。
  3. 回调内禁止重入 Runtime（含全部 S/I/E 入口）；
     由回调触发的入站事件必须经 Adapter-Stash 延迟（由 engine 层负责）。

回调协议（engine controller 必须实现，见 engine_controller.py）：
  H:
    host_delete_surrounding(before_chars, after_chars) -> auri_status_t
      # callbacks 层在 AURI_SUCCESS 后调 note_host_submitted(serial)
      # C-ABI 协议语义独立：delete 是平台操作，submitted 是协议追踪
    host_set_selection(start, end) -> auri_status_t          # 骨架返回 UNSUPPORTED
    host_set_composing_region(start, end) -> auri_status_t   # 骨架返回 UNSUPPORTED
    host_set_candidate_window(show, x, y, w, h) -> auri_status_t
      # presentation-only fire-and-forget；无 serial / Outcome
  Q:
    host_get_surrounding_text() -> (text, cursor_char, anchor_char) | None
    host_get_text_range() -> (start, end) | None            # 骨架返回 None
    host_get_caret_bounds() -> (x, y, w, h) | None          # 骨架返回 None
    host_get_selection() -> (start, end) | None             # 骨架返回 None
    host_get_content_type() -> (hint, purpose, dir) | None
    host_get_capability() -> list[int] (32 levels) | None
    host_is_candidate_popup_open() -> bool

本模块不依赖 `gi`，可配合 mock controller 独立单测。
"""

from __future__ import annotations

import ctypes
import logging
from typing import Final

from auri.abi import types as ffi_safe
from auri.domain.utf8_window import (
    _delete_byte_span_to_chars,
    _fill_bytes_view,
    _window_utf8,
)
from auri.abi.types import (
    AURI_ERR_BUFFER_TOO_SMALL,
    AURI_ERR_INTERNAL,
    AURI_ERR_INVALID_ARG,
    AURI_ERR_UNAVAILABLE,
    AURI_SUCCESS,
    CB_DELETE_SURROUNDING,
    CB_FRAME_READY,
    CB_GET_CAPABILITY,
    CB_GET_CARET_BOUNDS,
    CB_GET_CONTENT_TYPE,
    CB_GET_SELECTION,
    CB_GET_SURROUNDING_TEXT,
    CB_GET_TEXT_RANGE,
    CB_IS_CANDIDATE_POPUP_OPEN,
    CB_SET_CANDIDATE_WINDOW,
    CB_SET_COMPOSING_REGION,
    CB_SET_SELECTION,
    auri_caps_t,
    auri_range_t,
    auri_rect_t,
    auri_string_t,
)

logger: Final = logging.getLogger(__name__)


# =============================================================================
# ctx 指针 → controller 实例寻回
# =============================================================================


def _resolve_controller(ctx):
    """把 `void *ctx`（创建时传入的 id(controller)）还原为 RuntimeHostPort。

    controller 的强引用由 IBus factory / 全局 keep-alive 列表持有，回调期间必活。
    """
    if not ctx:
        return None
    try:
        return ctypes.cast(ctypes.c_void_p(ctx), ctypes.py_object).value
    except Exception:  # noqa: BLE001 - FFI 边界：防止任何未知异常外溢导致宿主崩溃
        logger.error("host callback: invalid ctx=0x%x", ctx)
        return None


# =============================================================================
# 回调异常兜底：Python 异常绝不穿透 ctypes 边界（镜像 Rust 侧 no_unwind）
# =============================================================================


def _guarded(fn):
    """包装回调：任何 Python 异常都转为 AURI_ERR_INTERNAL，不越界传播。"""

    def wrapper(*args):
        try:
            return fn(*args)
        except Exception:
            logger.exception(
                "host callback %s failed", getattr(fn, "__name__", repr(fn))
            )
            return AURI_ERR_INTERNAL

    wrapper.__name__ = getattr(fn, "__name__", "callback")
    return wrapper


# =============================================================================
# H 回调：宿主文档突变命令
# =============================================================================


@_guarded
def _delete_surrounding(ctx, sid, serial, before, after):
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    st = controller.host_get_surrounding_text()
    if st is None:
        return AURI_ERR_UNAVAILABLE
    text, cursor_char, _anchor = st
    before_chars, after_chars = _delete_byte_span_to_chars(
        text, cursor_char, before, after
    )
    # SUCCESS = Submitted only. IBus send is not Observed.
    # C-ABI 协议语义独立于平台操作：分两步编排。
    st = controller.host_delete_surrounding(before_chars, after_chars)
    if st == AURI_SUCCESS:
        controller.note_host_submitted(int(serial))
    return st


@_guarded
def _set_selection(ctx, sid, serial, start, end):
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    return controller.host_set_selection(start, end)


@_guarded
def _set_composing_region(ctx, sid, serial, start, end):
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    return controller.host_set_composing_region(start, end)


@_guarded
def _set_candidate_window(ctx, sid, show, rect_ptr):
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    x = y = w = h = 0
    if rect_ptr:
        r = rect_ptr.contents
        x, y, w, h = r.x, r.y, r.width, r.height
    # fire-and-forget：返回值不进入 Host Outcome 状态机
    return controller.host_set_candidate_window(bool(show), x, y, w, h)


def _frame_ready(ctx, sid, frame_id, borrowed_frame):
    """v5 FrameReady：只做有界 copy-out + 唤醒，禁止 IBus / 编辑会话 API。"""
    controller = _resolve_controller(ctx)
    if controller is None or not borrowed_frame:
        return
    try:
        controller.frame_ready(borrowed_frame.contents)
    except Exception:
        logger.exception(
            "frame_ready copy-out failed sid=%s frame_id=%s", sid, frame_id
        )


# =============================================================================
# Q 回调：宿主状态查询
# =============================================================================


@_guarded
def _get_surrounding_text(ctx, sid, before, after, out_text, out_cursor, out_anchor):
    if not out_text or not out_cursor or not out_anchor:
        return AURI_ERR_INVALID_ARG
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    st = controller.host_get_surrounding_text()
    if st is None:
        return AURI_ERR_UNAVAILABLE

    out = out_text.contents
    # §10.1：size 由 Runtime 预置，宿主只读校验，绝不覆写
    if out.size < ctypes.sizeof(auri_string_t):
        return AURI_ERR_BUFFER_TOO_SMALL

    text, cursor_char, anchor_char = st
    window, cursor_b, anchor_b = _window_utf8(
        text, cursor_char, anchor_char, before, after
    )

    _fill_bytes_view(out, window, controller._current_callback_refs)
    out_cursor.contents.value = cursor_b
    out_anchor.contents.value = anchor_b
    return AURI_SUCCESS


@_guarded
def _get_text_range(ctx, sid, out_ptr):
    if not out_ptr:
        return AURI_ERR_INVALID_ARG
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    r = controller.host_get_text_range()
    if r is None:
        return AURI_ERR_UNAVAILABLE
    out = out_ptr.contents
    if out.size < ctypes.sizeof(auri_range_t):
        return AURI_ERR_BUFFER_TOO_SMALL
    out.start, out.end = r
    return AURI_SUCCESS


@_guarded
def _get_caret_bounds(ctx, sid, out_ptr):
    if not out_ptr:
        return AURI_ERR_INVALID_ARG
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    r = controller.host_get_caret_bounds()
    if r is None:
        return AURI_ERR_UNAVAILABLE
    out = out_ptr.contents
    if out.size < ctypes.sizeof(auri_rect_t):
        return AURI_ERR_BUFFER_TOO_SMALL
    out.x, out.y, out.width, out.height = r
    out.scale = 1.0
    return AURI_SUCCESS


@_guarded
def _get_selection(ctx, sid, out_ptr):
    if not out_ptr:
        return AURI_ERR_INVALID_ARG
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    r = controller.host_get_selection()
    if r is None:
        return AURI_ERR_UNAVAILABLE
    out = out_ptr.contents
    if out.size < ctypes.sizeof(auri_range_t):
        return AURI_ERR_BUFFER_TOO_SMALL
    out.start, out.end = r
    return AURI_SUCCESS


@_guarded
def _get_content_type(ctx, sid, out_hint, out_purpose, out_dir):
    if not out_hint or not out_purpose or not out_dir:
        return AURI_ERR_INVALID_ARG
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    ct = controller.host_get_content_type()
    if ct is None:
        return AURI_ERR_UNAVAILABLE
    hint, purpose, dirn = ct
    out_hint.contents.value = hint
    out_purpose.contents.value = purpose
    out_dir.contents.value = dirn
    return AURI_SUCCESS


@_guarded
def _get_capability(ctx, sid, out_ptr):
    if not out_ptr:
        return AURI_ERR_INVALID_ARG
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    caps = controller.host_get_capability()
    if caps is None:
        return AURI_ERR_UNAVAILABLE
    out = out_ptr.contents
    if out.size < ctypes.sizeof(auri_caps_t):
        return AURI_ERR_BUFFER_TOO_SMALL
    for i in range(min(ffi_safe.AURI_CAP_MAX_DOMAINS, len(caps))):
        out.levels[i] = int(caps[i])
    return AURI_SUCCESS


@_guarded
def _is_candidate_popup_open(ctx, sid, out_ptr):
    if not out_ptr:
        return AURI_ERR_INVALID_ARG
    controller = _resolve_controller(ctx)
    if controller is None:
        return AURI_ERR_INVALID_ARG
    out_ptr.contents.value = 1 if controller.host_is_candidate_popup_open() else 0
    return AURI_SUCCESS


# =============================================================================
# 组装函数表
# =============================================================================


def create_host_callbacks():
    """构造 auri_host_callbacks_t，绑定 11 个 H/Q + FrameReady 并返回 (callbacks, keepalive)。

    `keepalive` 持有所有 CFUNCTYPE 实例的强引用（ctypes 回调对象若被 GC 会
    导致 C 侧函数指针悬空），调用方（engine）必须将其存为实例属性。
    """
    callbacks = ffi_safe.auri_host_callbacks_t()
    callbacks.size = ctypes.sizeof(ffi_safe.auri_host_callbacks_t)
    # _reserved0 保持 0（显式对齐填充）

    keepalive = []

    def _bind(cbtype, fn):
        c = cbtype(fn)
        keepalive.append(c)
        return c

    # H
    callbacks.delete_surrounding = _bind(CB_DELETE_SURROUNDING, _delete_surrounding)
    callbacks.set_selection = _bind(CB_SET_SELECTION, _set_selection)
    callbacks.set_composing_region = _bind(
        CB_SET_COMPOSING_REGION, _set_composing_region
    )
    callbacks.set_candidate_window = _bind(
        CB_SET_CANDIDATE_WINDOW, _set_candidate_window
    )
    # Q
    callbacks.get_surrounding_text = _bind(
        CB_GET_SURROUNDING_TEXT, _get_surrounding_text
    )
    callbacks.get_text_range = _bind(CB_GET_TEXT_RANGE, _get_text_range)
    callbacks.get_caret_bounds = _bind(CB_GET_CARET_BOUNDS, _get_caret_bounds)
    callbacks.get_selection = _bind(CB_GET_SELECTION, _get_selection)
    callbacks.get_content_type = _bind(CB_GET_CONTENT_TYPE, _get_content_type)
    callbacks.get_capability = _bind(CB_GET_CAPABILITY, _get_capability)
    callbacks.is_candidate_popup_open = _bind(
        CB_IS_CANDIDATE_POPUP_OPEN, _is_candidate_popup_open
    )
    callbacks.frame_ready = _bind(CB_FRAME_READY, _frame_ready)

    return callbacks, keepalive
