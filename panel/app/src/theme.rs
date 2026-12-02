//! 配色。默认跟随系统深浅色；高对比度覆盖用户颜色（ui-native-panel.md §7）。
//!
//! 品牌气质：AuriType = Aura（光环 / 气场 / 声场）+ Type。无门户 accent 时选中
//! 行用声波蓝系；深色下面板外有一圈极淡的声波蓝→极光紫气场。

/// 声波蓝 —— 品牌主色（气场、强调）。
pub const SONIC_BLUE: u32 = 0x3B8CFF;
/// 声波蓝（深）—— 选中行底色。白字对比度 ≥ 4.5:1（WCAG AA 正文）。
pub const SONIC_BLUE_DEEP: u32 = 0x2A6FE8;
/// 极光紫 —— 深色气场外圈 tint，不作铺底。白字对比度仅 ≈ 3.9:1，不承载文字。
pub const AURORA_PURPLE: u32 = 0x7B6CFF;
/// 极光紫（深）—— 选中块渐变终点。白字对比度 ≥ 4.5:1。
pub const AURORA_PURPLE_DEEP: u32 = 0x6A5AF0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rgba {
    pub r: f64,
    pub g: f64,
    pub b: f64,
    pub a: f64,
}

impl Rgba {
    pub const fn rgb(hex: u32) -> Self {
        Self::rgba(hex, 1.0)
    }

    pub const fn rgba(hex: u32, a: f64) -> Self {
        Self {
            r: ((hex >> 16) & 0xFF) as f64 / 255.0,
            g: ((hex >> 8) & 0xFF) as f64 / 255.0,
            b: (hex & 0xFF) as f64 / 255.0,
            a,
        }
    }

    /// 协议颜色 `0xRRGGBBAA`。
    pub fn from_protocol(c: u32) -> Self {
        Self::rgba(c >> 8, (c & 0xFF) as f64 / 255.0)
    }

    pub fn lerp(self, other: Self, t: f64) -> Self {
        let t = t.clamp(0.0, 1.0);
        Self {
            r: self.r + (other.r - self.r) * t,
            g: self.g + (other.g - self.g) * t,
            b: self.b + (other.b - self.b) * t,
            a: self.a + (other.a - self.a) * t,
        }
    }
}

/// sRGB 相对亮度。门户给出的主题色据此决定选中行用白字还是深字。
pub fn relative_luminance(c: Rgba) -> f64 {
    let lin = |u: f64| {
        if u <= 0.04045 {
            u / 12.92
        } else {
            ((u + 0.055) / 1.055).powf(2.4)
        }
    };
    0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b)
}

/// WCAG 对比度（忽略 alpha）。
pub fn contrast_ratio(a: Rgba, b: Rgba) -> f64 {
    let (la, lb) = (relative_luminance(a), relative_luminance(b));
    let (hi, lo) = if la > lb { (la, lb) } else { (lb, la) };
    (hi + 0.05) / (lo + 0.05)
}

