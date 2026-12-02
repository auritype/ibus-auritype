"""快捷键设置页：功能热键改绑（CAPTURE 阶段防引擎吞键录制）与候选翻页键开关。"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.pages.base import PrefPage, show_alert_dialog
from auri.preference.user_config import (
    SHORTCUT_ACTIONS,
    SHORTCUT_BY_ID,
    ShortcutAction,
    restore_shortcut_defaults,
    set_shortcut_spec,
    shortcut_display,
    shortcut_occupied,
    spec_from_key_name,
)
from gi.repository import Adw, Gdk, Gtk

_ACTION_FIELD_MAP: dict[str, str] = {
    "punct_width": "hotkey_punct_width",
    "output_script": "hotkey_output_script",
    "symbol_pad": "hotkey_symbol_pad",
}


class ShortcutsPage(PrefPage):
    def __init__(self, coordinator, window) -> None:
        super().__init__(coordinator, window)

        hotkey_group = self.make_group(
            "功能快捷键",
            "可改项须包含 Ctrl、Alt、Super 之一，或使用 Shift+Space；"
            "录制时按 Esc 取消，按 Backspace / Delete 禁用该快捷键。",
        )
        reset_all_btn = Gtk.Button(label="全部恢复默认")
        reset_all_btn.set_valign(Gtk.Align.CENTER)
        reset_all_btn.connect("clicked", lambda _b: self._restore_all_shortcuts())
        hotkey_group.set_header_suffix(reset_all_btn)

        self._badge_labels: dict[str, Gtk.Label] = {}
        for action in SHORTCUT_ACTIONS:
            row = Adw.ActionRow(title=action.label)
            if not action.rebindable:
                row.set_subtitle("系统核心键位（不可更改）")
            badge = Gtk.Label(label=shortcut_display(self.prefs, action))
            badge.add_css_class("dim-label")
            badge.add_css_class("monospace")
            badge.set_valign(Gtk.Align.CENTER)
            self._badge_labels[action.id] = badge
            row.add_suffix(badge)

            if action.rebindable:
                btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                btn_box.set_valign(Gtk.Align.CENTER)
                edit_btn = Gtk.Button(label="录制…")
                edit_btn.connect(
                    "clicked", lambda _b, aid=action.id: self._open_capture_dialog(aid)
                )
                restore_btn = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
                restore_btn.set_tooltip_text("恢复此项默认快捷键")
                restore_btn.connect(
                    "clicked",
                    lambda _b, act=action: self._apply_shortcut(act.id, act.default),
                )
                btn_box.append(edit_btn)
                btn_box.append(restore_btn)
                row.add_suffix(btn_box)
                row.set_activatable_widget(edit_btn)

            hotkey_group.add(row)
        self.add(hotkey_group)

        # ── 候选翻页键 ──
        page_group = self.make_group(
            "候选翻页键",
            "PageUp / PageDown 与上下方向键始终可翻页；可按习惯额外开启以下成对按键。",
        )
        self._minus_row = self.make_switch_row(
            "使用 [ - ] / [ = ] 翻页",
            active=(
                "-" in self.prefs.page_prev_keys or "=" in self.prefs.page_next_keys
            ),
            on_changed=self._on_page_keys_changed,
        )
        self._comma_row = self.make_switch_row(
            "使用 [ , ] / [ . ] 翻页",
            active=(
                "," in self.prefs.page_prev_keys or "." in self.prefs.page_next_keys
            ),
            on_changed=self._on_page_keys_changed,
        )
        self._bracket_row = self.make_switch_row(
            "使用 [ [ ] / [ ] ] 翻页",
            active=(
                "[" in self.prefs.page_prev_keys
                or "]" in self.prefs.page_next_keys
                or "bracketleft" in self.prefs.page_prev_keys
                or "bracketright" in self.prefs.page_next_keys
            ),
            on_changed=self._on_page_keys_changed,
        )
        page_group.add(self._minus_row)
        page_group.add(self._comma_row)
        page_group.add(self._bracket_row)
        self.add(page_group)

        self._loading = False

    def sync_ui(self) -> None:
        self._loading = True
        try:
            self._refresh_badges()
            self._sync_page_switches()
        finally:
            self._loading = False

    def _refresh_badges(self) -> None:
        for action in SHORTCUT_ACTIONS:
            label = self._badge_labels.get(action.id)
            if label is not None:
                label.set_label(shortcut_display(self.prefs, action))

    def _sync_page_switches(self) -> None:
        self._minus_row.set_active(
            "-" in self.prefs.page_prev_keys or "=" in self.prefs.page_next_keys
        )
        self._comma_row.set_active(
            "," in self.prefs.page_prev_keys or "." in self.prefs.page_next_keys
        )
        self._bracket_row.set_active(
            "[" in self.prefs.page_prev_keys
            or "]" in self.prefs.page_next_keys
            or "bracketleft" in self.prefs.page_prev_keys
            or "bracketright" in self.prefs.page_next_keys
        )

    def _apply_shortcut(self, action_id: str, spec: str) -> bool:
        action: ShortcutAction | None = SHORTCUT_BY_ID.get(action_id)
        if action is None or not action.rebindable:
            return False
        if shortcut_occupied(self.prefs, spec, action_id):
            show_alert_dialog(
                self.window,
                "快捷键冲突",
                "该组合键已被另一项功能占用，请换用其它组合键。",
            )
            return False
        set_shortcut_spec(self.prefs, action_id, spec)
        self._refresh_badges()
        dirty_field = _ACTION_FIELD_MAP.get(action_id)
        if dirty_field:
            self.commit_immediate(dirty_field)
        return True

    def _restore_all_shortcuts(self) -> None:
        if self._loading:
            return
        restore_shortcut_defaults(self.prefs)
        self._loading = True
        try:
            self._refresh_badges()
            self._sync_page_switches()
        finally:
            self._loading = False
        self.commit_immediate(
            "hotkey_punct_width",
            "hotkey_output_script",
            "hotkey_symbol_pad",
            "page_prev_keys",
            "page_next_keys",
        )
        self.toast("已恢复全部默认快捷键")

    def _on_page_keys_changed(self, _active: bool) -> None:
        if self._loading:
            return
        prev: list[str] = []
        nxt: list[str] = []
        if self._minus_row.get_active():
            prev.append("-")
            nxt.append("=")
        if self._comma_row.get_active():
            prev.append(",")
            nxt.append(".")
        if self._bracket_row.get_active():
            prev.append("[")
            nxt.append("]")
        self.prefs.page_prev_keys = prev
        self.prefs.page_next_keys = nxt
        self.commit_immediate("page_prev_keys", "page_next_keys")

    def _open_capture_dialog(self, action_id: str) -> None:
        action = SHORTCUT_BY_ID.get(action_id)
        if action is None or not action.rebindable:
            return

        dialog = Adw.Dialog(title=f"录制快捷键：{action.label}")
        dialog.set_content_width(400)
        dialog.set_content_height(220)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(18)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)
        box.set_valign(Gtk.Align.CENTER)

        prompt_label = Gtk.Label(label="请直接按下新的组合键")
        prompt_label.add_css_class("title-3")
        hint_label = Gtk.Label(
            label="须带 Ctrl、Alt、Super，或使用 Shift+Space。\n按 Backspace 清除绑定，按 Esc 取消。"
        )
        hint_label.set_justify(Gtk.Justification.CENTER)
        hint_label.set_wrap(True)
        hint_label.add_css_class("dim-label")
        box.append(prompt_label)
        box.append(hint_label)
        toolbar.set_content(box)
        dialog.set_child(toolbar)

        # 使用 CAPTURE 阶段控制器且不挂载任何文本输入控件，防止激活态输入法引擎优先吞掉按键
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def _on_key_pressed(
            _controller: Gtk.EventControllerKey,
            keyval: int,
            _keycode: int,
            state: Gdk.ModifierType,
        ) -> bool:
            if keyval == Gdk.KEY_Escape:
                dialog.close()
                return True
            if keyval in (Gdk.KEY_BackSpace, Gdk.KEY_Delete):
                dialog.close()
                self._apply_shortcut(action_id, "")
                return True
            name = Gdk.keyval_name(Gdk.keyval_to_lower(keyval)) or ""
            spec = spec_from_key_name(
                name,
                ctrl=bool(state & Gdk.ModifierType.CONTROL_MASK),
                alt=bool(state & Gdk.ModifierType.ALT_MASK),
                shift=bool(state & Gdk.ModifierType.SHIFT_MASK),
                super_key=bool(state & Gdk.ModifierType.SUPER_MASK),
            )
            if spec is None:
                # 纯修饰键按下途中静默等待主键；非法单键则给出提示
                if (
                    spec_from_key_name(
                        name, ctrl=True, alt=False, shift=False, super_key=False
                    )
                    is None
                    and spec_from_key_name(
                        name, ctrl=False, alt=False, shift=True, super_key=False
                    )
                    is None
                ):
                    return True
                hint_label.set_label(
                    "无效按键：需要配合 Ctrl、Alt、Super，或使用 Shift+Space（不支持其它单键）。"
                )
                return True
            dialog.close()
            self._apply_shortcut(action_id, spec)
            return True

        key_ctrl.connect("key-pressed", _on_key_pressed)
        dialog.add_controller(key_ctrl)
        dialog.present(self.window)
