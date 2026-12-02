"""关于聆风弹窗（Adw.AboutDialog）。"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.infra.version import package_version
from gi.repository import Adw, Gtk


def create_about_dialog() -> Adw.AboutDialog:
    return Adw.AboutDialog(
        application_name="聆风（AuriType）",
        application_icon="auritype-pinyin",
        developer_name="AuriType Group",
        version=package_version(),
        license_type=Gtk.License.GPL_3_0_ONLY,
        comments=(
            "Linux 拼音输入法。\n"
            "前端与自绘候选面板遵循 GPL-3.0-only；"
            "libauri 运行时遵循 BSD-3-Clause；"
            "拼音词库衍生自 rime-wanxiang（CC BY 4.0）。"
        ),
    )


def present_about_dialog(parent: Gtk.Widget | None) -> Adw.AboutDialog:
    dialog = create_about_dialog()
    dialog.present(parent)
    return dialog
