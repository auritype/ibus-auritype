"""X11 根坐标下的指针位置。

IBus 引擎进程在 Wayland 会话里走 Gdk Wayland 时，``get_position()`` 固定为
``(0, 0)``。用该值反推 Surface 原点会得到 ``origin = -relative``，候选框被钉在
屏幕左上角。面板本身是 XWayland，这里只认 X11 根指针（``xdotool``，无 libX11）。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess

logger = logging.getLogger(__name__)

_XDOTOOL_TIMEOUT_S = 0.25


def _parse_mouselocation(text: str) -> tuple[int, int] | None:
    vals: dict[str, int] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, raw = line.split("=", 1)
        try:
            vals[key.strip()] = int(raw.strip())
        except ValueError:
            continue
    if "X" not in vals or "Y" not in vals:
        return None
    x, y = vals["X"], vals["Y"]
    # 引擎内 Gdk Wayland 座的假读数；不能拿来反推窗原点。
    if x == 0 and y == 0:
        return None
    return x, y


def _x11_pointer() -> tuple[int, int] | None:
    exe = shutil.which("xdotool")
    if exe is None or not os.environ.get("DISPLAY"):
        return None
    try:
        out = subprocess.check_output(
            [exe, "getmouselocation", "--shell"],
            stderr=subprocess.DEVNULL,
            timeout=_XDOTOOL_TIMEOUT_S,
        )
    except (subprocess.SubprocessError, OSError):
        logger.debug("xdotool getmouselocation failed", exc_info=True)
        return None
    return _parse_mouselocation(out.decode("utf-8", "replace"))


def compositor_pointer_logical() -> tuple[int, int] | None:
    """当前指针的 X11 根坐标；不可用时 ``None``（含 ``(0, 0)`` 假读数）。"""
    return _x11_pointer()


def infer_surface_origin_from_pointer(rel_x: int, rel_y: int) -> tuple[int, int] | None:
    """``origin + (rel_x, rel_y) ≈ pointer`` 时反推 Surface 原点。

    仅当指针真在插入符上（例如刚点击输入区）时原点才准；指针不在场上则返回
    ``None``，交给面板的指针/安全区降级，而不是把锚点算到屏幕外。
    """
    ptr = compositor_pointer_logical()
    if ptr is None:
        logger.debug(
            "no usable X11 pointer; skip origin inference for relative caret (%d,%d)",
            rel_x,
            rel_y,
        )
        return None
    px, py = ptr
    origin = px - int(rel_x), py - int(rel_y)
    logger.info(
        "pointer (%d,%d) minus relative caret (%d,%d) → surface origin %s",
        px,
        py,
        rel_x,
        rel_y,
        origin,
    )
    return origin
