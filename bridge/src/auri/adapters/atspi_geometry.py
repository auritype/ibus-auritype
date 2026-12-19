"""AT-SPI 单点窗口原点（焦点事件一次，击键零 IPC）。

只在辅助功能焦点 / 窗口激活时，沿父链找到顶级 frame，读一次
``get_extents(SCREEN)``。不枚举子节点，不在按键路径上访问总线。
焦点未切换前，``SurfaceRelative + 该原点`` 全部走内存缓存。

``Atspi.init`` 仍只在服务 idle 时做一次：冷启动同步 init 会卡住 IBus。
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Final, Sequence

logger = logging.getLogger(__name__)

_SIZE_SLACK_W: Final = 48
_SIZE_SLACK_H: Final = 80
# 窗口可以比屏略大（边框），但不能大出一截还去匹配那块屏。
_OVERSIZE_PX: Final = 8
# 高不到一个正常顶层窗：标题条、气泡、候选条。不能当 Surface 原点。
_MIN_WINDOW_H: Final = 80

_atspi = None
_init_failed = False
_disabled = False
_listener = None
_bound_client = ""
_on_origin: Callable[[str, tuple[int, int]], None] | None = None
_cache_hint: str | None = None
_cache_origin: tuple[int, int] | None = None
_last_origin: tuple[int, int] | None = None
_last_origin_hint: str | None = None
_origin_mono: float = 0.0
_queued_source: object | None = None
_queue_id: int | None = None
_last_frame_key: object | None = None
_last_focus_source: object | None = None
_monitors_cache: list[MonitorGeom] | None = None
_last_refresh_mono: float = 0.0
# W0 peek 不得连发 AT-SPI；focus warm / arm 之间至少隔这么久。
_REFRESH_MIN_S: Final = 0.04


@dataclass(frozen=True)
class MonitorGeom:
    x: int
    y: int
    w: int
    h: int
    primary: bool = False


def _env_disabled() -> bool:
    raw = (os.environ.get("AURI_ATSPI") or "").strip().lower()
    return raw in ("0", "false", "off", "no")


def client_app_hint(client: str) -> str | None:
    """``gtk3-im:gnome-terminal-server`` → ``gnome-terminal-server``；无冒号则整段。"""
    name = (client or "").strip()
    if not name or name.lower() in ("gnome-shell", "fake"):
        return None
    if ":" in name:
        name = name.split(":", 1)[1].strip()
    return name or None


def _load_atspi():
    global _atspi, _init_failed, _disabled
    if _disabled or _env_disabled():
        _disabled = True
        return None
    if _atspi is not None or _init_failed:
        return _atspi
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        Atspi.init()
        _atspi = Atspi
        logger.info("AT-SPI ready for relative caret resolution")
    except Exception:
        _init_failed = True
        logger.exception("AT-SPI unavailable; relative caret stays on session HUD")
        _atspi = None
    return _atspi


def warmup_atspi() -> bool:
    """服务空闲时预热 Atspi.init，并注册焦点单点监听。"""
    if _env_disabled():
        logger.info("AT-SPI disabled via AURI_ATSPI")
        return False
    if _load_atspi() is None:
        return False
    _install_focus_listener()
    return True


def list_monitors() -> list[MonitorGeom]:
    """Gdk 显示器几何（与 XWayland 根坐标一致）。"""
    global _monitors_cache
    if _monitors_cache is not None:
        return list(_monitors_cache)
    try:
        import gi

        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk

        display = Gdk.Display.get_default()
        if display is None:
            Gdk.init([])
            display = Gdk.Display.get_default()
        if display is None:
            return []
        out: list[MonitorGeom] = []
        primary = display.get_primary_monitor()
        for i in range(display.get_n_monitors()):
            mon = display.get_monitor(i)
            g = mon.get_geometry()
            out.append(
                MonitorGeom(
                    int(g.x),
                    int(g.y),
                    int(g.width),
                    int(g.height),
                    primary=mon is primary or bool(mon.is_primary()),
                )
            )
        _monitors_cache = out
        return list(out)
    except Exception:
        logger.debug("Gdk monitors unavailable", exc_info=True)
        return []


def infer_monitor(
    frame_w: int,
    frame_h: int,
    monitors: Sequence[MonitorGeom] | None = None,
    pointer: tuple[int, int] | None = None,
) -> MonitorGeom | None:
    """用顶层窗口尺寸（±slack）匹配显示器；多候选时优先指针所在屏。

    对不上任何一块屏时返回 ``None``（整桌面矩形不能拿来加某一块屏的原点）。
    """
    mons = list(monitors) if monitors is not None else list_monitors()
    if not mons:
        return None
    sized = [
        m
        for m in mons
        if frame_w <= m.w + _OVERSIZE_PX
        and frame_h <= m.h + _OVERSIZE_PX
        and abs(m.w - frame_w) <= _SIZE_SLACK_W
        and abs(m.h - frame_h) <= _SIZE_SLACK_H
    ]
    if not sized:
        return None
    if pointer is not None:
        px, py = pointer
        on = [m for m in sized if m.x <= px < m.x + m.w and m.y <= py < m.y + m.h]
        if on:
            return on[0]
    if len(sized) == 1:
        return sized[0]
    for m in sized:
        if m.primary:
            return m
    return sized[0]


def _usable_pointer(pt: tuple[int, int] | None) -> tuple[int, int] | None:
    """Wayland 上 Gdk 座的 ``(0,0)`` 是假读数，不能用来选屏。"""
    if pt is None or pt == (0, 0):
        return None
    return int(pt[0]), int(pt[1])


def _gdk_pointer() -> tuple[int, int] | None:
    try:
        import gi

        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk

        display = Gdk.Display.get_default()
        if display is None:
            return None
        seat = display.get_default_seat()
        if seat is None:
            return None
        pointer = seat.get_pointer()
        if pointer is None:
            return None
        _screen, x, y, _mask = pointer.get_position()
        return int(x), int(y)
    except Exception:
        return None


_pointer_cache: tuple[int, int] | None = None
_pointer_cache_mono: float = 0.0
_POINTER_TTL_S: Final = 1.0


def _pointer_root() -> tuple[int, int] | None:
    """当前指针的根坐标（选屏用）。

    先认 Gdk；``(0,0)`` 视为不可用。再认 X11 根指针（短 TTL），避免每次
    focus warm 都打一次 ``xdotool``。
    """
    global _pointer_cache, _pointer_cache_mono
    usable = _usable_pointer(_gdk_pointer())
    if usable is not None:
        return usable
    now = time.monotonic()
    if _pointer_cache is not None and (now - _pointer_cache_mono) <= _POINTER_TTL_S:
        return _pointer_cache
    try:
        from auri.adapters.pointer_geometry import compositor_pointer_logical

        got = compositor_pointer_logical()
    except Exception:
        logger.debug("compositor pointer failed", exc_info=True)
        got = None
    _pointer_cache = got
    _pointer_cache_mono = now
    return got


def globalize_xy(
    x: int,
    y: int,
    *,
    frame_w: int,
    frame_h: int,
    monitors: Sequence[MonitorGeom] | None = None,
    pointer: tuple[int, int] | None = None,
) -> tuple[int, int]:
    """把 AT-SPI 屏内坐标平移到 X11 根坐标。"""
    mons = list(monitors) if monitors is not None else list_monitors()
    mon = infer_monitor(frame_w, frame_h, mons, pointer)
    # 尺寸对不上任何一块屏时保持原坐标。鼠标常留在另一块屏，不能拿来改原点。
    if mon is None and len(mons) == 1:
        mon = mons[0]
    if mon is None:
        return x, y
    # 若坐标已落在所推断显示器上，视为已是全局（少见的真·全局 SCREEN）。
    if mon.x <= x < mon.x + mon.w and mon.y <= y < mon.y + mon.h:
        return x, y
    return mon.x + x, mon.y + y


def _monitor_containing(
    point: tuple[int, int] | None, monitors: Sequence[MonitorGeom]
) -> MonitorGeom | None:
    if point is None:
        return None
    px, py = point
    for mon in monitors:
        if mon.x <= px < mon.x + mon.w and mon.y <= py < mon.y + mon.h:
            return mon
    return None


def spans_desktop(w: int, h: int, monitors: Sequence[MonitorGeom]) -> bool:
    """宽或高超过每一块物理屏：这是桌面/根节点，不是应用窗口。"""
    if not monitors:
        return False
    widest = max(m.w for m in monitors)
    tallest = max(m.h for m in monitors)
    return w > widest + _SIZE_SLACK_W or h > tallest + _SIZE_SLACK_H


def _valid_extents(x: int, y: int, w: int, h: int) -> bool:
    if w <= 0 or h <= 0:
        return False
    if x == -1 and y == -1:
        return False
    return True


def _find_frame(acc):
    """向上找到 role=frame 的顶层窗口。"""
    p = acc
    for _ in range(12):
        if p is None:
            return None
        try:
            role = (p.get_role_name() or "").lower()
        except Exception:
            role = ""
        if role == "frame":
            return p
        try:
            p = p.get_parent()
        except Exception:
            return None
    return None


def _norm_token(s: str) -> str:
    return "".join(ch for ch in s.lower() if ch.isalnum())


def _app_matches(app_name: str, hint: str) -> bool:
    a, h = app_name.lower(), hint.lower()
    if not a or not h:
        return False
    if h in a or a in h:
        return True
    return _norm_token(h) in _norm_token(a) or _norm_token(a) in _norm_token(h)


def _extents(Atspi, acc) -> tuple[int, int, int, int] | None:
    try:
        rect = acc.get_extents(Atspi.CoordType.SCREEN)
    except Exception:
        return None
    if rect is None:
        return None
    x, y, w, h = int(rect.x), int(rect.y), int(rect.width), int(rect.height)
    if not _valid_extents(x, y, w, h):
        return None
    return x, y, w, h


def _frame_key(acc: object) -> object:
    try:
        ident = acc.get_accessible_id()  # type: ignore[attr-defined]
    except Exception:
        ident = None
    return ident or id(acc)


def _frame_area(Atspi, win: object) -> int:
    ext = _extents(Atspi, win)
    if ext is None:
        return 0
    return max(0, int(ext[2]) * int(ext[3]))


def _pick_toplevel_frame(Atspi, app: object) -> object | None:
    """在应用直接子级中选顶层窗：优先 ACTIVE/FOCUSED，再取面积最大（避开小对话框）。"""
    try:
        n_win = int(app.get_child_count() or 0)  # type: ignore[attr-defined]
    except Exception:
        n_win = 0
    frames: list[object] = []
    for j in range(min(n_win, 16)):
        try:
            win = app.get_child_at_index(j)  # type: ignore[attr-defined]
        except Exception:  # noqa: S112 - AT-SPI 子节点可能在枚举期间失效，跳过该节点继续枚举
            continue
        if win is None:
            continue
        try:
            role = (win.get_role_name() or "").lower()
        except Exception:
            role = ""
        if role not in ("frame", "window", "dialog"):
            continue
        frames.append(win)
    if not frames:
        return None
    active = [w for w in frames if _frame_is_active(Atspi, w)]
    pool = active or frames
    return max(pool, key=lambda w: _frame_area(Atspi, w))


def _strip_frame(w: int, h: int) -> bool:
    """标题条、气泡、候选条。高不到一个正常顶层窗。"""
    return h < _MIN_WINDOW_H or w <= 0 or h <= 0


def _undersized_frame(w: int, h: int, monitors: Sequence[MonitorGeom]) -> bool:
    """远小于任一块物理屏：多半是对话框/气泡，不是主编辑窗。"""
    if _strip_frame(w, h):
        return True
    if not monitors or w <= 0 or h <= 0:
        return False
    sw = min(m.w for m in monitors)
    sh = min(m.h for m in monitors)
    return w < int(sw * 0.4) and h < int(sh * 0.4)


def _origin_from_extents(
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    monitors: Sequence[MonitorGeom],
    pointer: tuple[int, int] | None,
) -> tuple[int, int] | None:
    if _strip_frame(w, h):
        logger.info(
            "AT-SPI frame is a strip raw=(%d,%d %dx%d); not a window origin",
            x,
            y,
            w,
            h,
        )
        return None
    if spans_desktop(w, h, monitors):
        logger.info(
            "AT-SPI frame spans the desktop raw=(%d,%d %dx%d); not a window origin",
            x,
            y,
            w,
            h,
        )
        return None
    gx, gy = globalize_xy(
        x, y, frame_w=w, frame_h=h, monitors=monitors, pointer=pointer
    )
    # 尺寸对不上屏时仍用这份原点。GNOME 上窗口被挪走之后的根坐标
    # 由 CaretRoot 提供，这里不再叠合成器 frame rect。
    logger.info(
        "AT-SPI frame extents raw=(%d,%d %dx%d) origin=(%d,%d) pointer=%s",
        x,
        y,
        w,
        h,
        gx,
        gy,
        pointer,
    )
    return gx, gy


def read_frame_origin(acc: object) -> tuple[int, int] | None:
    """父链上的顶级 frame，一次 SCREEN extents。不访问子节点。

    若焦点落在过小的对话框上，改取同一 application 下面积最大的顶层窗。
    """
    Atspi = _atspi if _atspi is not None else _load_atspi()
    if Atspi is None or acc is None:
        return None
    frame = _find_frame(acc) or acc
    ext = _extents(Atspi, frame)
    if ext is None:
        return None
    x, y, w, h = ext
    monitors = list_monitors()
    pointer = _pointer_root()
    if _undersized_frame(w, h, monitors):
        try:
            app = acc.get_application()  # type: ignore[attr-defined]
        except Exception:
            app = None
        if app is not None:
            larger = _pick_toplevel_frame(Atspi, app)
            if larger is not None and larger is not frame:
                alt = _extents(Atspi, larger)
                if alt is not None and _frame_area(Atspi, larger) > w * h:
                    logger.info(
                        "AT-SPI focus frame undersized %dx%d; using largest toplevel %dx%d",
                        w,
                        h,
                        alt[2],
                        alt[3],
                    )
                    x, y, w, h = alt
                    frame = larger
    return _origin_from_extents(x, y, w, h, monitors=monitors, pointer=pointer)


def _publish(origin: tuple[int, int]) -> None:
    global _cache_hint, _cache_origin
    hint = client_app_hint(_bound_client)
    if hint is None:
        return
    _cache_hint = hint
    _cache_origin = origin
    age_ms = (
        int(round((time.monotonic() - _origin_mono) * 1000.0)) if _origin_mono else -1
    )
    logger.info(
        "ORIGIN_READY client=%r hint=%r origin=%s focus_pair_age_ms=%d",
        _bound_client,
        hint,
        origin,
        age_ms,
    )
    cb = _on_origin
    if cb is not None:
        try:
            cb(_bound_client, origin)
        except Exception:
            logger.exception("AT-SPI origin callback failed")


def _remember(origin: tuple[int, int]) -> None:
    """写入 Origin。后一次真实窗口读数覆盖前一次。

    不能把右缘气泡的非零坐标留住、再丢掉主窗 ``(0,0)``：相对光标加上那条
    气泡会跨进旁边的屏幕。
    """
    global _last_origin, _last_origin_hint, _origin_mono
    hint = client_app_hint(_bound_client)
    _last_origin = origin
    _last_origin_hint = hint
    _origin_mono = time.monotonic()
    _publish(origin)


def _flush_source() -> bool:
    """idle：把排队的焦点对象收成一次 extents。返回 False 以卸下 idle。"""
    global _queue_id, _queued_source, _last_frame_key, _last_focus_source
    from auri.adapters.caret_root import bus_owned

    _queue_id = None
    source = _queued_source
    _queued_source = None
    # Shell 切换输入源时在主线程同步等 CreateEngine。此时再向 Shell 要
    # extents 会互相等待，直到 AT-SPI 超时（实测约 2.3s）。总线已负责定位时不读。
    if source is None or _env_disabled() or bus_owned():
        return False
    _last_focus_source = source
    frame = _find_frame(source) or source
    key = _frame_key(frame)
    # 同一个 frame 被拖到另一块屏后 id 不变。必须重读 extents，
    # 不能把上次的原点再发出去。
    origin = read_frame_origin(source)
    if origin is None:
        logger.info("AT-SPI focused frame has no extents")
        return False
    _last_frame_key = key
    _remember(origin)
    return False


def _schedule_source(source: object) -> None:
    global _queued_source, _queue_id
    from auri.adapters.caret_root import bus_owned

    if bus_owned():
        return
    _queued_source = source
    if _queue_id is not None:
        return
    try:
        from gi.repository import GLib

        _queue_id = int(GLib.idle_add(_flush_source))
    except Exception:
        logger.debug(
            "AT-SPI idle schedule failed; reading extents inline", exc_info=True
        )
        _flush_source()


_NOT_AN_APP = frozenset({"gnome-shell", "fake", "bwrap", "flatpak", "snap"})
_focused_image: str | None = None
_focused_mono: float = 0.0
_focused_app_listener: Callable[[str], None] | None = None
_FOCUS_APP_FRESH_S: Final = 1.0


def focused_app_image() -> str | None:
    """Executable name of the window AT-SPI last focused, if it is still fresh."""
    if _focused_image is None:
        return None
    if (time.monotonic() - _focused_mono) > _FOCUS_APP_FRESH_S:
        return None
    return _focused_image


def set_focused_app_listener(listener: Callable[[str], None] | None) -> None:
    """Called when the focused window's application changes. Not the key path."""
    global _focused_app_listener
    _focused_app_listener = listener


