"""Java/XIM 链路诊断。``--repair-xim`` 只启用用户单元，不改 IDE 配置。"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import cast
from pathlib import Path

from auri.adapters.caret_root import (
    BUS_NAME as CARET_BUS_NAME,
    OBJECT_PATH as CARET_OBJECT_PATH,
    EXTENSION_UUID,
    extension_installed,
)
from auri.infra.identity import PINYIN_ENGINE_NAME, WUBI_ENGINE_NAME
from auri.xim_bridge import SYNC_ENV, XIM_SERVERS, ibus_daemon_running, selection_owner

WL_TOOLKIT_LINE = "-Dawt.toolkit.name=WLToolkit"
UNIT_NAME = "auritype-xim.service"
SYSTEM_UNIT = Path("/usr/lib/systemd/user") / UNIT_NAME
SYSTEM_EXT_DIR = Path("/usr/share/gnome-shell/extensions") / EXTENSION_UUID


@dataclass
class XimReport:
    session_type: str
    desktop: str
    engine: str
    display: str
    xmodifiers: str
    bridge_pid: int | None
    bridge_sync: bool
    owner: int | None
    daemon_up: bool
    jetbrains: tuple[Path, ...]
    caret_ext_path: Path | None = None
    caret_bus_owned: bool = False
    caret_health: tuple[bool, bool, bool, str, int, str] | None = None


def _process_name_pid(name: str) -> int | None:
    proc = Path("/proc")
    try:
        entries = list(proc.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        argv0 = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
        if Path(argv0).name == name:
            return int(entry.name)
    return None


def bridge_has_sync(pid: int | None) -> bool:
    if pid is None:
        return False
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return False
    for item in raw.split(b"\0"):
        if item == f"{SYNC_ENV}=1".encode():
            return True
    return False


def current_engine(run=None) -> str:
    if run is None:
        try:
            out = subprocess.run(
                ["ibus", "engine"],  # noqa: S607 - ibus 按 PATH 解析
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return (out.stdout or "").strip()
    return run()


def jetbrains_vmoptions(root: Path | None = None) -> tuple[Path, ...]:
    base = root if root is not None else Path.home() / ".config" / "JetBrains"
    if not base.is_dir():
        return ()
    found: list[Path] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        for name in ("idea64.vmoptions", "studio64.vmoptions"):
            path = child / name
            if path.is_file():
                found.append(path)
    return tuple(found)


def collect(
    *,
    environ: dict[str, str] | None = None,
    engine: str | None = None,
    owner: int | None | object = ...,
    jetbrains_root: Path | None = None,
    caret_ext_path: Path | None | object = ...,
    caret_bus_owned: bool | None = None,
    caret_health: tuple[bool, bool, bool, str, int, str] | None | object = ...,
) -> XimReport:
    env = os.environ if environ is None else environ
    pid = _process_name_pid("ibus-x11")
    if owner is ...:
        display = env.get("DISPLAY") or ""
        probed = selection_owner(display) if display else None
    else:
        probed = owner  # type: ignore[assignment]
    ext_path: Path | None = cast(
        "Path | None",
        extension_installed() if caret_ext_path is ... else caret_ext_path,
    )
    bus_ok = (
        _caret_bus_has_owner() if caret_bus_owned is None else bool(caret_bus_owned)
    )
    if caret_health is ...:
        health = _caret_health() if bus_ok else None
    else:
        health = caret_health  # type: ignore[assignment]
    return XimReport(
        session_type=env.get("XDG_SESSION_TYPE") or "",
        desktop=env.get("XDG_CURRENT_DESKTOP") or env.get("XDG_SESSION_DESKTOP") or "",
        engine=current_engine() if engine is None else engine,
        display=env.get("DISPLAY") or "",
        xmodifiers=env.get("XMODIFIERS") or "",
        bridge_pid=pid,
        bridge_sync=bridge_has_sync(pid),
        owner=probed,
        daemon_up=ibus_daemon_running(),
        jetbrains=jetbrains_vmoptions(jetbrains_root),
        caret_ext_path=ext_path,
        caret_bus_owned=bus_ok,
        caret_health=health,
    )


def _caret_bus_has_owner() -> bool:
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import GLib, Gio

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return bool(
            bus.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "NameHasOwner",
                GLib.Variant("(s)", (CARET_BUS_NAME,)),
                GLib.VariantType.new("(b)"),
                Gio.DBusCallFlags.NONE,
                200,
                None,
            ).unpack()[0]
        )
    except Exception:
        return False


def _caret_health() -> tuple[bool, bool, bool, str, int, str] | None:
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import GLib, Gio

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            CARET_BUS_NAME,
            CARET_OBJECT_PATH,
            CARET_BUS_NAME,
            "GetHealth",
            None,
            GLib.VariantType.new("(bbbbsus)"),
            Gio.DBusCallFlags.NO_AUTO_START,
            100,
            None,
        ).unpack()
        return (
            bool(reply[1]),
            bool(reply[2]),
            bool(reply[3]),
            str(reply[4]),
            int(reply[5]),
            str(reply[6]),
        )
    except Exception:
        return None


def render(report: XimReport, *, runtime_full: bool = False) -> str:
    session_ok = report.session_type == "wayland"
    engine_ok = report.engine in (PINYIN_ENGINE_NAME, WUBI_ENGINE_NAME)
    xim_ok = bool(
        report.owner and report.bridge_pid and report.bridge_sync and report.display
    )
    from auri.runtime_bootstrap import (
        format_runtime_report,
        get_runtime,
        reset_runtime_snapshot,
    )

    reset_runtime_snapshot()
    snap = get_runtime(apply_lexicon_env=False)
    lines = [
        f"[{'✓' if session_ok else '!'}] Session Type: {report.session_type or 'unknown'}"
        + (f" ({report.desktop})" if report.desktop else ""),
        f"[{'✓' if engine_ok else '!'}] Core Engine: {report.engine or 'unknown'}",
        format_runtime_report(snap, full=runtime_full),
    ]
    if "gnome" in (report.desktop or "").lower():
        health_ok = report.caret_health is None or (
            report.caret_health[0] and report.caret_health[1]
        )
        caret_ok = bool(report.caret_ext_path and report.caret_bus_owned and health_ok)
        lines.append(
            f"[{'✓' if caret_ok else '!'}] GNOME Caret Extension ({EXTENSION_UUID}):"
        )
        if report.caret_ext_path:
            lines.append(f"    - Installed: {report.caret_ext_path}")
        else:
            lines.append("    - Installed: missing")
        if report.caret_bus_owned:
            lines.append(f"    - Bus '{CARET_BUS_NAME}': owned")
            if report.caret_health is not None:
                mgr, panel, popup, eng, gen, err = report.caret_health
                lines.append(
                    f"    - Shell IBus: manager={'yes' if mgr else 'no'}"
                    f" panel={'attached' if panel else 'detached'}"
                    f" popup={'suppressed' if popup else 'raw'}"
                    f" engine={eng or 'none'} gen={gen}"
                )
                if err:
                    lines.append(f"    - Last Error: {err}")
        elif report.caret_ext_path:
            lines.append(f"    - Bus '{CARET_BUS_NAME}': not owned")
            lines.append(
                "    - Enable it now with `auri-doctor --repair-gnome-caret`. "
                "Shell scans extension directories only at login, so files added during this login still need one log out."
            )
        else:
            lines.append(
                "    - Quick Fix Available: Run `auri-doctor --repair-gnome-caret`"
            )
    lines.extend(
        [
            f"[{'✓' if xim_ok else '!'}] XWayland Subsystem:",
            f"    - DISPLAY: {report.display or 'unset'}"
            + (" (Available)" if report.display else ""),
            f"    - XMODIFIERS: {report.xmodifiers or 'unset'}"
            + (" (Valid)" if report.xmodifiers == "@im=ibus" else ""),
        ]
    )
    if report.bridge_pid and report.bridge_sync:
        lines.append(f"    - {SYNC_ENV}: 1 (set on ibus-x11 pid {report.bridge_pid})")
    elif report.bridge_pid:
        lines.append(f"    - {SYNC_ENV}: missing on ibus-x11 pid {report.bridge_pid}")
    else:
        lines.append(f"    - {SYNC_ENV}: ibus-x11 is not running")
    from auri.preference.user_config import USERDICT_CODE_SPACES, userdict_dir

    lines.append("    - User dictionary partitions:")
    for space in USERDICT_CODE_SPACES:
        partition = userdict_dir(code_space=space)
        marker = "✓" if partition.is_dir() else "·"
        lines.append(f"      [{marker}] {space}: {partition}")
    lines.append("    - XIM Server Status:")
    if report.owner:
        lines.append(f"      [✓] Selection '{XIM_SERVERS}' owner={report.owner}")
    elif report.owner == 0:
        lines.append(f"      [✗] Selection '{XIM_SERVERS}' has NO owner!")
    else:
        lines.append(f"      [✗] Selection '{XIM_SERVERS}' could not be probed")
    if report.bridge_pid:
        lines.append(
            f"      [✓] Process 'ibus-x11' is running (pid {report.bridge_pid})"
        )
    else:
        lines.append("      [✗] Process '/usr/libexec/ibus-x11' is NOT running.")
    if not report.owner or not report.bridge_pid or not report.bridge_sync:
        lines.append(
            "      -> Action: Java/AWT applications (e.g., IntelliJ IDEA) will fail to type Chinese."
        )
        lines.append("      -> Quick Fix Available: Run `auri-doctor --repair-xim`")
    if not report.daemon_up:
        lines.append("      [✗] ibus-daemon is not running")
    if report.jetbrains:
        lines.append("[!] JetBrains VM options (not modified):")
        for path in report.jetbrains:
            text = path.read_text(encoding="utf-8", errors="replace")
            state = "already set" if WL_TOOLKIT_LINE in text else "XWayland"
            lines.append(f"    - {path} ({state})")
        lines.append(
            f"    - Optional: `{WL_TOOLKIT_LINE}` via `auri-doctor --enable-jbr-wayland`"
        )
    return "\n".join(lines) + "\n"


def _dev_exec() -> str | None:
    here = Path(__file__).resolve()
    launcher = here.parents[2] / "bin" / "auritype-xim"
    if launcher.is_file():
        return str(launcher)
    return None


def unit_text(exec_start: str) -> str:
    return f"""[Unit]
