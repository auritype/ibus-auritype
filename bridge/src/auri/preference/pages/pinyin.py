"""拼音设置页：全双拼方案、双拼布局、纠错与模糊音。"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.pages.base import PrefPage
from auri.preference.pages.fuzzy import FuzzyExpanderSection  # noqa: E402
from auri.preference.user_config import (  # noqa: E402
    SCHEME_FULL_PINYIN,
    SCHEME_SHUANGPIN,
    SHUANGPIN_SCHEME_LABELS,
)


class PinyinPage(PrefPage):
    def __init__(self, coordinator, window) -> None:
        super().__init__(coordinator, window)

        scheme_group = self.make_group(
            "输入方案",
            "全拼已包含简拼输入支持，无需单独开启简拼选项。",
        )

        is_shuangpin = self.prefs.input_scheme == SCHEME_SHUANGPIN
        self._scheme_row, _ = self.make_combo_row(
            "拼音模式",
            (
                (str(SCHEME_FULL_PINYIN), "全拼"),
                (str(SCHEME_SHUANGPIN), "双拼"),
            ),
            active_id=str(SCHEME_SHUANGPIN if is_shuangpin else SCHEME_FULL_PINYIN),
            on_changed=self._on_scheme_changed,
        )
        scheme_group.add(self._scheme_row)

        shuangpin_options = [
            (str(val), label) for val, label in SHUANGPIN_SCHEME_LABELS
        ]
        self._shuangpin_row, self._shuangpin_ids = self.make_combo_row(
            "双拼键位方案",
            shuangpin_options,
            active_id=str(self.prefs.shuangpin_scheme),
            on_changed=self._on_shuangpin_scheme,
        )
        self._shuangpin_row.set_sensitive(is_shuangpin)
        scheme_group.add(self._shuangpin_row)

        self._show_raw_row = self.make_switch_row(
            "显示双拼原始按键",
            subtitle="在组合行直接展示双拼键码而非展开后的全拼字母",
            active=self.prefs.shuangpin_show_raw,
            on_changed=self._on_show_raw,
        )
        self._show_raw_row.set_sensitive(is_shuangpin)
        scheme_group.add(self._show_raw_row)
        self.add(scheme_group)

        tolerance_group = self.make_group("容错与模糊音")
        self._correction_row = self.make_switch_row(
            "拼音纠错",
            subtitle="自动容错相邻键位误触与常见顺序颠倒",
            active=self.prefs.correction_enabled,
            on_changed=self._on_correction,
        )
        tolerance_group.add(self._correction_row)

        self._fuzzy_section = FuzzyExpanderSection(self.prefs, self._on_fuzzy_changed)
        tolerance_group.add(self._fuzzy_section.expander)
        self.add(tolerance_group)

        self._loading = False

    def sync_ui(self) -> None:
        self._loading = True
        try:
            is_shuangpin = self.prefs.input_scheme == SCHEME_SHUANGPIN
            self._scheme_row.set_selected(1 if is_shuangpin else 0)
            target_sp = str(self.prefs.shuangpin_scheme)
            if target_sp in self._shuangpin_ids:
                self._shuangpin_row.set_selected(self._shuangpin_ids.index(target_sp))
            self._shuangpin_row.set_sensitive(is_shuangpin)
            self._show_raw_row.set_active(bool(self.prefs.shuangpin_show_raw))
            self._show_raw_row.set_sensitive(is_shuangpin)
            self._correction_row.set_active(bool(self.prefs.correction_enabled))
            self._fuzzy_section.sync_from_prefs(self.prefs)
        finally:
            self._loading = False

    def _on_scheme_changed(self, selected_id: str) -> None:
        if self._loading:
            return
        is_shuangpin = int(selected_id) == SCHEME_SHUANGPIN
        self.prefs.input_scheme = (
            SCHEME_SHUANGPIN if is_shuangpin else SCHEME_FULL_PINYIN
        )
        self._shuangpin_row.set_sensitive(is_shuangpin)
        self._show_raw_row.set_sensitive(is_shuangpin)
        self.commit_immediate("input_scheme")

    def _on_shuangpin_scheme(self, selected_id: str) -> None:
        if self._loading:
            return
        self.prefs.shuangpin_scheme = int(selected_id)
        self.commit_immediate("shuangpin_scheme")

    def _on_show_raw(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.shuangpin_show_raw = active
        self.commit_immediate("shuangpin_show_raw")

    def _on_correction(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.correction_enabled = active
        self.commit_immediate("correction_enabled")

    def _on_fuzzy_changed(self, field_name: str) -> None:
        if self._loading:
            return
        if field_name == "fuzzy_enabled":
            if self._fuzzy_section.apply_to_prefs_enable(self.prefs):
                self.commit_immediate("fuzzy_enabled")
        elif field_name == "fuzzy_pairs":
            if self._fuzzy_section.apply_to_prefs_pairs(self.prefs):
                self.commit_immediate("fuzzy_pairs")
