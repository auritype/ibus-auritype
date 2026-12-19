"""utils.py — 平台无关的 ABI 数据转换工具。

本模块是纯工具层，不依赖 gi / IBus，提供 C-ABI 帧数据在 Python 侧的
类型转换原语，供平台引擎和属性面板（property_ui.py）共享。

导出：
  - _iter_strided: ABI stride 数组安全遍历（含 3 层 OOB 防护）
  - copy_projection / CopiedProjection: 借用帧 → 不可变投影
  - frame_mode_* / panel_status_from_frame: ABI mode 解释映射
"""

from __future__ import annotations

import ctypes
import logging
import warnings
from dataclasses import dataclass, field

from auri.abi.types import (
    AURI_CANDIDATE_BASELINE_SIZE,
    AURI_LOCK_OBS_CAPS,
    AURI_MODE_DIRECT,
    AURI_MODE_FULL_WIDTH,
    AURI_MODE_PASSTHROUGH,
    AURI_MODE_TRADITIONAL,
    AURI_NO_HIGHLIGHT,
    AURI_SPAN_BASELINE_SIZE,
    auri_candidate_t,
    auri_output_t,
    auri_preedit_t,
    auri_span_t,
    auri_string_t,
    preedit_surfaces_for_kind,
    string_to_py,
)

_logger = logging.getLogger(__name__)

__all__ = [
    "CopiedProjection",
    "PanelStatusKind",
    "PanelStatusPaint",
    "_iter_strided",
    "copy_projection",
    "frame_lock_caps_on",
    "frame_mode_is_direct",
    "frame_mode_is_full_width",
    "frame_mode_is_traditional",
    "frame_mode_width_enabled",
    "panel_status_from_frame",
    "resolve_preedit_surfaces",
]


def resolve_preedit_surfaces(kind: int, surfaces: int) -> int:
    """delivery-only：Frame `_reserved1` → 有效逻辑呈现面。

    非 0：原样采用（libauri 已按 Capability 门控 HOST）。
    0：KNOWN_DEBT 旧生产者兼容，按 kind 套产品默认（panel-first）。
    """
    raw = int(surfaces or 0)
    if raw:
        return raw
    return preedit_surfaces_for_kind(int(kind or 0))


class PanelStatusKind:
    """Winning rung of the single IBus panel chrome ladder (not CoreState)."""

    GRAB = "grab"
    CAPS = "caps"
    DIRECT = "direct"
    SIMP = "simp"
    TRAD = "trad"


@dataclass(frozen=True)
class PanelStatusPaint:
    """Pure paint decision for icon_prop_key / primary panel symbol."""

    kind: str
    symbol: str
    tooltip: str


