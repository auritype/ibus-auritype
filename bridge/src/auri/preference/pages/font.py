"""外观设置页：候选字体家族（搜索 + 自定义输入）、排版参数、可空主题色与跨桌面缩放（REQ-3）。"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.font_catalog import (
    DEFAULT_FAMILY_ID,
    DEFAULT_FAMILY_LABEL,
    list_cjk_families,
)
from auri.preference.pages.base import PrefPage, widget_has_focus
from auri.preference.user_config import (
    FONT_LETTER_SPACING_MAX,
    FONT_LETTER_SPACING_MIN,
    FONT_LINE_HEIGHT_MAX,
    FONT_LINE_HEIGHT_MIN,
    FONT_SIZE_MAX,
    FONT_SIZE_MIN,
    FONT_WEIGHT_MAX,
    FONT_WEIGHT_MIN,
    CandidateFont,
    format_font_color,
    parse_font_color,
    reset_candidate_font,
)
from gi.repository import Adw, Gdk, Gtk

CUSTOM_FAMILY_ID = "__custom_family__"
CUSTOM_FAMILY_LABEL = "自定义字体家族名…"
_DEFAULT_PICKER_RGBA = 0x2A6FE8FF


def _int_to_rgba(color: int) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    rgba.red = ((color >> 24) & 0xFF) / 255.0
    rgba.green = ((color >> 16) & 0xFF) / 255.0
    rgba.blue = ((color >> 8) & 0xFF) / 255.0
    rgba.alpha = (color & 0xFF) / 255.0
    return rgba


def _rgba_to_int(rgba: Gdk.RGBA) -> int:
    r = max(0, min(255, int(round(rgba.red * 255.0))))
    g = max(0, min(255, int(round(rgba.green * 255.0))))
    b = max(0, min(255, int(round(rgba.blue * 255.0))))
    a = max(0, min(255, int(round(rgba.alpha * 255.0))))
    return (r << 24) | (g << 16) | (b << 8) | a


class FontPage(PrefPage):
    def __init__(self, coordinator, window) -> None:
        super().__init__(coordinator, window)

        font = self.prefs.font
        typo_group = self.make_group(
            "字体与排版",
            "仅作用于自绘候选面板，修改后即时热更新，无需重启输入法。"
            "默认内置阿里巴巴普惠体 3.0（覆盖常用字与 GB18030 L3 生僻字）。",
        )

        cjk_names = list_cjk_families()
        self._known_families = set(cjk_names)
        family_options: list[tuple[str, str]] = [
            (DEFAULT_FAMILY_ID, DEFAULT_FAMILY_LABEL),
            *((name, name) for name in cjk_names),
            (CUSTOM_FAMILY_ID, CUSTOM_FAMILY_LABEL),
        ]
        init_family = font.family.strip()
        if not init_family:
            active_family_id = DEFAULT_FAMILY_ID
        elif init_family in self._known_families:
            active_family_id = init_family
        else:
            active_family_id = CUSTOM_FAMILY_ID

        self._family_row, self._family_ids = self.make_combo_row(
            "字体家族",
            family_options,
            subtitle="可搜索系统已安装中文字体，或选择「自定义」手动填写家族名",
            active_id=active_family_id,
            enable_search=True,
            on_changed=self._on_family_combo_changed,
        )
        typo_group.add(self._family_row)

        self._custom_family_row = self.make_entry_row(
            "自定义字体家族名",
            init_family if active_family_id == CUSTOM_FAMILY_ID else "",
            on_changed=self._on_custom_family_changed,
            on_activated=self._on_custom_family_activated,
        )
        self._custom_family_row.set_visible(active_family_id == CUSTOM_FAMILY_ID)
        typo_group.add(self._custom_family_row)

        self._size_row = self.make_spin_row(
            "字号（逻辑像素）",
            font.size,
            FONT_SIZE_MIN,
            FONT_SIZE_MAX,
            1.0,
            0,
            on_changed=self._on_size_changed,
        )
        typo_group.add(self._size_row)

        self._weight_row = self.make_spin_row(
            "字重（100–900）",
            float(font.weight),
            float(FONT_WEIGHT_MIN),
            float(FONT_WEIGHT_MAX),
            50.0,
            0,
            on_changed=self._on_weight_changed,
        )
        typo_group.add(self._weight_row)

        self._italic_row = self.make_switch_row(
            "斜体样式",
            active=font.italic,
            on_changed=self._on_italic_changed,
        )
        typo_group.add(self._italic_row)

        self._line_height_row = self.make_spin_row(
            "行高倍数",
            font.line_height,
            FONT_LINE_HEIGHT_MIN,
            FONT_LINE_HEIGHT_MAX,
            0.05,
            2,
            on_changed=self._on_line_height_changed,
        )
        typo_group.add(self._line_height_row)

        self._letter_spacing_row = self.make_spin_row(
            "字间距（逻辑像素）",
            font.letter_spacing,
            FONT_LETTER_SPACING_MIN,
            FONT_LETTER_SPACING_MAX,
            0.1,
            1,
            on_changed=self._on_letter_spacing_changed,
        )
        typo_group.add(self._letter_spacing_row)

        self._fallback_row = self.make_entry_row(
            "回退字体链（逗号分隔）",
            ", ".join(font.fallback),
            on_changed=self._on_fallback_changed,
            on_activated=self._on_fallback_activated,
        )
        typo_group.add(self._fallback_row)
        self.add(typo_group)

        # ── 颜色与缩放 ──
        theme_group = self.make_group("颜色与桌面缩放")
        follow_theme = font.color is None
        self._follow_theme_row = self.make_switch_row(
            "跟随桌面主题文字色",
            subtitle="开启时自动适配桌面浅色、深色与高对比度模式",
            active=follow_theme,
            on_changed=self._on_follow_theme_changed,
        )
        theme_group.add(self._follow_theme_row)

        self._color_picker_row = Adw.ActionRow(
            title="自定义文字取色器",
            subtitle="选择候选正文颜色与不透明度",
        )
        color_dialog = Gtk.ColorDialog(with_alpha=True)
        self._color_btn = Gtk.ColorDialogButton(dialog=color_dialog)
        self._color_btn.set_valign(Gtk.Align.CENTER)
        self._color_btn.set_rgba(
            _int_to_rgba(font.color if font.color is not None else _DEFAULT_PICKER_RGBA)
        )
        self._color_btn.connect("notify::rgba", self._on_color_btn_changed)
        self._color_picker_row.add_suffix(self._color_btn)
        self._color_picker_row.set_visible(not follow_theme)
        theme_group.add(self._color_picker_row)

        self._color_hex_row = self.make_entry_row(
            "颜色十六进制（#RRGGBB 或 #RRGGBBAA）",
            format_font_color(font.color) if font.color is not None else "",
            on_changed=self._on_color_hex_changed,
            on_activated=self._on_color_hex_activated,
        )
        self._color_hex_row.set_visible(not follow_theme)
        theme_group.add(self._color_hex_row)

        self._scale_row = self.make_switch_row(
            "跟随系统字体缩放",
            subtitle="GNOME 下跟随 text-scaling-factor；KDE Plasma / X11 下由显示器全局缩放与 Xft.dpi 控制",
            active=font.scale_with_system,
            on_changed=self._on_scale_changed,
        )
        theme_group.add(self._scale_row)

        reset_row = Adw.ActionRow(
            title="恢复默认外观",
            subtitle="还原内置普惠体、默认字号与跟随桌面主题配色",
        )
        reset_btn = Gtk.Button(label="恢复默认")
        reset_btn.set_valign(Gtk.Align.CENTER)
        reset_btn.connect("clicked", self._on_reset_clicked)
        reset_row.add_suffix(reset_btn)
        theme_group.add(reset_row)
        self.add(theme_group)

        self._loading = False

    def sync_ui(self) -> None:
        self._loading = True
        try:
            f = self.prefs.font
            fam = f.family.strip()
            if not fam:
                self._family_row.set_selected(0)
                self._custom_family_row.set_visible(False)
            elif fam in self._known_families:
                self._family_row.set_selected(self._family_ids.index(fam))
                self._custom_family_row.set_visible(False)
            else:
                self._family_row.set_selected(self._family_ids.index(CUSTOM_FAMILY_ID))
                self._custom_family_row.set_visible(True)
                if not widget_has_focus(self._custom_family_row):
                    self._custom_family_row.set_text(fam)

            if not widget_has_focus(self._size_row):
                self._size_row.set_value(float(f.size))
            if not widget_has_focus(self._weight_row):
                self._weight_row.set_value(float(f.weight))
            self._italic_row.set_active(bool(f.italic))
            if not widget_has_focus(self._line_height_row):
                self._line_height_row.set_value(float(f.line_height))
            if not widget_has_focus(self._letter_spacing_row):
                self._letter_spacing_row.set_value(float(f.letter_spacing))
            if not widget_has_focus(self._fallback_row):
                self._fallback_row.set_text(", ".join(f.fallback))

            follow_theme = f.color is None
            self._follow_theme_row.set_active(follow_theme)
            self._color_picker_row.set_visible(not follow_theme)
            self._color_hex_row.set_visible(not follow_theme)
            if f.color is not None:
                self._color_btn.set_rgba(_int_to_rgba(f.color))
                if not widget_has_focus(self._color_hex_row):
                    self._color_hex_row.set_text(format_font_color(f.color))
            elif not widget_has_focus(self._color_hex_row):
                self._color_hex_row.set_text("")

            self._scale_row.set_active(bool(f.scale_with_system))
        finally:
            self._loading = False

    def _mutate_font(self, *, immediate: bool, **kwargs: object) -> None:
        if self._loading:
            return
        merged = {**self.prefs.font.__dict__, **kwargs}
        self.prefs.font = CandidateFont(**merged)
        if immediate:
            self.commit_immediate("font")
        else:
            self.commit_debounced("font")

    def _on_family_combo_changed(self, selected_id: str) -> None:
        if self._loading:
            return
        if selected_id == DEFAULT_FAMILY_ID:
            self._custom_family_row.set_visible(False)
            self._mutate_font(immediate=True, family="")
        elif selected_id == CUSTOM_FAMILY_ID:
            self._custom_family_row.set_visible(True)
            typed = self._custom_family_row.get_text().strip()
            self._mutate_font(immediate=True, family=typed)
        else:
            self._custom_family_row.set_visible(False)
            self._mutate_font(immediate=True, family=selected_id)

    def _on_custom_family_changed(self, text: str) -> None:
        self._mutate_font(immediate=False, family=text.strip())

    def _on_custom_family_activated(self, text: str) -> None:
        self._mutate_font(immediate=True, family=text.strip())

    def _on_size_changed(self, value: float) -> None:
        self._mutate_font(immediate=False, size=float(value))

    def _on_weight_changed(self, value: float) -> None:
        self._mutate_font(immediate=False, weight=int(round(value)))

    def _on_italic_changed(self, active: bool) -> None:
        self._mutate_font(immediate=True, italic=active)

    def _on_line_height_changed(self, value: float) -> None:
        self._mutate_font(immediate=False, line_height=float(value))

    def _on_letter_spacing_changed(self, value: float) -> None:
        self._mutate_font(immediate=False, letter_spacing=float(value))

    def _on_fallback_changed(self, text: str) -> None:
        parts = [p.strip() for p in text.split(",") if p.strip()]
        self._mutate_font(immediate=False, fallback=parts)

    def _on_fallback_activated(self, text: str) -> None:
        parts = [p.strip() for p in text.split(",") if p.strip()]
        self._mutate_font(immediate=True, fallback=parts)

    def _on_follow_theme_changed(self, active: bool) -> None:
        if self._loading:
            return
        self._color_picker_row.set_visible(not active)
        self._color_hex_row.set_visible(not active)
        if active:
            self._mutate_font(immediate=True, color=None)
        else:
            chosen = _rgba_to_int(self._color_btn.get_rgba())
            self._loading = True
            try:
                self._color_hex_row.set_text(format_font_color(chosen))
            finally:
                self._loading = False
            self._mutate_font(immediate=True, color=chosen)

    def _on_color_btn_changed(self, btn: Gtk.ColorDialogButton, _pspec: object) -> None:
        if self._loading or self._follow_theme_row.get_active():
            return
        chosen = _rgba_to_int(btn.get_rgba())
        self._loading = True
        try:
            self._color_hex_row.set_text(format_font_color(chosen))
        finally:
            self._loading = False
        self._mutate_font(immediate=True, color=chosen)

    def _on_color_hex_changed(self, text: str) -> None:
        if self._loading or self._follow_theme_row.get_active():
            return
        parsed = parse_font_color(text.strip())
        if parsed is None:
            # 输入中途（如刚敲下 "#"）保持不写回、不抹除文本，待合法后再同步取色器与落盘
            return
        self._loading = True
        try:
            self._color_btn.set_rgba(_int_to_rgba(parsed))
        finally:
            self._loading = False
        self._mutate_font(immediate=False, color=parsed)

    def _on_color_hex_activated(self, text: str) -> None:
        if self._loading or self._follow_theme_row.get_active():
            return
        parsed = parse_font_color(text.strip())
        if parsed is not None:
            self._mutate_font(immediate=True, color=parsed)

    def _on_scale_changed(self, active: bool) -> None:
        self._mutate_font(immediate=True, scale_with_system=active)

    def _on_reset_clicked(self, _btn: Gtk.Button) -> None:
        if self._loading:
            return
        reset_candidate_font(self.prefs)
        self.sync_ui()
        self.commit_immediate("font")
        self.toast("已恢复默认候选外观")
