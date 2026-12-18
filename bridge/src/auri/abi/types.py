# SPDX-License-Identifier: GPL-3.0-only
# SPDX-FileCopyrightText: 2026 Auritype Group <dev@auritype.com>

"""ffi_safe.py — AuriType C-ABI v5 的 Python ctypes 绑定层（纯 ctypes，不依赖 gi/IBus）。

本模块是 IBus 适配器最底层的一块，职责：

1. 以字节精确的方式镜像 `runtime/c-abi/include/auri.h` 中的
   全部结构体、枚举常量与导出函数签名；
2. 在导入期执行 `ctypes.sizeof` 布局断言，任何与 `docs/c-abi-spec.md` §6.1
   不一致的镜像都会立即抛 `AssertionError`（fail fast）；
3. 封装内存所有权边界：`safe_auri_output` 界定同步帧借用作用域；
   FrameReady 借用只在回调动态作用域内有效，必须 copy-out。

内存生命周期约定（`docs/c-abi-spec.md` §7）：
  * 同步入口返回的 `const auri_output_t*` 是 Runtime 借出的帧，宿主不 free；
    下次同 sid 同步调用前有效。OOM 返回静态保守错误帧，永不 NULL。
  * FrameReady 槽与同步槽分离；回调内不得调用线程亲和平台 API。
  * `auri_epoch_t` 在 `auri_output_t` 中是指针，不是值内嵌。
"""

from __future__ import annotations

import ctypes, ctypes.util

import logging
import os
from contextlib import contextmanager

logger = logging.getLogger(__name__)

LIB_NAME = "libauri.so"
LIB_SONAME = "libauri.so.1"

# =============================================================================
# 1. 常量与版本（header §0）
# =============================================================================

# AURI_ABI_VERSION 5：Amendment 0002 / baseline 3.3
AURI_ABI_VERSION = 5
AURI_CAP_MAX_DOMAINS = 32

AURI_NO_HIGHLIGHT = 0xFFFFFFFF
AURI_EXEC_COMPLETE = 0
AURI_PRED_PHRASE = 0
AURI_PRED_SUFFIX = 1

if ctypes.sizeof(ctypes.c_void_p) == 8:
    AURI_HOST_CALLBACKS_V4_SIZE = 96
    AURI_OUTPUT_V4_SIZE = 48
    # `auri_candidate_t.reading` 追加之前的历史尺寸（冻结常量，与 auri.h 同步）：
    # item_stride == 本值 ⇒ 该元素无 reading 字段（§6.5 尾部追加）。
    AURI_CANDIDATE_V5_SIZE = 56
else:
    AURI_HOST_CALLBACKS_V4_SIZE = 52
    AURI_OUTPUT_V4_SIZE = 32
    AURI_CANDIDATE_V5_SIZE = 48

# --- 错误码（auri_status_e）---
AURI_SUCCESS = 0
# auri_session_params_t.input_method
AURI_INPUT_METHOD_PINYIN = 0
AURI_INPUT_METHOD_WUBI = 1
AURI_ERR_INVALID_SESSION = -1
AURI_ERR_INVALID_ARG = -2
AURI_ERR_UNSUPPORTED = -3
AURI_ERR_INVALID_RANGE = -4
AURI_ERR_TIMEOUT = -5
AURI_ERR_UNAVAILABLE = -6
AURI_ERR_NO_MEMORY = -7
AURI_ERR_INTERNAL = -8
AURI_ERR_BUFFER_TOO_SMALL = -9
AURI_ERR_STALE = -10
AURI_ERR_HOST_REJECTED = -11
AURI_ERR_CANCELLED = -12
AURI_EXEC_CONTINUATION_REQUESTING = 1 << 15
AURI_PREEDIT_KIND_TEXT = 0
AURI_PREEDIT_KIND_CONTINUATION_HOLD = 1
# auri_preedit_t._reserved1 logical presentation surfaces (ADR-0013 / WI-P2-1d).
AURI_PREEDIT_SURFACE_HOST = 1 << 0
AURI_PREEDIT_SURFACE_PANEL_COMPOSITION = 1 << 1
AURI_PREEDIT_SURFACE_PANEL_AUX = 1 << 2
# auri_candidate_t._reserved0 match quality (WI-P2-1b).
AURI_MATCH_QUALITY_EXACT = 0
AURI_MATCH_QUALITY_FUZZY = 1
AURI_MATCH_QUALITY_CORRECTION = 2
AURI_MATCH_QUALITY_ABBREVIATION = 3
AURI_MATCH_QUALITY_RAW = 4


