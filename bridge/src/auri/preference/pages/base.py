"""GTK4 + libadwaita 1.5 页面基类与标准行式控件工厂。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING
import weakref

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, Gtk

if TYPE_CHECKING:
    from auri.preference.coordinator import PrefsCoordinator
    from auri.preference.user_config import Prefs


def widget_has_focus(widget: Gtk.Widget) -> bool:
    """判断控件自身或其内部可编辑子控件当前是否持有键盘焦点（防外部刷新打断输入）。"""
    if widget.has_focus():
        return True
    root = widget.get_root()
    if root is None:
        return False
    focused = root.get_focus()
    if focused is None:
        return False
    return bool(focused == widget or focused.is_ancestor(widget))


def show_alert_dialog(
    parent: Gtk.Widget | None,
    heading: str,
    body: str = "",
) -> None:
    dialog = Adw.AlertDialog.new(heading, body or None)
    dialog.add_response("ok", "确定")
    dialog.set_default_response("ok")
    dialog.set_close_response("ok")
    dialog.choose(parent, None, None)


def confirm_destructive_dialog(
    parent: Gtk.Widget | None,
    heading: str,
    body: str,
    confirm_label: str,
    on_confirmed: Callable[[], None],
) -> None:
    dialog = Adw.AlertDialog.new(heading, body)
    dialog.add_response("cancel", "取消")
    dialog.add_response("confirm", confirm_label)
    dialog.set_response_appearance("confirm", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")

    def _on_chosen(dlg: Adw.AlertDialog, result: Gio.AsyncResult) -> None:
        try:
            choice = dlg.choose_finish(result)
        except Exception:
            return
        if choice == "confirm":
            on_confirmed()

    dialog.choose(parent, None, _on_chosen)


class PrefPage(Adw.PreferencesPage):
    """基于 Adw.PreferencesPage 的标准卡片式偏好页基类（使用弱引用持有主窗口以消除跨 GObject 循环引用）。"""

    def __init__(
        self,
        coordinator: PrefsCoordinator,
        window: Adw.ApplicationWindow,
    ) -> None:
        super().__init__()
        self.coordinator = coordinator
        self._window_ref: weakref.ReferenceType[Adw.ApplicationWindow] = weakref.ref(
            window
        )
        self._loading = True

    @property
    def window(self) -> Adw.ApplicationWindow | None:
        return self._window_ref()

    @property
    def prefs(self) -> Prefs:
        return self.coordinator.prefs

    def commit_immediate(self, *dirty_fields: str) -> None:
        if self._loading:
            return
        self.coordinator.commit_immediate(dirty_fields)

    def commit_debounced(self, *dirty_fields: str) -> None:
        if self._loading:
            return
        self.coordinator.commit_debounced(dirty_fields)

    def toast(self, message: str) -> None:
        win = self.window
        show_toast = getattr(win, "show_toast", None) if win is not None else None
        if callable(show_toast):
            show_toast(message)

    def sync_ui(self) -> None:
        """外部配置变更后刷新控件（子类覆写；应对聚焦输入行做保护）。"""

    def on_page_shown(self) -> None:
        """侧栏切入本页时触发（按需懒加载子类覆写）。"""

    def cleanup(self) -> None:
        """窗口销毁前释放页面持有的定时器与大对象集合。"""

    # ── 标准控件工厂（严格限定 Adw 1.5 可用 API）──

    @staticmethod
    def make_group(title: str = "", description: str = "") -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup()
        if title:
            group.set_title(title)
        if description:
            group.set_description(description)
        return group

    @staticmethod
    def make_switch_row(
        title: str,
        *,
        subtitle: str = "",
        active: bool = False,
        on_changed: Callable[[bool], None] | None = None,
    ) -> Adw.SwitchRow:
        row = Adw.SwitchRow(title=title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_active(bool(active))
        if on_changed is not None:
            row.connect(
                "notify::active", lambda r, _pspec: on_changed(bool(r.get_active()))
            )
        return row

    @staticmethod
    def make_combo_row(
        title: str,
        options: Sequence[tuple[str, str]],
        *,
        subtitle: str = "",
        active_id: str = "",
        enable_search: bool = False,
        on_changed: Callable[[str], None] | None = None,
    ) -> tuple[Adw.ComboRow, list[str]]:
        ids = [item[0] for item in options]
        labels = [item[1] for item in options]
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new(labels))
        if subtitle:
            row.set_subtitle(subtitle)
        if enable_search:
            row.set_enable_search(True)
            expr = Gtk.PropertyExpression.new(Gtk.StringObject, None, "string")
            row.set_expression(expr)
        if active_id in ids:
            row.set_selected(ids.index(active_id))
        elif ids:
            row.set_selected(0)
        if on_changed is not None:

            def _notify_selected(r: Adw.ComboRow, _pspec: object) -> None:
                idx = int(r.get_selected())
                if 0 <= idx < len(ids):
                    on_changed(ids[idx])

            row.connect("notify::selected", _notify_selected)
        return row, ids

    @staticmethod
    def make_spin_row(
        title: str,
        value: float,
        lower: float,
        upper: float,
        step: float,
        digits: int,
        *,
        subtitle: str = "",
        on_changed: Callable[[float], None] | None = None,
    ) -> Adw.SpinRow:
        row = Adw.SpinRow.new_with_range(lower, upper, step)
        row.set_title(title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_digits(digits)
        row.set_value(float(value))
        if on_changed is not None:
            row.connect(
                "notify::value", lambda r, _pspec: on_changed(float(r.get_value()))
            )
        return row

    @staticmethod
    def make_entry_row(
        title: str,
        text: str = "",
        *,
        on_changed: Callable[[str], None] | None = None,
        on_activated: Callable[[str], None] | None = None,
    ) -> Adw.EntryRow:
        row = Adw.EntryRow(title=title)
        row.set_text(text)
        if on_changed is not None:
            row.connect("changed", lambda r: on_changed(r.get_text()))
        if on_activated is not None:
            row.connect("entry-activated", lambda r: on_activated(r.get_text()))
        return row


class ManagementPage(Gtk.Box):
    """用于词典 / 学习与偏好等带虚拟化表格页面的基类（弱引用持有主窗口）。"""

    def __init__(
        self,
        coordinator: PrefsCoordinator,
        window: Adw.ApplicationWindow,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.coordinator = coordinator
        self._window_ref: weakref.ReferenceType[Adw.ApplicationWindow] = weakref.ref(
            window
        )
        self._loading = True

    @property
    def window(self) -> Adw.ApplicationWindow | None:
        return self._window_ref()

    @property
    def prefs(self) -> Prefs:
        return self.coordinator.prefs

    def toast(self, message: str) -> None:
        win = self.window
        show_toast = getattr(win, "show_toast", None) if win is not None else None
        if callable(show_toast):
            show_toast(message)

    def sync_ui(self) -> None:
        """外部配置变更后刷新轻量状态（不在此处主线程全量重拉大表）。"""

    def on_page_shown(self) -> None:
        """侧栏切入本页时按需后台加载列表。"""

    def cleanup(self) -> None:
        """窗口销毁前取消延迟刷新定时器并清空虚拟化列表数据。"""
