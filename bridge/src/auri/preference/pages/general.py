"""常规设置页：默认中英模式、简繁输出、全半角标点与候选呈现说明。"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.pages.base import PrefPage
from gi.repository import Adw


class GeneralPage(PrefPage):
    def __init__(self, coordinator, window) -> None:
        super().__init__(coordinator, window)

        state_group = self.make_group(
            "输入状态",
            "设置激活输入法时的初始状态；输入过程中通过 Shift 或面板切换仅作用于当前会话。",
        )

        self._init_mode_row, self._init_mode_ids = self.make_combo_row(
            "默认输入模式",
            (("zh", "中文"), ("en", "英文")),
            subtitle="切换输入法或新建会话时采用的初始模式",
            active_id="zh" if self.prefs.init_chinese else "en",
            on_changed=self._on_init_mode,
        )
        state_group.add(self._init_mode_row)

        self._script_row, self._script_ids = self.make_combo_row(
            "输出字符集",
            (("0", "简体中文"), ("1", "繁体中文")),
            subtitle="控制上屏汉字与候选词条的简繁转换",
            active_id="1" if self.prefs.output_script == 1 else "0",
            on_changed=self._on_script,
        )
        state_group.add(self._script_row)

        self._width_row, self._width_ids = self.make_combo_row(
            "标点符号宽度",
            (("0", "半角标点"), ("1", "全角标点")),
            subtitle="中文模式下切换标点形状（默认 Shift+Space）；字母与数字保持半角",
            active_id="1" if self.prefs.punct_width == 1 else "0",
            on_changed=self._on_width,
        )
        state_group.add(self._width_row)
        self.add(state_group)

        rules_group = self.make_group("候选栏规则")
        reading_row = Adw.ActionRow(
            title="纠错读音提示与每页候选数",
            subtitle=(
                "仅对触发纠错的字在字后标注带调拼音，例如随(suí)时；"
                "打对的字与精确词不显示拼音。候选栏每页固定 5 项（数字键 1–5）。"
            ),
        )
        reading_row.set_activatable(False)
        rules_group.add(reading_row)
        self.add(rules_group)

        self._loading = False

    def sync_ui(self) -> None:
        self._loading = True
        try:
            self._init_mode_row.set_selected(0 if self.prefs.init_chinese else 1)
            self._script_row.set_selected(1 if self.prefs.output_script == 1 else 0)
            self._width_row.set_selected(1 if self.prefs.punct_width == 1 else 0)
        finally:
            self._loading = False

    def _on_init_mode(self, selected_id: str) -> None:
        if self._loading:
            return
        self.prefs.init_chinese = selected_id == "zh"
        self.commit_immediate("init_chinese")

    def _on_script(self, selected_id: str) -> None:
        if self._loading:
            return
        self.prefs.output_script = 1 if selected_id == "1" else 0
        self.commit_immediate("output_script")

    def _on_width(self, selected_id: str) -> None:
        if self._loading:
            return
        self.prefs.punct_width = 1 if selected_id == "1" else 0
        self.commit_immediate("punct_width")