def preedit_surfaces_for_kind(kind: int, host_can_set_text: bool = True) -> int:
    """Legacy fallback when Frame left ``_reserved1 == 0``（旧生产者）。

    新产品面由 libauri 按 Capability 写入；此处默认与 Rust
    ``preedit_surfaces_for_kind`` 对齐（panel-first；能力不足时清 HOST）。
    ``host_can_set_text`` 默认 True 仅兼容旧调用；新路径应传
    ``CapabilitySnapshot.host_preedit_writable`` 等价值。
    """
    if int(kind) == AURI_PREEDIT_KIND_CONTINUATION_HOLD:
        surfaces = AURI_PREEDIT_SURFACE_PANEL_AUX
    else:
        surfaces = AURI_PREEDIT_SURFACE_PANEL_COMPOSITION
    if not host_can_set_text:
        surfaces &= ~AURI_PREEDIT_SURFACE_HOST
    return surfaces
AURI_CREDENTIAL_NOT_CONFIGURED = 0
AURI_CREDENTIAL_CONFIGURED = 1
AURI_CREDENTIAL_LOCKED = 2

# --- 处置（auri_disposition_e，零值 = 最安全值 PASSED_THROUGH）---
AURI_DISPO_PASSED_THROUGH = 0
AURI_DISPO_CONSUMED = 1
AURI_DISPO_DEFERRED = 2  # reserved; Runtime MUST NOT emit
AURI_DISPO_STASHED = 3  # reserved; Runtime MUST NOT emit

# --- Host Outcome（auri_host_op_state_e；零值 = SUBMITTED，非成功）---
AURI_HOST_OP_SUBMITTED = 0
AURI_HOST_OP_OBSERVED = 1
AURI_HOST_OP_REJECTED = 2
AURI_HOST_OP_UNKNOWN = 3

# --- 文本方向（auri_text_direction_e）---
AURI_DIR_AUTO = 0
AURI_DIR_LTR = 1
AURI_DIR_RTL = 2

# --- 变更原因（auri_change_cause_e）---
AURI_CAUSE_UNKNOWN = 0
AURI_CAUSE_IM = 1
AURI_CAUSE_HOST = 2

# --- 焦点原因（auri_focus_reason_e）---
AURI_FOCUS_ENTER = 0
AURI_FOCUS_LEAVE = 1
AURI_FOCUS_RESYNC = 2

# --- 能力级别（auri_cap_level_e）---
AURI_CAP_UNKNOWN = 0
AURI_CAP_FULL = 1
AURI_CAP_PARTIAL = 2
AURI_CAP_LIMITED = 3
AURI_CAP_UNSUPPORTED = 4

# --- 能力域（auri_cap_domain_e）---
AURI_CAP_COMMIT = 0
AURI_CAP_SURROUNDING_TEXT = 1
AURI_CAP_CARET = 2
AURI_CAP_SELECTION = 3
AURI_CAP_RECONVERSION = 4
AURI_CAP_ACK = 5
AURI_CAP_TRANSACTION = 6
AURI_CAP_CONTENT_TYPE = 7
AURI_CAP_REPEAT_INFO = 8
AURI_CAP_CHANGE_CAUSE = 9
AURI_CAP_AVAILABILITY = 10
AURI_CAP_CANDIDATE_POPUP = 11
AURI_CAP_PREEDIT = 12

# --- 输入提示位掩码（auri_input_hint_e）---
AURI_HINT_NONE = 0
AURI_HINT_PASSWORD = 1 << 0
AURI_HINT_EMAIL = 1 << 1
AURI_HINT_NUMBER = 1 << 2
AURI_HINT_URL = 1 << 3
AURI_HINT_PHONE = 1 << 4
AURI_HINT_MULTILINE = 1 << 5
AURI_HINT_EXCLUSIVE = 1 << 6  # 游戏/全屏独占；IBus 无此宿主事实，不得臆造

# --- 输入用途（auri_input_purpose_e）---
AURI_PURPOSE_NORMAL = 0
AURI_PURPOSE_SEARCH = 1
AURI_PURPOSE_TERMINAL = 2

# --- 修饰键位掩码（auri_modifier_e）---
AURI_MOD_NONE = 0
AURI_MOD_SHIFT = 1 << 0
AURI_MOD_CONTROL = 1 << 1
AURI_MOD_ALT = 1 << 2
AURI_MOD_META = 1 << 3
AURI_MOD_CAPS_LOCK = 1 << 4
AURI_MOD_NUM_LOCK = 1 << 5

# --- 高亮样式（auri_span_style_e）---
AURI_SPAN_STYLE_NONE = 0
AURI_SPAN_STYLE_UNDERLINE_SOLID = 1
AURI_SPAN_STYLE_UNDERLINE_DOTTED = 2
AURI_SPAN_STYLE_HIGHLIGHT = 3
AURI_SPAN_STYLE_DIM = 4

# --- 模式位掩码（auri_mode_e）---
AURI_MODE_PASSTHROUGH = 0
AURI_MODE_NATIVE = 1 << 1
AURI_MODE_FULL_WIDTH = 1 << 2
AURI_MODE_DIRECT = 1 << 3
AURI_MODE_TRADITIONAL = 1 << 4
# Axis C — KeyboardContext lock observation (Frame.lock_obs). Not InputMode.
AURI_LOCK_OBS_CAPS = 1 << 0