def clear_focused_app_listener(listener: Callable[[str], None]) -> None:
    """Drop the listener only if it is still ours (multi-engine safe)."""
    global _focused_app_listener
    if _focused_app_listener is listener:
        _focused_app_listener = None


def _exe_name(pid: int) -> str | None:
    try:
        exe = os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return None
    base = os.path.basename(exe)
    if base.endswith(" (deleted)"):
        base = base[: -len(" (deleted)")]
    return base or None


def _application_image(source: object) -> str | None:
    try:
        app: Any = source.get_application()  # type: ignore[attr-defined]
    except Exception:
        app = None
    target: Any = app if app is not None else source
    pid = 0
    try:
        pid = int(target.get_process_id() or 0)
    except Exception:
        pid = 0
    if pid > 0:
        image = _exe_name(pid)
        if image and image.lower() not in _NOT_AN_APP:
            return image
    try:
        name = str(target.get_name() or "").strip()
    except Exception:
        name = ""
    if name and name.lower() not in _NOT_AN_APP:
        return name
    return None


def _remember_focused_app(source: object) -> None:
    global _focused_image, _focused_mono
    image = _application_image(source)
    if not image:
        return
    changed = image != _focused_image
    _focused_image = image
    _focused_mono = time.monotonic()
    if changed and _focused_app_listener is not None:
        try:
            _focused_app_listener(image)
        except Exception:
            logger.exception("focused application listener failed")


