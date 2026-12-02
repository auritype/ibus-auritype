"""模糊音折叠行组件（内嵌于拼音设置页）。"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.user_config import (
    DEFAULT_FUZZY_PAIRS,
    FUZZY_PAIR_LABELS,
    Prefs,
)
from gi.repository import Adw


class FuzzyExpanderSection:
    """将模糊音总开关与 10 组音节对封装为单个 Adw.ExpanderRow。"""

    def __init__(
        self,
        prefs: Prefs,
        on_commit: Callable[..., None],
    ) -> None:
        self._on_commit = on_commit
        self._loading = True

        self.expander = Adw.ExpanderRow(
            title="启用模糊音",
            subtitle="勾选需要等价匹配的声母与韵母对",
            show_enable_switch=True,
        )
        self.expander.set_enable_expansion(bool(prefs.fuzzy_enabled))
        self.expander.set_expanded(bool(prefs.fuzzy_enabled))
        self.expander.connect("notify::enable-expansion", self._on_enable_changed)

        self._pair_rows: dict[str, Adw.SwitchRow] = {}
        active_pairs = set(prefs.fuzzy_pairs)
        for key in DEFAULT_FUZZY_PAIRS:
            row = Adw.SwitchRow(title=FUZZY_PAIR_LABELS.get(key, key))
            row.set_active(key in active_pairs)
            row.connect("notify::active", self._on_pair_changed)
            self._pair_rows[key] = row
            self.expander.add_row(row)

        self._loading = False

    def sync_from_prefs(self, prefs: Prefs) -> None:
        self._loading = True
        try:
            self.expander.set_enable_expansion(bool(prefs.fuzzy_enabled))
            active_pairs = set(prefs.fuzzy_pairs)
            for key, row in self._pair_rows.items():
                row.set_active(key in active_pairs)
        finally:
            self._loading = False

    def apply_to_prefs_enable(self, prefs: Prefs) -> bool:
        if self._loading:
            return False
        prefs.fuzzy_enabled = bool(self.expander.get_enable_expansion())
        return True

    def apply_to_prefs_pairs(self, prefs: Prefs) -> bool:
        if self._loading:
            return False
        prefs.fuzzy_pairs = [
            key for key, row in self._pair_rows.items() if row.get_active()
        ]
        return True

    def _on_enable_changed(self, _row: Adw.ExpanderRow, _pspec: object) -> None:
        if self._loading:
            return
        self._on_commit("fuzzy_enabled")

    def _on_pair_changed(self, _row: Adw.SwitchRow, _pspec: object) -> None:
        if self._loading:
            return
        self._on_commit("fuzzy_pairs")