# =============================================================================
# 2. 原始类型别名（header §1）
# =============================================================================

auri_status_t = ctypes.c_int32
auri_session_id_t = ctypes.c_uint64
auri_event_id_t = ctypes.c_uint64
auri_serial_t = ctypes.c_uint32
auri_generation_t = ctypes.c_uint64
auri_len_t = ctypes.c_uint32  # UTF-8 字节偏移/长度
auri_bool_t = ctypes.c_uint8  # 必须严格为 0 / 1

# 不透明句柄：C 侧不暴露布局，Python 侧用 c_void_p 携带
auri_runtime_t = ctypes.c_void_p

# 枚举底层类型（全部为 32 位定宽）
auri_disposition_t = ctypes.c_int32
auri_text_direction_t = ctypes.c_int32
auri_change_cause_t = ctypes.c_int32
auri_focus_reason_t = ctypes.c_int32
auri_cap_level_t = ctypes.c_int32
auri_cap_domain_t = ctypes.c_int32
auri_input_hint_t = ctypes.c_uint32
auri_input_purpose_t = ctypes.c_int32
auri_modifier_t = ctypes.c_uint32
auri_span_style_t = ctypes.c_int32
auri_mode_t = ctypes.c_uint32
auri_host_op_state_t = ctypes.c_int32

# =============================================================================
# 3. 结构体镜像（header §3 —— 字段顺序/类型与 C 完全一致，含 _reserved/_pad）
# =============================================================================


class auri_epoch_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        # v5 复用原 _reserved0：候选窗每页条数（配 page_size 用）。
        ("page_size", ctypes.c_uint32),
        ("session_uid", auri_session_id_t),
        ("context_generation", auri_generation_t),
        ("composition_generation", auri_generation_t),
        ("monotonic_seq", auri_serial_t),
        # v5 复用原 _reserved1：跨页候选总数（candidates.num 仅为当前页切片）。
        ("candidate_total", ctypes.c_uint32),
    ]


class auri_range_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("start", auri_len_t),
        ("end", auri_len_t),
    ]


class auri_rect_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("x", ctypes.c_int32),
        ("y", ctypes.c_int32),
        ("width", ctypes.c_int32),
        ("height", ctypes.c_int32),
        ("scale", ctypes.c_float),
    ]


class auri_string_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("data", ctypes.POINTER(ctypes.c_uint8)),
        ("len", auri_len_t),
        ("_pad_tail", ctypes.c_uint32),
    ]


class auri_caps_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("levels", auri_cap_level_t * AURI_CAP_MAX_DOMAINS),
    ]


class auri_span_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("start", auri_len_t),
        ("end", auri_len_t),
        ("style", auri_span_style_t),
    ]


class auri_preedit_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("text", auri_string_t),
        ("cursor", auri_len_t),
        ("_reserved1", ctypes.c_uint32),
        (
            "spans",
            ctypes.c_void_p,
        ),  # 若 span_stride 匹配，局部 cast 为 const auri_span_t*
        ("span_stride", ctypes.c_uint32),
        ("num_spans", ctypes.c_uint32),
        ("_reserved2", ctypes.c_uint32),
        ("_pad_tail", ctypes.c_uint32),
        # 正在组合的原始拼音。text 是组合区显示。
        ("composing", auri_string_t),
    ]


class auri_commit_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("text", auri_string_t),
        ("cursor_offset", ctypes.c_int32),
        ("_pad_tail", ctypes.c_uint32),
    ]


class auri_candidate_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("text", auri_string_t),
        ("label", auri_string_t),
        # v5 append —— 读音（带调拼音；字节规范 §6.4/§6.5）。
        # 仅**整词命中**的候选填充；组合路径与无码元表产物为零长串。
        # 与 text / label 同 arena、同借用寿命：宿主 MUST NOT free。
        ("reading", auri_string_t),
    ]


class auri_candidates_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        (
            "items",
            ctypes.c_void_p,
        ),  # 若 item_stride 匹配，局部 cast 为 const auri_candidate_t*
        ("item_stride", ctypes.c_uint32),
        ("num", ctypes.c_uint32),
        ("page", ctypes.c_uint32),
        ("highlighted", ctypes.c_uint32),
    ]


class auri_prediction_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("text", auri_string_t),
        ("accept_mode", ctypes.c_uint32),
        ("_pad", ctypes.c_uint32),
    ]


