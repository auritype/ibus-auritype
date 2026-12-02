"""偏好设置主壳层：Adw.Application 单实例 + NavigationSplitView 左导右内容（兼容 GNOME / KDE Plasma）。"""

from __future__ import annotations

import signal
import threading
import weakref
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from auri.preference import credential_store
from auri.preference.coordinator import PrefsCoordinator
from auri.preference.pages.about import present_about_dialog
from auri.preference.pages.ai import AiPage
from auri.preference.pages.font import FontPage
from auri.preference.pages.general import GeneralPage
from auri.preference.pages.learning import LearningPage
from auri.preference.pages.pinyin import PinyinPage
from auri.preference.pages.shortcuts import ShortcutsPage
from auri.preference.pages.wubi import WubiPage
from auri.preference.pages.userdict import UserdictPage
from auri.preference.personalization_client import (
    PersonalizationPrefsClient,
)
from auri.preference.user_config import Prefs, user_config_path
from gi.repository import Adw, Gio, GLib, Gtk

APP_ICON_NAME = "auritype-pinyin"


def _make_sidebar_row(page_id: str, title: str, icon_name: str) -> Gtk.ListBoxRow:
    row = Gtk.ListBoxRow()
    row.set_name(page_id)
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    box.set_margin_top(8)
    box.set_margin_bottom(8)
    box.set_margin_start(10)
    box.set_margin_end(10)
    icon = Gtk.Image.new_from_icon_name(icon_name)
    label = Gtk.Label(label=title, xalign=0.0)
    label.set_hexpand(True)
    box.append(icon)
    box.append(label)
    row.set_child(box)
    return row


