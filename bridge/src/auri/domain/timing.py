# timing.py
"""timing.py — AURI_DEBUG 环境变量驱动的 stderr 计时工具。

同时服务 frame_renderer（候选渲染耗时）与 input_adapter（按键全路径耗时）。
"""

from __future__ import annotations

import os
import sys

_DEBUG_TIMING = os.environ.get("AURI_DEBUG", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
_TIMING_THRESHOLD_S = 0.001
# 60 FPS。超过这个时间的按键即使用户没开 AURI_DEBUG 也记一行（不含文本）。
FRAME_BUDGET_S = 1.0 / 60.0


def debug_timing_enabled() -> bool:
    return _DEBUG_TIMING


def emit_timing(total_s: float, line: str) -> None:
    if _DEBUG_TIMING and total_s >= _TIMING_THRESHOLD_S:
        print(f"⏱ {line}", file=sys.stderr, flush=True)


def emit_timing_always(line: str) -> None:
    """AURI_DEBUG=1 时每键必打（不等阈值），用于全链路节点耗时对比。"""
    if _DEBUG_TIMING:
        print(f"⏱ {line}", file=sys.stderr, flush=True)


def emit_timing_line(line: str, *, force: bool = False) -> None:
    """``force`` 用于超过 60 FPS 预算的键，不依赖 AURI_DEBUG。"""
    if force or _DEBUG_TIMING:
        print(f"⏱ {line}", file=sys.stderr, flush=True)