class auri_output_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("disposition", auri_disposition_t),
        ("preedit", ctypes.POINTER(auri_preedit_t)),
        ("candidates", ctypes.POINTER(auri_candidates_t)),
        ("commit", ctypes.POINTER(auri_commit_t)),
        ("epoch", ctypes.POINTER(auri_epoch_t)),
        ("mode", auri_mode_t),
        ("error", auri_status_t),
        ("frame_id", ctypes.c_uint64),
        ("execution_state", ctypes.c_uint32),
        ("lock_obs", ctypes.c_uint32),
        ("prediction", ctypes.POINTER(auri_prediction_t)),
        ("suggestions", ctypes.POINTER(auri_string_t)),
        ("suggestion_count", auri_len_t),
        ("_pad_suggestions", ctypes.c_uint32),
    ]


class auri_session_params_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("input_method", ctypes.c_uint32),
        ("frontend_instance_id", ctypes.c_uint64),
        ("seat_or_display_id", ctypes.c_uint64),
    ]


class auri_event_meta_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("event_id", auri_event_id_t),
        ("context_generation", auri_generation_t),
        ("platform_object_generation", auri_generation_t),
    ]


class auri_presented_frame_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("event_id", auri_event_id_t),
        ("frame_id", ctypes.c_uint64),
        ("context_generation", auri_generation_t),
        ("platform_object_generation", auri_generation_t),
        ("evidence", auri_status_t),
        ("_pad", ctypes.c_uint32),
    ]


class auri_host_outcome_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        ("event_id", auri_event_id_t),
        ("serial", auri_serial_t),
        ("_reserved1", ctypes.c_uint32),
        ("expected_composition_generation", auri_generation_t),
        ("platform_object_generation", auri_generation_t),
        ("state", auri_host_op_state_t),
        ("reason", auri_status_t),
    ]


# --- stride 基线大小（platform-semantic-abi.md §4 不变式）---
# 基线 = v2 首次发布时对应元素结构体的 sizeof，为固定历史常量，不随未来版本变化。
# 消费者以自身编译期 sizeof 为「期望」；append-only 演进下生产者 MUST 保证 stride >= 基线。
# 注：`auri_candidate_t` 自 v5 起尾部追加 `reading`（历史尺寸见 AURI_CANDIDATE_V5_SIZE）。
AURI_CANDIDATE_BASELINE_SIZE = AURI_CANDIDATE_V5_SIZE  # 最旧可接受步长（v5，无 reading）；见 utils._iter_strided
AURI_SPAN_BASELINE_SIZE = ctypes.sizeof(auri_span_t)  # v2 freeze


# =============================================================================
# 4. 回调签名类型（header §4 —— 4 H + 7 Q + FrameReady）
# =============================================================================

CB_DELETE_SURROUNDING = ctypes.CFUNCTYPE(
    auri_status_t,
    ctypes.c_void_p,
    auri_session_id_t,
    auri_serial_t,
    auri_len_t,
    auri_len_t,
)
CB_SET_SELECTION = ctypes.CFUNCTYPE(
    auri_status_t,
    ctypes.c_void_p,
    auri_session_id_t,
    auri_serial_t,
    auri_len_t,
    auri_len_t,
)
CB_SET_COMPOSING_REGION = ctypes.CFUNCTYPE(
    auri_status_t,
    ctypes.c_void_p,
    auri_session_id_t,
    auri_serial_t,
    auri_len_t,
    auri_len_t,
)
CB_SET_CANDIDATE_WINDOW = ctypes.CFUNCTYPE(
    auri_status_t,
    ctypes.c_void_p,
    auri_session_id_t,
    auri_bool_t,
    ctypes.POINTER(auri_rect_t),
)

CB_GET_SURROUNDING_TEXT = ctypes.CFUNCTYPE(
    auri_status_t,
    ctypes.c_void_p,
    auri_session_id_t,
    auri_len_t,
    auri_len_t,
    ctypes.POINTER(auri_string_t),
    ctypes.POINTER(auri_len_t),
    ctypes.POINTER(auri_len_t),
)
CB_GET_TEXT_RANGE = ctypes.CFUNCTYPE(
    auri_status_t, ctypes.c_void_p, auri_session_id_t, ctypes.POINTER(auri_range_t)
)
CB_GET_CARET_BOUNDS = ctypes.CFUNCTYPE(
    auri_status_t, ctypes.c_void_p, auri_session_id_t, ctypes.POINTER(auri_rect_t)
)
CB_GET_SELECTION = ctypes.CFUNCTYPE(
    auri_status_t, ctypes.c_void_p, auri_session_id_t, ctypes.POINTER(auri_range_t)
)
CB_GET_CONTENT_TYPE = ctypes.CFUNCTYPE(
    auri_status_t,
    ctypes.c_void_p,
    auri_session_id_t,
    ctypes.POINTER(auri_input_hint_t),
    ctypes.POINTER(auri_input_purpose_t),
    ctypes.POINTER(auri_text_direction_t),
)
CB_GET_CAPABILITY = ctypes.CFUNCTYPE(
    auri_status_t, ctypes.c_void_p, auri_session_id_t, ctypes.POINTER(auri_caps_t)
)
CB_IS_CANDIDATE_POPUP_OPEN = ctypes.CFUNCTYPE(
    auri_status_t, ctypes.c_void_p, auri_session_id_t, ctypes.POINTER(auri_bool_t)
)
CB_FRAME_READY = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    auri_session_id_t,
    ctypes.c_uint64,
    ctypes.POINTER(auri_output_t),
)