def panel_status_from_frame(
    mode: int,
    lock_obs: int,
    *,
    ime_engaged: bool = True,
    schema: str = "pinyin",
    pinyin_scheme: str = "full",
) -> PanelStatusPaint | None:
    """Single chrome ladder: !engaged > Caps > Direct「英」> Native 方案/简繁.

    Axes (Amendments 0004/0005/0006):
      - IME engagement is Wrapper-level policy (Focus-Out / password / Secret).
        ``ime_engaged=False`` → GRAB ⌨ (rung 1).
      - Caps is Axis C from ``lock_obs & AURI_LOCK_OBS_CAPS`` only.
      - 「英/中」is Axis A Native vs Direct from Frame ``mode`` (shown as「En」).
      - 简/繁 is OutputPolicy ``AURI_MODE_TRADITIONAL``, not InputMode.
      - ``pinyin_scheme``: ``"full"``（全拼，含简拼）→ 简/繁；``"shuangpin"`` → 双/雙.

    ``None`` means PASSTHROUGH empty/error frame: keep the last paint.
    """
    if int(mode) == AURI_MODE_PASSTHROUGH:
        _logger.debug("[shift-debug] panel_status: PASSTHROUGH → None")
        return None
    if not ime_engaged:
        _logger.debug("[shift-debug] panel_status: mode=0x%04X → GRAB", int(mode))
        return PanelStatusPaint(
            PanelStatusKind.GRAB,
            "⌨",
            "静默状态",
        )
    if bool(int(lock_obs) & AURI_LOCK_OBS_CAPS):
        _logger.debug(
            "[shift-debug] panel_status: mode=0x%04X lock_obs=0x%X → CAPS",
            int(mode),
            int(lock_obs),
        )
        return PanelStatusPaint(
            PanelStatusKind.CAPS,
            "A",
            "锁定大写",
        )
    if frame_mode_is_direct(mode):
        _logger.debug("[shift-debug] panel_status: mode=0x%04X → DIRECT", int(mode))
        return PanelStatusPaint(
            PanelStatusKind.DIRECT,
            "En",
            "英语",
        )
    is_wubi = schema == "wubi"
    is_shuangpin = (not is_wubi) and pinyin_scheme == "shuangpin"
    if frame_mode_is_traditional(mode):
        _logger.debug(
            "[shift-debug] panel_status: mode=0x%04X → TRAD schema=%s scheme=%s",
            int(mode),
            schema,
            pinyin_scheme,
        )
        if is_wubi:
            return PanelStatusPaint(
                PanelStatusKind.TRAD,
                "繁",
                "五笔 · 繁体输出",
            )
        if is_shuangpin:
            return PanelStatusPaint(
                PanelStatusKind.TRAD,
                "雙",
                "双拼 · 繁体输出",
            )
        return PanelStatusPaint(
            PanelStatusKind.TRAD,
            "繁",
            "繁体中文",
        )
    _logger.debug(
        "[shift-debug] panel_status: mode=0x%04X → SIMP schema=%s scheme=%s",
        int(mode),
        schema,
        pinyin_scheme,
    )
    if is_wubi:
        return PanelStatusPaint(
            PanelStatusKind.SIMP,
            "五",
            "五笔 · 简体输出",
        )
    if is_shuangpin:
        return PanelStatusPaint(
            PanelStatusKind.SIMP,
            "双",
            "双拼 · 简体输出",
        )
    return PanelStatusPaint(
        PanelStatusKind.SIMP,
        "简",
        "简体中文",
    )


def frame_mode_is_direct(mode: int) -> bool | None:
    """Map a frame `mode` snapshot to IBus 英/中.

    ``None`` means PASSTHROUGH (empty/error frame): keep the last paint.
    Treating 0 as Native flips the OS indicator after Shift-to-Direct,
    because later keys do not re-emit a mode-change event.
    """
    if int(mode) == AURI_MODE_PASSTHROUGH:
        return None
    return bool(int(mode) & AURI_MODE_DIRECT)


def frame_mode_is_full_width(mode: int) -> bool | None:
    """Map frame `mode` to Direct ASCII full-width policy.

    ``None`` means PASSTHROUGH: keep the last paint. Native still carries
    this bit so the panel switch shows the Direct policy without routing.
    """
    if int(mode) == AURI_MODE_PASSTHROUGH:
        return None
    return bool(int(mode) & AURI_MODE_FULL_WIDTH)


def frame_mode_is_traditional(mode: int) -> bool | None:
    """Map frame `mode` to OutputPolicy Traditional (繁).

    ``None`` means PASSTHROUGH: keep the last paint.
    """
    if int(mode) == AURI_MODE_PASSTHROUGH:
        return None
    return bool(int(mode) & AURI_MODE_TRADITIONAL)


def frame_mode_width_enabled(mode: int) -> bool | None:
    """全/半角标点切换仅在 Native（非 Direct）模式下可用。

    Direct 模式（英文输入）下全/半角切换不可用（sensitive=False），
    仅 Native（中文组合）模式下允许用户切换全/半角标点形状。

    ``None`` means PASSTHROUGH: keep the last sensitive paint.
    """
    if int(mode) == AURI_MODE_PASSTHROUGH:
        return None
    return not bool(int(mode) & AURI_MODE_DIRECT)


def frame_lock_caps_on(lock_obs: int, mode: int) -> bool | None:
    """Axis C Caps lamp badge from Frame ``lock_obs``.

    ``None`` means PASSTHROUGH empty/error frame: keep the last badge paint.
    Only ``AURI_LOCK_OBS_CAPS`` (Known true) shows 「A」; Unknown/off hide it.
    """
    if int(mode) == AURI_MODE_PASSTHROUGH:
        return None
    return bool(int(lock_obs) & AURI_LOCK_OBS_CAPS)