def _on_focus_event(event: object) -> None:
    try:
        et = str(getattr(event, "type", "") or "")
        if et.endswith("focused") and int(getattr(event, "detail1", 1) or 0) == 0:
            return
        source = getattr(event, "source", None)
    except Exception:
        logger.debug("AT-SPI focus event ignored", exc_info=True)
        return
    if source is None:
        return
    from auri.adapters.caret_root import bus_owned

    if bus_owned():
        return
    _remember_focused_app(source)
    _schedule_source(source)


def _install_focus_listener() -> None:
    global _listener
    if _listener is not None or _atspi is None:
        return
    try:

        def _cb(event: object, *_user: object) -> None:
            _on_focus_event(event)

        listener = _atspi.EventListener.new(_cb, None)
        for name in ("object:state-changed:focused", "window:activate"):
            listener.register(name)
        _listener = listener
        logger.info("AT-SPI focus listener registered (window extents only)")
    except Exception:
        logger.exception("AT-SPI focus listener failed")


def _frame_is_active(Atspi, acc: object) -> bool:
    try:
        st = acc.get_state_set()  # type: ignore[attr-defined]
    except Exception:
        return False
    if st is None:
        return False
    return bool(
        st.contains(Atspi.StateType.ACTIVE) or st.contains(Atspi.StateType.FOCUSED)
    )


