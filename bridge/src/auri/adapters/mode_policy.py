"""Share Chinese/English the way the desktop already shares input sources.

GNOME ``per-window`` and IBus ``use-global-engine`` are read on the Gio loop.
A failed read stays shared. The key path does not talk to D-Bus or the disk.
"""

from __future__ import annotations

import os
from pathlib import Path

from auri.infra.logger import get_logger

try:
    from gi.repository import GLib  # type: ignore[attr-defined]
except ImportError:
    GLib = None

try:
    from gi.repository import Gio  # type: ignore[attr-defined]
except ImportError:
    Gio = None

from auri.abi.types import safe_auri_output
from auri.adapters.atspi_geometry import client_app_hint

logger = get_logger(__name__)

SCOPE_SHARED = 0
SCOPE_PER_APP = 1

_IBUS_SCHEMA = "org.freedesktop.ibus.general"
_IBUS_KEY = "use-global-engine"
_GNOME_SCHEMA = "org.gnome.desktop.input-sources"
_GNOME_KEY = "per-window"


def scope_from_readings(
    use_global_engine: bool | None, per_window: bool | None
) -> int:
    """``None`` means that setting could not be read.

    Both unreadable stays shared. A per-window desktop, or IBus not using one
    global engine, remembers the mode per application.
    """
    if use_global_engine is None and per_window is None:
        return SCOPE_SHARED
    if per_window is True or use_global_engine is False:
        return SCOPE_PER_APP
    return SCOPE_SHARED


def app_id_from_client(client: str) -> str | None:
    """Window app id from an IBus client name.

    ``gnome-shell`` without a window id is not an application.
    """
    return client_app_hint(client)


_NOT_AN_APP = frozenset({"gnome-shell", "fake", "bwrap", "flatpak", "snap"})


def identity_for_focus(
    client: str, window_app_id: str | None, *, anchored: bool = False
) -> str | None:
    """Application key for this focus.

    A real IBus client wins. ``gnome-shell`` / ``fake`` / empty right after
    that client are only the coordinate-space echo: when ``anchored`` is set
    they must not replace the application, even if another window is still
    reported as focused. Later, with the anchor released, the same
    placeholder uses the focused window.
    """
    hinted = client_app_hint(client)
    if hinted:
        return hinted
    if anchored:
        return None
    window = (window_app_id or "").strip()
    if window and window.lower() not in _NOT_AN_APP:
        return window
    return None


def app_identity_dirs() -> tuple[Path, Path]:
    system = Path("/usr/share/auritype/config/app-identity.d")
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        root = Path(xdg)
    else:
        root = Path.home() / ".config"
    return system, root / "auritype" / "app-identity.d"


def _read_bool(schema: str, key: str) -> bool | None:
    if Gio is None:
        return None
    try:
        settings = Gio.Settings.new(schema)
        return bool(settings.get_boolean(key))
    except Exception:
        return None


class ModePolicyMonitor:
    """Watch the framework switches and the identity drop-in directories."""

    def __init__(self, session, renderer, properties):
        self._session = session
        self._renderer = renderer
        self._properties = properties
        self._settings: list = []
        self._monitors: list = []
        self._reload_timeout = 0
        self._unreadable_logged = False
        self._logged_scope: int | None = None
        self._arm_settings()
        self._arm_dirs()
        self.apply()

    def cancel(self) -> None:
        if GLib is not None and self._reload_timeout:
            GLib.source_remove(self._reload_timeout)
            self._reload_timeout = 0
        for monitor in self._monitors:
            try:
                monitor.cancel()
            except Exception:
                pass
        self._monitors.clear()
        self._settings.clear()

    def apply(self) -> None:
        use_global = _read_bool(_IBUS_SCHEMA, _IBUS_KEY)
        per_window = _read_bool(_GNOME_SCHEMA, _GNOME_KEY)
        if use_global is None and per_window is None:
            if not self._unreadable_logged:
                logger.info("input-mode share policy unreadable; staying shared")
                self._unreadable_logged = True
        else:
            self._unreadable_logged = False
        scope = scope_from_readings(use_global, per_window)
        self._session.queue_or_execute(self._send_scope, scope)

    def _on_settings_changed(self, _settings, _key) -> None:
        self.apply()

    def _arm_settings(self) -> None:
        if Gio is None:
            return
        for schema in (_IBUS_SCHEMA, _GNOME_SCHEMA):
            try:
                settings = Gio.Settings.new(schema)
            except Exception:
                continue
            settings.connect("changed", self._on_settings_changed)
            self._settings.append(settings)

    def _arm_dirs(self) -> None:
        if Gio is None:
            return
        system, user = app_identity_dirs()
        try:
            user.mkdir(parents=True, exist_ok=True)
        except Exception:
            logger.exception("app identity user directory was not created")
        for path in (system, user):
            if not path.is_dir():
                continue
            try:
                gfile = Gio.File.new_for_path(str(path))
                monitor = gfile.monitor_directory(Gio.FileMonitorFlags.NONE, None)
                monitor.connect("changed", self._on_dir_changed)
                self._monitors.append(monitor)
            except Exception:
                logger.exception("app identity directory monitor not started: %s", path)

    def _on_dir_changed(self, _monitor, gfile, _other, _event) -> None:
        name = ""
        if gfile is not None:
            base = getattr(gfile, "get_basename", None)
            if base is not None:
                name = base() or ""
        if name and not name.endswith(".toml"):
            return
        if GLib is None:
            self._session.queue_or_execute(self._send_reload)
            return
        if self._reload_timeout:
            GLib.source_remove(self._reload_timeout)
        self._reload_timeout = GLib.timeout_add(150, self._flush_reload)

    def _flush_reload(self):
        self._reload_timeout = 0
        self._session.queue_or_execute(self._send_reload)
        return False

    def _send_reload(self) -> None:
        with self._session.process_lock("app-identity"):
            self._session.reload_app_identity_raw()

    def _send_scope(self, scope: int) -> None:
        if scope != self._logged_scope:
            logger.info(
                "input-mode share policy scope=%s",
                "per-app" if scope == SCOPE_PER_APP else "shared",
            )
            self._logged_scope = scope
        with self._session.process_lock("mode-scope"):
            self._session.clear_callback_refs()
            out = self._session.set_mode_scope_raw(scope)
            if out is None:
                return
            with safe_auri_output(out) as frame:
                contents = frame.contents
                previous = getattr(self._properties, "last_mode", None)
                changed = previous is not None and contents.mode != previous
                self._renderer.apply_observation_frame(
                    contents,
                    report_presented=changed,
                    replace_projection=changed,
                )
                self._properties.render(
                    contents.mode, getattr(contents, "lock_obs", 0)
                )