def _iter_strided(
    items_addr: int, stride: int, count: int, ctype_struct, baseline_size: int
):
    """按 stride 遍历 ABI 的定长元素数组（items + item_stride + num 模式）。

    实现 platform-semantic-abi.md §4 规定的三层 stride 安全校验规则：
      - stride >= expected_sizeof → 直接 from_address 寻址（Rule 1）
      - baseline_size <= stride < expected_sizeof → memmove 截断拷贝到零初始化本地
        结构体，严禁强转新版结构体防 OOB（Rule 2）
      - stride < baseline_size → 保守忽略 + 告警（Rule 3）
    """
    if not items_addr or count <= 0:
        return

    expected_size = ctypes.sizeof(ctype_struct)

    # 历史兼容兜底：若 stride 未设置（为 0），默认等于当前结构体大小
    if stride == 0:
        stride = expected_size

    # Rule 3：stride 小于基线大小 → 保守忽略（数据残损或降级混用）
    if stride < baseline_size:
        warnings.warn(
            f"_iter_strided: stride={stride} < baseline={baseline_size}, "
            f"ignoring {count} element(s)",
            stacklevel=2,
        )
        return

    for i in range(count):
        elem_addr = items_addr + i * stride

        if baseline_size <= stride < expected_size:
            # Rule 2：stride 小于期望大小（旧生产者、新消费者）→
            # MUST 拷贝到零初始化本地结构体，严禁强转新版结构体防 OOB
            buf = ctype_struct()
            ctypes.memmove(ctypes.byref(buf), elem_addr, stride)
            yield buf
        else:
            # Rule 1：stride >= 期望大小（新生产者/同等大小）→ 直接安全寻址
            # 仅读取前 expected_size 字节，自动截断/忽略高版本追加的字段
            yield ctype_struct.from_address(elem_addr)


@dataclass
class CopiedProjection:
    """FrameReady / 呈现观察的有界 copy-out。不得保留借用指针。"""

    sid: int
    frame_id: int
    context_generation: int
    composition_generation: int
    monotonic_seq: int
    error: int
    mode: int
    execution_state: int
    lock_obs: int = 0
    preedit: str | None = None
    # AURI_PREEDIT_KIND_*：0 = 普通组合，1 = 续写待确认组合。
    preedit_kind: int = 0
    # AURI_PREEDIT_SURFACE_* bitmask；0 = 旧帧，交付层按 kind 套产品默认。
    preedit_surfaces: int = 0
    preedit_cursor: int = 0
    preedit_spans: list[tuple[int, int, int]] = field(default_factory=list)
    # 正在组合的原始拼音。组合区已经是汉字时仍保留这一串。
    composing: str | None = None
    # (text, label, reading, match_quality)。`reading` = 读音（§6.4）；
    # `match_quality` = AURI_MATCH_QUALITY_*（WI-P2-1b；旧帧缺省 0 = Exact）。
    candidates: list[tuple[str, str, str, int]] = field(default_factory=list)
    highlighted: int = AURI_NO_HIGHLIGHT
    page: int = 0
    # 跨页候选总数（`candidates` 只是当前页切片）与每页条数。
    candidate_total: int = 0
    candidate_page_size: int = 0
    prediction: str | None = None
    prediction_mode: int = 0
    # ROW3 五槽；None = 空位。缺 ABI 字段时由 prediction 填槽 0。
    suggestions: tuple[str | None, ...] = (None, None, None, None, None)
    # NG-8：帧级 provenance（0=词典 1=AI·本地 2=AI·云端），来自 candidates/prediction._reserved0。
    enhancement_provenance: int = 0


def composing_pinyin(pre: auri_preedit_t) -> str:
    """读 `auri_preedit_t.composing`。旧帧 size 不够时当作没有。"""
    field = getattr(auri_preedit_t, "composing", None)
    if field is None:
        return ""
    if int(pre.size) < int(field.offset) + ctypes.sizeof(auri_string_t):
        return ""
    return string_to_py(pre.composing)