def lookup_app_window_origin(client: str) -> tuple[int, int] | None:
    """桌面下列出应用，只读其直接子窗口。不进入窗口内部控件。"""
    hint = client_app_hint(client)
    Atspi = _atspi if _atspi is not None else _load_atspi()
    if hint is None or Atspi is None or not hasattr(Atspi, "get_desktop"):
        return None
    try:
        desktop = Atspi.get_desktop(0)
    except Exception:
        logger.debug("AT-SPI desktop unavailable", exc_info=True)
        return None
    if desktop is None:
        return None
    try:
        n_apps = int(desktop.get_child_count() or 0)
    except Exception:
        return None
    matched = False
    for i in range(n_apps):
        try:
            app = desktop.get_child_at_index(i)
        except Exception:  # noqa: S112 - AT-SPI 子节点可能在枚举期间失效，跳过该节点继续枚举
            continue
        if app is None:
            continue
        try:
            name = app.get_name() or ""
        except Exception:
            name = ""
        if not _app_matches(name, hint):
            continue
        matched = True
        chosen = _pick_toplevel_frame(Atspi, app)
        if chosen is None:
            logger.info("AT-SPI application %r has no top-level frame", name)
            return None
        return read_frame_origin(chosen)
    if not matched:
        logger.info("AT-SPI desktop has no application matching %r", hint)
    return None