Description=AuriType XIM bridge for Java on XWayland
PartOf=graphical-session.target
After=graphical-session.target
ConditionEnvironment=WAYLAND_DISPLAY

[Service]
Type=simple
Environment={SYNC_ENV}=1
PassEnvironment=DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS
ExecStart={exec_start}
Restart=on-failure
RestartSec=2s

[Install]
WantedBy=graphical-session.target
"""


def repair_xim(
    *,
    systemctl=None,
    unit_dir: Path | None = None,
    system_unit: Path | None = None,
) -> int:
    """启用并启动 ``auritype-xim.service``。系统单元缺失时写入用户目录。"""
    system = SYSTEM_UNIT if system_unit is None else system_unit
    dest_dir = (
        unit_dir
        if unit_dir is not None
        else Path.home() / ".config" / "systemd" / "user"
    )
    if unit_dir is None:
        env_dir = Path.home() / ".config" / "environment.d"
        env_dir.mkdir(parents=True, exist_ok=True)
        (env_dir / "50-auritype.conf").write_text(
            "XMODIFIERS=@im=ibus\nGTK_IM_MODULE=ibus\nQT_IM_MODULE=ibus\nIBUS_ENABLE_SYNC_MODE=1\n",
            encoding="utf-8",
        )
    if not system.is_file():
        exec_start = _dev_exec() or "/usr/libexec/auritype-xim"
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / UNIT_NAME).write_text(unit_text(exec_start), encoding="utf-8")
    run = systemctl or _systemctl
    code = run(["daemon-reload"])
    if code != 0:
        return code
    return run(["enable", "--now", UNIT_NAME])


def enable_jbr_wayland(root: Path | None = None) -> int:
    paths = jetbrains_vmoptions(root)
    if not paths:
        print("no JetBrains idea64.vmoptions found", file=sys.stderr)
        return 1
    for path in paths:
        text = path.read_text(encoding="utf-8")
        if WL_TOOLKIT_LINE in text:
            continue
        if text and not text.endswith("\n"):
            text += "\n"
        path.write_text(text + WL_TOOLKIT_LINE + "\n", encoding="utf-8")
        print(f"wrote {WL_TOOLKIT_LINE} to {path}")
    return 0


def _dev_extension_dir() -> Path | None:
    here = Path(__file__).resolve()
    cand = here.parents[2] / "gnome-shell" / EXTENSION_UUID
    if (cand / "extension.js").is_file() and (cand / "metadata.json").is_file():
        return cand
    return None


def _user_ext_dir(user_ext_root: Path | None = None) -> Path:
    root = (
        user_ext_root
        if user_ext_root is not None
        else Path.home() / ".local" / "share" / "gnome-shell" / "extensions"
    )
    return root / EXTENSION_UUID


def _ext_present(folder: Path) -> bool:
    return (folder / "extension.js").is_file() and (folder / "metadata.json").is_file()


def repair_gnome_caret(
    *,
    ext_source: Path | None = None,
    user_ext_root: Path | None = None,
    system_ext_dir: Path | None = None,
    enable_fn=None,
) -> int:
    """确保扩展文件就位并请 GNOME Shell 启用它。

    系统目录已有扩展时禁止再写入 ``~/.local``（会 shadow ``/usr/share``）；
    若用户目录存在同 UUID 影子则删除。仅系统缺失时才回落到用户目录并警告。
    """
    import shutil

    system_dir = SYSTEM_EXT_DIR if system_ext_dir is None else system_ext_dir
    user_dir = _user_ext_dir(user_ext_root)

    if _ext_present(system_dir):
        if user_dir.exists():
            shutil.rmtree(user_dir)
            print(f"removed user shadow {user_dir} (system ext at {system_dir})")
    else:
        source = ext_source or _dev_extension_dir()
        if source is None or not (source / "extension.js").is_file():
            print(f"extension source for {EXTENSION_UUID} not found", file=sys.stderr)
            return 1
        user_dir.mkdir(parents=True, exist_ok=True)
        for name in (
            "metadata.json",
            "extension.js",
            "caretRoot.js",
            "caretMachine.js",
            "shellIbus.js",
        ):
            shutil.copy2(source / name, user_dir / name)
        print(
            f"WARNING: installed {EXTENSION_UUID} under {user_dir}; "
            "this shadows a future /usr/share install. Prefer packaging or "
            "dev-install-gnome-ext to the system path, then "
            "dev-clean-gnome-ext-shadow.",
            file=sys.stderr,
        )

    enabler = enable_fn or _enable_gnome_extension
    if enabler(EXTENSION_UUID):
        return 0
    print(
        f"Please log out and log back in once. {EXTENSION_UUID} is already in place; "
        "GNOME Shell will load it on the next login.",
        file=sys.stderr,
    )
    return 0


def _enable_gnome_extension(uuid: str) -> bool:
    proc = subprocess.run(
        ["gnome-extensions", "enable", uuid],  # noqa: S607 - gnome-extensions 按 PATH 解析
        check=False,
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def _systemctl(args: list[str]) -> int:
    proc = subprocess.run(["systemctl", "--user", *args], check=False)  # noqa: S607 - systemctl 按 PATH 解析
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="auri-doctor")
    parser.add_argument("--repair-xim", action="store_true")
    parser.add_argument("--repair-gnome-caret", action="store_true")
    parser.add_argument("--enable-jbr-wayland", action="store_true")
    parser.add_argument(
        "--runtime",
        action="store_true",
        help="打印完整 Runtime 产物/env 快照（排障用；默认仅一行摘要）",
    )
    args = parser.parse_args(argv)
    if args.repair_xim:
        code = repair_xim()
        if code != 0:
            return code
    if args.repair_gnome_caret:
        code = repair_gnome_caret()
        if code != 0:
            return code
    if args.enable_jbr_wayland:
        code = enable_jbr_wayland()
        if code != 0:
            return code
    text = render(collect(), runtime_full=args.runtime)
    if not text.endswith("\n"):
        text += "\n"
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
