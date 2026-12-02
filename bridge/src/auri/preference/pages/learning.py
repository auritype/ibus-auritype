"""学习与偏好管理页：对齐 P2-B 偏好证据产品面（段习惯置顶 / 停止重排 / 输入历史管理）。"""

from __future__ import annotations

import threading
from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.pages.base import (
    ManagementPage,
    confirm_destructive_dialog,
    show_alert_dialog,
)
from auri.preference.personalization_client import (
    FormattedPersonalizationRow,
    LearningSnapshot,
    PersonalizationPrefsClient,
)
from gi.repository import (
    Adw,
    Gio,
    GLib,
    GObject,
    Gtk,
    Pango,
)


class _EntryRowItem(GObject.Object):
    def __init__(self, row: FormattedPersonalizationRow) -> None:
        super().__init__()
        self.data = row


def _make_entry_column(
    title: str,
    getter: Callable[[FormattedPersonalizationRow], str],
    *,
    expand: bool = False,
) -> Gtk.ColumnViewColumn:
    factory = Gtk.SignalListItemFactory()

    def _setup(_fac: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        label = Gtk.Label(xalign=0.0)
        label.set_margin_top(6)
        label.set_margin_bottom(6)
        label.set_margin_start(8)
        label.set_margin_end(8)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        list_item.set_child(label)

    def _bind(_fac: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        item = list_item.get_item()
        child = list_item.get_child()
        if isinstance(item, _EntryRowItem) and isinstance(child, Gtk.Label):
            child.set_label(getter(item.data))

    factory.connect("setup", _setup)
    factory.connect("bind", _bind)
    col = Gtk.ColumnViewColumn.new(title, factory)
    col.set_expand(expand)
    col.set_resizable(True)
    return col


class LearningPage(ManagementPage):
    """管理 user_learning_enabled 总开关、段习惯（Pinned/Preferred）与输入历史。"""

    def __init__(
        self,
        coordinator,
        window,
        client: PersonalizationPrefsClient,
    ) -> None:
        super().__init__(coordinator, window)
        self.client = client
        self._loaded_once = False
        self._refresh_inflight = False
        self._clear_inflight = False
        self._delayed_reload_id = 0
        self._disposed = False

        # ── 顶部服务状态横幅 ──
        self._banner = Adw.Banner(title="")
        self._banner.set_revealed(False)
        self.append(self._banner)

        # ── 学习总开关与子视图切换 ──
        top_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        top_box.set_margin_top(14)
        top_box.set_margin_bottom(12)
        top_box.set_margin_start(18)
        top_box.set_margin_end(18)

        switch_group = Adw.PreferencesGroup()
        self._learning_switch = Adw.SwitchRow(
            title="学习输入历史与段习惯",
            subtitle="关闭后停止记录新的输入历史与同码改选习惯；已有记录与手动用户词典保留，不记录输入上下文",
        )
        self._learning_switch.set_active(bool(self.prefs.user_learning_enabled))
        self._learning_switch.connect("notify::active", self._on_learning_toggled)
        switch_group.add(self._learning_switch)
        top_box.append(switch_group)

        # 子栏切换（段习惯 vs 输入历史）+ 刷新按钮
        switcher_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tab_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        tab_box.add_css_class("linked")
        self._habit_tab_btn = Gtk.ToggleButton(label="段习惯")
        self._habit_tab_btn.set_active(True)
        self._history_tab_btn = Gtk.ToggleButton(
            label="输入历史", group=self._habit_tab_btn
        )
        self._habit_tab_btn.connect("toggled", self._on_tab_toggled)
        tab_box.append(self._habit_tab_btn)
        tab_box.append(self._history_tab_btn)
        switcher_bar.append(tab_box)

        self._status_caption = Gtk.Label(label="切入本页时加载", xalign=1.0)
        self._status_caption.set_hexpand(True)
        self._status_caption.set_ellipsize(Pango.EllipsizeMode.END)
        self._status_caption.add_css_class("caption")
        self._status_caption.add_css_class("dim-label")
        switcher_bar.append(self._status_caption)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("刷新学习与偏好记录")
        refresh_btn.connect("clicked", lambda _b: self.reload_snapshot_async())
        switcher_bar.append(refresh_btn)
        top_box.append(switcher_bar)
        self.append(top_box)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        # ── 子视图堆栈 ──
        self._sub_stack = Gtk.Stack()
        self._sub_stack.set_vexpand(True)
        self._sub_stack.set_hexpand(True)

        self._habit_store = Gio.ListStore.new(_EntryRowItem)
        self._habit_selection = Gtk.SingleSelection.new(self._habit_store)
        self._habit_selection.set_autoselect(False)
        self._sub_stack.add_named(self._build_habit_pane(), "habit")

        self._history_store = Gio.ListStore.new(_EntryRowItem)
        self._history_selection = Gtk.SingleSelection.new(self._history_store)
        self._history_selection.set_autoselect(False)
        self._sub_stack.add_named(self._build_history_pane(), "history")

        self.append(self._sub_stack)
        self._loading = False

    def _build_habit_pane(self) -> Gtk.Widget:
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.set_margin_top(10)
        bar.set_margin_bottom(10)
        bar.set_margin_start(18)
        bar.set_margin_end(18)

        pin_btn = Gtk.Button(label="置顶")
        pin_btn.add_css_class("suggested-action")
        pin_btn.connect("clicked", lambda _b: self._on_habit_op("pin"))

        unpin_btn = Gtk.Button(label="取消置顶")
        unpin_btn.connect("clicked", lambda _b: self._on_habit_op("unpin"))

        dismiss_btn = Gtk.Button(label="停用")
        dismiss_btn.set_tooltip_text("停止同码优先重排，保留记录")
        dismiss_btn.connect("clicked", lambda _b: self._on_habit_op("dismiss"))

        forget_btn = Gtk.Button(label="遗忘")
        forget_btn.set_tooltip_text("永久删除并写墓碑")
        forget_btn.connect("clicked", lambda _b: self._on_habit_op("forget"))

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        clear_btn = Gtk.Button(label="清空")
        clear_btn.set_tooltip_text("清空全部段习惯")
        clear_btn.add_css_class("destructive-action")
        clear_btn.connect("clicked", lambda _b: self._on_clear_habit())

        for w in (pin_btn, unpin_btn, dismiss_btn, forget_btn, spacer, clear_btn):
            bar.append(w)
        pane.append(bar)
        pane.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        cv = Gtk.ColumnView.new(self._habit_selection)
        cv.set_show_row_separators(True)
        cv.append_column(_make_entry_column("方案", lambda r: r.scheme_label))
        cv.append_column(_make_entry_column("拼音键", lambda r: r.key, expand=True))
        cv.append_column(_make_entry_column("候选词", lambda r: r.surface, expand=True))
        cv.append_column(_make_entry_column("改选次数", lambda r: r.count_text))
        cv.append_column(_make_entry_column("最近时间", lambda r: r.last_text))
        cv.append_column(_make_entry_column("状态", lambda r: r.status_text))

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_child(cv)
        pane.append(scrolled)
        return pane

    def _build_history_pane(self) -> Gtk.Widget:
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.set_margin_top(10)
        bar.set_margin_bottom(10)
        bar.set_margin_start(18)
        bar.set_margin_end(18)

        dismiss_btn = Gtk.Button(label="停止召回")
        dismiss_btn.connect("clicked", lambda _b: self._on_history_op("dismiss"))

        forget_btn = Gtk.Button(label="永久遗忘")
        forget_btn.connect("clicked", lambda _b: self._on_history_op("forget"))

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        clear_btn = Gtk.Button(label="清空输入历史")
        clear_btn.add_css_class("destructive-action")
        clear_btn.connect("clicked", lambda _b: self._on_clear_history())

        for w in (dismiss_btn, forget_btn, spacer, clear_btn):
            bar.append(w)
        pane.append(bar)
        pane.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        cv = Gtk.ColumnView.new(self._history_selection)
        cv.set_show_row_separators(True)
        cv.append_column(_make_entry_column("方案", lambda r: r.scheme_label))
        cv.append_column(_make_entry_column("拼音键", lambda r: r.key, expand=True))
        cv.append_column(
            _make_entry_column("历史词句", lambda r: r.surface, expand=True)
        )
        cv.append_column(_make_entry_column("上屏次数", lambda r: r.count_text))
        cv.append_column(_make_entry_column("最近时间", lambda r: r.last_text))
        cv.append_column(_make_entry_column("状态", lambda r: r.status_text))

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_child(cv)
        pane.append(scrolled)
        return pane

    def _window_alive(self) -> bool:
        if self._disposed:
            return False
        win = self.window
        return win is not None and not getattr(win, "is_closing", False)

    def cleanup(self) -> None:
        self._disposed = True
        if self._delayed_reload_id:
            GLib.source_remove(self._delayed_reload_id)
            self._delayed_reload_id = 0
        self._habit_store.remove_all()
        self._history_store.remove_all()

    def _schedule_delayed_reload(self) -> None:
        if self._disposed:
            return
        if self._delayed_reload_id:
            GLib.source_remove(self._delayed_reload_id)
        self._delayed_reload_id = int(GLib.timeout_add(350, self._delayed_reload))

    def sync_ui(self) -> None:
        self._loading = True
        try:
            self._learning_switch.set_active(bool(self.prefs.user_learning_enabled))
        finally:
            self._loading = False

    def on_page_shown(self) -> None:
        if not self._loaded_once:
            self._loaded_once = True
            self.reload_snapshot_async()

    def _on_learning_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        if self._loading:
            return
        self.prefs.user_learning_enabled = bool(row.get_active())
        self.coordinator.commit_immediate(["user_learning_enabled"])

    def _on_tab_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._sub_stack.set_visible_child_name(
            "habit" if btn.get_active() else "history"
        )

    def reload_snapshot_async(self) -> None:
        if self._refresh_inflight:
            return
        self._refresh_inflight = True
        self._status_caption.set_label("正在加载…")

        def worker() -> None:
            snapshot: LearningSnapshot | None = None
            error_msg: str | None = None
            try:
                snapshot = self.client.fetch_learning_snapshot()
            except (OSError, ValueError) as exc:
                error_msg = str(exc)
            GLib.idle_add(self._apply_snapshot, snapshot, error_msg)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_snapshot(
        self, snapshot: LearningSnapshot | None, error_msg: str | None
    ) -> bool:
        self._refresh_inflight = False
        if not self._window_alive():
            return False
        if error_msg is not None or snapshot is None:
            self._status_caption.set_label("读取失败")
            show_alert_dialog(
                self.window, "读取个性化数据失败", error_msg or "未知错误"
            )
            return False

        if snapshot.service_status == "active":
            self._banner.set_revealed(False)
        elif snapshot.service_status == "missing":
            self._banner.set_title(
                "个性化守护服务未运行（请执行 systemctl --user start auritype-personalization.socket）"
            )
            self._banner.set_revealed(True)
        else:
            self._banner.set_title(
                "当前为单进程模式；多会话实时共享学习建议启用 auritype-personalization 服务"
            )
            self._banner.set_revealed(True)

        habit_items = [_EntryRowItem(r) for r in snapshot.habits]
        hist_items = [_EntryRowItem(r) for r in snapshot.history]
        self._habit_store.splice(0, self._habit_store.get_n_items(), habit_items)
        self._history_store.splice(0, self._history_store.get_n_items(), hist_items)
        self._status_caption.set_label(
            f"段习惯 {len(habit_items)} 条 · 输入历史 {len(hist_items)} 条"
        )
        return False

    def _selected_row(
        self, selection: Gtk.SingleSelection
    ) -> FormattedPersonalizationRow | None:
        item = selection.get_selected_item()
        if isinstance(item, _EntryRowItem):
            return item.data
        show_alert_dialog(self.window, "未选择记录", "请先在表格中选择一条记录。")
        return None

    def _submit_op(
        self, kind: str, action: str, row: FormattedPersonalizationRow
    ) -> None:
        action_labels = {
            "pin": "置顶",
            "unpin": "取消置顶",
            "dismiss": "停止重排" if kind == "habit" else "停止召回",
            "forget": "永久遗忘",
        }
        label = action_labels.get(action, action)

        def _execute() -> None:
            try:
                self.client.queue_op(kind, action, row.scheme_tag, row.key, row.surface)
            except (OSError, ValueError) as exc:
                show_alert_dialog(self.window, f"{label}失败", str(exc))
                return
            self.toast(f"已提交{label}「{row.surface}」")
            self._schedule_delayed_reload()

        if action == "forget":
            confirm_destructive_dialog(
                self.window,
                f"永久遗忘「{row.surface}」？",
                f"将删除「{row.key} → {row.surface}」并写入墓碑标记，不可撤销。",
                "永久遗忘",
                _execute,
            )
        else:
            _execute()

    def _delayed_reload(self) -> bool:
        self._delayed_reload_id = 0
        if self._window_alive():
            self.reload_snapshot_async()
        return False

    def _on_habit_op(self, action: str) -> None:
        row = self._selected_row(self._habit_selection)
        if row is not None:
            self._submit_op("habit", action, row)

    def _on_history_op(self, action: str) -> None:
        row = self._selected_row(self._history_selection)
        if row is not None:
            self._submit_op("history", action, row)

    def _run_clear_async(self, kind: str) -> None:
        if self._clear_inflight:
            return
        self._clear_inflight = True
        self._status_caption.set_label("正在清空…")

        def worker() -> None:
            err_msg: str | None = None
            try:
                if kind == "habit":
                    self.client.clear_habit()
                else:
                    self.client.clear_history()
            except OSError as exc:
                err_msg = str(exc)
            GLib.idle_add(self._on_clear_finished, kind, err_msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_clear_finished(self, kind: str, err_msg: str | None) -> bool:
        self._clear_inflight = False
        if not self._window_alive():
            return False
        title = "段习惯" if kind == "habit" else "输入历史"
        if err_msg is not None:
            self._status_caption.set_label("清空失败")
            show_alert_dialog(self.window, f"清空{title}失败", err_msg)
            return False
        self.toast(f"已清空全部{title}")
        self.reload_snapshot_async()
        return False

    def _on_clear_habit(self) -> None:
        confirm_destructive_dialog(
            self.window,
            "清空全部段习惯？",
            "将删除本机全部同码改选与置顶偏好记录，不可撤销（不影响用户词典与输入历史）。",
            "清空段习惯",
            lambda: self._run_clear_async("habit"),
        )

    def _on_clear_history(self) -> None:
        confirm_destructive_dialog(
            self.window,
            "清空全部输入历史？",
            "将删除本机全部近期表达输入历史记录，不可撤销（不影响用户词典与段习惯）。",
            "清空输入历史",
            lambda: self._run_clear_async("history"),
        )