def _schedule_app_sniff() -> None:
    """排队一次应用窗 sniff。

    不得在 ``_atspi is None`` 时直接放弃：服务 warmup 也是 idle，FocusIn 常更早到达。
    在本 idle 内再 ``_load_atspi()``（避免 FocusIn 同步 init 卡住按键路径）。
    """
    client = _bound_client

    def _run() -> bool:
        if client != _bound_client or _env_disabled():
            return False
        Atspi = _load_atspi()
        if Atspi is None or not hasattr(Atspi, "get_desktop"):
            return False
        try:
            origin = lookup_app_window_origin(client)
        except Exception:
            logger.exception("AT-SPI window lookup failed for %r", client)
            return False
        if origin is not None and client == _bound_client:
            _remember(origin)
        return False

    try:
        from gi.repository import GLib

        # 高于默认 idle，尽量赶在首次 present / W0 预算前完成。
        GLib.idle_add(_run, priority=GLib.PRIORITY_HIGH_IDLE)
    except Exception:
        logger.debug("AT-SPI focus lookup schedule failed", exc_info=True)
        _run()


def note_focus(
    client: str, on_origin: Callable[[str, tuple[int, int]], None] | None = None
) -> None:
    """IBus FocusIn：绑定客户端，并在空闲时只读该应用的顶层窗口。

    相对 caret 宿主（gtk/xim/qt 等带应用 hint 的 client）一律调度 sniff；
    无 hint 的 shell/fake 跳过。
    """
    global _bound_client, _on_origin, _cache_hint, _cache_origin, _last_refresh_mono
    from auri.adapters.caret_root import bus_owned

    _bound_client = client or ""
    _on_origin = on_origin
    _cache_hint = None
    _cache_origin = None
    _last_refresh_mono = 0.0
    if bus_owned():
        logger.debug("note_focus skip sniff: caret root bus owns relative placement")
        return
    hint = client_app_hint(_bound_client)
    if hint is None:
        logger.debug("note_focus skip sniff: no app hint for %r", client)
        return
    logger.debug("note_focus client=%r hint=%r; schedule sniff", client, hint)
    # 不把上一块屏的原点立刻再发出去。窗口刚拖走时，第一次组合会把它锁死。
    # 空闲 sniff / 焦点重读拿到当前 extents 后再写入。
    _schedule_app_sniff()