class auri_host_callbacks_t(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("_reserved0", ctypes.c_uint32),
        # H: Host Document Mutation Commands
        ("delete_surrounding", CB_DELETE_SURROUNDING),
        ("set_selection", CB_SET_SELECTION),
        ("set_composing_region", CB_SET_COMPOSING_REGION),
        ("set_candidate_window", CB_SET_CANDIDATE_WINDOW),
        # Q: Host State Queries
        ("get_surrounding_text", CB_GET_SURROUNDING_TEXT),
        ("get_text_range", CB_GET_TEXT_RANGE),
        ("get_caret_bounds", CB_GET_CARET_BOUNDS),
        ("get_selection", CB_GET_SELECTION),
        ("get_content_type", CB_GET_CONTENT_TYPE),
        ("get_capability", CB_GET_CAPABILITY),
        ("is_candidate_popup_open", CB_IS_CANDIDATE_POPUP_OPEN),
        # v5: Enhancement FrameReady；size < offsetof(frame_ready) 时忽略
        ("frame_ready", CB_FRAME_READY),
    ]


# =============================================================================
# 5. 库加载
# =============================================================================


def _candidate_paths():
    """按优先级返回 libauri.so 的候选路径（委托 runtime_bootstrap）。"""
    from auri.runtime_bootstrap import get_runtime

    # 锚点用本文件，保证与历史「按 abi 模块位置判 installed」一致。
    snap = get_runtime(anchor_file=__file__, apply_lexicon_env=False)
    return [c.path for c in snap.libauri_candidates if c.path]


def _ensure_dict_path():
    """在未显式设置 AURI_LEXICON_ROOT 时按 bootstrap 探测并 setdefault。"""
    from auri.runtime_bootstrap import get_runtime

    get_runtime(anchor_file=__file__, apply_lexicon_env=True, refresh=True)


def load_cabi(path: str | None = None):
    """加载 libauri.so 并返回 CDLL（首次调用或显式 path 时绑定签名）。"""
    from auri.runtime_bootstrap import format_runtime_report, get_runtime

    if path is not None:
        candidates = [path]
        snap = None
    else:
        snap = get_runtime(anchor_file=__file__, apply_lexicon_env=True)
        candidates = [c.path for c in snap.libauri_candidates if c.path]

    last_err: Exception | None = None
    for p in candidates:
        if p and os.path.exists(p):
            try:
                return ctypes.CDLL(p)
            except OSError as exc:  # 存在但加载失败（依赖缺失/架构不匹配）
                last_err = exc
                logger.warning("failed to load %s: %s", p, exc)

    tried = "\n  ".join(c for c in candidates if c)
    detail = ""
    if snap is not None:
        detail = "\n" + format_runtime_report(snap, full=True)
    raise FileNotFoundError(
        f"Could not locate or load {LIB_NAME}. Tried:\n  {tried}\n"
        f"Install libauri1, or build the sibling libauri checkout "
        f"(make -C ../libauri build && sudo make -C ../libauri install), "
        f"or set AURI_CABI_LIB=<path to libauri.so>"
        f"{detail}"
    ) from last_err


# =============================================================================
# 6. 导出函数签名绑定（header §5）
# =============================================================================


def _bind_if_present(lib, name, argtypes, restype):
    """Bind a symbol added after the installed libauri. Absence is not an error."""
    fn = getattr(lib, name, None)
    if fn is None:
        return
    fn.argtypes = argtypes
    fn.restype = restype


