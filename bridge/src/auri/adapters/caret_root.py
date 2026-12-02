"""GNOME Shell 扩展推来的舞台光标（ADR-0006）。

总线名存在时，相对光标的根坐标只来自这里，不再加 AT-SPI 原点。
单元测试注入缓存，不连接会话总线。

数据生命周期（Bridge 进程）::

    _cache          当前代舞台根矩形；写=publish(信号|RestoreLastCaret)；
                    清=clear_all(focus token 变)|clear_generation(hide)
    _listener       单槽 → 当前 Presenter._on_caret_root；dispose 时 detach
    Ext.lastCarets  不在本模块；RestoreLastCaret 只同步读入 _cache

调用链（切回缺光标）::

    present → _arm_w0 → _try_finish_w0?
           → _try_restore_last_caret → restore_last_caret → Ext.RestoreLastCaret
           → publish(notify=False) → _try_finish_w0 → ANCHOR_LOCKED
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sys
from collections.abc import Callable, Mapping

logger = logging.getLogger(__name__)

BUS_NAME = "com.auritype.CaretRoot"
OBJECT_PATH = "/com/auritype/CaretRoot"
IFACE = "com.auritype.CaretRoot"
EXTENSION_UUID = "auritype-window-origin@auritype"
SHELL_BUS = "org.gnome.Shell.Extensions"
SHELL_PATH = "/org/gnome/Shell/Extensions"
SHELL_IFACE = "org.gnome.Shell.Extensions"
SHELL_SETTINGS_SCHEMA = "org.gnome.shell"
ENABLED_EXTENSIONS_KEY = "enabled-extensions"
DISABLED_EXTENSIONS_KEY = "disabled-extensions"
CARET_ROOT_WAIT_MS = 300
# Shell 在登录时会忙几十到几百毫秒。200ms 的同步调用会在名字还没人占用时失败，
# 以前失败一次就不再试，于是每次重启都起不来。
ENABLE_DBUS_TIMEOUT_MS = 5000
ENABLE_RETRY_MS = 2000
ENABLE_RETRY_LIMIT = 30
ENABLE_FALSE_LIMIT = 3
# 与扩展 StageCaret 的 flags bit0 一致：矩形可能已经是舞台坐标。
STAGE_MAY_BE_GLOBAL = 1

_cache: tuple[int, int, int, int, int] | None = None
_owned: bool | None = None
_owned_override: bool | None = None
_listener: Callable[[], None] | None = None
_watch_installed = False
_stage_override: Callable[..., tuple[int, int, int, int] | None] | None = None
_restore_override: Callable[[], tuple[int, int, int, int, int] | None] | None = None
_stage_failed = False
_restore_failed = False
_session_bus = None  # 缓存会话总线，避免每次 StageCaret/RestoreLastCaret 都 bus_get_sync
_enable_timer = 0
_enable_tries = 0
_enable_shell_tries = 0
_enable_false = 0
_enable_inflight = False
_enable_settled = False
_enable_persisted = False
_persist_logged = False
_extensions_disabled_logged = False
_shell_watch_armed = False


def set_owned_for_tests(owned: bool | None) -> None:
    """``None`` 恢复默认：测试进程视为总线上没有 owner。"""
    global _owned_override
    _owned_override = owned


def set_stage_caret_for_tests(
    fn: Callable[..., tuple[int, int, int, int] | None] | None,
) -> None:
    """测试注入 ``StageCaret``。``None`` 表示不调用 Shell。"""
    global _stage_override
    _stage_override = fn


def set_restore_last_caret_for_tests(
    fn: Callable[[], tuple[int, int, int, int, int] | None] | None,
) -> None:
    """测试注入 ``RestoreLastCaret``。返回 ``(generation, x, y, w, h)`` 或 ``None``。"""
    global _restore_override
    _restore_override = fn


def bus_owned() -> bool:
    if _owned_override is not None:
        return _owned_override
    if "unittest" in sys.modules:
        return False
    return _owned is True


def cached_generation() -> int | None:
    if _cache is None:
        return None
    return _cache[0]


def cached_rect() -> tuple[int, int, int, int] | None:
    if _cache is None:
        return None
    return _cache[1], _cache[2], _cache[3], _cache[4]


def publish(
    generation: int, x: int, y: int, w: int, h: int, *, notify: bool = True
) -> None:
    """记下一代根光标。更旧的代次丢弃。

    ``notify=False``：只写缓存（供 RestoreLastCaret 同步路径），避免 call_sync
    栈上重入 Presenter。
    """
    global _cache
    generation = int(generation)
    if _cache is not None and generation < _cache[0]:
        return
    _cache = (generation, int(x), int(y), int(w), int(h))
    if notify:
        _notify()


def clear_generation(generation: int | None) -> None:
    """只丢掉这一代。``None`` 或更晚的缓存保持不动。"""
    global _cache
    if generation is None or _cache is None:
        return
    if _cache[0] == int(generation):
        _cache = None


def _get_session_bus():
    """懒缓存会话总线；失败时丢弃缓存以便下次重试。"""
    global _session_bus
    if _session_bus is not None:
        return _session_bus
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio  # type: ignore[attr-defined]
    except Exception:
        logger.debug("caret root gio unavailable", exc_info=True)
        return None
    try:
        _session_bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception:
        logger.debug("session bus unavailable", exc_info=True)
        _session_bus = None
        return None
    return _session_bus


def _reset_session_bus() -> None:
    global _session_bus
    _session_bus = None


def stage_caret(
    x: int, y: int, w: int, h: int, *, may_be_global: bool
) -> tuple[int, int, int, int] | None:
    """请 Shell 把矩形换成焦点窗口的舞台坐标。失败则 ``None``，调用方改走缓存或原矩形。"""
    global _stage_failed
    if _stage_override is not None:
        return _stage_override(int(x), int(y), int(w), int(h), may_be_global)
    if "unittest" in sys.modules:
        return None
    try:
        from gi.repository import Gio, GLib  # type: ignore[attr-defined]
    except Exception:
        logger.debug("stage caret gio unavailable", exc_info=True)
        return None
    bus = _get_session_bus()
    if bus is None:
        return None
    flags = STAGE_MAY_BE_GLOBAL if may_be_global else 0
    try:
        reply = bus.call_sync(
            BUS_NAME,
            OBJECT_PATH,
            IFACE,
            "StageCaret",
            GLib.Variant("(iiiiu)", (int(x), int(y), int(w), int(h), flags)),
            GLib.VariantType.new("(iiii)"),
            Gio.DBusCallFlags.NO_AUTO_START,
            100,
            None,
        ).unpack()
    except Exception:
        _reset_session_bus()
        if not _stage_failed:
            _stage_failed = True
            logger.info("stage caret call failed; panel keeps waiting for a pushed caret")
        else:
            logger.debug("stage caret call failed", exc_info=True)
        return None
    try:
        sx, sy, sw, sh = (int(reply[0]), int(reply[1]), int(reply[2]), int(reply[3]))
    except (TypeError, ValueError, IndexError):
        logger.info("stage caret reply is not a rect: %r", reply)
        return None
    logger.info(
        "STAGE_CARET (%d,%d %dx%d) -> (%d,%d %dx%d) may_be_global=%s",
        int(x),
        int(y),
        int(w),
        int(h),
        sx,
        sy,
        sw,
        sh,
        may_be_global,
    )
    return sx, sy, sw, sh


def restore_last_caret() -> tuple[int, int, int, int] | None:
    """请扩展按焦点窗口 ``lastCarets`` 同步返回舞台光标（切回恢复）。

    成功则 ``publish(notify=False)`` 并返回矩形；无记忆/失败返回 ``None``。
    扩展不发 ``CaretRoot`` 信号，避免 ``call_sync`` 重入主循环。
    """
    global _restore_failed
    if _restore_override is not None:
        got = _restore_override()
        if got is None:
            return None
        generation, x, y, w, h = got
        publish(int(generation), int(x), int(y), int(w), int(h), notify=False)
        return int(x), int(y), int(w), int(h)
    if "unittest" in sys.modules:
        return None
    try:
        from gi.repository import Gio, GLib  # type: ignore[attr-defined]
    except Exception:
        logger.debug("restore last caret gio unavailable", exc_info=True)
        return None
    bus = _get_session_bus()
    if bus is None:
        return None
    try:
        reply = bus.call_sync(
            BUS_NAME,
            OBJECT_PATH,
            IFACE,
            "RestoreLastCaret",
            None,
            GLib.VariantType.new("(buiiii)"),
            Gio.DBusCallFlags.NO_AUTO_START,
            100,
            None,
        ).unpack()
    except Exception:
        _reset_session_bus()
        if not _restore_failed:
            _restore_failed = True
            logger.info("restore last caret call failed; waiting for caret or HUD")
        else:
            logger.debug("restore last caret call failed", exc_info=True)
        return None
    try:
        ok, generation, x, y, w, h = (
            bool(reply[0]),
            int(reply[1]),
            int(reply[2]),
            int(reply[3]),
            int(reply[4]),
            int(reply[5]),
        )
    except (TypeError, ValueError, IndexError):
        logger.info("restore last caret reply bad: %r", reply)
        return None
    if not ok:
        logger.debug("RESTORE_LAST_CARET miss gen=%d", generation)
        return None
    # notify=False：调用方紧接着 _try_finish_w0，避免 publish→listener 与 W0 重入。
    publish(generation, x, y, w, h, notify=False)
    logger.info(
        "RESTORE_LAST_CARET gen=%d rect=(%d,%d %dx%d)",
        generation,
        x,
        y,
        w,
        h,
    )
    return x, y, w, h


def clear_all() -> None:
    """焦点切换：全部代次作废。"""
    global _cache
    _cache = None


def attach(listener: Callable[[], None]) -> None:
    """注册当前 Presenter 的 CaretRoot 回调（进程内单槽，后写覆盖）。"""
    global _listener
    _listener = listener
    ensure_watching()


def _same_listener(a: object, b: object) -> bool:
    """bound method 每次取属性都是新对象，需按 ``__self__``/``__func__`` 比较。"""
    if a is b:
        return True
    if a is None or b is None:
        return False
    return (
        getattr(a, "__self__", None) is getattr(b, "__self__", None)
        and getattr(a, "__func__", a) is getattr(b, "__func__", b)
    )


def detach(listener: Callable[[], None] | None = None) -> None:
    """引擎销毁时摘掉回调，避免指向已死 Presenter。

    传入 listener 时仅当仍是当前槽才清（后创建的 Presenter 不被先销毁的盖掉）。
    """
    global _listener
    if listener is None or _same_listener(_listener, listener):
        _listener = None


def _notify() -> None:
    if _listener is None:
        return
    try:
        _listener()
    except Exception:
        logger.debug("caret root listener failed", exc_info=True)


def ensure_watching() -> None:
    global _watch_installed
    if _watch_installed or "unittest" in sys.modules:
        return
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio  # type: ignore[attr-defined]
    except Exception:
        logger.debug("caret root watch unavailable", exc_info=True)
        return
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception:
        logger.debug("session bus unavailable for caret root", exc_info=True)
        return
    bus.signal_subscribe(
        "org.freedesktop.DBus",
        "org.freedesktop.DBus",
        "NameOwnerChanged",
        "/org/freedesktop/DBus",
        BUS_NAME,
        Gio.DBusSignalFlags.NONE,
        _on_owner,
    )
    bus.signal_subscribe(
        BUS_NAME,
        IFACE,
        "CaretRoot",
        OBJECT_PATH,
        None,
        Gio.DBusSignalFlags.NONE,
        _on_caret,
    )
    bus.signal_subscribe(
        BUS_NAME,
        IFACE,
        "CaretRootClear",
        OBJECT_PATH,
        None,
        Gio.DBusSignalFlags.NONE,
        _on_clear,
    )
    _watch_installed = True
    _refresh_owner(bus)


def _refresh_owner(bus) -> None:
    global _owned
    try:
        from gi.repository import GLib  # type: ignore[attr-defined]
        from gi.repository import Gio  # type: ignore[attr-defined]

        owned = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (BUS_NAME,)),
            GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NONE,
            20,
            None,
        ).unpack()[0]
    except Exception:
        logger.debug("caret root name owner check failed", exc_info=True)
        _owned = False
        return
    _owned = bool(owned)
    if _owned:
        logger.info("caret root bus is owned")
        _stop_enable_retries()
    else:
        _ensure_extension_enable(bus)


def _is_gnome_session(environ: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    desk = f"{env.get('XDG_CURRENT_DESKTOP', '')}:{env.get('XDG_SESSION_DESKTOP', '')}".lower()
    # Ubuntu 会话的 XDG_SESSION_DESKTOP 常常只有 ubuntu，没有 GNOME 这几个字母。
    return "gnome" in desk or "ubuntu" in desk


def gnome_caret_target(environ: Mapping[str, str], *, shell_owned: bool) -> str:
    """决定这一拍要不要碰 GNOME 扩展。

    返回 ``now``（写入启用列表，Shell 已在则立刻启用）、``wait``（桌面还未知，
    等 ``org.gnome.Shell.Extensions`` 出现）或 ``skip``（明确是别的桌面）。

    ibus-daemon 经常比 gnome-session 导入 ``XDG_CURRENT_DESKTOP`` 更早。
    变量为空不能当成「不是 GNOME」：那样每次登录都在 Shell 起来之前失败一次，
    重启后总线名仍然没人占用。Shell 已经在总线上时，即使变量还是空的也可以启用。
    """
    if shell_owned or _is_gnome_session(environ):
        return "now"
    desk = f"{environ.get('XDG_CURRENT_DESKTOP', '')}:{environ.get('XDG_SESSION_DESKTOP', '')}"
    if any(part.strip() for part in desk.split(":")):
        return "skip"
    return "wait"


def extension_lists_for_enable(
    enabled: list[str],
    disabled: list[str],
    uuid: str,
) -> tuple[list[str], list[str], bool]:
    """得到 ``gnome-extensions enable`` 会写下的两份列表。

    仍留在 ``disabled-extensions`` 里的 uuid，Shell 视为关闭。
    """
    new_enabled = list(enabled)
    new_disabled = list(disabled)
    changed = False
    if uuid not in new_enabled:
        new_enabled.append(uuid)
        changed = True
    if uuid in new_disabled:
        new_disabled = [item for item in new_disabled if item != uuid]
        changed = True
    return new_enabled, new_disabled, changed


def apply_enabled_extension(settings, uuid: str) -> bool:
    """把 uuid 写入 enabled-extensions，并从 disabled-extensions 去掉。

    列表有变化时返回 True。已经启用则返回 False。
    """
    enabled = [str(item) for item in settings.get_strv(ENABLED_EXTENSIONS_KEY)]
    disabled = [str(item) for item in settings.get_strv(DISABLED_EXTENSIONS_KEY)]
    new_enabled, new_disabled, changed = extension_lists_for_enable(enabled, disabled, uuid)
    if not changed:
        return False
    if new_enabled != enabled:
        settings.set_strv(ENABLED_EXTENSIONS_KEY, new_enabled)
    if new_disabled != disabled:
        settings.set_strv(DISABLED_EXTENSIONS_KEY, new_disabled)
    return True


def plan_gnome_caret_enable(
    *,
    shell_owned: bool,
    environ: Mapping[str, str],
    installed: bool,
    settled: bool,
) -> str:
    """一拍的动作：``skip``、``wait``、``persist`` 或 ``enable``。

    ``enable`` 含写入启用列表。``persist`` 只写入，等 Shell 起来再调用。
    失败不得结束这一次会话里的后续尝试：ibus 进程活得比 Shell 长，
    第一次调用经常发生在 ``org.gnome.Shell.Extensions`` 出现之前。
    """
    if settled or not installed:
        return "skip"
    target = gnome_caret_target(environ, shell_owned=shell_owned)
    if target == "skip":
        return "skip"
    if target == "wait":
        return "wait"
    if shell_owned:
        return "enable"
    return "persist"


def extension_search_dirs(home: Path | None = None) -> tuple[Path, ...]:
    user_home = Path.home() if home is None else home
    return (
        user_home / ".local" / "share" / "gnome-shell" / "extensions" / EXTENSION_UUID,
        Path("/usr/share/gnome-shell/extensions") / EXTENSION_UUID,
        Path("/usr/local/share/gnome-shell/extensions") / EXTENSION_UUID,
    )


def extension_installed(home: Path | None = None) -> Path | None:
    for folder in extension_search_dirs(home):
        if (folder / "extension.js").is_file() and (folder / "metadata.json").is_file():
            return folder
    return None


def _name_owned(bus, name: str) -> bool:
    try:
        from gi.repository import GLib, Gio  # type: ignore[attr-defined]

        owned = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (name,)),
            GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NO_AUTO_START,
            200,
            None,
        ).unpack()[0]
    except Exception:
        logger.debug("name owner check failed for %s", name, exc_info=True)
        return False
    return bool(owned)


def _open_shell_settings():
    try:
        from gi.repository import Gio  # type: ignore[attr-defined]

        source = Gio.SettingsSchemaSource.get_default()
        if source is None or source.lookup(SHELL_SETTINGS_SCHEMA, True) is None:
            return None
        return Gio.Settings.new(SHELL_SETTINGS_SCHEMA)
    except Exception:
        logger.debug("org.gnome.shell settings unavailable", exc_info=True)
        return None


def _persist_shell_extension() -> None:
    """把扩展记进用户的 enabled-extensions。

    Shell 只在登录时扫描扩展目录，并且只启用这份列表里的 uuid。
    ``EnableExtension`` 在 Shell 还没起来时会失败；列表先写上，下次登录
    Shell 自己就会加载。当前登录里 Shell 已经扫描过时，改这份键也会立刻启用。
    """
    global _enable_persisted, _persist_logged, _extensions_disabled_logged
    if _enable_persisted:
        return
    settings = _open_shell_settings()
    if settings is None:
        return
    if not _extensions_disabled_logged:
        try:
            locked = bool(settings.get_boolean("disable-user-extensions"))
        except Exception:
            locked = False
        if locked:
            _extensions_disabled_logged = True
            logger.info(
                "org.gnome.shell disable-user-extensions is true; "
                "GNOME Shell will not load %s until extensions are allowed",
                EXTENSION_UUID,
            )
    try:
        changed = apply_enabled_extension(settings, EXTENSION_UUID)
    except Exception:
        if not _persist_logged:
            _persist_logged = True
            logger.info("could not write org.gnome.shell enabled-extensions", exc_info=True)
        return
    _enable_persisted = True
    if changed:
        logger.info("added %s to org.gnome.shell enabled-extensions", EXTENSION_UUID)


def _stop_enable_retries() -> None:
    global _enable_timer
    timer = _enable_timer
    _enable_timer = 0
    if not timer:
        return
    try:
        from gi.repository import GLib  # type: ignore[attr-defined]

        GLib.source_remove(timer)
    except Exception:
        logger.debug("failed to remove extension enable timer", exc_info=True)


def _on_enable_extension(*args) -> None:
    global _enable_inflight, _enable_settled, _enable_false
    _enable_inflight = False
    if len(args) < 2:
        logger.debug("unexpected EnableExtension callback arity %s", len(args))
        return
    bus, result = args[0], args[1]
    try:
        ok = bool(bus.call_finish(result).unpack()[0])
    except Exception:
        logger.debug("gnome-shell EnableExtension call failed", exc_info=True)
        return
    if ok or bus_owned():
        logger.info("enabled GNOME Shell extension %s", EXTENSION_UUID)
        _enable_settled = True
        _stop_enable_retries()
        return
    _enable_false += 1
    if _enable_false < ENABLE_FALSE_LIMIT:
        logger.debug("EnableExtension returned false (%s)", _enable_false)
        return
    logger.info(
        "GNOME Shell extension %s is installed; please log out and log back in once so Shell can load it",
        EXTENSION_UUID,
    )
    _enable_settled = True
    _stop_enable_retries()


def _call_enable_extension(bus) -> None:
    global _enable_inflight
    if _enable_inflight or _enable_settled or bus_owned():
        return
    try:
        from gi.repository import GLib, Gio  # type: ignore[attr-defined]

        _enable_inflight = True
        bus.call(
            SHELL_BUS,
            SHELL_PATH,
            SHELL_IFACE,
            "EnableExtension",
            GLib.Variant("(s)", (EXTENSION_UUID,)),
            GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NO_AUTO_START,
            ENABLE_DBUS_TIMEOUT_MS,
            None,
            _on_enable_extension,
        )
    except Exception:
        _enable_inflight = False
        logger.debug("gnome-shell EnableExtension call failed", exc_info=True)


def _on_shell_owner(conn, _sender, _path, _iface, _signal, params) -> None:
    _name, _old, new = params.unpack()
    if not new or _enable_settled or bus_owned():
        return
    _ensure_extension_enable(conn, shell_owned=True)


def _arm_enable_retries(bus) -> None:
    global _enable_timer, _shell_watch_armed
    if not _shell_watch_armed:
        try:
            from gi.repository import Gio  # type: ignore[attr-defined]

            bus.signal_subscribe(
                "org.freedesktop.DBus",
                "org.freedesktop.DBus",
                "NameOwnerChanged",
                "/org/freedesktop/DBus",
                SHELL_BUS,
                Gio.DBusSignalFlags.NONE,
                _on_shell_owner,
            )
            _shell_watch_armed = True
        except Exception:
            logger.debug("shell name watch failed", exc_info=True)
    if _enable_timer or _enable_settled:
        return
    try:
        from gi.repository import GLib  # type: ignore[attr-defined]

        _enable_timer = int(GLib.timeout_add(ENABLE_RETRY_MS, _retry_extension_enable, bus))
    except Exception:
        logger.debug("extension enable retry was not scheduled", exc_info=True)


def _give_up_enable_retries(shell_seen: bool) -> bool:
    global _enable_timer
    if shell_seen or _enable_persisted or _is_gnome_session():
        logger.info(
            "GNOME caret extension %s is still not owned; "
            "log out once if this login installed the files",
            EXTENSION_UUID,
        )
    else:
        logger.debug("stopped waiting for GNOME Shell to enable %s", EXTENSION_UUID)
    _enable_timer = 0
    return False


def _retry_extension_enable(bus) -> bool:
    """Shell 还没出现时最多等 ``ENABLE_RETRY_LIMIT`` 拍。

    出现之后另计失败次数。登录前期的等待不能把 Shell 起来后的那几次调用预算吃光。
    """
    global _enable_tries, _enable_shell_tries, _enable_timer
    if _enable_settled or bus_owned():
        _enable_timer = 0
        return False
    if _enable_inflight:
        return True
    shell_owned = _name_owned(bus, SHELL_BUS)
    if shell_owned:
        _enable_shell_tries += 1
        if _enable_shell_tries > ENABLE_FALSE_LIMIT + 2:
            return _give_up_enable_retries(True)
    else:
        _enable_tries += 1
        if _enable_tries > ENABLE_RETRY_LIMIT:
            return _give_up_enable_retries(False)
    _ensure_extension_enable(bus, shell_owned=shell_owned)
    if _enable_settled:
        _enable_timer = 0
        return False
    return True


def _ensure_extension_enable(bus, *, shell_owned: bool | None = None) -> None:
    """请当前用户会话启用光标扩展，并在 Shell 晚到时继续试。

    系统目录里的扩展不会因为装进 ``/usr/share`` 就自动运行。Shell 只加载
    ``org.gnome.shell enabled-extensions`` 里的 uuid。以前只在进程启动时
    同步调用一次 ``EnableExtension``，超时 200ms，失败就记住不再试。
    ibus 几乎总是比 Shell 更早占上会话总线，所以重启之后总线名一直没人占用，
    直到有人手敲 ``gnome-extensions enable``。
    """
    if "unittest" in sys.modules or _enable_settled:
        return
    installed = extension_installed() is not None
    if shell_owned is None:
        shell_owned = _name_owned(bus, SHELL_BUS)
    action = plan_gnome_caret_enable(
        shell_owned=shell_owned,
        environ=os.environ,
        installed=installed,
        settled=_enable_settled,
    )
    if action == "skip":
        return
    if action in ("persist", "enable"):
        _persist_shell_extension()
    if action == "enable":
        _call_enable_extension(bus)
    _arm_enable_retries(bus)


def _on_owner(_conn, _sender, _path, _iface, _signal, params) -> None:
    global _owned
    _name, _old, new = params.unpack()
    _owned = bool(new)
    if _owned:
        _stop_enable_retries()
    else:
        clear_all()
    logger.info("caret root owner now %s", "present" if _owned else "absent")


def _on_caret(_conn, _sender, _path, _iface, _signal, params) -> None:
    generation, x, y, w, h = params.unpack()
    publish(generation, x, y, w, h)


def _on_clear(_conn, _sender, _path, _iface, _signal, params) -> None:
    (generation,) = params.unpack()
    clear_generation(generation)