def peek_cached_origin(
    client: str, *, now: float | None = None
) -> tuple[int, int] | None:
    """只读焦点缓存。``now`` 保留给旧调用方，不触发总线。"""
    del now
    return resolve_surface_origin(client)


def resolve_surface_origin(
    client: str, *, now: float | None = None, bypass_cache: bool = False
) -> tuple[int, int] | None:
    """当前焦点窗口原点。只读缓存，绝不遍历桌面树。"""
    del now, bypass_cache
    hint = client_app_hint(client)
    if hint is None or _cache_hint != hint or _cache_origin is None:
        return None
    return _cache_origin


def _source_matches_hint(source: object, hint: str) -> bool:
    """焦点对象是否属于当前 IBus client；防止切应用后误用旧 frame 原点。"""
    try:
        app = source.get_application()  # type: ignore[attr-defined]
    except Exception:
        return True
    if app is None:
        return True
    try:
        name = app.get_name() or ""
    except Exception:
        return True
    if not name:
        return True
    return _app_matches(name, hint)


def refresh_focus_origin(client: str) -> tuple[int, int] | None:
    """对 ``_last_focus_source`` 再读 frame（父链 + 最大 toplevel）。

    通常不枚举桌面树；仅在首次 FocusIn 还没有 focus source、或切应用后
    source 属于旧 app 时，做一次冷查找补齐 Origin。供 focus warm / W0
    **arm 一次**（非 16 ms peek）。窗口拖到另一块屏后 accessible id 不变，
    不能把搬动前的缓存直接交出去。``CaretRoot`` 有 owner 时只读缓存。
    """
    global _bound_client, _last_frame_key, _last_refresh_mono
    from auri.adapters.caret_root import bus_owned

    hint = client_app_hint(client)
    if hint is None or bus_owned():
        return resolve_surface_origin(client) if hint is not None else None
    cached = resolve_surface_origin(client)
    if _env_disabled():
        return cached
    # 首次 FocusIn（或切应用后焦点源还是旧 app）没有可重读的 focus source。
    # 此时 idle sniff 可能晚于首次 W0；在 focus warm 里做一次冷查找，
    # 让首个相对 caret 在 present 前就有 Origin。
    if _last_focus_source is None or not _source_matches_hint(_last_focus_source, hint):
        if cached is not None:
            return cached
        # focus warm 与 W0 arm 各至多一次；cold miss 不套 40ms 限频，
        # 否则第一次 FocusIn 的同步查找失败后，W0 arm 会被立刻限掉。
        origin = lookup_app_window_origin(client)
        if origin is not None:
            if not _bound_client:
                _bound_client = client
            _remember(origin)
            logger.info("ORIGIN_COLD client=%r origin=%s", client, origin)
        return origin
    bound_hint = client_app_hint(_bound_client) if _bound_client else None
    if bound_hint is not None and bound_hint != hint:
        return None
    now = time.monotonic()
    if _last_refresh_mono and (now - _last_refresh_mono) < _REFRESH_MIN_S:
        return cached
    Atspi = _atspi if _atspi is not None else _load_atspi()
    if Atspi is None:
        return cached
    _last_refresh_mono = now
    origin = read_frame_origin(_last_focus_source)
    if origin is None:
        return cached
    if not _bound_client:
        _bound_client = client
    _last_frame_key = _frame_key(_find_frame(_last_focus_source) or _last_focus_source)
    _remember(origin)
    logger.info(
        "ORIGIN_REFRESH client=%r origin=%s (focus frame re-read)",
        client,
        origin,
    )
    return origin