def _bind_all(lib):
    """为导出函数设置 argtypes/restype，确保 ctypes 不隐式截断。"""
    P_OUTPUT = ctypes.POINTER(auri_output_t)

    # --- 注册与生命周期 ---
    lib.auri_create.argtypes = [
        ctypes.POINTER(auri_host_callbacks_t),
        ctypes.c_void_p,
        ctypes.POINTER(auri_runtime_t),
    ]
    lib.auri_create.restype = auri_status_t

    lib.auri_destroy.argtypes = [auri_runtime_t]
    lib.auri_destroy.restype = None

    _bind_if_present(
        lib,
        "auri_continuation_diag",
        [auri_runtime_t, auri_session_id_t, ctypes.POINTER(ctypes.c_uint64)],
        auri_status_t,
    )

    _bind_if_present(
        lib,
        "auri_pump_async",
        [auri_runtime_t, auri_session_id_t, ctypes.c_uint64],
        ctypes.POINTER(auri_output_t),
    )

    _bind_if_present(
        lib,
        "auri_credential_store",
        [
            ctypes.POINTER(ctypes.c_uint8),
            auri_len_t,
            ctypes.POINTER(ctypes.c_uint8),
            auri_len_t,
        ],
        auri_status_t,
    )
    _bind_if_present(
        lib,
        "auri_credential_delete",
        [ctypes.POINTER(ctypes.c_uint8), auri_len_t],
        auri_status_t,
    )
    _bind_if_present(
        lib,
        "auri_credential_status",
        [
            ctypes.POINTER(ctypes.c_uint8),
            auri_len_t,
            ctypes.POINTER(ctypes.c_uint32),
        ],
        auri_status_t,
    )
    _bind_if_present(
        lib,
        "auri_credential_migrate_legacy",
        [ctypes.POINTER(ctypes.c_uint8), auri_len_t],
        auri_status_t,
    )

    # --- S: 会话 ---
    lib.auri_create_session.argtypes = [
        auri_runtime_t,
        ctypes.POINTER(auri_session_id_t),
    ]
    lib.auri_create_session.restype = auri_status_t

    lib.auri_create_session_ex.argtypes = [
        auri_runtime_t,
        ctypes.POINTER(auri_session_params_t),
        ctypes.POINTER(auri_session_id_t),
    ]
    lib.auri_create_session_ex.restype = auri_status_t

    lib.auri_destroy_session.argtypes = [auri_runtime_t, auri_session_id_t]
    lib.auri_destroy_session.restype = auri_status_t

    _bind_if_present(
        lib,
        "auri_session_set_cloud_transport_fd",
        [auri_runtime_t, auri_session_id_t, ctypes.c_int],
        auri_status_t,
    )

    lib.auri_activate.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        ctypes.POINTER(auri_caps_t),
    ]
    lib.auri_activate.restype = auri_status_t

    lib.auri_deactivate.argtypes = [auri_runtime_t, auri_session_id_t]
    lib.auri_deactivate.restype = auri_status_t

    lib.auri_reset.argtypes = [auri_runtime_t, auri_session_id_t]
    lib.auri_reset.restype = P_OUTPUT

    lib.auri_toggle_punct_width.argtypes = [auri_runtime_t, auri_session_id_t]
    lib.auri_toggle_punct_width.restype = P_OUTPUT

    lib.auri_toggle_output_script.argtypes = [auri_runtime_t, auri_session_id_t]
    lib.auri_toggle_output_script.restype = P_OUTPUT

    lib.auri_toggle_input_mode.argtypes = [auri_runtime_t, auri_session_id_t]
    lib.auri_toggle_input_mode.restype = P_OUTPUT

    lib.auri_reload_config.argtypes = [auri_runtime_t, auri_session_id_t]
    lib.auri_reload_config.restype = P_OUTPUT

    lib.auri_advance.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        ctypes.c_uint64,
    ]
    lib.auri_advance.restype = P_OUTPUT

    # --- I: 输入处理 ---
    lib.auri_process_key.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.c_uint32,
        auri_modifier_t,
        auri_bool_t,
    ]
    lib.auri_process_key.restype = P_OUTPUT

    lib.auri_process_text.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.POINTER(auri_string_t),
    ]
    lib.auri_process_text.restype = P_OUTPUT

    # --- E: 宿主事件（适配器推送）---
    lib.auri_e_focus.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        auri_bool_t,
        auri_focus_reason_t,
    ]
    lib.auri_e_focus.restype = P_OUTPUT

    lib.auri_e_candidate_selected.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.c_uint32,
    ]
    lib.auri_e_candidate_selected.restype = P_OUTPUT

    lib.auri_e_candidate_page.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.c_int32,
    ]
    lib.auri_e_candidate_page.restype = P_OUTPUT

    lib.auri_e_candidate_deleted.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.c_uint32,
    ]
    lib.auri_e_candidate_deleted.restype = P_OUTPUT

    _bind_if_present(
        lib,
        "auri_e_suggestion_selected",
        [
            auri_runtime_t,
            auri_session_id_t,
            auri_event_id_t,
            ctypes.c_uint32,
        ],
        P_OUTPUT,
    )

    lib.auri_e_surrounding_text.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.POINTER(auri_string_t),
        auri_len_t,
        auri_len_t,
    ]
    lib.auri_e_surrounding_text.restype = P_OUTPUT

    lib.auri_e_selection.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        auri_len_t,
        auri_len_t,
    ]
    lib.auri_e_selection.restype = P_OUTPUT

    lib.auri_e_content_type_changed.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        auri_input_hint_t,
        auri_input_purpose_t,
        auri_text_direction_t,
    ]
    lib.auri_e_content_type_changed.restype = P_OUTPUT

    lib.auri_e_caret_bounds.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.POINTER(auri_rect_t),
    ]
    lib.auri_e_caret_bounds.restype = P_OUTPUT

    lib.auri_e_capability_changed.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.POINTER(auri_caps_t),
    ]
    lib.auri_e_capability_changed.restype = P_OUTPUT

    lib.auri_e_change_cause.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        auri_change_cause_t,
    ]
    lib.auri_e_change_cause.restype = P_OUTPUT

    lib.auri_e_repeat_info.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    lib.auri_e_repeat_info.restype = P_OUTPUT

    lib.auri_e_available.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_event_id_t,
        auri_bool_t,
    ]
    lib.auri_e_available.restype = P_OUTPUT

    # --- E: 异步 Ack ---
    lib.auri_e_ack.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        auri_serial_t,
        auri_status_t,
    ]
    lib.auri_e_ack.restype = auri_status_t

    lib.auri_e_focus_ex.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        ctypes.POINTER(auri_event_meta_t),
        auri_bool_t,
        auri_focus_reason_t,
    ]
    lib.auri_e_focus_ex.restype = P_OUTPUT

    # Older libauri builds omit these. Missing symbols keep today's shared mode.
    _bind_if_present(
        lib,
        "auri_set_app_identity",
        [
            auri_runtime_t,
            auri_session_id_t,
            ctypes.POINTER(auri_string_t),
            ctypes.POINTER(auri_string_t),
            ctypes.POINTER(auri_string_t),
            ctypes.POINTER(auri_string_t),
        ],
        auri_status_t,
    )
    _bind_if_present(
        lib,
        "auri_set_mode_scope",
        [auri_runtime_t, auri_session_id_t, ctypes.c_uint32],
        P_OUTPUT,
    )
    _bind_if_present(
        lib,
        "auri_reload_app_identity",
        [auri_runtime_t, auri_session_id_t],
        auri_status_t,
    )

    lib.auri_e_content_type_changed_ex.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        ctypes.POINTER(auri_event_meta_t),
        auri_input_hint_t,
        auri_input_purpose_t,
        auri_text_direction_t,
    ]
    lib.auri_e_content_type_changed_ex.restype = P_OUTPUT

    lib.auri_e_presented_frame.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        ctypes.POINTER(auri_presented_frame_t),
    ]
    lib.auri_e_presented_frame.restype = P_OUTPUT

    lib.auri_e_host_outcome.argtypes = [
        auri_runtime_t,
        auri_session_id_t,
        ctypes.POINTER(auri_host_outcome_t),
    ]
    lib.auri_e_host_outcome.restype = auri_status_t

    return lib