/// 在填充色上对比度更高的文字色（白或深灰）。
pub fn text_on(fill: Rgba) -> Rgba {
    let dark = Rgba::rgb(0x1F1F1F);
    let white = Rgba::rgb(0xFFFFFF);
    if contrast_ratio(fill, dark) > contrast_ratio(fill, white) {
        dark
    } else {
        white
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Scheme {
    #[default]
    Light,
    Dark,
    HighContrast,
}

/// 外投阴影：`color.a` 为紧贴面板边缘处的总不透明度，向外按二次曲线衰减到 0。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Shadow {
    pub color: Rgba,
    /// 逻辑像素。
    pub blur: f64,
    /// 纵向偏移（逻辑像素，向下为正）。
    pub dy: f64,
}

impl Shadow {
    pub const NONE: Shadow = Shadow {
        color: Rgba::rgba(0x000000, 0.0),
        blur: 0.0,
        dy: 0.0,
    };

    pub fn visible(&self) -> bool {
        self.color.a > 0.0 && self.blur > 0.0
    }
}

/// 阴影所需的表面外边距（逻辑像素）。
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Margins {
    pub side: f64,
    pub top: f64,
    pub bottom: f64,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Theme {
    /// 面板底色渐变顶部（或实心底时的整板色）。
    pub background: Rgba,
    /// 面板底色渐变底部。
    pub background_bottom: Rgba,
    /// 玻璃上沿高光（alpha=0 表示不画）。
    pub glass_rim: Rgba,
    /// 外轮廓：高对比度，或无合成器时（没有阴影可以界定边缘）。
    pub border: Rgba,
    pub text: Rgba,
    pub label: Rgba,
    /// 未选中候选序号。比 `label` 更淡，避免和词条抢视线。
    pub index: Rgba,
    /// 辅助行（Ghost / 来源以外的弱信息）。组合区拼音不用这一色。
    pub secondary: Rgba,
    /// 拼音音节分隔符。比字母更淡，只标出边界。高对比度与字母同色。
    pub separator: Rgba,
    /// Ghost 行浅槽的表面与边缘。拼音行和候选行不铺这层底。
    pub rail_bg: Rgba,
    pub rail_border: Rgba,
    /// 组合行与候选行之间的固定分割线；Ghost 一侧不画。
    pub rule: Rgba,
    /// 远端品牌微文案。
    pub brand: Rgba,
    /// 选中块渐变起点（左）。
    pub highlight_bg: Rgba,
    /// 选中块渐变终点（右）；与起点相同即纯色。
    pub highlight_bg_end: Rgba,
    pub highlight_text: Rgba,
    /// 选中块下的聚焦光。
    pub highlight_glow: Shadow,
    /// 选中块上沿内高光（alpha=0 表示不画）。
    pub highlight_sheen: Rgba,
    /// 指针悬停底色（候选与可用的翻页按钮）。
    pub hover_bg: Rgba,
    /// 指针悬停描边（高对比度；alpha=0 表示不画）。
    pub hover_border: Rgba,
    /// preedit 光标「|」。
    pub caret: Rgba,
    pub disabled: Rgba,
    /// 高对比度：任何表面都描边。
    pub stroke_outline: bool,
    /// ARGB 下走渐变 + 上沿高光。
    pub frosted: bool,
    /// 合成器确实模糊了背后内容时的玻璃不透明度（顶、底）；只对 `frosted` 生效。
    pub blurred_alpha: (f64, f64),
    /// 玻璃内侧光边：上沿取该色，两侧渐弱，底边近乎消失（alpha=0 表示不画）。
    pub edge_light: Rgba,
    /// 磨砂颗粒强度（0 表示不画）。
    pub grain: f64,
    /// 左上角的品牌光源（径向渐变，alpha=0 表示不画）。
    pub corner_light: Rgba,
    /// 主光源阴影（向下偏移，定义「浮起」）。
    pub key_shadow: Shadow,
    /// 环境阴影（贴边，替代描边界定轮廓）。
    pub ambient_shadow: Shadow,
    /// 品牌气场（深色）；`blur == 0` 表示不画。
    pub glow: Shadow,
}

impl Theme {
    pub fn for_scheme(scheme: Scheme, user_text: Option<u32>, accent: Option<Rgba>) -> Self {
        // 没有合成器模糊时，半透明只会把底下的文字透进来；面板保持 ≥ 0.92 不透明，
        // 空间感靠阴影、冷色渐变与上沿高光。
        let mut t = match scheme {
            Scheme::Light => Theme {
                background: Rgba::rgba(0xF8FAFE, 0.94),
                background_bottom: Rgba::rgba(0xEEF2FA, 0.96),
                glass_rim: Rgba::rgba(0xFFFFFF, 0.70),
                border: Rgba::rgba(0x1A2A55, 0.18),
                text: Rgba::rgb(0x18202F),
                label: Rgba::rgb(0x5B6577),
                index: Rgba::rgb(0x78828E),
                secondary: Rgba::rgb(0x566174),
                separator: Rgba::rgb(0x8490A2),
                rail_bg: Rgba::rgba(0xDCE4F2, 0.58),
                rail_border: Rgba::rgba(0x1A2A55, 0.14),
                rule: Rgba::rgba(0x1A2A55, 0.28),
                brand: Rgba::rgb(0x758096),
                highlight_bg: Rgba::rgb(SONIC_BLUE_DEEP),
                highlight_bg_end: Rgba::rgb(AURORA_PURPLE_DEEP),
                highlight_text: Rgba::rgb(0xFFFFFF),
                highlight_glow: Shadow {
                    color: Rgba::rgba(SONIC_BLUE_DEEP, 0.26),
                    blur: 8.0,
                    dy: 2.0,
                },
                highlight_sheen: Rgba::rgba(0xFFFFFF, 0.28),
                hover_bg: Rgba::rgba(0x1A2A55, 0.07),
                hover_border: Rgba::rgba(0x000000, 0.0),
                caret: Rgba::rgb(SONIC_BLUE_DEEP),
                disabled: Rgba::rgb(0xB8BFCC),
                stroke_outline: false,
                frosted: true,
                blurred_alpha: (0.78, 0.82),
                edge_light: Rgba::rgba(0xFFFFFF, 0.90),
                grain: 0.022,
                corner_light: Rgba::rgb(SONIC_BLUE)
                    .lerp(Rgba::rgb(AURORA_PURPLE), 0.5)
                    .with_alpha(0.05),
                key_shadow: Shadow {
                    color: Rgba::rgba(0x1A2A55, 0.16),
                    blur: 16.0,
                    dy: 4.0,
                },
                ambient_shadow: Shadow {
                    color: Rgba::rgba(0x1A2A55, 0.12),
                    blur: 2.5,
                    dy: 0.0,
                },
                glow: Shadow::NONE,
            },
            Scheme::Dark => Theme {
                background: Rgba::rgba(0x1E283B, 0.93),
                background_bottom: Rgba::rgba(0x141B2B, 0.95),
                glass_rim: Rgba::rgba(0x9DB8FF, 0.12),
                border: Rgba::rgba(0xFFFFFF, 0.14),
                text: Rgba::rgb(0xEEF2FA),
                label: Rgba::rgb(0x9AA6BA),
                index: Rgba::rgb(0x7C889C),
                secondary: Rgba::rgb(0xA5AFC2),
                separator: Rgba::rgb(0x6A7688),
                rail_bg: Rgba::rgba(0x2A3144, 0.78),
                rail_border: Rgba::rgba(0x46516B, 0.48),
                rule: Rgba::rgba(0x3A445A, 0.82),
                brand: Rgba::rgb(0x8F9AAF),
                highlight_bg: Rgba::rgb(SONIC_BLUE_DEEP),
                highlight_bg_end: Rgba::rgb(AURORA_PURPLE_DEEP),
                highlight_text: Rgba::rgb(0xFFFFFF),
                highlight_glow: Shadow {
                    color: Rgba::rgba(SONIC_BLUE, 0.42),
                    blur: 10.0,
                    dy: 2.0,
                },
                highlight_sheen: Rgba::rgba(0xFFFFFF, 0.22),
                hover_bg: Rgba::rgba(0xDCE6FF, 0.08),
                hover_border: Rgba::rgba(0x000000, 0.0),
                caret: Rgba::rgb(SONIC_BLUE),
                disabled: Rgba::rgb(0x4A5468),
                stroke_outline: false,
                frosted: true,
                blurred_alpha: (0.82, 0.86),
                edge_light: Rgba::rgba(0xDCE6FF, 0.18),
                grain: 0.035,
                corner_light: Rgba::rgba(AURORA_PURPLE, 0.08),
                key_shadow: Shadow {
                    color: Rgba::rgba(0x000000, 0.42),
                    blur: 16.0,
                    dy: 4.0,
                },
                ambient_shadow: Shadow {
                    color: Rgba::rgba(0x000000, 0.30),
                    blur: 2.0,
                    dy: 0.0,
                },
                glow: Shadow {
                    color: Rgba::rgb(SONIC_BLUE)
                        .lerp(Rgba::rgb(AURORA_PURPLE), 0.35)
                        .with_alpha(0.10),
                    blur: 14.0,
                    dy: 0.0,
                },
            },
            Scheme::HighContrast => Theme {
                background: Rgba::rgb(0x000000),
                background_bottom: Rgba::rgb(0x000000),
                glass_rim: Rgba::rgba(0x000000, 0.0),
                border: Rgba::rgb(0xFFFFFF),
                text: Rgba::rgb(0xFFFFFF),
                label: Rgba::rgb(0xFFFFFF),
                index: Rgba::rgb(0xFFFFFF),
                secondary: Rgba::rgb(0xFFFFFF),
                separator: Rgba::rgb(0xFFFFFF),
                rail_bg: Rgba::rgb(0x000000),
                rail_border: Rgba::rgb(0xFFFFFF),
                rule: Rgba::rgb(0xFFFFFF),
                brand: Rgba::rgb(0xFFFFFF),
                highlight_bg: Rgba::rgb(0xFFFF00),
                highlight_bg_end: Rgba::rgb(0xFFFF00),
                highlight_text: Rgba::rgb(0x000000),
                highlight_glow: Shadow::NONE,
                highlight_sheen: Rgba::rgba(0x000000, 0.0),
                hover_bg: Rgba::rgba(0x000000, 0.0),
                hover_border: Rgba::rgb(0xFFFFFF),
                caret: Rgba::rgb(0xFFFFFF),
                disabled: Rgba::rgb(0x808080),
                stroke_outline: true,
                frosted: false,
                blurred_alpha: (1.0, 1.0),
                edge_light: Rgba::rgba(0x000000, 0.0),
                grain: 0.0,
                corner_light: Rgba::rgba(0x000000, 0.0),
                key_shadow: Shadow::NONE,
                ambient_shadow: Shadow::NONE,
                glow: Shadow::NONE,
            },
        };
        if scheme != Scheme::HighContrast {
            if let Some(c) = user_text {
                t.text = Rgba::from_protocol(c);
                t.caret = t.text;
            }
            if let Some(bg) = accent {
                // 用户主题色：纯色，不叠品牌渐变。
                t.highlight_bg = Rgba { a: 1.0, ..bg };
                t.highlight_bg_end = t.highlight_bg;
                t.highlight_text = text_on(t.highlight_bg);
                t.highlight_glow.color = bg.with_alpha(t.highlight_glow.color.a);
                if user_text.is_none() {
                    t.caret = t.highlight_bg;
                }
            }
        }
        t
    }

    /// 背后内容已被合成器模糊：玻璃可以更通透（透进来的只是色块，不再是能读的文字）。
    pub fn over_blur(mut self) -> Self {
        if self.frosted {
            self.background.a = self.blurred_alpha.0;
            self.background_bottom.a = self.blurred_alpha.1;
        }
        self
    }

    pub fn shadows(&self) -> [Shadow; 3] {
        [self.glow, self.key_shadow, self.ambient_shadow]
    }

    /// 让所有可见阴影完整落在表面内所需的外边距。
    pub fn shadow_margins(&self) -> Margins {
        let mut m = Margins::default();
        for s in self.shadows().iter().filter(|s| s.visible()) {
            m.side = m.side.max(s.blur);
            m.top = m.top.max(s.blur - s.dy);
            m.bottom = m.bottom.max(s.blur + s.dy);
        }
        Margins {
            side: m.side.ceil(),
            top: m.top.max(0.0).ceil(),
            bottom: m.bottom.max(0.0).ceil(),
        }
    }
}

impl Rgba {
    pub const fn with_alpha(self, a: f64) -> Self {
        Self { a, ..self }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 半透明底合成到最不利的桌面背景上（与文字明暗相同的一侧）。
    fn over(fg: Rgba, bg: Rgba) -> Rgba {
        let a = fg.a;
        Rgba {
            r: fg.r * a + bg.r * (1.0 - a),
            g: fg.g * a + bg.g * (1.0 - a),
            b: fg.b * a + bg.b * (1.0 - a),
            a: 1.0,
        }
    }

    #[test]
    fn protocol_color_is_rrggbbaa() {
        let c = Rgba::from_protocol(0xFF000080);
        assert_eq!((c.r, c.g, c.b), (1.0, 0.0, 0.0));
        assert!((c.a - 128.0 / 255.0).abs() < 1e-9);
    }

    #[test]
    fn high_contrast_ignores_user_color() {
        let t = Theme::for_scheme(Scheme::HighContrast, Some(0xFF0000FF), None);
        assert_eq!(t.text, Rgba::rgb(0xFFFFFF));
        let t = Theme::for_scheme(Scheme::Light, Some(0xFF0000FF), None);
        assert_eq!(t.text, Rgba::rgb(0xFF0000));
    }

    #[test]
    fn accent_paints_highlight_and_high_contrast_ignores_it() {
        let yellow = Rgba::rgb(0xF5C211);
        let t = Theme::for_scheme(Scheme::Light, None, Some(yellow));
        assert_eq!(t.highlight_bg, Rgba { a: 1.0, ..yellow });
        assert_eq!(
            t.highlight_bg_end, t.highlight_bg,
            "accent is solid, no brand gradient"
        );
        assert_eq!(t.highlight_text, Rgba::rgb(0x1F1F1F));
        let blue = Rgba::rgb(0x1C71D8);
        let t = Theme::for_scheme(Scheme::Dark, None, Some(blue));
        assert_eq!(t.highlight_text, Rgba::rgb(0xFFFFFF));
        let t = Theme::for_scheme(Scheme::HighContrast, None, Some(yellow));
        assert_eq!(t.highlight_bg, Rgba::rgb(0xFFFF00));
        assert_eq!(t.highlight_text, Rgba::rgb(0x000000));
    }

    #[test]
    fn default_highlight_meets_wcag_aa_along_the_gradient() {
        for scheme in [Scheme::Light, Scheme::Dark] {
            let t = Theme::for_scheme(scheme, None, None);
            assert_eq!(t.highlight_bg, Rgba::rgb(SONIC_BLUE_DEEP));
            assert_eq!(t.highlight_bg_end, Rgba::rgb(AURORA_PURPLE_DEEP));
            for i in 0..=10 {
                // 渲染器在 sRGB 空间线性插值，与此一致。
                let fill = t.highlight_bg.lerp(t.highlight_bg_end, i as f64 / 10.0);
                assert_eq!(fill.a, 1.0, "{scheme:?} highlight must be opaque");
                let c = contrast_ratio(t.highlight_text, fill);
                assert!(c >= 4.5, "{scheme:?} highlight contrast {c:.2} at {i}/10");
            }
        }
        assert!(contrast_ratio(Rgba::rgb(0xFFFFFF), Rgba::rgb(AURORA_PURPLE)) < 4.5);
    }

    #[test]
    fn text_stays_legible_over_worst_case_desktop() {
        // 浅色面板下面是黑底白字、深色面板下面是白底黑字时，透出来的底色最伤对比。
        // 有模糊时文字会被抹平，但大片同色底仍原样透出，判据不变。
        let cases = [
            (Scheme::Light, Rgba::rgb(0x000000)),
            (Scheme::Dark, Rgba::rgb(0xFFFFFF)),
        ];
        for (scheme, desktop) in cases {
            let plain = Theme::for_scheme(scheme, None, None);
            let blurred = plain.over_blur();
            for (t, min_alpha) in [(plain, 0.9), (blurred, 0.75)] {
                for bg in [t.background, t.background_bottom] {
                    assert!(bg.a >= min_alpha, "{scheme:?} glass alpha {}", bg.a);
                    let seen = over(bg, desktop);
                    let c = contrast_ratio(t.text, seen);
                    assert!(c >= 7.0, "{scheme:?} a={} body text contrast {c:.2}", bg.a);
                    let c = contrast_ratio(t.label, seen);
                    assert!(c >= 3.0, "{scheme:?} a={} label contrast {c:.2}", bg.a);
                    // 未选中序号可以比来源更淡，但仍要在正常不透明度的最坏桌面上可读。
                    if bg.a >= 0.9 {
                        let c = contrast_ratio(t.index, seen);
                        assert!(c >= 3.0, "{scheme:?} index contrast {c:.2}");
                        assert!(
                            c + 0.4 < contrast_ratio(t.label, seen),
                            "{scheme:?} index should read quieter than label"
                        );
                    }
                }
            }
            assert!(blurred.background.a < plain.background.a);
        }
        let hc = Theme::for_scheme(Scheme::HighContrast, None, None);
        assert_eq!(hc.over_blur(), hc);
    }

    #[test]
    fn pinyin_separator_reads_softer_than_the_letters() {
        for scheme in [Scheme::Light, Scheme::Dark] {
            let t = Theme::for_scheme(scheme, None, None);
            for bg in [t.background, t.background_bottom] {
                let glass = Rgba { a: 1.0, ..bg };
                let letters = contrast_ratio(t.text, glass);
                let sep = contrast_ratio(t.separator, glass);
                assert!(sep >= 2.8, "{scheme:?} separator contrast {sep:.2}");
                assert!(
                    sep + 1.5 < letters,
                    "{scheme:?} separator {sep:.2} should sit well below letters {letters:.2}"
                );
            }
        }
        let hc = Theme::for_scheme(Scheme::HighContrast, None, None);
        assert_eq!(hc.separator, hc.text);
    }

    #[test]
    fn caret_and_hover_stay_distinguishable() {
        let cases = [
            (Scheme::Light, Rgba::rgb(0x000000)),
            (Scheme::Dark, Rgba::rgb(0xFFFFFF)),
        ];
        for (scheme, desktop) in cases {
            let t = Theme::for_scheme(scheme, None, None);
            for bg in [t.background, t.background_bottom] {
                let glass = over(bg, desktop);
                // WCAG 1.4.11：光标是界面组件，≥ 3:1。
                let c = contrast_ratio(t.caret, glass);
                assert!(c >= 3.0, "{scheme:?} caret contrast {c:.2}");
                // 悬停只是提示：底色变化克制，且不拉低正文对比度。
                let hovered = over(t.hover_bg, glass);
                let c = contrast_ratio(t.text, hovered);
                assert!(c >= 7.0, "{scheme:?} hovered text contrast {c:.2}");
                assert!(t.hover_bg.a > 0.0 && t.hover_bg.a <= 0.1);
            }
        }
        let hc = Theme::for_scheme(Scheme::HighContrast, None, None);
        assert_eq!(hc.hover_border, Rgba::rgb(0xFFFFFF));
        let custom = Theme::for_scheme(Scheme::Light, Some(0x00AA00FF), None);
        assert_eq!(custom.caret, custom.text);
    }

    #[test]
    fn ghost_stays_legible_on_its_well_and_candidates_on_glass() {
        for (scheme, desktop) in [
            (Scheme::Light, Rgba::rgb(0x000000)),
            (Scheme::Dark, Rgba::rgb(0xFFFFFF)),
        ] {
            let t = Theme::for_scheme(scheme, None, None);
            let panel = over(t.background, desktop);
            let rail = over(t.rail_bg, panel);
            // 建议正文和「来自云端 / 来自本地」落在 Ghost 浅槽上；候选直接落在玻璃上。
            let ghost = contrast_ratio(t.secondary, rail);
            let source = contrast_ratio(t.label, rail);
            let word = contrast_ratio(t.text, panel);
            assert!(ghost >= 4.5, "{scheme:?} ghost contrast {ghost:.2}");
            assert!(source >= 4.5, "{scheme:?} source contrast {source:.2}");
            assert!(word >= 4.5, "{scheme:?} candidate contrast {word:.2}");
        }
    }

    #[test]
    fn high_contrast_strokes_and_has_no_shadow() {
        let hc = Theme::for_scheme(Scheme::HighContrast, None, None);
        assert!(hc.stroke_outline && !hc.frosted);
        assert_eq!(hc.shadow_margins(), Margins::default());
        let light = Theme::for_scheme(Scheme::Light, None, None);
        assert!(!light.stroke_outline && !light.glow.visible());
        let dark = Theme::for_scheme(Scheme::Dark, None, None);
        assert!(dark.glow.visible() && dark.glow.color.a <= 0.12);
    }

    #[test]
    fn margins_cover_offset_key_shadow() {
        let t = Theme::for_scheme(Scheme::Light, None, None);
        let m = t.shadow_margins();
        assert_eq!(m.side, 16.0);
        assert_eq!(m.top, 12.0);
        assert_eq!(m.bottom, 20.0);
    }
}