def _looks_like_caret_box(w: int, h: int, monitors: Sequence[MonitorGeom]) -> bool:
    """排除整页 document / 小弹层；只要像插入符/字符框的小矩形。"""
    if h <= 0 or w < 0:
        return False
    if h > 96 or w > 256:
        return False
    if monitors and any(w >= int(m.w * 0.5) and h >= int(m.h * 0.2) for m in monitors):
        return False
    return True


def _character_caret_extents(Atspi, acc: object) -> tuple[int, int, int, int] | None:
    """Text 接口插入符处字符框；GTK4 Wayland 常抛错 → None。"""
    try:
        off = int(acc.get_caret_offset())  # type: ignore[attr-defined]
    except Exception:
        return None
    for candidate in (off, max(0, off - 1), 0):
        try:
            rect = acc.get_character_extents(candidate, Atspi.CoordType.SCREEN)  # type: ignore[attr-defined]
        except Exception:  # noqa: S112 - AT-SPI 子节点可能在枚举期间失效，跳过该节点继续枚举
            continue
        if rect is None:
            continue
        x, y, w, h = int(rect.x), int(rect.y), int(rect.width), int(rect.height)
        if not _valid_extents(x, y, w, h):
            continue
        return x, y, w, h
    return None


def _accept_caret_fallback(
    x: int,
    y: int,
    w: int,
    h: int,
    *,
    monitors: Sequence[MonitorGeom],
) -> tuple[int, int, int, int] | None:
    if spans_desktop(w, h, monitors) or not _looks_like_caret_box(w, h, monitors):
        logger.debug(
            "AT-SPI caret candidate raw=(%d,%d %dx%d) not caret-like; skip",
            x,
            y,
            w,
            h,
        )
        return None
    if any(m.x <= x < m.x + m.w and m.y <= y < m.y + m.h for m in monitors):
        # 与 Origin 同一条拒收：Wayland 小弹层 SCREEN 原点常假 (0,0)。
        if (x, y) == (0, 0) and _undersized_frame(w, h, monitors):
            logger.info(
                "AT-SPI reject caret fallback (0,0) undersized %dx%d",
                w,
                h,
            )
            return None
        return x, y, w, h
    pointer = _pointer_root()
    gx, gy = globalize_xy(
        x, y, frame_w=w, frame_h=h, monitors=monitors, pointer=pointer
    )
    if (gx, gy) == (0, 0) and _undersized_frame(w, h, monitors):
        return None
    return gx, gy, w, h