# =============================================================================
# 7. 布局断言（header §6.1 —— 导入期 fail fast）
# =============================================================================


def _sizeof_table():
    ptr = ctypes.sizeof(ctypes.c_void_p)
    common = {
        "auri_range_t": 12,
        "auri_rect_t": 24,
        "auri_caps_t": 132,
        "auri_span_t": 16,
    }
    if ptr == 8:
        platform_specific = {
            "auri_epoch_t": 40,
            "auri_string_t": 24,
            "auri_preedit_t": 88,
            "auri_commit_t": 40,
            # v5 append `reading`：56 → 80（+sizeof(auri_string_t)）
            "auri_candidate_t": 80,
            "auri_candidates_t": 32,
            "auri_output_t": 88,
            "auri_host_callbacks_t": 104,
            "auri_prediction_t": 40,
            "auri_session_params_t": 24,
            "auri_event_meta_t": 32,
            "auri_presented_frame_t": 48,
            "auri_host_outcome_t": 48,
        }
    elif ptr == 4:
        platform_specific = {
            "auri_epoch_t": 40,
            "auri_string_t": 20,
            "auri_preedit_t": 76,
            "auri_commit_t": 36,
            # v5 append `reading`：48 → 68（+sizeof(auri_string_t)）
            "auri_candidate_t": 68,
            "auri_candidates_t": 28,
            "auri_output_t": 52,
            "auri_host_callbacks_t": 56,
            "auri_prediction_t": 36,
            "auri_session_params_t": 24,
            "auri_event_meta_t": 32,
            "auri_presented_frame_t": 48,
            "auri_host_outcome_t": 48,
        }
    else:
        raise RuntimeError(f"Unsupported pointer size: {ptr}")
    common.update(platform_specific)
    return common


