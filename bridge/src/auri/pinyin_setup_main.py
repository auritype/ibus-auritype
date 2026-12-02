"""GTK4 + libadwaita 偏好设置入口 —— 单实例薄壳启动器。"""

from __future__ import annotations

import os
import sys

APP_ID = "com.auritype.Setup"
DEV_APP_ID = "com.auritype.Setup.Devel"


def resolve_application_id(environ: dict[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    explicit = (env.get("AURITYPE_SETUP_APP_ID") or "").strip()
    if explicit:
        return explicit
    if env.get("AURITYPE_SETUP_DEV") == "1":
        return DEV_APP_ID
    return APP_ID


def split_launcher_argv(argv: list[str]) -> tuple[bool, list[str]]:
    """剥离本启动器专有标志 ``--standalone``，其余透传给 ``Gio.Application.run``。"""
    standalone = False
    passthrough: list[str] = []
    for index, arg in enumerate(argv):
        if index > 0 and arg == "--standalone":
            standalone = True
            continue
        passthrough.append(arg)
    return standalone, passthrough


def _require_gtk_adw() -> None:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gtk  # noqa: F401
    except (ImportError, ValueError) as exc:
        sys.stderr.write(
            "用户偏好设置需要 GTK 4 与 libadwaita"
            "（请安装：python3-gi gir1.2-gtk-4.0 gir1.2-adw-1）。\n"
        )
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(1) from exc


def split_page_arg(argv: list[str]) -> tuple[str | None, list[str]]:
    """Extract ``--page <id>`` / ``--page=<id>`` before Gio sees the argv."""
    page: str | None = None
    out: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--page" and index + 1 < len(argv):
            page = argv[index + 1]
            index += 2
            continue
        if arg.startswith("--page="):
            page = arg.split("=", 1)[1]
            index += 1
            continue
        out.append(arg)
        index += 1
    return page, out


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv if argv is None else argv)
    standalone, app_argv = split_launcher_argv(raw_argv)
    page, app_argv = split_page_arg(app_argv)
    _require_gtk_adw()
    from auri.preference.window import PreferencesApplication

    app = PreferencesApplication(
        application_id=resolve_application_id(),
        standalone=standalone,
        initial_page=page,
    )
    return int(app.run(app_argv))


if __name__ == "__main__":
    raise SystemExit(main())