def resolve_caret_rect(
    client: str, *, now: float | None = None, bypass_cache: bool = False
) -> tuple[int, int, int, int] | None:
    """焦点插入符 / 字符框的 SCREEN 根坐标。

    优先 Text ``get_character_extents``；否则仅接受**像插入符**的控件
    extents（排除整页 text view 与 Wayland ``(0,0)`` 小弹层）。
    """
    del now, bypass_cache
    hint = client_app_hint(client)
    if hint is None or _last_focus_source is None:
        return None
    Atspi = _atspi if _atspi is not None else _load_atspi()
    if Atspi is None:
        return None
    monitors = list_monitors()
    acc = _last_focus_source
    for label, ext in (
        ("character", _character_caret_extents(Atspi, acc)),
        ("component", _extents(Atspi, acc)),
    ):
        if ext is None:
            continue
        x, y, w, h = ext
        accepted = _accept_caret_fallback(x, y, w, h, monitors=monitors)
        if accepted is None:
            continue
        ax, ay, aw, ah = accepted
        logger.info(
            "AT-SPI focus caret %s raw=(%d,%d %dx%d) as absolute fallback",
            label,
            ax,
            ay,
            aw,
            ah,
        )
        return accepted
    return None


def relative_to_root(
    rel_x: int, rel_y: int, rel_w: int, rel_h: int, origin: tuple[int, int]
) -> tuple[int, int, int, int]:
    return origin[0] + rel_x, origin[1] + rel_y, rel_w, rel_h


def clear_origin_cache() -> None:
    """丢掉已绑定的窗口原点。不取消焦点监听，也不忘记刚刚读到的 extents。"""
    global _cache_hint, _cache_origin
    _cache_hint = None
    _cache_origin = None