def verify_layout():
    """断言 ctypes 镜像与 C header §6.1 的 sizeof 完全一致。"""
    structs = {
        "auri_epoch_t": auri_epoch_t,
        "auri_range_t": auri_range_t,
        "auri_rect_t": auri_rect_t,
        "auri_string_t": auri_string_t,
        "auri_caps_t": auri_caps_t,
        "auri_span_t": auri_span_t,
        "auri_preedit_t": auri_preedit_t,
        "auri_commit_t": auri_commit_t,
        "auri_candidate_t": auri_candidate_t,
        "auri_candidates_t": auri_candidates_t,
        "auri_output_t": auri_output_t,
        "auri_host_callbacks_t": auri_host_callbacks_t,
        "auri_prediction_t": auri_prediction_t,
        "auri_session_params_t": auri_session_params_t,
        "auri_event_meta_t": auri_event_meta_t,
        "auri_presented_frame_t": auri_presented_frame_t,
        "auri_host_outcome_t": auri_host_outcome_t,
    }
    for name, want in _sizeof_table().items():
        got = ctypes.sizeof(structs[name])
        if got != want:
            raise AssertionError(
                f"{name}: ctypes sizeof {got} != expected {want} "
                f"(ctypes mirror is out of sync with auri.h §6.1)"
            )
    logger.debug("ffi_safe layout audit passed: %d structs match §6.1", len(structs))


# =============================================================================
# 8. 内存所有权辅助（RAII）
# =============================================================================


def release_output(out_ptr) -> None:
    """方案 2（Borrow）：帧由 Runtime 持有、下次同 sid 调用前有效；无需释放（no-op）。"""
    # 已废除 auri_output_release 符号，此处无操作。
    _ = out_ptr


@contextmanager
def safe_auri_output(out_ptr):
    """上下文管理器：界定同步帧借用作用域。v5 同步入口永不返回 NULL。

    用法：
        out = lib.auri_process_key(rt, sid, event_id, ...)
        with safe_auri_output(out) as frame:
            o = frame.contents
            ...渲染 o.commit / o.preedit / o.candidates...
    """
    if not out_ptr:
        raise RuntimeError("ABI contract violation: NULL frame")
    try:
        yield out_ptr
    finally:
        release_output(out_ptr)


def contents_or_none(ptr):
    """返回指针解引用后的结构体，NULL 返回 None（避免 .contents 崩溃）。"""
    return ptr.contents if ptr else None


# =============================================================================
# 9. UTF-8 字符串换算（边界安全）
# =============================================================================


def string_to_py(s: auri_string_t) -> str:
    """把 C 侧的 auri_string_t 解码为 Python str。

    使用显式 `len` 做边界读取（`ctypes.string_at(data, len)`），
    不依赖 NUL 终止，因此可安全处理内嵌 NUL 与超长文本。
    """
    if not s.data or s.len == 0:
        return ""
    return ctypes.string_at(s.data, s.len).decode("utf-8", "replace")


def py_to_string_view(text: str) -> auri_string_t:
    """把 Python str 编码为借用语义的 auri_string_t（用于传入 ABI）。

    返回对象持有底层缓冲区引用（`_keepalive`），因此只要返回值仍被引用，
    `data` 指针在 C 调用期间就保持有效。调用方在 C 调用返回前不得释放。
    """
    s = auri_string_t()
    s.size = ctypes.sizeof(auri_string_t)
    data = text.encode("utf-8")
    buf = ctypes.create_string_buffer(data)
    s.data = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint8))
    s.len = len(data)
    # keep-alive：把缓冲区挂在结构体实例上，防止 data 指针悬空
    s._keepalive = buf  # type: ignore[attr-defined]
    return s


# =============================================================================
# 模块加载：解析库 + 绑定签名 + 布局审计 + 默认词典路径
# =============================================================================

_ensure_dict_path()
lib = _bind_all(load_cabi())
verify_layout()

__all__ = [
    "lib",
    "load_cabi",
    "verify_layout",
    "release_output",
    "safe_auri_output",
    "contents_or_none",
    "string_to_py",
    "py_to_string_view",
    "AURI_CANDIDATE_BASELINE_SIZE",
    "AURI_CANDIDATE_V5_SIZE",
    "AURI_SPAN_BASELINE_SIZE",
    "AURI_LOCK_OBS_CAPS",
    # structs
    "auri_epoch_t",
    "auri_range_t",
    "auri_rect_t",
    "auri_string_t",
    "auri_caps_t",
    "auri_span_t",
    "auri_preedit_t",
    "auri_commit_t",
    "auri_candidate_t",
    "auri_candidates_t",
    "auri_output_t",
    "auri_host_callbacks_t",
    "auri_prediction_t",
    "auri_session_params_t",
    "auri_event_meta_t",
    "auri_presented_frame_t",
    "auri_host_outcome_t",
    # callback types
    "CB_DELETE_SURROUNDING",
    "CB_SET_SELECTION",
    "CB_SET_COMPOSING_REGION",
    "CB_SET_CANDIDATE_WINDOW",
    "CB_GET_SURROUNDING_TEXT",
    "CB_GET_TEXT_RANGE",
    "CB_GET_CARET_BOUNDS",
    "CB_GET_SELECTION",
    "CB_GET_CONTENT_TYPE",
    "CB_GET_CAPABILITY",
    "CB_IS_CANDIDATE_POPUP_OPEN",
    "CB_FRAME_READY",
]
