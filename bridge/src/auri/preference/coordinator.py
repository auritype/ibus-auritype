"""偏好设置持久化协调器：脏键增量 Patch、防抖合并、自产写盘回声抑制与目录监视。"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from copy import deepcopy
from pathlib import Path

from auri.infra.logger import get_logger
from auri.preference.user_config import (
    Prefs,
    file_stat_signature,
    load_prefs,
    overlay_watch_matches,
    resolve_config_target,
    save_prefs_patch_with_stat,
    user_config_path,
)

try:
    from gi.repository import Gio, GLib
except ImportError:  # pragma: no cover
    Gio = None
    GLib = None

logger = get_logger(__name__)

DEBOUNCE_WRITE_MS = 300
MONITOR_DEBOUNCE_MS = 150


def _default_schedule(delay_ms: int, callback: Callable[[], bool]) -> int:
    if GLib is None:
        callback()
        return 0
    return int(GLib.timeout_add(delay_ms, callback))


def _default_remove(source_id: int) -> None:
    if GLib is not None and source_id:
        GLib.source_remove(source_id)


class PrefsCoordinator:
    """管理设置窗口进程内的 Prefs 状态、防抖落盘与外部变更同步。"""

    def __init__(
        self,
        path: Path | None = None,
        *,
        schedule_timeout: Callable[[int, Callable[[], bool]], int] = _default_schedule,
        remove_timeout: Callable[[int], None] = _default_remove,
        watch_disk: bool = True,
    ) -> None:
        self.path: Path = path or user_config_path()
        self.prefs: Prefs = load_prefs(self.path)
        self._schedule_timeout = schedule_timeout
        self._remove_timeout = remove_timeout
        self._pending_dirty: set[str] = set()
        self._flush_source_id: int = 0
        self._reload_source_id: int = 0
        self._last_self_stat: tuple[int, int, int, int] | None = file_stat_signature(
            self.path
        )
        self._listeners: list[Callable[[Prefs], None]] = []
        self._monitor: object | None = None
        self._closed: bool = False
        if watch_disk:
            self._arm_directory_monitor()

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def pending_dirty(self) -> frozenset[str]:
        return frozenset(self._pending_dirty)

    def subscribe(self, listener: Callable[[Prefs], None]) -> None:
        self._listeners.append(listener)

    def commit_immediate(self, dirty_fields: Iterable[str]) -> None:
        """离散控件（SwitchRow / ComboRow / 快捷键）即时增量落盘。"""
        if self._closed:
            return
        self._pending_dirty.update(dirty_fields)
        self.flush_pending()

    def commit_debounced(
        self, dirty_fields: Iterable[str], delay_ms: int = DEBOUNCE_WRITE_MS
    ) -> None:
        """连续输入控件（EntryRow / SpinRow）防抖合并落盘，避免每键双 fsync。"""
        if self._closed:
            return
        self._pending_dirty.update(dirty_fields)
        if not self._pending_dirty:
            return
        if self._flush_source_id:
            self._remove_timeout(self._flush_source_id)
            self._flush_source_id = 0
        self._flush_source_id = self._schedule_timeout(delay_ms, self._on_flush_timeout)

    def _on_flush_timeout(self) -> bool:
        self._flush_source_id = 0
        self.flush_pending()
        return False

    def flush_pending(self) -> bool:
        """同步将当前挂起的脏字段增量写入磁盘，并在锁内获取精确 fstat 指纹。"""
        if self._flush_source_id:
            self._remove_timeout(self._flush_source_id)
            self._flush_source_id = 0
        if not self._pending_dirty:
            return False
        dirty = set(self._pending_dirty)
        self._pending_dirty.clear()
        _saved_path, sig = save_prefs_patch_with_stat(self.prefs, dirty, self.path)
        self._last_self_stat = sig
        return True

    def handle_external_change_now(self) -> bool:
        """处理一次外部配置文件变更；若指纹等于本进程最近一次写盘则直接抑制。"""
        if self._closed:
            return False
        current_stat = file_stat_signature(self.path)
        if current_stat is not None and current_stat == self._last_self_stat:
            return False
        fresh = load_prefs(self.path)
        # 保留当前尚未防抖落盘的内存编辑值，绝不冲掉用户正在敲击的字段
        for field_name in self._pending_dirty:
            setattr(fresh, field_name, deepcopy(getattr(self.prefs, field_name)))
        self.prefs = fresh
        self._last_self_stat = current_stat
        for listener in list(self._listeners):
            listener(self.prefs)
        return True

    def shutdown(self) -> None:
        """窗口关闭 / 应用退出时：先同步刷入未落盘输入，再取消目录监视与定时器。"""
        if self._closed:
            return
        try:
            self.flush_pending()
        except Exception:
            logger.exception("failed to flush pending preferences on shutdown")
        self._closed = True
        if self._reload_source_id:
            self._remove_timeout(self._reload_source_id)
            self._reload_source_id = 0
        if self._monitor is not None:
            cancel = getattr(self._monitor, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:
                    logger.debug("cancel setup config monitor failed", exc_info=True)
            self._monitor = None
        self._listeners.clear()

    def _arm_directory_monitor(self) -> None:
        if Gio is None:
            return
        try:
            real_target = resolve_config_target(self.path)
            real_target.parent.mkdir(parents=True, exist_ok=True)
            self._watched_filename = real_target.name
            flags = Gio.FileMonitorFlags.NONE
            watch_moves = getattr(Gio.FileMonitorFlags, "WATCH_MOVES", None)
            if watch_moves is not None:
                flags |= watch_moves
            gfile = Gio.File.new_for_path(str(real_target.parent))
            monitor = gfile.monitor_directory(flags, None)
            monitor.connect("changed", self._on_dir_changed)
            self._monitor = monitor
        except OSError:
            logger.debug("setup config directory monitor unavailable", exc_info=True)

    def _on_dir_changed(
        self, _monitor: object, gfile: object, other: object, event: object
    ) -> None:
        if self._closed or Gio is None:
            return
        skip = {
            Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,
            Gio.FileMonitorEvent.PRE_UNMOUNT,
            Gio.FileMonitorEvent.UNMOUNTED,
        }
        if event in skip:
            return
        paths = [
            getattr(gfile, "get_path", lambda: None)() if gfile is not None else None,
            getattr(other, "get_path", lambda: None)() if other is not None else None,
        ]
        watched_name = getattr(self, "_watched_filename", self.path.name)
        if not overlay_watch_matches(paths, watched_name):
            return
        if self._reload_source_id:
            self._remove_timeout(self._reload_source_id)
        self._reload_source_id = self._schedule_timeout(
            MONITOR_DEBOUNCE_MS, self._on_reload_timeout
        )

    def _on_reload_timeout(self) -> bool:
        self._reload_source_id = 0
        self.handle_external_change_now()
        return False
