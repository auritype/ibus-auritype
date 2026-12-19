"""用户自定义词典管理页：虚拟化列表（Gtk.ColumnView）、按需后台加载与 Portal 原生文件框（KDE Dolphin / GNOME）。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.pages.base import (
    ManagementPage,
    confirm_destructive_dialog,
    show_alert_dialog,
)
from auri.preference.personalization_client import (
    PersonalizationPrefsClient,
)
from auri.preference.user_config import UserdictImportResult
from gi.repository import (
    Adw,
    Gio,
    GLib,
    GObject,
    Gtk,
    Pango,
)


class _WordRowItem(GObject.Object):
    def __init__(self, pinyin: str, word: str, weight: int) -> None:
        super().__init__()
        self.pinyin = pinyin
        self.word = word
        self.weight = weight


def _make_text_column(
    title: str,
    getter: Callable[[_WordRowItem], str],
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
        if isinstance(item, _WordRowItem) and isinstance(child, Gtk.Label):
            child.set_label(getter(item))

    factory.connect("setup", _setup)
    factory.connect("bind", _bind)
    col = Gtk.ColumnViewColumn.new(title, factory)
    col.set_expand(expand)
    col.set_resizable(True)
    return col


def _build_text_file_dialog(title: str, *, initial_name: str = "") -> Gtk.FileDialog:
    dialog = Gtk.FileDialog(title=title)
    filt = Gtk.FileFilter()
    filt.set_name("词典文本 (*.txt, *.tsv)")
    filt.add_pattern("*.txt")
    filt.add_pattern("*.tsv")
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(filt)
    dialog.set_filters(filters)
    dialog.set_default_filter(filt)
    if initial_name:
        dialog.set_initial_name(initial_name)
    return dialog


class UserdictPage(ManagementPage):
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
        self._delayed_reload_id = 0
        self._disposed = False
        self._code_space = "pinyin"

        header_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        header_box.set_margin_top(16)
        header_box.set_margin_bottom(12)
        header_box.set_margin_start(18)
        header_box.set_margin_end(18)

        desc = Gtk.Label(
            label=(
                "管理本机用户自定义词典（静态词库补充；同码候选置顶请前往「学习与偏好」）。"
                "支持导入 UTF-8 文本（每行「拼音<TAB>词条[<TAB>权重]」或「拼音 词条」）；"
                "导入默认增量合并，替换导入会先清空现有词条。"
            ),
            xalign=0.0,
        )
        desc.set_wrap(True)
        desc.add_css_class("dim-label")
        header_box.append(desc)

        action_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        action_bar.set_hexpand(True)

        self._space_dropdown = Gtk.DropDown.new_from_strings(
            ["拼音", "五笔86", "五笔98"]
        )
        self._space_dropdown.set_selected(0)
        self._space_dropdown.connect("notify::selected", self._on_code_space_changed)
        action_bar.append(self._space_dropdown)

        add_btn = Gtk.Button(label="添加…")
        add_btn.add_css_class("suggested-action")
        add_btn.connect("clicked", lambda _b: self._open_add_dialog())

        import_btn = Gtk.Button(label="导入…")
        import_btn.connect("clicked", lambda _b: self._start_import(mode="merge"))

        export_btn = Gtk.Button(label="导出…")
        export_btn.connect("clicked", lambda _b: self._start_export())

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("刷新词条镜像")
        refresh_btn.connect("clicked", lambda _b: self.reload_words_async())

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        self._forget_btn = Gtk.Button(label="遗忘")
        self._forget_btn.set_tooltip_text("永久遗忘所选词条")
        self._forget_btn.connect("clicked", lambda _b: self._on_forget_selected())

        more_pop = Gtk.Popover()
        more_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        more_box.set_margin_top(6)
        more_box.set_margin_bottom(6)
        more_box.set_margin_start(6)
        more_box.set_margin_end(6)

        def _on_menu_replace(_b: Gtk.Button) -> None:
            more_pop.popdown()
            self._start_import(mode="replace")

        def _on_menu_clear(_b: Gtk.Button) -> None:
            more_pop.popdown()
            self._on_clear_all()

        replace_btn = Gtk.Button(label="替换导入（先清空）…")
        replace_btn.add_css_class("flat")
        replace_btn.connect("clicked", _on_menu_replace)
        clear_btn = Gtk.Button(label="清空全部用户词条…")
        clear_btn.add_css_class("flat")
        clear_btn.add_css_class("destructive-action")
        clear_btn.connect("clicked", _on_menu_clear)
        more_box.append(replace_btn)
        more_box.append(clear_btn)
        more_pop.set_child(more_box)

        more_btn = Gtk.MenuButton(
            icon_name="view-more-symbolic",
            popover=more_pop,
            tooltip_text="替换导入与清空词典",
        )

        for widget in (
            add_btn,
            import_btn,
            export_btn,
            refresh_btn,
            spacer,
            self._forget_btn,
            more_btn,
        ):
            action_bar.append(widget)

        header_box.append(action_bar)

        self._count_label = Gtk.Label(label="切入本页时自动读取镜像", xalign=0.0)
        self._count_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._count_label.add_css_class("caption")
        self._count_label.add_css_class("dim-label")
        header_box.append(self._count_label)
        self.append(header_box)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        self._store = Gio.ListStore.new(_WordRowItem)
        self._selection = Gtk.SingleSelection.new(self._store)
        self._selection.set_autoselect(False)

        self._column_view = Gtk.ColumnView.new(self._selection)
        self._column_view.set_show_row_separators(True)
        self._column_view.set_show_column_separators(False)
        self._column_view.append_column(
            _make_text_column("编码", lambda it: it.pinyin, expand=True)
        )
        self._column_view.append_column(
            _make_text_column("词条", lambda it: it.word, expand=True)
        )
        self._column_view.append_column(
            _make_text_column("权重", lambda it: str(it.weight), expand=False)
        )

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)
        scrolled.set_child(self._column_view)
        self.append(scrolled)

        self._loading = False

    def code_space(self) -> str:
        return self._code_space

    def set_code_space(self, code_space: str) -> None:
        index = {"pinyin": 0, "wubi86": 1, "wubi98": 2}.get(code_space, 0)
        self._space_dropdown.set_selected(index)

    def _on_code_space_changed(
        self, dropdown: Gtk.DropDown, _param: GObject.ParamSpec
    ) -> None:
        selected = dropdown.get_selected()
        self._code_space = ("pinyin", "wubi86", "wubi98")[
            selected if selected < 3 else 0
        ]
        if self._loaded_once:
            self.reload_words_async()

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
        self._store.remove_all()

    def _schedule_delayed_reload(self) -> None:
        if self._disposed:
            return
        if self._delayed_reload_id:
            GLib.source_remove(self._delayed_reload_id)
        self._delayed_reload_id = int(GLib.timeout_add(350, self._delayed_reload))

    def on_page_shown(self) -> None:
        if not self._loaded_once:
            self._loaded_once = True
            self.reload_words_async()

    def reload_words_async(self) -> None:
        if self._refresh_inflight:
            return
        self._refresh_inflight = True
        self._count_label.set_label("正在读取用户词典镜像…")

        def worker() -> None:
            error_msg: str | None = None
            rows: list[tuple[str, str, int]] = []
            try:
                rows = self.client.read_userdict_words(code_space=self._code_space)
            except (OSError, ValueError) as exc:
                error_msg = str(exc)
            GLib.idle_add(self._apply_loaded_words, rows, error_msg)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_loaded_words(
        self, rows: list[tuple[str, str, int]], error_msg: str | None
    ) -> bool:
        self._refresh_inflight = False
        if not self._window_alive():
            return False
        if error_msg is not None:
            self._count_label.set_label("读取失败")
            show_alert_dialog(self.window, "读取用户词典失败", error_msg)
            return False
        items = [_WordRowItem(py, wd, wt) for py, wd, wt in rows]
        self._store.splice(0, self._store.get_n_items(), items)
        self._count_label.set_label(
            f"共 {len(items)} 条已落盘词条（新增/删除请求在引擎重载配置后写入镜像，可点刷新核对）"
        )
        return False

    def _open_add_dialog(self) -> None:
        dialog = Adw.Dialog(title="添加用户词条")
        dialog.set_content_width(420)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="取消")
        save_btn = Gtk.Button(label="添加")
        save_btn.add_css_class("suggested-action")
        header.pack_start(cancel_btn)
        header.pack_end(save_btn)
        toolbar.add_top_bar(header)

        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            description="拼音连写或用隔音符 ' 分隔音节（如 nihao 或 xi'an），权重为非负整数。"
        )
        py_row = Adw.EntryRow(title="拼音（如 nihao）")
        word_row = Adw.EntryRow(title="词条汉字")
        weight_row = Adw.SpinRow.new_with_range(0, 1_000_000, 10)
        weight_row.set_title("初始权重")
        weight_row.set_digits(0)
        weight_row.set_value(100)
        group.add(py_row)
        group.add(word_row)
        group.add(weight_row)
        page.add(group)
        toolbar.set_content(page)
        dialog.set_child(toolbar)

        cancel_btn.connect("clicked", lambda _b: dialog.close())

        def _submit(_btn: Gtk.Widget) -> None:
            pinyin = py_row.get_text().strip()
            word = word_row.get_text().strip()
            weight = int(round(weight_row.get_value()))
            if not pinyin or not word:
                show_alert_dialog(dialog, "填写不完整", "拼音和词条均不能为空。")
                return
            try:
                result = self.client.add_userdict_word(
                    pinyin, word, weight, code_space=self._code_space
                )
            except (OSError, ValueError) as exc:
                show_alert_dialog(dialog, "添加失败", str(exc))
                return
            dialog.close()
            self._present_import_summary(result)

        save_btn.connect("clicked", _submit)
        word_row.connect("entry-activated", _submit)
        dialog.present(self.window)

    def _present_import_summary(self, result: UserdictImportResult) -> None:
        summary = result.summary_zh()
        r = result.report
        if r.skipped > 0 or r.unread_cap > 0 or r.replace:
            show_alert_dialog(self.window, "词典导入结果", summary)
        else:
            self.toast(summary)
        self._schedule_delayed_reload()

    def _delayed_reload(self) -> bool:
        self._delayed_reload_id = 0
        if self._window_alive():
            self.reload_words_async()
        return False

    def _start_import(self, *, mode: str) -> None:
        title = "替换导入用户词典" if mode == "replace" else "导入用户词典"
        file_dialog = _build_text_file_dialog(title)

        def _on_opened(dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = dlg.open_finish(res)
            except GLib.Error:
                return
            if gfile is None:
                return
            if mode == "replace":
                confirm_destructive_dialog(
                    self.window,
                    "确认替换导入？",
                    "替换导入会先删除本机用户自定义词典中的全部现有词条，再导入所选文件，不可撤销（除非已事先导出）。",
                    "确认替换",
                    lambda: self._execute_import_gfile(gfile, mode="replace"),
                )
            else:
                self._execute_import_gfile(gfile, mode="merge")

        file_dialog.open(self.window, None, _on_opened)

    def _execute_import_gfile(self, gfile: Gio.File, *, mode: str) -> None:
        local_path = gfile.get_path()
        try:
            if local_path:
                result = self.client.import_userdict_path(
                    Path(local_path), mode=mode, code_space=self._code_space
                )
            else:
                ok, raw_bytes, _etag = gfile.load_contents(None)
                if not ok:
                    show_alert_dialog(
                        self.window, "导入失败", "无法从文件门户读取内容。"
                    )
                    return
                try:
                    text = bytes(raw_bytes).decode("utf-8")
                except UnicodeDecodeError as exc:
                    show_alert_dialog(
                        self.window, "编码错误", f"词典文件须为 UTF-8：{exc}"
                    )
                    return
                result = self.client.import_userdict_text(
                    text, mode=mode, code_space=self._code_space
                )
        except (OSError, ValueError) as exc:
            show_alert_dialog(self.window, "导入未完成", str(exc))
            return
        self._present_import_summary(result)

    def _start_export(self) -> None:
        raw_mirror = self.client.read_userdict_mirror_bytes(code_space=self._code_space)
        if raw_mirror is None:
            show_alert_dialog(
                self.window,
                "暂无可导出词条",
                "尚未生成用户词典镜像（添加或导入词条并经引擎落盘后即可导出）。",
            )
            return
        file_dialog = _build_text_file_dialog(
            "导出用户词典", initial_name="userdict.txt"
        )

        def _on_saved(dlg: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = dlg.save_finish(res)
            except GLib.Error:
                return
            if gfile is None:
                return
            local_path = gfile.get_path()
            try:
                if local_path:
                    ok = self.client.export_userdict_path(
                        Path(local_path), code_space=self._code_space
                    )
                    if not ok:
                        show_alert_dialog(self.window, "导出失败", "镜像文件不存在。")
                        return
                else:
                    gfile.replace_contents(
                        raw_mirror,
                        None,
                        False,
                        Gio.FileCreateFlags.REPLACE_DESTINATION,
                        None,
                    )
            except (OSError, GLib.Error) as exc:
                show_alert_dialog(self.window, "导出失败", str(exc))
                return
            self.toast("已导出用户词典")

        file_dialog.save(self.window, None, _on_saved)

    def _on_forget_selected(self) -> None:
        item = self._selection.get_selected_item()
        if not isinstance(item, _WordRowItem):
            show_alert_dialog(
                self.window, "未选择词条", "请先在列表中点击选择要遗忘的词条。"
            )
            return
        word = item.word

        def _do_forget() -> None:
            try:
                self.client.forget_word(word, code_space=self._code_space)
            except (OSError, ValueError) as exc:
                show_alert_dialog(self.window, "遗忘失败", str(exc))
                return
            self.toast(f"已提交遗忘「{word}」")
            self._schedule_delayed_reload()

        confirm_destructive_dialog(
            self.window,
            f"永久遗忘「{word}」？",
            "该词将从本机用户自定义词典中永久移除，不可撤销。",
            "永久遗忘",
            _do_forget,
        )

    def _on_clear_all(self) -> None:
        # 优先取已加载列表，若尚未加载则从磁盘镜像读取真实词条，避免异步加载前误判为空
        count = self._store.get_n_items()
        words: list[str] = []
        if count > 0:
            for i in range(count):
                row_obj = self._store.get_item(i)
                if isinstance(row_obj, _WordRowItem):
                    words.append(row_obj.word)
        else:
            try:
                words = [
                    wd
                    for _py, wd, _wt in self.client.read_userdict_words(
                        code_space=self._code_space
                    )
                ]
            except (OSError, ValueError) as exc:
                show_alert_dialog(self.window, "读取用户词典失败", str(exc))
                return
        if not words:
            show_alert_dialog(self.window, "词典为空", "当前没有可清空的用户词条。")
            return

        def _do_clear() -> None:
            def worker() -> None:
                err_msg: str | None = None
                try:
                    self.client.forget_all_words(words, code_space=self._code_space)
                except (OSError, ValueError) as exc:
                    err_msg = str(exc)
                GLib.idle_add(self._on_clear_all_finished, err_msg)

            threading.Thread(target=worker, daemon=True).start()

        confirm_destructive_dialog(
            self.window,
            f"清空全部 {len(words)} 条用户词条？",
            "将永久删除本机用户自定义词典中的全部词条（不影响输入历史与段习惯）。",
            "清空词典",
            _do_clear,
        )

    def _on_clear_all_finished(self, err_msg: str | None) -> bool:
        if not self._window_alive():
            return False
        if err_msg is not None:
            show_alert_dialog(self.window, "清空失败", err_msg)
            return False
        self.toast("已提交清空用户词典请求")
        self._schedule_delayed_reload()
        return False