class PreferencesWindow(Adw.ApplicationWindow):
    """系统设置样式的偏好主窗口（左分类侧栏 + 右内容卡片/表格）。"""

    def __init__(
        self,
        application: Adw.Application | None = None,
        *,
        config_path: Path | None = None,
        watch_disk: bool = True,
        run_credential_migration: bool = True,
    ) -> None:
        super().__init__(application=application, title="AuriType 聆风设置")
        self.set_default_size(900, 620)
        self.set_size_request(360, 420)
        self.set_icon_name(APP_ICON_NAME)

        self.is_closing = False
        self.coordinator = PrefsCoordinator(config_path, watch_disk=watch_disk)
        self.personalization_client = PersonalizationPrefsClient(self.coordinator.path)

        # ── Toast 浮层 + 左右分栏（自适应窄屏折叠，标准双 HeaderBar 适配 KDE 左/右关闭按钮）──
        self._toast_overlay = Adw.ToastOverlay()
        self._split_view = Adw.NavigationSplitView()
        self._split_view.set_min_sidebar_width(200)
        self._split_view.set_max_sidebar_width(250)

        breakpoint_cond = Adw.BreakpointCondition.parse("max-width: 620sp")
        breakpoint_obj = Adw.Breakpoint.new(breakpoint_cond)
        breakpoint_obj.add_setter(self._split_view, "collapsed", True)
        self.add_breakpoint(breakpoint_obj)

        # 左侧栏：标题栏（含主菜单 → 关于聆风）+ 导航列表
        sidebar_toolbar = Adw.ToolbarView()
        sidebar_header = Adw.HeaderBar()
        menu = Gio.Menu()
        menu.append("关于聆风", "win.about")
        menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            menu_model=menu,
            tooltip_text="主菜单",
        )
        sidebar_header.pack_end(menu_btn)
        sidebar_toolbar.add_top_bar(sidebar_header)

        self._sidebar_list = Gtk.ListBox()
        self._sidebar_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._sidebar_list.add_css_class("navigation-sidebar")
        self._sidebar_list.connect("row-selected", self._on_sidebar_selected)
        self._sidebar_list.connect("row-activated", self._on_sidebar_activated)

        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar_scroll.set_vexpand(True)
        sidebar_scroll.set_child(self._sidebar_list)
        sidebar_toolbar.set_content(sidebar_scroll)

        sidebar_nav = Adw.NavigationPage.new(sidebar_toolbar, "聆风设置")
        sidebar_nav.set_tag("sidebar")
        self._split_view.set_sidebar(sidebar_nav)

        # 右侧内容区：标准 HeaderBar + 页面 Stack
        content_toolbar = Adw.ToolbarView()
        content_toolbar.add_top_bar(Adw.HeaderBar())
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(120)
        content_toolbar.set_content(self._stack)

        self._content_nav = Adw.NavigationPage.new(content_toolbar, "常规")
        self._content_nav.set_tag("content")
        self._split_view.set_content(self._content_nav)

        self._toast_overlay.set_child(self._split_view)
        self.set_content(self._toast_overlay)

        # ── 窗口级 Action（使用弱引用避免 SimpleAction 闭包强引用自身形成环）──
        self_ref = weakref.ref(self)
        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", lambda *_: present_about_dialog(self_ref()))
        self.add_action(about_action)

        # ── 构建 8 个侧栏功能页 ──
        self.ai_page = AiPage(self.coordinator, self)
        self.userdict_page = UserdictPage(
            self.coordinator, self, self.personalization_client
        )
        page_specs: list[tuple[str, str, str, Gtk.Widget]] = [
            (
                "general",
                "常规",
                "preferences-system-symbolic",
                GeneralPage(self.coordinator, self),
            ),
            (
                "pinyin",
                "拼音",
                "input-keyboard-symbolic",
                PinyinPage(self.coordinator, self),
            ),
            (
                "wubi",
                "五笔",
                "input-keyboard-symbolic",
                WubiPage(self.coordinator, self),
            ),
            (
                "ai",
                "云端",
                "network-server-symbolic",
                self.ai_page,
            ),
            (
                "userdict",
                "词典",
                "accessories-dictionary-symbolic",
                self.userdict_page,
            ),
            (
                "learning",
                "学习与偏好",
                "document-open-recent-symbolic",
                LearningPage(self.coordinator, self, self.personalization_client),
            ),
            (
                "appearance",
                "外观",
                "applications-graphics-symbolic",
                FontPage(self.coordinator, self),
            ),
            (
                "shortcuts",
                "快捷键",
                "preferences-desktop-keyboard-shortcuts-symbolic",
                ShortcutsPage(self.coordinator, self),
            ),
        ]

        self._pages_by_id: dict[str, tuple[str, Gtk.Widget]] = {}
        self._sidebar_rows: dict[str, Gtk.ListBoxRow] = {}
        for page_id, title, icon_name, widget in page_specs:
            self._pages_by_id[page_id] = (title, widget)
            self._stack.add_named(widget, page_id)
            row = _make_sidebar_row(page_id, title, icon_name)
            self._sidebar_rows[page_id] = row
            self._sidebar_list.append(row)

        first_row = self._sidebar_rows["general"]
        self._sidebar_list.select_row(first_row)

        self.coordinator.subscribe(self._on_external_prefs)
        self.connect("close-request", self._on_close_request)

        if run_credential_migration:
            self._start_legacy_credential_migration()
        else:
            self.ai_page.migration_complete()

    @property
    def prefs(self) -> Prefs:
        return self.coordinator.prefs

    def show_toast(self, message: str) -> None:
        if self.is_closing:
            return
        toast = Adw.Toast.new(message)
        toast.set_timeout(2)
        self._toast_overlay.add_toast(toast)

    def select_page(self, page_id: str) -> bool:
        row = self._sidebar_rows.get(page_id)
        if row is None:
            return False
        self._sidebar_list.select_row(row)
        return True

    def visible_page_id(self) -> str:
        return str(self._stack.get_visible_child_name() or "")

    def _on_sidebar_selected(
        self, _box: Gtk.ListBox, row: Gtk.ListBoxRow | None
    ) -> None:
        if row is None:
            return
        page_id = row.get_name()
        entry = self._pages_by_id.get(page_id)
        if entry is None:
            return
        title, widget = entry
        self._content_nav.set_title(title)
        self._stack.set_visible_child_name(page_id)
        on_shown = getattr(widget, "on_page_shown", None)
        if callable(on_shown):
            on_shown()

    def _on_sidebar_activated(self, _box: Gtk.ListBox, _row: Gtk.ListBoxRow) -> None:
        if self._split_view.get_collapsed():
            self._split_view.set_show_content(True)

    def _on_external_prefs(self, _prefs: Prefs) -> None:
        if self.is_closing:
            return
        for _title, widget in self._pages_by_id.values():
            sync_fn = getattr(widget, "sync_ui", None)
            if callable(sync_fn):
                sync_fn()

    def _start_legacy_credential_migration(self) -> None:
        path = self.coordinator.path or user_config_path()

        def worker() -> None:
            try:
                credential_store.migrate_legacy_config(path)
            except credential_store.CredentialStoreError as error:
                GLib.idle_add(self._deliver_migration_result, str(error))
            else:
                GLib.idle_add(self._deliver_migration_result, None)

        threading.Thread(target=worker, daemon=True).start()

    def _deliver_migration_result(self, error_msg: str | None) -> bool:
        if self.is_closing:
            return False
        if error_msg is not None:
            self.ai_page.show_migration_error(error_msg)
        else:
            self.ai_page.migration_complete()
        return False

    def cleanup(self) -> None:
        if self.is_closing:
            return
        self.is_closing = True
        self.coordinator.shutdown()
        for _title, widget in list(self._pages_by_id.values()):
            page_cleanup = getattr(widget, "cleanup", None)
            if callable(page_cleanup):
                page_cleanup()
        self._pages_by_id.clear()
        self._sidebar_rows.clear()
        self.remove_action("about")

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        self.cleanup()
        return False


