"""config_monitor.py — Gio/config filesystem watch + stat-keyed prefs cache."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gi.repository import GLib

try:
    from gi.repository import Gio
except ImportError:
    Gio = None

from auri.abi.types import safe_auri_output
from auri.infra.logger import get_logger
from auri.panel import protocol as panel_proto
from auri.preference import user_config as uc

logger = get_logger(__name__)

_PrefsCacheEntry = tuple[str, tuple[int, int, int, int] | None, uc.Prefs]
_PREFS_CACHE: _PrefsCacheEntry | None = None


def invalidate_prefs_cache() -> None:
    """清空进程内 Prefs 缓存，强制下次读取按最新 stat 重新加载。"""
    global _PREFS_CACHE
    _PREFS_CACHE = None


def cached_prefs(path: Path | None = None) -> uc.Prefs:
    """按文件 (dev, ino, mtime_ns, size) 指纹缓存 Prefs，热路径避免重复 open/read/parse。"""
    global _PREFS_CACHE
    target = path or uc.user_config_path()
    key = str(target)
    sig = uc.file_stat_signature(target)
    entry = _PREFS_CACHE
    if entry is not None and entry[0] == key and entry[1] == sig:
        return entry[2]
    prefs = uc.load_prefs(target)
    # 读取期间若发生并发替换，以读完后的当前指纹为准。
    post_sig = uc.file_stat_signature(target)
    _PREFS_CACHE = (key, post_sig, prefs)
    return prefs


def panel_style_pref() -> panel_proto.Style:
    """候选面板样式（presentation only，不进 CoreConfig）。"""
    try:
        prefs = cached_prefs()
        font = getattr(prefs, "font", None)
    except Exception:
        return panel_proto.Style()
    families = (font.family,) if font and font.family else ()
    fallback = tuple(font.fallback) if font else ()
    return panel_proto.Style(
        families=families,
        fallback=fallback,
        size=float(font.size) if font else 16.0,
        weight=int(font.weight) if font else 400,
        italic=bool(font.italic) if font else False,
        line_height=float(font.line_height) if font else 1.2,
        letter_spacing=float(font.letter_spacing) if font else 0.0,
        color=font.color if font else None,
        scale_with_system=bool(font.scale_with_system) if font else True,
    )


def _gio_watch_flags() -> Any:
    if Gio is None:
        return 0
    flags = Gio.FileMonitorFlags.NONE
    watch_moves = getattr(Gio.FileMonitorFlags, "WATCH_MOVES", None)
    if watch_moves is not None:
        flags |= watch_moves
    return flags


def _gio_path(gfile: object) -> str | None:
    if gfile is None:
        return None
    getter = getattr(gfile, "get_path", None)
    if getter is None:
        return None
    result = getter()
    return str(result) if result is not None else None


def _gio_overlay_event(
    event: object, gfile: object, other: object, filename: str
) -> bool:
    if Gio is None:
        return False
    # 注意：不得跳过 ATTRIBUTE_CHANGED —— _touch_user_config(os.utime) 仅产生该事件，
    # 用于唤醒引擎消费个性化与词典 inbox 队列；overlay_watch_matches 已过滤临时文件。
    skip = {
        Gio.FileMonitorEvent.PRE_UNMOUNT,
        Gio.FileMonitorEvent.UNMOUNTED,
    }
    if event in skip:
        return False
    return uc.overlay_watch_matches([_gio_path(gfile), _gio_path(other)], filename)


class IBusConfigMonitor:
    """Arms Gio directory monitors for user config + inbox; debounce reload."""

    def __init__(self, engine: object, session: object, renderer: object) -> None:
        self._engine = engine
        self._session = session
        self._renderer = renderer
        self._config_monitor: Any = None
        self._inbox_monitor: Any = None
        self._watched_inbox_dir: Path | None = None
        self._config_reload_timeout = 0
        self._arm_config_monitor()
        self._arm_inbox_monitor()

    def cancel(self) -> None:
        if self._config_reload_timeout:
            GLib.source_remove(self._config_reload_timeout)
            self._config_reload_timeout = 0
        if self._config_monitor is not None:
            try:
                self._config_monitor.cancel()
            except Exception:
                logger.debug("cancel config monitor failed", exc_info=True)
            self._config_monitor = None
        if self._inbox_monitor is not None:
            try:
                self._inbox_monitor.cancel()
            except Exception:
                logger.debug("cancel inbox monitor failed", exc_info=True)
            self._inbox_monitor = None
        self._watched_inbox_dir = None

    def _arm_config_monitor(self) -> None:
        if Gio is None:
            return
        try:
            path = uc.resolve_config_target(uc.user_config_path())
            path.parent.mkdir(parents=True, exist_ok=True)
            self._watched_config_name = path.name
            gfile = Gio.File.new_for_path(str(path.parent))
            self._config_monitor = gfile.monitor_directory(_gio_watch_flags(), None)
            self._config_monitor.connect("changed", self._on_config_dir_changed)
        except Exception:
            logger.exception("config directory monitor not started")

    def _arm_inbox_monitor(self) -> None:
        if Gio is None:
            return
        try:
            directory = uc.inbox_dir()
            if self._inbox_monitor is not None and self._watched_inbox_dir == directory:
                return
            if self._inbox_monitor is not None:
                try:
                    self._inbox_monitor.cancel()
                except Exception:
                    pass
                self._inbox_monitor = None
            uc.restrict_private_data_dir(directory.parent)
            uc.restrict_private_data_dir(directory)
            gfile = Gio.File.new_for_path(str(directory))
            self._inbox_monitor = gfile.monitor_directory(_gio_watch_flags(), None)
            self._inbox_monitor.connect("changed", self._on_inbox_dir_changed)
            self._watched_inbox_dir = directory
        except Exception:
            logger.exception("userdict directory monitor not started")

    def _on_config_dir_changed(
        self, _monitor: object, gfile: object, other: object, event: object
    ) -> None:
        target_name = getattr(self, "_watched_config_name", uc.USER_CONFIG_FILE_NAME)
        if not _gio_overlay_event(event, gfile, other, target_name):
            return
        self._schedule_config_reload()

    def _on_inbox_dir_changed(
        self, _monitor: object, gfile: object, other: object, event: object
    ) -> None:
        name = Path(_gio_path(other) or _gio_path(gfile) or "").name
        if not name.endswith(uc.INBOX_REQUEST_SUFFIX) or name.startswith("."):
            return
        self._schedule_config_reload()

    def _schedule_config_reload(self) -> None:
        if self._config_reload_timeout:
            GLib.source_remove(self._config_reload_timeout)
        self._config_reload_timeout = GLib.timeout_add(150, self._flush_config_reload)

    def _flush_config_reload(self) -> bool:
        self._config_reload_timeout = 0
        invalidate_prefs_cache()
        self._arm_inbox_monitor()
        self._renderer.refresh_panel_style()  # type: ignore[attr-defined]
        self._session.queue_or_execute(self._send_reload_config)  # type: ignore[attr-defined]
        return False

    def _send_reload_config(self) -> None:
        with self._session.process_lock("reload_config"):  # type: ignore[attr-defined]
            self._session.clear_callback_refs()  # type: ignore[attr-defined]
            out = self._session.reload_config_raw()  # type: ignore[attr-defined]
            with safe_auri_output(out) as frame:
                self._renderer.apply_input_frame(frame.contents)  # type: ignore[attr-defined]
