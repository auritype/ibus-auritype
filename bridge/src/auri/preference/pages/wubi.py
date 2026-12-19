"""五笔设置页：86/98、四码唯一、五码顶字与选重键。"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.pages.base import PrefPage


class WubiPage(PrefPage):
    def __init__(self, coordinator, window) -> None:
        super().__init__(coordinator, window)

        scheme = self.make_group(
            "五笔方案",
            "86 与 98 使用独立的词库与学习命名空间；切换后新会话生效。",
        )
        self._variant_row, _ = self.make_combo_row(
            "码表版本",
            (("86", "86 版"), ("98", "98 版")),
            active_id="98" if self.prefs.wubi_variant == 98 else "86",
            on_changed=self._on_variant,
        )
        scheme.add(self._variant_row)
        self.add(scheme)

        rules = self.make_group("录入规则")
        self._auto_row = self.make_switch_row(
            "四码唯一自动上屏",
            subtitle="四码恰好只有一个精确候选时直接上屏",
            active=bool(self.prefs.wubi_auto_commit_unique),
            on_changed=self._on_auto_commit,
        )
        rules.add(self._auto_row)
        self._top_row = self.make_switch_row(
            "满四码再按字母顶字",
            subtitle="先上屏当前首选，再用新字母开始下一组编码",
            active=bool(self.prefs.wubi_top_commit_on_overflow),
            on_changed=self._on_top_commit,
        )
        rules.add(self._top_row)
        self._select_row = self.make_switch_row(
            "使用 ; / ' 选择第 2/3 个候选",
            subtitle="关闭后按普通标点处理，不参与选重",
            active=bool(self.prefs.wubi_select_keys_enabled),
            on_changed=self._on_select_keys,
        )
        rules.add(self._select_row)
        self._z_row, self._z_ids = self.make_combo_row(
            "Z 键行为",
            (
                ("commercial", "商业习惯（空闲重复 + 码中通配）"),
                ("repeat", "仅重复上次上屏"),
                ("wildcard", "仅通配（含码首）"),
                ("passthrough", "不占用 Z（透传）"),
            ),
            active_id=(
                self.prefs.wubi_z_behavior
                if self.prefs.wubi_z_behavior
                in ("commercial", "repeat", "wildcard", "passthrough")
                else "commercial"
            ),
            on_changed=self._on_z_behavior,
        )
        rules.add(self._z_row)
        self.add(rules)

        self._loading = False

    def sync_ui(self) -> None:
        self._loading = True
        try:
            self._variant_row.set_selected(1 if self.prefs.wubi_variant == 98 else 0)
            self._auto_row.set_active(bool(self.prefs.wubi_auto_commit_unique))
            self._top_row.set_active(bool(self.prefs.wubi_top_commit_on_overflow))
            self._select_row.set_active(bool(self.prefs.wubi_select_keys_enabled))
            target_z = (
                self.prefs.wubi_z_behavior
                if self.prefs.wubi_z_behavior
                in ("commercial", "repeat", "wildcard", "passthrough")
                else "commercial"
            )
            if target_z in self._z_ids:
                self._z_row.set_selected(self._z_ids.index(target_z))
        finally:
            self._loading = False

    def _on_variant(self, selected_id: str) -> None:
        if self._loading:
            return
        self.prefs.wubi_variant = 98 if int(selected_id) == 98 else 86
        self.commit_immediate("wubi_variant")

    def _on_auto_commit(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.wubi_auto_commit_unique = bool(active)
        self.commit_immediate("wubi_auto_commit_unique")

    def _on_top_commit(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.wubi_top_commit_on_overflow = bool(active)
        self.commit_immediate("wubi_top_commit_on_overflow")

    def _on_select_keys(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.wubi_select_keys_enabled = bool(active)
        self.commit_immediate("wubi_select_keys_enabled")

    def _on_z_behavior(self, selected_id: str) -> None:
        if self._loading:
            return
        self.prefs.wubi_z_behavior = (
            selected_id
            if selected_id in ("commercial", "repeat", "wildcard", "passthrough")
            else "commercial"
        )
        self.commit_immediate("wubi_z_behavior")