class PreferencesApplication(Adw.Application):
    """单实例偏好设置应用：二次启动经 D-Bus 自动激活并提窗。"""

    def __init__(
        self,
        application_id: str = "com.auritype.Setup",
        *,
        standalone: bool = False,
        initial_page: str | None = None,
    ) -> None:
        flags = (
            Gio.ApplicationFlags.NON_UNIQUE
            if standalone
            else Gio.ApplicationFlags.DEFAULT_FLAGS
        )
        super().__init__(application_id=application_id, flags=flags)
        GLib.set_prgname(application_id)
        if not GLib.get_application_name():
            GLib.set_application_name("AuriType 聆风设置")
        Gtk.Window.set_default_icon_name(APP_ICON_NAME)
        self._window: PreferencesWindow | None = None
        self._initial_page = initial_page
        self._unix_signal_sources: list[int] = []

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", self._on_quit_action)
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q", "<Control>w"])

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        # 挂载 SIGTERM/SIGINT 到 GLib 主循环，确保桌面注销或 kill 时有序执行 do_shutdown 刷入防抖配置
        unix_signal_add = getattr(GLib, "unix_signal_add", None)
        if callable(unix_signal_add):
            for sig in (signal.SIGTERM, signal.SIGINT):
                try:
                    sid = int(
                        unix_signal_add(
                            GLib.PRIORITY_DEFAULT, sig, self._on_unix_signal
                        )
                    )
                    if sid:
                        self._unix_signal_sources.append(sid)
                except Exception:
                    pass

    def _on_unix_signal(self) -> bool:
        self._unix_signal_sources.clear()
        self.quit()
        return False

    def do_activate(self) -> None:
        Adw.Application.do_activate(self)
        if self._window is None:
            self._window = PreferencesWindow(application=self)
            self._window.connect("destroy", self._on_window_destroyed)
            if self._initial_page == "wubi":
                from auri.preference.user_config import load_prefs

                variant = load_prefs().wubi_variant
                self._window.userdict_page.set_code_space(
                    "wubi98" if variant == 98 else "wubi86"
                )
            if self._initial_page:
                self._window.select_page(self._initial_page)
        self._window.present()

    def do_shutdown(self) -> None:
        for sid in self._unix_signal_sources:
            GLib.source_remove(sid)
        self._unix_signal_sources.clear()
        if self._window is not None:
            self._window.cleanup()
            self._window = None
        Adw.Application.do_shutdown(self)

    def _on_window_destroyed(self, _win: Gtk.Widget) -> None:
        self._window = None

    def _on_quit_action(self, *_args: object) -> None:
        if self._window is not None:
            self._window.close()
        else:
            self.quit()