def copy_projection(sid: int, o: auri_output_t) -> CopiedProjection:
    """把借用帧拷成不可变投影。FrameReady 回调必须在返回前完成这次拷贝。"""
    ctx_gen = comp_gen = mono = 0
    candidate_total = 0
    candidate_page_size = 0
    if o.epoch:
        ep = o.epoch.contents
        ctx_gen = int(ep.context_generation)
        comp_gen = int(ep.composition_generation)
        mono = int(ep.monotonic_seq)
        candidate_total = int(getattr(ep, "candidate_total", 0))
        candidate_page_size = int(getattr(ep, "page_size", 0))

    preedit = None
    preedit_kind = 0
    preedit_surfaces = 0
    cursor = 0
    composing = None
    preedit_spans: list[tuple[int, int, int]] = []
    if o.preedit:
        pre = o.preedit.contents
        raw = composing_pinyin(pre)
        if raw:
            composing = raw
        if pre.text.len:
            preedit = string_to_py(pre.text)
            preedit_kind = int(getattr(pre, "_reserved0", 0) or 0)
            preedit_surfaces = resolve_preedit_surfaces(
                preedit_kind, int(getattr(pre, "_reserved1", 0) or 0)
            )
            cursor = int(pre.cursor)
            if pre.spans and pre.num_spans:
                for span in _iter_strided(
                    pre.spans,
                    pre.span_stride,
                    pre.num_spans,
                    auri_span_t,
                    AURI_SPAN_BASELINE_SIZE,
                ):
                    preedit_spans.append(
                        (int(span.start), int(span.end), int(span.style))
                    )

    cands: list[tuple[str, str, str, int]] = []
    highlighted = AURI_NO_HIGHLIGHT
    page = 0
    enhancement_provenance = 0
    if o.candidates:
        c = o.candidates.contents
        highlighted = int(c.highlighted)
        page = int(c.page)
        enhancement_provenance = int(getattr(c, "_reserved0", 0) or 0)
        for cand in _iter_strided(
            c.items,
            c.item_stride,
            c.num,
            auri_candidate_t,
            AURI_CANDIDATE_BASELINE_SIZE,
        ):
            # 读音（§6.4）：零长 = 无读音。旧生产者（item_stride ==
            # AURI_CANDIDATE_V5_SIZE，无 reading 字段）若按 Rule 2 截断拷贝到
            # 零初始化本地结构体，`reading` 恒为零长串，无越界读。
            cands.append(
                (
                    string_to_py(cand.text),
                    string_to_py(cand.label),
                    string_to_py(cand.reading),
                    int(getattr(cand, "_reserved0", 0) or 0),
                )
            )

    pred = None
    pred_mode = 0
    if o.prediction:
        p = o.prediction.contents
        if p.text.len:
            pred = string_to_py(p.text)
            pred_mode = int(p.accept_mode)
            if enhancement_provenance == 0:
                enhancement_provenance = int(getattr(p, "_reserved0", 0) or 0)

    suggestions: list[str | None] = [None] * 5
    count = int(getattr(o, "suggestion_count", 0) or 0)
    ptr = getattr(o, "suggestions", None)
    if ptr and count > 0:
        n = min(count, 5)
        arr = ctypes.cast(ptr, ctypes.POINTER(auri_string_t))
        for i in range(n):
            s = string_to_py(arr[i])
            suggestions[i] = s or None
    elif pred:
        suggestions[0] = pred

    return CopiedProjection(
        sid=sid,
        frame_id=int(o.frame_id),
        context_generation=ctx_gen,
        composition_generation=comp_gen,
        monotonic_seq=mono,
        error=int(o.error),
        mode=int(o.mode),
        execution_state=int(o.execution_state),
        lock_obs=int(o.lock_obs),
        preedit=preedit,
        preedit_kind=preedit_kind,
        preedit_surfaces=preedit_surfaces,
        preedit_cursor=cursor,
        preedit_spans=preedit_spans,
        composing=composing,
        candidates=cands,
        highlighted=highlighted,
        page=page,
        candidate_total=candidate_total,
        candidate_page_size=candidate_page_size,
        prediction=pred,
        prediction_mode=pred_mode,
        suggestions=tuple(suggestions),
        enhancement_provenance=enhancement_provenance,
    )
