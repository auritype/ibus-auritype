"""X11 激活窗口原点：gtk-im 相对光标 → 根坐标（无需 AT-SPI）。

GNOME Wayland 上 ``_NET_ACTIVE_WINDOW`` 常为 0，且 ctypes 直调 libX11 易触发
``munmap_chunk`` 类堆错误；此处仅用 ``xdotool`` 子进程（无 XFree）。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from typing import Final

logger = logging.getLogger(__name__)

_ORIGIN_TTL_S: Final = 0.1
_cache_mono: float = 0.0
_cache_origin: tuple[int, int] | None = None
_XDOTOOL_TIMEOUT_S: Final = 0.25


def is_gtk_im_client(client: str) -> bool:
    c = (client or "").strip().lower()
    return c.startswith(("gtk3-im:", "gtk4-im:", "gtk-im:"))


def wants_x11_surface_origin(client: str) -> bool:
    """可能经 XWayland 暴露窗根、可用 xdotool 旁路的 IM client。"""
    c = (client or "").strip().lower()
    if is_gtk_im_client(c):
        return True
    return c.startswith(("xim", "qt", "qibus"))


def _client_app_hint(client: str) -> str | None:
    name = (client or "").strip()
    if not name or name.lower() in ("gnome-shell", "fake"):
        return None
    if ":" in name:
        name = name.split(":", 1)[1].strip()
    return name or None


def _hint_wm_tokens(client: str) -> tuple[str, ...]:
    hint = _client_app_hint(client) or ""
    tokens: list[str] = []
    for part in hint.replace("_", " ").replace("-", " ").split():
        p = part.strip().lower()
        if len(p) >= 3:
            tokens.append(p)
    if "firefox" in hint.lower():
        tokens.extend(("firefox", "navigator", "mozilla"))
    return tuple(dict.fromkeys(tokens))


def _wm_matches(client: str, wm_name: str, wm_class: str) -> bool:
    tokens = _hint_wm_tokens(client)
    if not tokens:
        return True
    hay = f"{wm_name} {wm_class}".lower()
    return any(t in hay for t in tokens)


def _run_xdotool(args: list[str]) -> str | None:
    if shutil.which("xdotool") is None:
        return None
    display = os.environ.get("DISPLAY")
    if not display:
        return None
    env = os.environ.copy()
    try:
        out = subprocess.check_output(
            ["xdotool", *args],  # noqa: S607 - xdotool 按 PATH 解析，X11 会话既定工具
            env=env,
            stderr=subprocess.DEVNULL,
            timeout=_XDOTOOL_TIMEOUT_S,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    text = out.decode("utf-8", "replace").strip()
    return text or None


def _window_origin(wid: str) -> tuple[int, int] | None:
    shell = _run_xdotool(["getwindowgeometry", "--shell", wid])
    if not shell:
        return None
    vals: dict[str, int] = {}
    for line in shell.splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        try:
            vals[k.strip()] = int(v.strip())
        except ValueError:
            continue
    # xdotool: WINDOW 相对父窗；X/Y 常为根坐标（与 XWayland 面板一致）
    if "X" in vals and "Y" in vals:
        return vals["X"], vals["Y"]
    return None


def _candidate_window_ids(client: str) -> list[str]:
    ids: list[str] = []
    active = _run_xdotool(["getactivewindow"])
    if active and active != "0":
        ids.append(active)
    hint = (_client_app_hint(client) or "").lower()
    for spec in (
        ["search", "--class", "Firefox"],
        ["search", "--class", "Navigator"],
        ["search", "--classname", "firefox"],
        ["search", "--name", hint] if hint else [],
    ):
        if not spec:
            continue
        raw = _run_xdotool(spec)
        if not raw:
            continue
        for wid in raw.splitlines():
            w = wid.strip()
            if w and w not in ids:
                ids.append(w)
    return ids


def _query_active_origin(client: str) -> tuple[int, int] | None:
    for wid in _candidate_window_ids(client):
        wm_class = _run_xdotool(["getwindowclassname", wid]) or ""
        wm_name = _run_xdotool(["getwindowname", wid]) or ""
        if not _wm_matches(client, wm_name, wm_class):
            continue
        origin = _window_origin(wid)
        if origin is not None:
            return origin
    logger.debug(
        "xdotool could not resolve IM window for %r (Wayland Firefox often has no X11 window)",
        client,
    )
    return None


def resolve_im_surface_origin(
    client: str, *, now: float | None = None, bypass_cache: bool = False
) -> tuple[int, int] | None:
    """X11/XWayland IM 客户端：当前焦点窗左上角根坐标（旁路；Wayland 纯窗常失败）。"""
    global _cache_mono, _cache_origin

    if not wants_x11_surface_origin(client):
        return None

    t = time.monotonic() if now is None else now
    if (
        not bypass_cache
        and _cache_origin is not None
        and (t - _cache_mono) <= _ORIGIN_TTL_S
    ):
        return _cache_origin

    try:
        origin = _query_active_origin(client)
    except Exception:
        logger.exception("X11 IM origin lookup failed for %r", client)
        origin = None
    _cache_mono = t
    _cache_origin = origin
    if origin is not None:
        logger.info("X11 IM surface origin for %r: %s", client, origin)
    return origin


def clear_origin_cache() -> None:
    global _cache_mono, _cache_origin
    _cache_mono = 0.0
    _cache_origin = None
