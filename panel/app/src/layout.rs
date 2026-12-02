//! 排版：把 `Show` 排成面板布局（逻辑像素），并提供点选命中测试。
//!
//! 字号单位为逻辑像素；按所在显示器 scale 栅格化由渲染层负责。

use std::cell::Cell;
use std::collections::HashSet;

use auri_panel_proto::{Badge, Show, Style, SIZE_MAX, SIZE_MIN};
use pango::prelude::*;

use crate::bundled_font;

const SCALE: f64 = pango::SCALE as f64;

/// 最小宽度折合的候选位数。
const MIN_SLOTS: f64 = 5.0;
/// 面板宽度台阶（字宽倍数）。
const WIDTH_STEP_EM: f64 = 2.0;
/// 组合行与 Ghost 行的最小高度。工具按钮与建议槽标签都不小于这个尺寸。
const MIN_AUX_ROW: f64 = 22.0;

/// ROW3 槽位按键标签（对应 SuggestionBank 槽 0..4）。
const SUGGESTION_LABELS: [&str; 5] = ["6", "7", "8", "9", "0"];

/// 间距与圆角，全部按字号比例取整（16 px 时：外边距 10/8、选中块 6/4、圆角 10/6）。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Metrics {
    pub pad_x: f64,
    pub pad_y: f64,
    pub item_gap: f64,
    pub label_gap: f64,
    pub row_gap: f64,
    /// 面板外圆角。
    pub radius: f64,
    /// 选中块圆角；小于外圆角，避免选中块比面板「更圆」。
    pub hl_radius: f64,
    pub hl_pad_x: f64,
    pub hl_pad_y: f64,
}

impl Metrics {
    pub fn for_size(s: f64) -> Self {
        Self {
            pad_x: (s * 0.625).round().max(8.0),
            pad_y: (s * 0.5).round().max(6.0),
            item_gap: (s * 0.25).round().max(2.0),
            label_gap: (s * 0.25).round().max(3.0),
            row_gap: (s * 0.375).round().max(4.0),
            radius: (s * 0.625).round().clamp(8.0, 18.0),
            hl_radius: (s * 0.375).round().clamp(4.0, 10.0),
            hl_pad_x: (s * 0.375).round().max(4.0),
            hl_pad_y: (s * 0.25).round().max(3.0),
        }
    }

    /// 文本列左缘（候选、preedit、辅助行共用）。
    pub fn text_x(&self) -> f64 {
        self.pad_x + self.hl_pad_x
    }
}

/// 由 `Style` 派生的字体集合。候选词用 `text`；序号、辅助行、读音由其派生（REQ-3 FR-3）。
#[derive(Debug, Clone)]
pub struct Fonts {
    pub text: pango::FontDescription,
    pub label: pango::FontDescription,
    pub small: pango::FontDescription,
    pub size_px: f64,
    pub line_height: f64,
    pub letter_spacing: f64,
}

pub fn family_chain(style: &Style) -> String {
    let mut chain: Vec<String> = Vec::new();
    let mut push = |raw: &str| {
        let f = raw.trim();
        if !f.is_empty() && !chain.iter().any(|c| c.eq_ignore_ascii_case(f)) {
            chain.push(f.to_string());
        }
    };
    for f in style.families.iter().chain(style.fallback.iter()) {
        push(f);
    }
    // 基础版与 L3 增补同属一个家族：常用字走基础版，扩展区走 L3，最后才是系统 sans。
    push(bundled_font::FAMILY);
    push("sans-serif");
    chain.join(",")
}

fn pango_weight(w: u16) -> pango::Weight {
    match w {
        0..=149 => pango::Weight::Thin,
        150..=249 => pango::Weight::Ultralight,
        250..=324 => pango::Weight::Light,
        325..=364 => pango::Weight::Semilight,
        365..=389 => pango::Weight::Book,
        390..=449 => pango::Weight::Normal,
        450..=549 => pango::Weight::Medium,
        550..=649 => pango::Weight::Semibold,
        650..=749 => pango::Weight::Bold,
        750..=849 => pango::Weight::Ultrabold,
        _ => pango::Weight::Heavy,
    }
}

impl Fonts {
    /// `text_scale` 为系统无障碍字体缩放（仅 `scale_with_system` 时生效）。
    pub fn from_style(style: &Style, text_scale: f64) -> Self {
        let style = style.clamped();
        let factor = if style.scale_with_system && text_scale.is_finite() && text_scale > 0.0 {
            text_scale
        } else {
            1.0
        };
        let size_px = (style.size as f64 * factor).clamp(SIZE_MIN as f64, SIZE_MAX as f64);
        let family = family_chain(&style);
        let make = |px: f64, weight: pango::Weight, italic: bool| {
            let mut d = pango::FontDescription::new();
            d.set_family(&family);
            d.set_absolute_size(px * SCALE);
            d.set_weight(weight);
            d.set_style(if italic {
                pango::Style::Italic
            } else {
                pango::Style::Normal
            });
            d
        };
        Self {
            text: make(size_px, pango_weight(style.weight), style.italic),
            // 序号比词条小一档、并请求 Light。0.8 em 在 16 px 正文下是 13 px：
            // 再小的话「7」的顶横只剩 1 设备像素，浅灰色里看不见。
            // 内置普惠体只有 Regular，字重请求会落到这一档。
            label: make((size_px * 0.8).round(), pango::Weight::Light, false),
            small: make(
                (size_px * 0.75).round().max(SIZE_MIN as f64),
                pango::Weight::Normal,
                false,
            ),
            size_px,
            line_height: style.line_height as f64,
            letter_spacing: style.letter_spacing as f64,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Box2 {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Box2 {
    pub(crate) fn contains(&self, x: f64, y: f64) -> bool {
        x >= self.x && x < self.x + self.w && y >= self.y && y < self.y + self.h
    }

    pub fn lerp(self, to: Box2, t: f64) -> Box2 {
        let t = t.clamp(0.0, 1.0);
        let mix = |a: f64, b: f64| a + (b - a) * t;
        Box2 {
            x: mix(self.x, to.x),
            y: mix(self.y, to.y),
            w: mix(self.w, to.w),
            h: mix(self.h, to.h),
        }
    }
}

/// 建议行浅槽铺到面板外缘。靠候选的一边用行框的直边，靠外的一边贴到面板边。
/// 外圆角由绘制时裁进面板圆角得到，这里只给矩形范围。
pub fn ghost_well_band(row: Box2, panel: Box2) -> Box2 {
    let at_bottom = row.y + row.h * 0.5 >= panel.y + panel.h * 0.5;
    if at_bottom {
        Box2 {
            x: panel.x,
            y: row.y,
            w: panel.w,
            h: (panel.y + panel.h - row.y).max(1.0),
        }
    } else {
        Box2 {
            x: panel.x,
            y: panel.y,
            w: panel.w,
            h: (row.y + row.h - panel.y).max(1.0),
        }
    }
}

/// 动效在某一帧的取值；默认值即静止终态。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Motion {
    /// 滑动中的选中块位置；`None` 用排版终点。
    pub highlight: Option<Box2>,
    /// 翻页过渡或边界阻尼：候选整体的水平位移（逻辑像素）。翻页同时改不透明度，阻尼保持不透明。
    pub items_dx: f64,
    pub items_alpha: f64,
    /// 收窄过渡：面板右缘（连同翻页按钮）比排版终点多出的宽度（逻辑像素）。
    pub extra_w: f64,
    /// 收窄时留在玻璃右侧的透明宽度，用来把窗口尺寸保持住。
    /// 右缘在这块缓冲里滑动，停住后它才变成 0，窗口只改一次大小。
    pub reserve_w: f64,
    /// 组合光标的呼吸强度，1 为最亮。系统关闭动效时保持 1。
    pub caret_alpha: f64,
}

impl Default for Motion {
    fn default() -> Self {
        Self {
            highlight: None,
            items_dx: 0.0,
            items_alpha: 1.0,
            extra_w: 0.0,
            reserve_w: 0.0,
            caret_alpha: 1.0,
        }
    }
}

/// 一段已定位的文本：`(x, y)` 为 layout 左上角。
pub struct Text {
    pub layout: pango::Layout,
    pub x: f64,
    pub y: f64,
}

pub struct Item {
    pub bounds: Box2,
    pub label: Option<Text>,
    pub text: Text,
}

/// 组合行。不铺底框，也不包含 Ghost。
pub struct CompositionRow {
    pub bounds: Box2,
}

/// ROW3 单个建议槽：仅已填时画 6/7/8/9/0 + 正文；空槽宽为 0（不占位、不画号）。
/// 槽下标仍对应按键，空槽不可点。
pub struct SuggestionSlot {
    pub bounds: Box2,
    /// 与候选序号同款：`fonts.label` + `tnum`；空槽为 `None`。
    pub label: Option<Text>,
    /// 序号字形盒（竖直居中用）；空槽为零盒。
    pub label_chip: Box2,
    pub text: Option<Text>,
    pub filled: bool,
}

/// Ghost / ROW3 独立成行。浅槽在面板有内容时留着。
/// 已填槽按内容宽从左排布；空槽不占宽、不画号。来源贴右缘；偏好设置在行右端。
pub struct GhostRow {
    pub bounds: Box2,
    pub slots: Vec<SuggestionSlot>,
    /// 任一槽已填（渲染/测试用）。
    #[allow(dead_code)]
    pub filled: bool,
    pub source: Option<Text>,
}

/// 翻页按钮：渲染层在 `bounds` 中心画矢量 chevron，不依赖字体里 ‹ › 的字重与大小。
pub struct Arrow {
    pub bounds: Box2,
    pub enabled: bool,
}

/// 右缘露出的下一词。只给效果图用：正式点击和滚轮还没接上。
pub struct Peek {
    pub text: Text,
    /// 淡入从这里开始，字形再往右被面板圆角裁掉。
    pub fade: f64,
    pub bounds: Box2,
    pub hover: bool,
}

pub struct PanelLayout {
    pub w: f64,
    pub h: f64,
    pub metrics: Metrics,
    pub preedit: Option<Text>,
    /// Bridge 已物化的次级后缀（如 ` -> Shànghǎi`）；紧跟 preedit 正文。
    pub preedit_hint: Option<Text>,
    /// 组合光标「|」。跟拼音同一字号，不写进拼音串。
    pub preedit_caret: Option<Text>,
    /// 光标笔画中心：`(x, y, h)`。`y` 与组合文字同一行顶。
    pub preedit_cursor: Option<(f64, f64, f64)>,
    /// 当前候选覆盖区浅底（来自 spans，或无 spans 时的 dim_from 前缀）。
    pub preedit_syllable: Option<Box2>,
    /// 汉字前景色只写进 Pango 属性一次。同一份排版会被动效帧反复绘制。
    pub preedit_colored: Cell<bool>,
    /// Frame style runs（字节区间）。空 = 不着色/不下划线（不猜拼音）。
    pub preedit_spans: Vec<auri_panel_proto::PreeditSpan>,
    pub composition: Option<CompositionRow>,
    /// 组合行右侧低频工具入口；固定在右缘，不参与候选编号。
    pub preferences_button: Option<Box2>,
    /// 锚点下方时在候选之下；翻到锚点上方时与组合行对调，候选留在中间。
    pub ghost: Option<GhostRow>,
    pub items: Vec<Item>,
    pub highlight: Option<usize>,
    pub prev: Option<Arrow>,
    pub next: Option<Arrow>,
    pub peek: Option<Peek>,
    /// 被排版截掉的候选数（工作区放不下）。
    pub dropped: usize,
    /// 不计 `min_w` 下限时按内容应有的宽度；`w - natural_w` 即为保持宽度留下的空白。
    pub natural_w: f64,
    pub motion: Motion,
    /// 指针悬停的目标（由 App 按指针位置填入）。
    pub hover: Option<Hit>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Hit {
    Candidate(usize),
    /// ROW3 建议槽 0..4（仅已填命中）。
    Suggestion(usize),
    PagePrev,
    PageNext,
    OpenPreferences,
}

impl PanelLayout {
    /// 先按目标本身命中；落在缝里再左右各外扩半个候选间距，相邻目标之间没有点不中的空隙。
    pub fn hit(&self, x: f64, y: f64) -> Option<Hit> {
        let target = self
            .target_within(x, y, 0.0)
            .or_else(|| self.target_within(x, y, self.metrics.item_gap / 2.0))?;
        let enabled = |a: &Option<Arrow>| a.as_ref().is_some_and(|a| a.enabled);
        match target {
            Hit::PagePrev if !enabled(&self.prev) => None,
            Hit::PageNext if !enabled(&self.next) => None,
            t => Some(t),
        }
    }

    /// 点在禁用的翻页按钮上。调用方播放一次边界阻尼，点击不落到相邻候选。
    pub fn blocked_page(&self, x: f64, y: f64) -> Option<i8> {
        let target = self
            .target_within(x, y, 0.0)
            .or_else(|| self.target_within(x, y, self.metrics.item_gap / 2.0))?;
        match target {
            Hit::PagePrev if self.prev.as_ref().is_some_and(|a| !a.enabled) => Some(-1),
            Hit::PageNext if self.next.as_ref().is_some_and(|a| !a.enabled) => Some(1),
            _ => None,
        }
    }

    /// 含禁用的翻页按钮：点在禁用按钮上不应落到相邻按钮。
    fn target_within(&self, x: f64, y: f64, slop: f64) -> Option<Hit> {
        let hits = |b: &Box2| {
            Box2 {
                x: b.x - slop,
                w: b.w + 2.0 * slop,
                ..*b
            }
            .contains(x, y)
        };
        if self.preferences_button.as_ref().is_some_and(|b| hits(b)) {
            return Some(Hit::OpenPreferences);
        }
        if let Some(i) = self.items.iter().position(|it| hits(&it.bounds)) {
            return Some(Hit::Candidate(i));
        }
        if let Some(ghost) = &self.ghost {
            if let Some(i) = ghost
                .slots
                .iter()
                .position(|s| s.filled && hits(&s.bounds))
            {
                return Some(Hit::Suggestion(i));
            }
        }
        match (&self.prev, &self.next) {
            (Some(p), _) if hits(&p.bounds) => Some(Hit::PagePrev),
            (_, Some(n)) if hits(&n.bounds) => Some(Hit::PageNext),
            _ => None,
        }
    }

    /// 面板翻到锚点上方时调用。组合行与 Ghost 行对调，候选留在中间。
    /// 宽高与左缘不变。
    pub fn face_anchor_above(&mut self) {
        let comp = self.composition.as_ref().map(|c| c.bounds);
        let ghost = self.ghost.as_ref().map(|g| g.bounds);
        match (comp, ghost) {
            (Some(c), Some(g)) => {
                self.offset_composition(g.y - c.y);
                self.offset_ghost(c.y - g.y);
            }
            (None, Some(g)) => {
                let top = self.candidate_top();
                let Some(top) = top else {
                    return;
                };
                let new_y = self.metrics.pad_y;
                let ghost_dy = new_y - g.y;
                let candidate_dy = new_y + g.h + self.metrics.row_gap - top;
                self.offset_ghost(ghost_dy);
                self.offset_candidates(candidate_dy);
            }
            (Some(c), None) => {
                let bottom = self.candidate_bottom();
                let Some(bottom) = bottom else {
                    return;
                };
                let new_y = bottom + self.metrics.row_gap;
                let comp_dy = new_y - c.y;
                let candidate_dy =
                    self.metrics.pad_y - self.candidate_top().unwrap_or(self.metrics.pad_y);
                self.offset_composition(comp_dy);
                self.offset_candidates(candidate_dy);
            }
            (None, None) => {}
        }
        self.center_ghost_in_well();
    }

    /// 槽标签、正文、来源按浅槽色带的中线摆，不按行框摆。
    /// 色带比行框多出贴到面板外缘的那截边距，只按行框居中会贴着靠候选的一侧。
    fn center_ghost_in_well(&mut self) {
        let Some(row) = self.ghost.as_mut() else {
            return;
        };
        let panel = Box2 {
            x: 0.0,
            y: 0.0,
            w: self.w,
            h: self.h,
        };
        let band = ghost_well_band(row.bounds, panel);
        let mid = band.y + band.h * 0.5;
        for slot in row.slots.iter_mut() {
            if let Some(label) = slot.label.as_mut() {
                let lh = LayoutEngine::size(&label.layout).1;
                slot.label_chip.y = mid - lh * 0.5;
                slot.label_chip.h = lh;
                label.y = slot.label_chip.y;
            }
            if let Some(text) = slot.text.as_mut() {
                let th = LayoutEngine::size(&text.layout).1;
                text.y = mid - th * 0.5;
            }
            slot.bounds.y = band.y;
            slot.bounds.h = band.h;
        }
        if let Some(button) = self.preferences_button.as_mut() {
            button.y = mid - button.h * 0.5;
        }
        if let Some(src) = row.source.as_mut() {
            let h = LayoutEngine::size(&src.layout).1;
            src.y = mid - h * 0.5;
        }
    }

    fn candidate_top(&self) -> Option<f64> {
        self.items
            .first()
            .map(|it| it.bounds.y)
            .or_else(|| self.prev.as_ref().map(|a| a.bounds.y))
    }

    fn candidate_bottom(&self) -> Option<f64> {
        self.items
            .iter()
            .map(|it| it.bounds.y + it.bounds.h)
            .chain(self.prev.iter().map(|a| a.bounds.y + a.bounds.h))
            .chain(self.next.iter().map(|a| a.bounds.y + a.bounds.h))
            .reduce(f64::max)
    }

    fn offset_candidates(&mut self, dy: f64) {
        if dy == 0.0 {
            return;
        }
        for it in &mut self.items {
            it.bounds.y += dy;
            if let Some(label) = it.label.as_mut() {
                label.y += dy;
            }
            it.text.y += dy;
        }
        for arrow in [&mut self.prev, &mut self.next].into_iter().flatten() {
            arrow.bounds.y += dy;
        }
    }

    fn offset_composition(&mut self, dy: f64) {
        if dy == 0.0 {
            return;
        }
        if let Some(pre) = self.preedit.as_mut() {
            pre.y += dy;
        }
        if let Some(hint) = self.preedit_hint.as_mut() {
            hint.y += dy;
        }
        if let Some(caret) = self.preedit_caret.as_mut() {
            caret.y += dy;
        }
        if let Some((_, y, _)) = self.preedit_cursor.as_mut() {
            *y += dy;
        }
        if let Some(syll) = self.preedit_syllable.as_mut() {
            syll.y += dy;
        }
        if let Some(comp) = self.composition.as_mut() {
            comp.bounds.y += dy;
        }
    }

    fn offset_ghost(&mut self, dy: f64) {
        if dy == 0.0 {
            return;
        }
        if let Some(button) = self.preferences_button.as_mut() {
            button.y += dy;
        }
        if let Some(ghost) = self.ghost.as_mut() {
            ghost.bounds.y += dy;
            for slot in ghost.slots.iter_mut() {
                slot.bounds.y += dy;
                slot.label_chip.y += dy;
                if let Some(label) = slot.label.as_mut() {
                    label.y += dy;
                }
                if let Some(text) = slot.text.as_mut() {
                    text.y += dy;
                }
            }
            if let Some(src) = ghost.source.as_mut() {
                src.y += dy;
            }
        }
    }

    /// 首个候选文本相对面板左缘的偏移，用于与组合起点左缘对齐。
    pub fn inset_x(&self) -> f64 {
        self.metrics.text_x()
    }

    /// 选中块排版终点。
    pub fn highlight_bounds(&self) -> Option<Box2> {
        self.highlight.map(|i| self.items[i].bounds)
    }

    /// 本帧实际绘制的选中块（滑动中取动效位置）。
    pub fn highlight_box(&self) -> Option<Box2> {
        self.highlight_bounds()
            .map(|end| self.motion.highlight.unwrap_or(end))
    }
}

pub struct LayoutEngine {
    ctx: pango::Context,
}

impl Default for LayoutEngine {
    fn default() -> Self {
        Self::new()
    }
}

fn px(v: i32) -> f64 {
    v as f64 / SCALE
}

/// 组合条文本光标。U+007C，跟拼音同一字号。
pub const PREEDIT_CARET: &str = "|";

/// 竖线和前一个字母之间的空隙。约 0.12 em，落在 1.5–3 逻辑像素。
pub fn caret_gap(size_px: f64) -> f64 {
    (size_px * 0.12).clamp(1.5, 3.0)
}

/// 从 Frame spans 取 DIM 字节区间（未覆盖拼音）。
pub fn dim_span_bytes(spans: &[auri_panel_proto::PreeditSpan]) -> Option<(u32, u32)> {
    spans
        .iter()
        .find(|s| s.style == auri_panel_proto::SPAN_STYLE_DIM && s.end > s.start)
        .map(|s| (s.start, s.end))
}

/// 当前候选盖住的组合区浅底：有 DIM 时取 `[0, dim_start)`；否则取 spans 外包络。
///
/// 无 spans → `None`（交给 [`covered_prefix_bytes`]）。
pub fn covered_span_bytes(
    spans: &[auri_panel_proto::PreeditSpan],
    text_len: u32,
) -> Option<(u32, u32)> {
    if spans.is_empty() {
        return None;
    }
    if let Some((dim_start, _)) = dim_span_bytes(spans) {
        return (dim_start > 0).then_some((0, dim_start.min(text_len)));
    }
    let start = spans.iter().map(|s| s.start).min()?;
    let end = spans.iter().map(|s| s.end).max()?.min(text_len);
    (end > start).then_some((start, end))
}

/// 无 spans 时的浅底：按字符下标前缀（Bridge `dim_from`），不分类拼音/汉字。
///
/// KNOWN_DEBT：旧 Show 无 spans 时的无语义前缀；新路径应带 spans。
pub fn covered_prefix_bytes(text: &str, dim_from: Option<u32>) -> Option<(u32, u32)> {
    let end = match dim_from {
        None => text.len(),
        Some(n) => text
            .char_indices()
            .nth(n as usize)
            .map(|(b, _)| b)
            .unwrap_or(text.len()),
    };
    (end > 0).then_some((0, end as u32))
}

/// 虚线下划线区间：DOTTED（及无 DOTTED 时的 DIM）字节区间。
pub fn underline_span_bytes(spans: &[auri_panel_proto::PreeditSpan]) -> Vec<(u32, u32)> {
    let dotted: Vec<_> = spans
        .iter()
        .filter(|s| s.style == auri_panel_proto::SPAN_STYLE_UNDERLINE_DOTTED && s.end > s.start)
        .map(|s| (s.start, s.end))
        .collect();
    if !dotted.is_empty() {
        return dotted;
    }
    spans
        .iter()
        .filter(|s| s.style == auri_panel_proto::SPAN_STYLE_DIM && s.end > s.start)
        .map(|s| (s.start, s.end))
        .collect()
}

/// 拼音串里的音节分隔符 `'`，字节区间（纯字形 HOW，非输入语义）。
pub fn separator_spans(text: &str) -> Vec<(u32, u32)> {
    let mut out = Vec::new();
    for (i, c) in text.char_indices() {
        if c == '\'' {
            out.push((i as u32, (i + c.len_utf8()) as u32));
        }
    }
    out
}

impl LayoutEngine {
    pub fn new() -> Self {
        let fontmap = bundled_font::new_font_map();
        let ctx = fontmap.create_context();
        pangocairo::functions::context_set_resolution(&ctx, 96.0);
        let mut fo = cairo::FontOptions::new().expect("cairo font options");
        fo.set_antialias(cairo::Antialias::Gray);
        fo.set_hint_style(cairo::HintStyle::Slight);
        fo.set_hint_metrics(cairo::HintMetrics::Off);
        pangocairo::functions::context_set_font_options(&ctx, Some(&fo));
        Self { ctx }
    }

    pub fn context(&self) -> &pango::Context {
        &self.ctx
    }

    /// 预热 Fontconfig 与 CJK 字形缓存，避免首帧卡顿（性能预算：冷启动到首帧 ≤ 300 ms）。
    pub fn warm_up(&self, fonts: &Fonts) {
        let l = self.text("中文候选 Aa 1", &fonts.text, 0.0);
        let _ = l.pixel_size();
    }

    /// 在右缘钉一截下一页的词。面板不够宽时向右加宽，并把右缘的设置按钮和来源一起挪过去。
    /// 只给效果图测试用；正式点击和滚轮还没接上。
    #[cfg(test)]
    pub(crate) fn attach_peek(
        &self,
        layout: &mut PanelLayout,
        fonts: &Fonts,
        word: &str,
        hover: bool,
    ) {
        let Some(row) = layout.items.first().map(|it| it.bounds) else {
            layout.peek = None;
            return;
        };
        let word = word.trim();
        if word.is_empty() {
            layout.peek = None;
            return;
        }
        let m = layout.metrics;
        let text = self.text(word, &fonts.text, fonts.letter_spacing);
        let text_h = Self::size(&text).1;
        let fade = (fonts.size_px * 0.22).round().max(3.0);
        // 面板内只留半个字宽，其余画到圆角外面被裁掉。
        let slice = (fonts.size_px * 0.52).round().clamp(8.0, 12.0);
        let gap = (fonts.size_px * 0.75).round().max(10.0);
        let last_right = layout
            .items
            .iter()
            .map(|it| it.bounds.x + it.bounds.w)
            .fold(m.pad_x, f64::max);
        let needed = last_right + gap + slice;
        if layout.w + 0.5 < needed {
            let grow = needed - layout.w;
            layout.w = needed;
            layout.natural_w += grow;
            if let Some(b) = layout.preferences_button.as_mut() {
                b.x += grow;
            }
            if let Some(row) = layout.composition.as_mut() {
                row.bounds.w += grow;
            }
            if let Some(ghost) = layout.ghost.as_mut() {
                ghost.bounds.w += grow;
                if let Some(src) = ghost.source.as_mut() {
                    src.x += grow;
                }
            }
        }
        let glyph_x = layout.w - slice;
        let row_h = (row.h - 2.0 * m.hl_pad_y).max(1.0);
        let baseline_y = row.y + m.hl_pad_y + (row_h - text_h) / 2.0 + px(text.baseline());
        let y = baseline_y - px(text.baseline());
        let fade_x = (glyph_x - fade).max(last_right + 4.0);
        layout.peek = Some(Peek {
            text: Text {
                layout: text,
                x: glyph_x,
                y,
            },
            fade: (glyph_x - fade_x).max(1.0),
            bounds: Box2 {
                x: fade_x,
                y: row.y,
                w: (layout.w - fade_x).max(slice),
                h: row.h,
            },
            hover,
        });
    }

    #[cfg(test)]
    pub(crate) fn caption(&self, desc: &pango::FontDescription, text: &str) -> pango::Layout {
        self.text(text, desc, 0.0)
    }

    pub fn installed_families(&self) -> HashSet<String> {
        self.ctx
            .list_families()
            .iter()
            .map(|f| f.name().to_lowercase())
            .collect()
    }

    /// 用户指定（family + fallback）中缺失的字体名。
    pub fn missing_families(&self, style: &Style) -> Vec<String> {
        let installed = self.installed_families();
        style
            .families
            .iter()
            .chain(style.fallback.iter())
            .filter(|f| !f.trim().is_empty() && !installed.contains(&f.trim().to_lowercase()))
            .cloned()
            .collect()
    }

    fn text(&self, s: &str, desc: &pango::FontDescription, letter_spacing: f64) -> pango::Layout {
        self.text_with(s, desc, letter_spacing, "")
    }

    /// `features` 为 OpenType 特性串（如 `"tnum"`），空串表示不设。
    fn text_with(
        &self,
        s: &str,
        desc: &pango::FontDescription,
        letter_spacing: f64,
        features: &str,
    ) -> pango::Layout {
        let l = pango::Layout::new(&self.ctx);
        l.set_font_description(Some(desc));
        if letter_spacing != 0.0 || !features.is_empty() {
            let attrs = pango::AttrList::new();
            if letter_spacing != 0.0 {
                attrs.insert(pango::AttrInt::new_letter_spacing(
                    (letter_spacing * SCALE) as i32,
                ));
            }
            if !features.is_empty() {
                attrs.insert(pango::AttrFontFeatures::new(features));
            }
            l.set_attributes(Some(&attrs));
        }
        l.set_text(s);
        l
    }

    fn size(l: &pango::Layout) -> (f64, f64) {
        let (_, logical) = l.extents();
        (px(logical.width()), px(logical.height()))
    }

    fn ellipsize(l: &pango::Layout, max_w: f64, mode: pango::EllipsizeMode) {
        l.set_width((max_w.max(1.0) * SCALE) as i32);
        l.set_ellipsize(mode);
    }

    /// 中段省略：保留句首与句尾（句尾略多，是刚输入的部分）。Pango 的
    /// `EllipsizeMode::Middle` 会在「…」后留出约一个字宽的空隙，这里自己拼接。
    fn truncate_middle(l: &pango::Layout, max_w: f64) {
        let chars: Vec<char> = l.text().chars().collect();
        let joined = |kept: usize| {
            let head = kept / 2;
            let tail = kept - head;
            let mut s: String = chars[..head].iter().collect();
            s.push('…');
            s.extend(&chars[chars.len() - tail..]);
            s
        };
        // 二分最多能保留的字数；一个字都放不下时仍至少给出首字 + 「…」。
        let (mut lo, mut hi) = (1, chars.len().saturating_sub(1));
        while lo < hi {
            let mid = (lo + hi).div_ceil(2);
            l.set_text(&joined(mid));
            if Self::size(l).0 <= max_w {
                lo = mid;
            } else {
                hi = mid - 1;
            }
        }
        l.set_text(&joined(lo.min(chars.len().saturating_sub(1))));
    }

    /// 解析 ROW3 五槽文本：优先 `Show.suggestions`；全空时回退 `aux` → 槽 0（兼容旧 Bridge）。
    fn suggestion_texts(show: &Show) -> [Option<&str>; 5] {
        let any = show
            .suggestions
            .iter()
            .any(|s| s.as_ref().is_some_and(|t| !t.is_empty()));
        if any {
            let mut out = [None; 5];
            for (i, s) in show.suggestions.iter().enumerate() {
                out[i] = s.as_deref().filter(|t| !t.is_empty());
            }
            out
        } else {
            let mut out = [None; 5];
            out[0] = show.aux.as_deref().filter(|t| !t.is_empty());
            out
        }
    }

    /// ROW3：已填槽按「序号 + 正文」内容宽从左排布；空槽宽 0、不画号；来源贴右缘。
    /// 序号字体/特性与候选行一致（`fonts.label` + `tnum`）；
    /// 词条左右内边距与词条间距也与候选行同款（`hl_pad_x` + `item_gap`）。
    #[allow(clippy::too_many_arguments)]
    fn ghost_cluster(
        &self,
        show: &Show,
        fonts: &Fonts,
        m: &Metrics,
        slot_x: f64,
        slot_right: f64,
        row_top: f64,
        row_h: f64,
    ) -> (Vec<SuggestionSlot>, Option<Text>) {
        let place_y = |h: f64| row_top + (row_h - h) / 2.0;
        let texts = Self::suggestion_texts(show);
        let any_filled = texts.iter().any(|t| t.is_some());
        // 与候选行一致：条目宽含左右 hl_pad，条目之间只留 item_gap。
        let pad = m.hl_pad_x;
        let gap = m.item_gap;

        let source_layout = if any_filled {
            match show.aux_badge {
                Badge::Cloud => Some(self.text("来自云端", &fonts.small, 0.0)),
                Badge::Neural => Some(self.text("来自本地", &fonts.small, 0.0)),
                // 拼音前缀补全等词库侧车（Bridge：Lexical provenance → BADGE_USER）。
                Badge::User => Some(self.text("来自词库", &fonts.small, 0.0)),
                Badge::None => None,
            }
        } else {
            None
        };
        let source_w = source_layout
            .as_ref()
            .map(Self::size)
            .map(|v| v.0)
            .unwrap_or(0.0);
        let mut use_source = source_layout.is_some();
        let source_span = if use_source { source_w + gap } else { 0.0 };
        let avail = (slot_right - slot_x - source_span).max(1.0);
        if use_source && avail < fonts.size_px * 8.0 {
            use_source = false;
        }
        let source_span = if use_source { source_w + gap } else { 0.0 };
        let avail = (slot_right - slot_x - source_span).max(1.0);

        // 先量自然宽，再按剩余宽度从左压缩（省略正文），空槽不占宽。
        let filled_count = texts.iter().filter(|t| t.is_some()).count();
        let mut slots = Vec::with_capacity(5);
        let mut x = slot_x;
        let mut placed = 0usize;
        for (i, label_s) in SUGGESTION_LABELS.iter().enumerate() {
            let Some(body) = texts[i] else {
                slots.push(SuggestionSlot {
                    bounds: Box2 {
                        x,
                        y: row_top,
                        w: 0.0,
                        h: row_h,
                    },
                    label: None,
                    label_chip: Box2 {
                        x,
                        y: place_y(0.0),
                        w: 0.0,
                        h: 0.0,
                    },
                    text: None,
                    filled: false,
                });
                continue;
            };

            let label_layout = self.text_with(label_s, &fonts.label, 0.0, "tnum");
            let (label_w, label_h) = Self::size(&label_layout);
            let text_layout = self.text(body, &fonts.text, fonts.letter_spacing);
            let (natural_tw, _) = Self::size(&text_layout);
            let label_span = label_w + m.label_gap;
            let natural_w = 2.0 * pad + label_span + natural_tw;

            placed += 1;
            let after = filled_count.saturating_sub(placed);
            let reserve_after = if after > 0 {
                after as f64 * (2.0 * pad + fonts.size_px * 2.0 + gap)
            } else {
                0.0
            };
            let room = (slot_x + avail - x - reserve_after).max(fonts.size_px + 2.0 * pad);
            let slot_w = natural_w.min(room);
            let text_limit = (slot_w - 2.0 * pad - label_span).max(fonts.size_px * 0.5);
            if natural_tw > text_limit {
                Self::ellipsize(&text_layout, text_limit, pango::EllipsizeMode::End);
            }
            let (tw, th) = Self::size(&text_layout);
            let slot_w = 2.0 * pad + label_span + tw;
            let content_x = x + pad;

            let label_chip = Box2 {
                x: content_x,
                y: place_y(label_h),
                w: label_w,
                h: label_h,
            };
            let label = Text {
                layout: label_layout,
                x: label_chip.x,
                y: label_chip.y,
            };
            let text = Text {
                layout: text_layout,
                x: content_x + label_span,
                y: place_y(th),
            };
            slots.push(SuggestionSlot {
                bounds: Box2 {
                    x,
                    y: row_top,
                    w: slot_w,
                    h: row_h,
                },
                label: Some(label),
                label_chip,
                text: Some(text),
                filled: true,
            });
            x += slot_w + gap;
        }

        let source = if use_source {
            source_layout.map(|layout| {
                let (w, h) = Self::size(&layout);
                Text {
                    layout,
                    x: slot_right - w,
                    y: place_y(h),
                }
            })
        } else {
            None
        };
        (slots, source)
    }

    /// 组合行只用整行宽度。Ghost 在另一行，不挤占拼音。
    fn place_preedit(
        &self,
        show: &Show,
        fonts: &Fonts,
        m: &Metrics,
        content_w: f64,
        row_top: f64,
        row_h: f64,
    ) -> (
        Option<Text>,
        Option<Text>,
        Option<Text>,
        Option<(f64, f64, f64)>,
        Option<Box2>,
        Option<CompositionRow>,
        Option<Box2>,
    ) {
        let Some(p) = show.preedit.as_ref().filter(|p| !p.text.is_empty()) else {
            return (None, None, None, None, None, None, None);
        };
        let preedit_x = m.text_x();
        let right = m.pad_x + content_w - m.hl_pad_x;
        // 组合行不放符号面板入口：面板只在没有组合时打开（快捷键 / 托盘菜单）。
        let text_right = right;
        let room = (text_right - preedit_x).max(1.0);
        // 「|」跟拼音同一字号。左缘离开插入点约 0.12 em，不贴住前一个字母。
        let caret_layout = self.text(PREEDIT_CARET, &fonts.text, 0.0);
        let (ink, logical) = caret_layout.extents();
        let ink_off = px(ink.x());
        let ink_w = px(ink.width()).max(0.0);
        let ink_h = px(ink.height()).max(0.0);
        let gap = caret_gap(fonts.size_px);
        let reserve = px(logical.width()).max(ink_w).max(1.0) + gap;
        let hint_raw = p.hint.as_deref().filter(|h| !h.is_empty());
        let hint_layout = hint_raw.map(|h| self.text(h, &fonts.text, fonts.letter_spacing));
        let hint_w = hint_layout.as_ref().map(|l| Self::size(l).0).unwrap_or(0.0);
        let text_room = (room - reserve - hint_w).max(1.0);
        let l = self.text(&p.text, &fonts.text, fonts.letter_spacing);
        if Self::size(&l).0 > text_room {
            // 省略掉离光标远的一端，光标附近始终可见。
            let tail = p.cursor as usize * 2 >= p.text.chars().count();
            let mode = if tail {
                pango::EllipsizeMode::Start
            } else {
                pango::EllipsizeMode::End
            };
            Self::ellipsize(&l, text_room, mode);
        }
        let (tw, th) = Self::size(&l);
        let ty = row_top + (row_h - th).max(0.0) / 2.0;
        let cursor_chars = p.cursor as usize;
        let byte = p
            .text
            .char_indices()
            .nth(cursor_chars)
            .map(|(b, _)| b)
            .unwrap_or(p.text.len());
        let pos = l.index_to_pos(byte as i32);
        let insertion = preedit_x + px(pos.x());
        let span = ink_w.max(1.0);
        let min_left = preedit_x;
        let max_left = (text_right - span).max(min_left);
        // 行首没有前一个字母，竖线仍从插入点起笔。
        let shift = if cursor_chars == 0 { 0.0 } else { gap };
        let left = (insertion + shift).clamp(min_left, max_left);
        let caret = Text {
            layout: caret_layout,
            x: left - ink_off,
            y: ty,
        };
        let cursor = Some((left + ink_w / 2.0, ty, ink_h));
        // delivery-only 浅底：优先 Frame spans；无 spans → dim_from/整段前缀（KNOWN_DEBT）。
        let text_len = p.text.len() as u32;
        let syllable_bytes = covered_span_bytes(&p.spans, text_len).or_else(|| {
            if p.spans.is_empty() {
                covered_prefix_bytes(&p.text, p.dim_from)
            } else {
                None
            }
        });
        let syllable = syllable_bytes.and_then(|(b0, b1)| {
            let a = l.index_to_pos(b0 as i32);
            let b = l.index_to_pos(b1 as i32);
            let x0 = (preedit_x + px(a.x())).min(preedit_x + text_room);
            let x1 = (preedit_x + px(b.x())).min(preedit_x + text_room);
            (x1 > x0 + 0.5).then_some(Box2 {
                x: x0,
                y: ty,
                w: x1 - x0,
                h: th.max(1.0),
            })
        });
        let hint = hint_layout.map(|hl| {
            let hy = row_top + (row_h - Self::size(&hl).1).max(0.0) / 2.0;
            Text {
                layout: hl,
                x: preedit_x + tw,
                y: hy,
            }
        });
        (
            Some(Text {
                layout: l,
                x: preedit_x,
                y: ty,
            }),
            hint,
            Some(caret),
            cursor,
            syllable,
            Some(CompositionRow {
                bounds: Box2 {
                    x: m.pad_x,
                    y: row_top,
                    w: content_w,
                    h: row_h,
                },
            }),
            None,
        )
    }

    /// Ghost / ROW3 独占一行。没有正文时仍可占位，避免候选离开中间。
    /// 建议行不再放设置入口（设置走 IBus/系统首选项，不占面板建议区）。
    fn place_ghost(
        &self,
        show: &Show,
        fonts: &Fonts,
        m: &Metrics,
        content_w: f64,
        row_top: f64,
        row_h: f64,
    ) -> GhostRow {
        // 与候选行同起点：条目自身含 hl_pad_x，首个序号落在 text_x。
        let left = m.pad_x;
        let right = m.pad_x + content_w - m.hl_pad_x;
        let (slots, source) = self.ghost_cluster(show, fonts, m, left, right, row_top, row_h);
        let filled = slots.iter().any(|s| s.filled);
        GhostRow {
            bounds: Box2 {
                x: m.pad_x,
                y: row_top,
                w: content_w,
                h: row_h,
            },
            slots,
            filled,
            source,
        }
    }

    /// 排版。`max` 为逻辑像素可用尺寸（geometry::available_size / scale）。
    pub fn build(&self, show: &Show, fonts: &Fonts, max: (f64, f64)) -> PanelLayout {
        self.build_with(show, fonts, max, 0.0)
    }

    /// 同 [`Self::build`]，面板宽度不低于 `min_w`（逻辑像素，含外边距；仍受 `max` 限制）。
    /// App 用它让同一次输入内的面板只变宽、不变窄。
    pub fn build_with(
        &self,
        show: &Show,
        fonts: &Fonts,
        max: (f64, f64),
        min_w: f64,
    ) -> PanelLayout {
        let m = Metrics::for_size(fonts.size_px);
        let max_w = max.0.max(1.0);
        let content_max = (max_w - 2.0 * m.pad_x).max(1.0);
        let has_preedit = show.preedit.as_ref().is_some_and(|p| !p.text.is_empty());
        let has_ghost = Self::suggestion_texts(show).iter().any(|t| t.is_some());
        let has_candidates = !show.candidates.is_empty();
        // 面板有内容就保留 Ghost / ROW3 行；建议到达不改变高度。
        let has_ghost_row = has_preedit || has_ghost || has_candidates;
        let mut width: f64 = 0.0;

        // 行高跟字号走，不跟字符串长度走。
        // 候选行保留选中块内边距。组合行与 Ghost 行去掉这份内边距，
        // 紧贴文字行高，同时不低于工具按钮和建议槽标签所需的 22 px。
        let text_h = Self::size(&self.text("中Ag", &fonts.text, 0.0)).1;
        let row_h = text_h.max(fonts.size_px * fonts.line_height);
        let item_h = row_h + 2.0 * m.hl_pad_y;
        // 建议序号与候选同款（无芯片）；行高仍不低于工具按钮所需的 MIN_AUX_ROW。
        let rail_h = row_h.max(MIN_AUX_ROW).min(item_h);
        let mut y = m.pad_y;
        if has_preedit {
            y += rail_h;
            if has_candidates {
                y += m.row_gap;
            }
        }

        let paged = show.page > 0 || show.page_count > 1;
        // 翻页按钮：一个行高的正方形点击区。箭头本身就是翻页提示。
        let arrow_w = item_h;
        let arrows_w = if paged {
            2.0 * arrow_w + m.item_gap
        } else {
            0.0
        };

        let mut items = Vec::new();
        let mut x = m.pad_x;
        let row_y = y;
        let limit_w = (content_max - arrows_w).max(1.0);
        for (i, c) in show.candidates.iter().enumerate() {
            // 等宽数字：翻页后 1–9 的序号列不左右跳。
            let label =
                (!c.label.is_empty()).then(|| self.text_with(&c.label, &fonts.label, 0.0, "tnum"));
            let text = self.text(&c.text, &fonts.text, fonts.letter_spacing);
            let lw = label
                .as_ref()
                .map(|l| Self::size(l).0 + m.label_gap)
                .unwrap_or(0.0);
            let mut tw = Self::size(&text).0;
            let mut w = 2.0 * m.hl_pad_x + lw + tw;

            if i > 0 && x - m.pad_x + w > limit_w {
                break;
            }
            // 首候选过长时只占行宽约 3/5：序号键 2、3… 对应的候选仍然看得见。
            let item_max = if i == 0 && show.candidates.len() > 1 {
                (limit_w * 0.6).max(fonts.size_px * 6.0).min(limit_w)
            } else {
                limit_w
            };
            if w > item_max {
                Self::truncate_middle(&text, (item_max - 2.0 * m.hl_pad_x - lw).max(fonts.size_px));
                tw = Self::size(&text).0;
                w = 2.0 * m.hl_pad_x + lw + tw;
            }

            let (ix, iy) = (x, row_y);
            let baseline_y = iy + m.hl_pad_y + (row_h - text_h) / 2.0 + px(text.baseline());
            let place = |l: pango::Layout, lx: f64| {
                let by = baseline_y - px(l.baseline());
                Text {
                    layout: l,
                    x: lx,
                    y: by,
                }
            };
            let mut cx = ix + m.hl_pad_x;
            let label = label.map(|l| {
                let t = place(l, cx);
                cx += lw;
                t
            });
            let text = place(text, cx);

            items.push(Item {
                bounds: Box2 {
                    x: ix,
                    y: iy,
                    w,
                    h: item_h,
                },
                // 候选旁不画读音（`Candidate::reading` 协议字段仍保留，避免改 IPC）。
                label,
                text,
            });
            x += w + m.item_gap;
        }
        let dropped = show.candidates.len() - items.len();

        let mut row_end = (x - m.item_gap).max(m.pad_x);
        let arrows_y = row_y;
        let mk_arrow = |ax: f64, enabled: bool| Arrow {
            bounds: Box2 {
                x: ax,
                y: arrows_y,
                w: arrow_w,
                h: item_h,
            },
            enabled,
        };
        let (mut prev, mut next) = (None, None);
        if paged {
            let start = row_end + m.item_gap;
            let p = mk_arrow(start, show.page > 0);
            let n = mk_arrow(
                p.bounds.x + p.bounds.w,
                show.page_count == 0 || show.page + 1 < show.page_count,
            );
            row_end = n.bounds.x + n.bounds.w;
            prev = Some(p);
            next = Some(n);
        }

        if !items.is_empty() || prev.is_some() {
            width = width.max(row_end - m.pad_x);
            y = row_y + item_h;
        }

        // 最小宽度：约 5 个「序号 + 1.5 字」的候选位，末页只剩一两个候选时不缩成一小截。
        // 只有组合或 Ghost 行时也用这份最小宽度，文字不单独撑宽面板。
        if !items.is_empty() || has_preedit || has_ghost_row {
            let label_w = Self::size(&self.text_with("8", &fonts.label, 0.0, "tnum")).0;
            let slot = 2.0 * m.hl_pad_x + label_w + m.label_gap + 1.5 * fonts.size_px;
            let slots = MIN_SLOTS * slot + (MIN_SLOTS - 1.0) * m.item_gap + arrows_w;
            width = width.max(slots.min(content_max));
        }

        let step_width = |content: f64| -> (f64, f64) {
            let step = WIDTH_STEP_EM * fonts.size_px;
            let fit = (content + 2.0 * m.pad_x).ceil();
            let natural = ((fit / step).ceil() * step)
                .ceil()
                .min(max_w.floor())
                .max(fit);
            let content = natural.max(min_w.min(max_w.floor())) - 2.0 * m.pad_x;
            (natural, content)
        };
        let (natural_w, locked) = step_width(width);
        width = locked;

        // 翻页按钮钉在右端：候选增减、变长变短时按钮不跟着跑。
        let shift = (m.pad_x + width - row_end).max(0.0);
        for a in [&mut prev, &mut next].into_iter().flatten() {
            a.bounds.x += shift;
        }

        if has_ghost_row && (has_preedit || !items.is_empty() || prev.is_some()) {
            y += m.row_gap;
        }
        let ghost_top = y;
        if has_ghost_row {
            y += rail_h;
        }

        let bottom_pad = m.pad_y;

        // 两行都吃已经定下来的宽度，文字都不回头改 width。
        let (
            preedit,
            preedit_hint,
            preedit_caret,
            preedit_cursor,
            preedit_syllable,
            composition,
            _preferences_in_preedit,
        ) = self.place_preedit(show, fonts, &m, width, m.pad_y, rail_h);
        let ghost = has_ghost_row
            .then(|| self.place_ghost(show, fonts, &m, width, ghost_top, rail_h));
        let preferences_button = None;

        let highlight = usize::try_from(show.highlight)
            .ok()
            .filter(|&h| h < items.len());
        let mut layout = PanelLayout {
            w: (width + 2.0 * m.pad_x).ceil(),
            h: (y + bottom_pad).ceil(),
            metrics: m,
            preedit,
            preedit_hint,
            preedit_caret,
            preedit_cursor,
            preedit_syllable,
            preedit_colored: Cell::new(false),
            preedit_spans: show
                .preedit
                .as_ref()
                .map(|p| p.spans.clone())
                .unwrap_or_default(),
            composition,
            preferences_button,
            ghost,
            items,
            highlight,
            prev,
            next,
            peek: None,
            dropped,
            natural_w,
            motion: Motion::default(),
            hover: None,
        };
        layout.center_ghost_in_well();
        layout
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use auri_panel_proto::{Badge, Candidate, Preedit};

    fn show(n: usize) -> Show {
        Show {
            frame_id: 1,
            epoch: 1,
            highlight: 0,
            page: 0,
            page_count: 1,
            candidates: (0..n)
                .map(|i| Candidate {
                    label: format!("{}", i + 1),
                    text: format!("候选{i}"),
                    reading: String::new(),
                    badge: Badge::None,
                })
                .collect(),
            aux: Some("hou'xuan".into()),
            preedit: None,
            aux_badge: Badge::None,
            edge: 0,
            suggestions: Default::default(),
        }
    }

    fn fonts(size: f32) -> Fonts {
        Fonts::from_style(
            &Style {
                size,
                ..Style::default()
            },
            1.0,
        )
    }

    #[test]
    fn index_size_keeps_the_seven_bar() {
        let px = fonts(16.0).label.size() as f64 / pango::SCALE as f64;
        assert!(
            px >= 13.0,
            "16 px 正文的序号应至少 13 px，否则「7」的顶横会消失：{px}"
        );
    }

    #[test]
    fn family_chain_dedups_and_ends_with_sans() {
        let s = Style {
            families: vec!["Noto Sans CJK SC".into(), " ".into()],
            fallback: vec!["noto sans cjk sc".into(), "AR PL UMing CN".into()],
            ..Style::default()
        };
        assert_eq!(
            family_chain(&s),
            "Noto Sans CJK SC,AR PL UMing CN,Alibaba PuHuiTi 3.0,sans-serif"
        );
    }

    #[test]
    fn empty_style_defaults_to_bundled_family() {
        assert_eq!(
            family_chain(&Style::default()),
            "Alibaba PuHuiTi 3.0,sans-serif"
        );
    }

    #[test]
    fn bundled_family_is_not_duplicated() {
        let s = Style {
            families: vec!["alibaba puhuiti 3.0".into()],
            ..Style::default()
        };
        assert_eq!(family_chain(&s), "alibaba puhuiti 3.0,sans-serif");
    }

    #[test]
    fn gb18030_l3_extension_uses_bundled_face_when_file_present() {
        // 默认测试不加载字库（见 bundled_font::load_enabled）。
        // 「中」在基础版里；U+20000 只在 L3 增补里。两份家族名相同。
        if std::env::var_os("AURITYPE_LOAD_BUNDLED_FONT").is_none()
            || bundled_font::font_dir().is_none()
        {
            return;
        }
        let e = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        for sample in ["中", "\u{20000}"] {
            let layout = e.text(sample, &fonts.text, 0.0);
            let line = layout.line(0).expect("line");
            let family = line.runs()[0]
                .item()
                .analysis()
                .font()
                .describe()
                .family()
                .unwrap_or_default()
                .to_string();
            assert!(
                family.to_lowercase().contains("alibaba") || family.contains("普惠"),
                "sample={sample} shaped family={family}"
            );
        }
    }

    #[test]
    fn horizontal_fits_and_drops_overflow() {
        let e = LayoutEngine::new();
        let wide = e.build(&show(9), &fonts(16.0), (4000.0, 400.0));
        assert_eq!(wide.items.len(), 9);
        assert_eq!(wide.dropped, 0);
        let narrow = e.build(&show(9), &fonts(16.0), (220.0, 400.0));
        assert!(narrow.items.len() < 9 && !narrow.items.is_empty());
        assert_eq!(narrow.dropped, 9 - narrow.items.len());
        assert!(narrow.w <= 220.0 + 1.0, "w={} must fit", narrow.w);
    }

    #[test]
    fn single_overlong_candidate_is_ellipsized() {
        let e = LayoutEngine::new();
        let mut s = show(1);
        s.candidates[0].text = "很长的候选".repeat(40);
        let l = e.build(&s, &fonts(16.0), (300.0, 400.0));
        assert_eq!(l.items.len(), 1);
        assert!(l.w <= 301.0, "w={}", l.w);
    }

    #[test]
    fn bigger_font_makes_bigger_panel() {
        let e = LayoutEngine::new();
        let a = e.build(&show(5), &fonts(14.0), (4000.0, 400.0));
        let b = e.build(&show(5), &fonts(28.0), (4000.0, 400.0));
        assert!(b.w > a.w * 1.5 && b.h > a.h * 1.5);
    }

    #[test]
    fn hit_testing_maps_candidates_and_arrows() {
        let e = LayoutEngine::new();
        let mut s = show(3);
        s.page = 1;
        s.page_count = 3;
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let b = l.items[2].bounds;
        assert_eq!(l.hit(b.x + 1.0, b.y + 1.0), Some(Hit::Candidate(2)));
        let p = l.prev.as_ref().unwrap().bounds;
        let n = l.next.as_ref().unwrap().bounds;
        assert_eq!(l.hit(p.x + 1.0, p.y + 1.0), Some(Hit::PagePrev));
        assert_eq!(l.hit(n.x + 1.0, n.y + 1.0), Some(Hit::PageNext));
        assert_eq!(l.hit(-5.0, -5.0), None);
    }

    #[test]
    fn first_page_disables_prev_arrow() {
        let e = LayoutEngine::new();
        let mut s = show(3);
        s.page_count = 2;
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        assert!(!l.prev.as_ref().unwrap().enabled);
        let p = l.prev.as_ref().unwrap().bounds;
        assert_eq!(l.hit(p.x + 1.0, p.y + 1.0), None);
        assert_eq!(l.blocked_page(p.x + 1.0, p.y + 1.0), Some(-1));
        let n = l.next.as_ref().unwrap().bounds;
        assert_eq!(l.blocked_page(n.x + 1.0, n.y + 1.0), None);
        s.page = 1;
        let end = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let n = end.next.as_ref().unwrap().bounds;
        assert_eq!(end.blocked_page(n.x + 1.0, n.y + 1.0), Some(1));
    }

    #[test]
    fn preedit_row_and_cursor() {
        let e = LayoutEngine::new();
        let mut s = show(2);
        s.preedit = Some(Preedit {
            text: "nihao".into(),
            cursor: 2,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let (cx, _, ch) = l.preedit_cursor.unwrap();
        assert!(cx > l.metrics.pad_x && ch > 0.0);
        let caret = l.preedit_caret.as_ref().unwrap();
        assert_eq!(caret.layout.text().as_str(), PREEDIT_CARET);
        assert!(!l
            .preedit
            .as_ref()
            .unwrap()
            .layout
            .text()
            .contains(PREEDIT_CARET));
        assert!(l.items[0].bounds.y > l.preedit.as_ref().unwrap().y);
        assert!(l.preedit_syllable.is_some(), "整段拼音都属于当前候选");
        assert!(
            l.preferences_button.is_none(),
            "建议区不再放设置按钮"
        );
    }

    #[test]
    fn preedit_hint_sits_after_text() {
        let e = LayoutEngine::new();
        let mut s = show(1);
        s.preedit = Some(Preedit {
            text: "shgnhai".into(),
            cursor: 7,
            dim_from: None,
            spans: vec![],
            hint: Some(" -> Shànghǎi".into()),
        });
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let pre = l.preedit.as_ref().expect("preedit");
        let hint = l.preedit_hint.as_ref().expect("hint");
        assert_eq!(hint.layout.text().as_str(), " -> Shànghǎi");
        let pre_right = pre.x + LayoutEngine::size(&pre.layout).0;
        assert!(
            (hint.x - pre_right).abs() < 0.5,
            "hint.x={} pre_right={}",
            hint.x,
            pre_right
        );
    }

    #[test]
    fn above_anchor_moves_composition_below_candidates_and_keeps_size() {
        let e = LayoutEngine::new();
        let mut s = show(3);
        s.preedit = Some(Preedit {
            text: "nihao".into(),
            cursor: 2,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        s.page = 1;
        s.page_count = 3;
        let below = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let mut above = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        above.face_anchor_above();

        assert_eq!(above.w, below.w);
        assert_eq!(above.h, below.h);
        let pre = above.preedit.as_ref().unwrap();
        let item = &above.items[0];
        let ghost = above.ghost.as_ref().unwrap();
        assert_eq!(pre.x, below.preedit.as_ref().unwrap().x, "左缘不动");
        assert_eq!(item.bounds.y, below.items[0].bounds.y, "候选留在中间");
        assert!(ghost.bounds.y < item.bounds.y, "Ghost 换到上沿");
        assert!(item.bounds.y + item.bounds.h < pre.y, "组合换到下沿");
        let (cx, cy, _) = above.preedit_cursor.unwrap();
        let (bx, by, _) = below.preedit_cursor.unwrap();
        assert_eq!(cx, bx);
        assert!(cy > by);
        assert!(
            (above.preedit_caret.as_ref().unwrap().y - pre.y).abs() < 0.01,
            "翻转后光标仍贴着组合文字"
        );
        let b = above.items[1].bounds;
        assert_eq!(above.hit(b.x + 1.0, b.y + 1.0), Some(Hit::Candidate(1)));
        let n = above.next.as_ref().unwrap().bounds;
        assert_eq!(above.hit(n.x + 1.0, n.y + 1.0), Some(Hit::PageNext));

        let mut only = show(0);
        only.preedit = Some(Preedit {
            text: "ni".into(),
            cursor: 2,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        only.aux = None;
        let mut only_layout = e.build(&only, &fonts(16.0), (4000.0, 400.0));
        let only_h = only_layout.h;
        let only_y = only_layout.preedit.as_ref().unwrap().y;
        let ghost_y = only_layout.ghost.as_ref().unwrap().bounds.y;
        only_layout.face_anchor_above();
        assert_eq!(only_layout.h, only_h);
        assert!(only_layout.preedit.as_ref().unwrap().y > only_y);
        assert!(only_layout.ghost.as_ref().unwrap().bounds.y < ghost_y);

        let mut no_preedit = show(2);
        no_preedit.aux = None;
        let mut bare = e.build(&no_preedit, &fonts(16.0), (4000.0, 400.0));
        assert!(bare.composition.is_none());
        assert!(!bare.ghost.as_ref().unwrap().filled);
        let size = (bare.w, bare.h);
        bare.face_anchor_above();
        assert_eq!((bare.w, bare.h), size);
        assert!(
            bare.ghost.as_ref().unwrap().bounds.y < bare.items[0].bounds.y,
            "没有组合时，翻转仍把 Ghost 放在远端上方"
        );
    }

    #[test]
    fn header_height_ignores_preedit_length_and_does_not_widen() {
        let e = LayoutEngine::new();
        let f = fonts(16.0);
        let mut short = show(3);
        short.preedit = Some(Preedit {
            text: "n".into(),
            cursor: 1,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        let mut long = show(3);
        long.preedit = Some(Preedit {
            text: "zhonghuarenmingongheguo".into(),
            cursor: 4,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        let bare = e.build(&show(3), &f, (4000.0, 400.0));
        let a = e.build(&short, &f, (4000.0, 400.0));
        let b = e.build(&long, &f, (4000.0, 400.0));
        assert_eq!(a.h, b.h, "字母变多不改变面板高度");
        assert_eq!(a.w, b.w, "组合条不单独撑宽");
        assert_eq!(a.w, bare.w, "拼音不比候选行更宽");
        assert!(a.preedit.as_ref().unwrap().y < a.items[0].bounds.y);
        assert!(b.preedit_syllable.is_some());
    }

    #[test]
    fn covered_pinyin_gets_the_ground_and_the_tail_does_not() {
        use auri_panel_proto::{PreeditSpan, SPAN_STYLE_DIM, SPAN_STYLE_UNDERLINE_DOTTED};
        let e = LayoutEngine::new();
        let f = fonts(16.0);
        let text = "dan'yu'an";
        let dim_start = "dan'yu'".len() as u32;
        let full_end = text.len() as u32;
        let mut owned = show(2);
        owned.preedit = Some(Preedit {
            text: text.into(),
            cursor: 9,
            dim_from: Some(7),
            spans: vec![
                PreeditSpan {
                    start: 0,
                    end: full_end,
                    style: SPAN_STYLE_UNDERLINE_DOTTED,
                },
                PreeditSpan {
                    start: dim_start,
                    end: full_end,
                    style: SPAN_STYLE_DIM,
                },
            ],
            hint: None,
        });
        let mut whole = owned.clone();
        // 无 DIM = 整段仍属当前候选
        whole.preedit.as_mut().unwrap().spans = vec![PreeditSpan {
            start: 0,
            end: full_end,
            style: SPAN_STYLE_UNDERLINE_DOTTED,
        }];
        whole.preedit.as_mut().unwrap().dim_from = None;
        let mut caret_home = owned.clone();
        caret_home.preedit.as_mut().unwrap().cursor = 0;
        let partial = e.build(&owned, &f, (4000.0, 400.0));
        let full = e.build(&whole, &f, (4000.0, 400.0));
        let home = e.build(&caret_home, &f, (4000.0, 400.0));
        let pill = partial.preedit_syllable.expect("盖住的 dan'yu 有浅底");
        let all = full.preedit_syllable.expect("整段盖住时浅底铺满");
        assert!((pill.x - all.x).abs() < 0.5);
        assert!(pill.w < all.w - 1.0, "an 不在浅底里");
        let again = home.preedit_syllable.expect("光标挪走也不改浅底");
        assert!((again.x - pill.x).abs() < 0.5 && (again.w - pill.w).abs() < 0.5);

        let mut echoed = show(1);
        let han = "丹羽".len() as u32;
        let mixed = "丹羽an";
        echoed.preedit = Some(Preedit {
            text: mixed.into(),
            cursor: 4,
            dim_from: None,
            // 浅底只包未上屏拼音：Frame 只给 an 下 DOTTED，不猜汉字。
            spans: vec![PreeditSpan {
                start: han,
                end: mixed.len() as u32,
                style: SPAN_STYLE_UNDERLINE_DOTTED,
            }],
            hint: None,
        });
        let echoed = e.build(&echoed, &f, (4000.0, 400.0));
        let rest = echoed
            .preedit_syllable
            .expect("剩下的 an 仍是组合，要有浅底");
        let origin = echoed.preedit.as_ref().unwrap().x;
        assert!(rest.x > origin + 1.0, "浅底从拼音起，不盖已上屏的字");
    }

    /// 旧字符类启发式已移出绘制路径；对照样例保留在测试内，防止误加回生产。
    mod retired_char_class {
        #[derive(Debug, Clone, Copy, PartialEq, Eq)]
        struct PreeditRun {
            start: u32,
            end: u32,
            han: bool,
        }

        fn is_pinyin_char(c: char) -> bool {
            c.is_ascii_alphanumeric() || c == '\'' || c == ' '
        }

        fn preedit_runs(text: &str) -> Vec<PreeditRun> {
            let mut runs = Vec::new();
            let mut start = 0usize;
            let mut han: Option<bool> = None;
            for (i, c) in text.char_indices() {
                let this = !is_pinyin_char(c);
                match han {
                    Some(prev) if prev != this => {
                        runs.push(PreeditRun {
                            start: start as u32,
                            end: i as u32,
                            han: prev,
                        });
                        start = i;
                        han = Some(this);
                    }
                    None => {
                        start = i;
                        han = Some(this);
                    }
                    _ => {}
                }
            }
            if let Some(prev) = han {
                runs.push(PreeditRun {
                    start: start as u32,
                    end: text.len() as u32,
                    han: prev,
                });
            }
            runs
        }

        fn covered_pinyin_bytes(text: &str, dim_from: Option<u32>) -> Option<(u32, u32)> {
            let limit = dim_from.map(|n| n as usize).unwrap_or(usize::MAX);
            let mut start: Option<u32> = None;
            let mut last_letter_end: Option<u32> = None;
            for (i, (byte, ch)) in text.char_indices().enumerate() {
                if i >= limit {
                    break;
                }
                if ch.is_ascii_alphabetic() {
                    if start.is_none() {
                        start = Some(byte as u32);
                    }
                    last_letter_end = Some((byte + ch.len_utf8()) as u32);
                } else if start.is_some() && !is_pinyin_char(ch) {
                    break;
                }
            }
            let start = start?;
            let end = last_letter_end?;
            (end > start).then_some((start, end))
        }

        fn uncommitted_pinyin_bytes(text: &str) -> Vec<(u32, u32)> {
            preedit_runs(text)
                .into_iter()
                .filter(|run| !run.han)
                .map(|run| (run.start, run.end))
                .collect()
        }

        #[test]
        fn documents_retired_han_pinyin_split() {
            let runs = preedit_runs("你好ni'hao");
            assert_eq!(
                runs,
                vec![
                    PreeditRun {
                        start: 0,
                        end: "你好".len() as u32,
                        han: true,
                    },
                    PreeditRun {
                        start: "你好".len() as u32,
                        end: "你好ni'hao".len() as u32,
                        han: false,
                    },
                ]
            );
            let (b0, b1) = covered_pinyin_bytes("dan'yu'an", Some(7)).unwrap();
            assert_eq!(&"dan'yu'an"[b0 as usize..b1 as usize], "dan'yu");
            let spans = uncommitted_pinyin_bytes("丹羽an");
            assert_eq!(spans.len(), 1);
            assert_eq!(&"丹羽an"[spans[0].0 as usize..spans[0].1 as usize], "an");
        }
    }

    #[test]
    fn separator_spans_are_apostrophes_only() {
        assert_eq!(separator_spans("wo'ai'beijing"), vec![(2, 3), (5, 6)]);
        assert!(separator_spans("你好").is_empty());
    }

    #[test]
    fn frame_spans_drive_dim_and_underline_ranges() {
        use auri_panel_proto::{
            PreeditSpan, SPAN_STYLE_DIM, SPAN_STYLE_UNDERLINE_DOTTED, SPAN_STYLE_UNDERLINE_SOLID,
        };
        let han = "你好".len() as u32;
        let spans = vec![
            PreeditSpan {
                start: 0,
                end: han,
                style: SPAN_STYLE_UNDERLINE_SOLID,
            },
            PreeditSpan {
                start: han,
                end: han + 2,
                style: SPAN_STYLE_UNDERLINE_DOTTED,
            },
            PreeditSpan {
                start: han,
                end: han + 2,
                style: SPAN_STYLE_DIM,
            },
        ];
        assert_eq!(dim_span_bytes(&spans), Some((han, han + 2)));
        assert_eq!(covered_span_bytes(&spans, han + 2), Some((0, han)));
        assert_eq!(underline_span_bytes(&spans), vec![(han, han + 2)]);
        let dim_only = vec![PreeditSpan {
            start: 3,
            end: 5,
            style: SPAN_STYLE_DIM,
        }];
        assert_eq!(underline_span_bytes(&dim_only), vec![(3, 5)]);
        assert_eq!(covered_span_bytes(&dim_only, 5), Some((0, 3)));
        assert_eq!(covered_prefix_bytes("nihao", None), Some((0, 5)));
        assert_eq!(covered_prefix_bytes("dan'yu'an", Some(7)), Some((0, 7)));
        assert!(covered_span_bytes(&[], 5).is_none());
    }

    #[test]
    fn ghost_row_has_five_labeled_slots_without_tab() {
        let e = LayoutEngine::new();
        let mut s = show(2);
        s.candidates[0].reading = "yǒu".into();
        s.aux = Some("您好".into());
        s.suggestions = [
            Some("您好".into()),
            None,
            Some("你好呀".into()),
            None,
            None,
        ];
        s.aux_badge = Badge::Cloud;
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let drawn: String = l
            .items
            .iter()
            .flat_map(|it| it.label.iter().chain([&it.text]))
            .map(|t| t.layout.text().to_string())
            .collect();
        assert!(!drawn.contains("yǒu"), "{drawn}");
        assert!(l.composition.is_none(), "没有拼音时不留组合行");
        let row = l.ghost.as_ref().expect("ghost row");
        assert_eq!(row.slots.len(), 5);
        let labels: Vec<_> = row
            .slots
            .iter()
            .map(|s| {
                s.label
                    .as_ref()
                    .map(|t| t.layout.text().to_string())
                    .unwrap_or_default()
            })
            .collect();
        // 仅已填槽画号；空槽不显示 7/9/0。
        assert_eq!(labels, ["6", "", "8", "", ""]);
        assert!(row.slots[0].filled);
        assert!(!row.slots[1].filled);
        assert_eq!(row.slots[1].bounds.w, 0.0, "空槽不占宽");
        assert!(row.slots[1].label.is_none(), "空槽不画号");
        assert!(row.slots[2].filled);
        assert!(
            row.slots[2].bounds.w > row.slots[0].bounds.w,
            "槽宽随内容：「你好呀」应宽于「您好」 ({} vs {})",
            row.slots[2].bounds.w,
            row.slots[0].bounds.w
        );
        assert_eq!(
            row.slots[0].text.as_ref().unwrap().layout.text().as_str(),
            "您好"
        );
        assert!(row.bounds.y >= l.items[0].bounds.y + l.items[0].bounds.h);
        let source = row.source.as_ref().expect("cloud source");
        assert_eq!(source.layout.text().as_str(), "来自云端");
        assert!(l.preferences_button.is_none(), "建议区无设置按钮");
        // 空槽不可点（filled 门闩）；已填槽可点。
        assert!(!row.slots[1].filled);
        let filled = &row.slots[2];
        assert_eq!(
            l.hit(filled.bounds.x + filled.bounds.w * 0.5, filled.bounds.y + 1.0),
            Some(Hit::Suggestion(2))
        );
    }

    #[test]
    fn gaps_between_targets_are_clickable_but_disabled_arrows_absorb_clicks() {
        let e = LayoutEngine::new();
        let mut s = show(3);
        s.page_count = 2;
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let (a, b) = (l.items[0].bounds, l.items[1].bounds);
        let mid_y = a.y + a.h / 2.0;
        assert!(b.x - (a.x + a.w) > 1.0, "items have a gap");
        assert_eq!(l.hit(a.x + a.w + 0.5, mid_y), Some(Hit::Candidate(0)));
        assert_eq!(l.hit(b.x - 0.5, mid_y), Some(Hit::Candidate(1)));
        // 首页的「上一页」禁用：点它的右缘不能误翻到下一页。
        let p = l.prev.as_ref().unwrap().bounds;
        assert_eq!(l.hit(p.x + p.w - 0.5, mid_y), None);
        let n = l.next.as_ref().unwrap().bounds;
        assert_eq!(l.hit(n.x + 0.5, mid_y), Some(Hit::PageNext));
    }

    #[test]
    fn suggestion_bar_stays_when_empty_and_does_not_move_candidates() {
        let e = LayoutEngine::new();
        let preedit = Some(Preedit {
            text: "nihao".into(),
            cursor: 5,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        let mut bare = show(3);
        bare.aux = None;
        bare.preedit = preedit.clone();
        let without = e.build(&bare, &fonts(16.0), (4000.0, 400.0));
        let mut with_aux = show(3);
        with_aux.aux = Some("您好".into());
        with_aux.aux_badge = Badge::Neural;
        with_aux.preedit = preedit;
        let with = e.build(&with_aux, &fonts(16.0), (4000.0, 400.0));
        assert_eq!(without.items[0].bounds.y, with.items[0].bounds.y);
        assert_eq!(without.h, with.h, "空建议区与有正文同高");
        assert_eq!(
            without.preedit.as_ref().unwrap().x,
            with.preedit.as_ref().unwrap().x,
            "Ghost 到达不挤动拼音"
        );
        let empty = without.ghost.as_ref().expect("reserved ghost row");
        assert!(!empty.filled);
        assert_eq!(empty.slots.len(), 5);
        assert!(empty.slots.iter().all(|s| !s.filled && s.label.is_none()));
        assert!(empty.slots.iter().all(|s| s.bounds.w == 0.0));
        assert!(empty.source.is_none());
        assert!(empty.bounds.y > without.items[0].bounds.y);
        let row = with.ghost.as_ref().expect("ghost row");
        assert!(row.filled);
        assert!(row.slots[0].filled);
        assert_eq!(
            row.slots[0]
                .label
                .as_ref()
                .map(|t| t.layout.text().to_string())
                .as_deref(),
            Some("6")
        );
        assert_eq!(
            row.source.as_ref().unwrap().layout.text().as_str(),
            "来自本地"
        );

        let mut lexicon = show(3);
        lexicon.aux = Some("高兴地".into());
        lexicon.aux_badge = Badge::User;
        lexicon.suggestions = [Some("高兴地".into()), None, None, None, None];
        let lex = e.build(&lexicon, &fonts(16.0), (4000.0, 400.0));
        assert_eq!(
            lex.ghost
                .as_ref()
                .unwrap()
                .source
                .as_ref()
                .unwrap()
                .layout
                .text()
                .as_str(),
            "来自词库"
        );

        let mut candidates_only = show(3);
        candidates_only.aux = None;
        let alone = e.build(&candidates_only, &fonts(16.0), (4000.0, 400.0));
        assert!(alone.composition.is_none());
        let empty = alone.ghost.as_ref().expect("候选存在时保留 Ghost 行");
        assert!(
            !empty.filled
                && empty
                    .slots
                    .iter()
                    .all(|s| !s.filled && s.label.is_none() && s.bounds.w == 0.0)
        );
        assert!(alone.h < without.h, "没有组合时只少组合行");
    }

    #[test]
    fn candidate_row_is_taller_than_the_auxiliary_rows() {
        let e = LayoutEngine::new();
        let mut s = show(3);
        s.preedit = Some(Preedit {
            text: "wo'ai'beijing'daxue".into(),
            cursor: 19,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        s.aux = Some("，这里一直是我向往的地方。".into());
        s.aux_badge = Badge::Cloud;
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let item = l.items[0].bounds;
        let comp = l.composition.expect("composition").bounds;
        let ghost = l.ghost.as_ref().expect("ghost").bounds;
        assert_eq!(comp.h, ghost.h, "组合行与 Ghost 行同高");
        assert!(
            item.h > comp.h + 1.0,
            "候选行应更高：candidate {} aux {}",
            item.h,
            comp.h
        );
        let padding = 2.0 * l.metrics.hl_pad_y;
        assert!(
            item.h + 0.1 >= comp.h + padding * 0.5,
            "候选行仍应明显高于辅助行：candidate {} aux {} pad {}",
            item.h,
            comp.h,
            padding
        );
        assert!(l.preferences_button.is_none(), "建议区无设置按钮");
        let slot0 = &l.ghost.as_ref().unwrap().slots[0];
        let label = slot0.label.as_ref().expect("filled slot shows index");
        assert_eq!(label.layout.text().as_str(), "6");
        let panel = Box2 {
            x: 0.0,
            y: 0.0,
            w: l.w,
            h: l.h,
        };
        let band = ghost_well_band(ghost, panel);
        let lh = LayoutEngine::size(&label.layout).1;
        let mid = label.y + lh * 0.5;
        assert!(
            (mid - (band.y + band.h * 0.5)).abs() < 0.75,
            "槽序号应在浅槽色带的中线上：label {mid} band {}",
            band.y + band.h * 0.5
        );
        let text = slot0.text.as_ref().expect("filled suggestion text");
        let text_h = LayoutEngine::size(&text.layout).1;
        let text_mid = text.y + text_h * 0.5;
        assert!((text_mid - mid).abs() < 0.75, "建议文字与槽序号同一中线");
        // 序号字形盒紧贴文字，不再是固定键帽宽；条目宽含与候选同款的左右 hl_pad。
        assert!(
            slot0.label_chip.w + 0.1 >= LayoutEngine::size(&label.layout).0,
            "label box tracks glyph width"
        );
        assert!(
            (label.x - slot0.bounds.x - l.metrics.hl_pad_x).abs() < 0.5,
            "首个序号与候选同款内边距"
        );
        assert!(
            slot0.bounds.w + 0.1
                >= 2.0 * l.metrics.hl_pad_x
                    + slot0.label_chip.w
                    + l.metrics.label_gap
                    + LayoutEngine::size(&text.layout).0,
            "slot width follows pad+label+text like candidates"
        );
    }

    #[test]
    fn suggestion_item_gap_matches_candidate_item_gap() {
        let e = LayoutEngine::new();
        let mut s = show(3);
        s.preedit = Some(Preedit {
            text: "ni".into(),
            cursor: 2,
            dim_from: None,
            spans: vec![],
            hint: None,
        });
        s.suggestions = [
            Some("你好".into()),
            Some("您".into()),
            Some("拟".into()),
            None,
            None,
        ];
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let c_gap = l.items[1].bounds.x - (l.items[0].bounds.x + l.items[0].bounds.w);
        let ghost = l.ghost.as_ref().expect("ghost");
        let a = &ghost.slots[0];
        let b = &ghost.slots[1];
        assert!(a.filled && b.filled);
        let s_gap = b.bounds.x - (a.bounds.x + a.bounds.w);
        assert!(
            (s_gap - c_gap).abs() < 0.5,
            "建议词条间距 {s_gap} 应对齐候选间距 {c_gap}"
        );
        assert!(
            (s_gap - l.metrics.item_gap).abs() < 0.5,
            "间距即 item_gap（左右 pad 在条目宽内）"
        );
    }

    #[test]
    fn suggestion_text_does_not_widen_the_panel() {
        let e = LayoutEngine::new();
        let f = fonts(16.0);
        let preedit = Some(Preedit {
            text: "nihao".into(),
            cursor: 5,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        let mut bare = show(3);
        bare.aux = None;
        bare.preedit = preedit.clone();
        let without = e.build(&bare, &f, (4000.0, 400.0));
        let mut long = show(3);
        long.aux = Some("这是一条很长的云端联想建议，不应该把候选面板撑得更宽".into());
        long.aux_badge = Badge::Cloud;
        long.preedit = preedit;
        let with = e.build(&long, &f, (4000.0, 400.0));
        assert_eq!(without.w, with.w, "建议到达不改面板宽度");
        assert_eq!(without.h, with.h);
        let row = with.ghost.as_ref().expect("ghost row");
        assert!(row.filled);
        assert!(row.source.is_some());
        let text = row.slots[0].text.as_ref().expect("slot0 text");
        let text_w = LayoutEngine::size(&text.layout).0;
        let source = row.source.as_ref().unwrap();
        assert!(
            text.x + text_w <= source.x + 1.0,
            "省略后的建议正文停在来源左侧"
        );
        let source_right = source.x + LayoutEngine::size(&source.layout).0;
        let right = row.bounds.x + row.bounds.w - with.metrics.hl_pad_x;
        assert!(source_right <= right + 1.0, "来源仍在面板内");
    }

    #[test]
    fn narrow_composition_prioritizes_preedit_and_contains_ghost() {
        let e = LayoutEngine::new();
        let mut s = show(5);
        s.preedit = Some(Preedit {
            text: "wo'ai'beijing'daxue".into(),
            cursor: 19,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        s.aux = Some("，这里一直是我向往的地方，而且还有很长的后续。".into());
        let l = e.build(&s, &fonts(16.0), (240.0, 400.0));
        let preedit = l.preedit.as_ref().expect("preedit");
        let row = l.ghost.as_ref().expect("ghost row");
        assert!(preedit.y + 1.0 < row.bounds.y, "Ghost 在组合行下面");
        assert!(l.items[0].bounds.y > preedit.y && l.items[0].bounds.y < row.bounds.y);
        assert_eq!(row.slots.len(), 5, "窄宽仍保留五槽索引位");
        assert!(
            row.slots.iter().all(|s| {
                s.label.as_ref().is_none_or(|t| {
                    matches!(t.layout.text().as_str(), "6" | "7" | "8" | "9" | "0")
                })
            }),
            "窄宽不出现 Tab；空槽无号"
        );
        assert!(
            row.slots[0].filled && row.slots[0].label.is_some(),
            "有正文的槽仍画序号"
        );
        assert!(row.source.is_none(), "窄宽先去掉来源");
        let preedit_right = preedit.x + LayoutEngine::size(&preedit.layout).0;
        assert!(preedit_right <= l.w - l.metrics.hl_pad_x + 1.0);
        if let Some(text) = &row.slots[0].text {
            let ghost_right = text.x + LayoutEngine::size(&text.layout).0;
            assert!(ghost_right <= row.bounds.x + row.bounds.w - l.metrics.hl_pad_x + 1.0);
        }
    }

    #[test]
    fn overlong_first_candidate_leaves_room_for_the_next() {
        let e = LayoutEngine::new();
        let mut s = show(3);
        s.candidates[0].text = "中华人民共和国国务院新闻办公室发布会".repeat(3);
        let l = e.build(&s, &fonts(16.0), (600.0, 400.0));
        assert!(l.items.len() >= 2, "visible={}", l.items.len());
        let shown = l.items[0].text.layout.text();
        assert!(
            shown.starts_with('中') && shown.ends_with("发布会"),
            "{shown}"
        );
        assert!(shown.contains('…'));
        let it = &l.items[0];
        assert!(it.bounds.w <= (600.0 - 2.0 * l.metrics.pad_x) * 0.6 + 1.0);
    }

    #[test]
    fn long_preedit_keeps_the_cursor_end_visible() {
        let e = LayoutEngine::new();
        let mut s = show(1);
        let text = "zhonghuarenmingongheguo".repeat(6);
        s.preedit = Some(Preedit {
            cursor: text.chars().count() as u32,
            text,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        let l = e.build(&s, &fonts(16.0), (300.0, 400.0));
        let p = l.preedit.as_ref().unwrap();
        assert_eq!(p.layout.ellipsize(), pango::EllipsizeMode::Start);
        let caret = l.preedit_caret.as_ref().unwrap();
        let (ink, _) = caret.layout.extents();
        let right = caret.x + px(ink.x()) + px(ink.width());
        assert!(
            right <= l.w + 0.5,
            "caret right {right} inside panel w={}",
            l.w
        );
    }

    #[test]
    fn preedit_cursor_is_the_bar_at_the_insertion_point() {
        let e = LayoutEngine::new();
        let mut s = show(1);
        s.preedit = Some(Preedit {
            text: "nihao".into(),
            cursor: 2,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        let l = e.build(&s, &fonts(16.0), (4000.0, 400.0));
        let pre = l.preedit.as_ref().unwrap();
        assert_eq!(pre.layout.text().as_str(), "nihao");
        let caret = l.preedit_caret.as_ref().unwrap();
        assert_eq!(caret.layout.text().as_str(), PREEDIT_CARET);
        assert!((caret.y - pre.y).abs() < 0.01);
        let (ink, _) = caret.layout.extents();
        let left = caret.x + px(ink.x());
        let center = left + px(ink.width()) / 2.0;
        let (cx, _, h) = l.preedit_cursor.unwrap();
        assert!((center - cx).abs() < 0.01, "center {center} cx {cx}");
        assert!(
            (h - px(ink.height())).abs() < 0.01,
            "用字库里的原高度，不再放大"
        );
        let insertion = pre.x + px(pre.layout.index_to_pos("ni".len() as i32).x());
        let gap = caret_gap(16.0);
        assert!(
            (left - (insertion + gap)).abs() < 0.6,
            "竖线左缘 {left} 应离开插入点 {insertion} {gap} 逻辑像素"
        );
        let before = pre.x + px(pre.layout.index_to_pos(0).x());
        let after = pre.x + px(pre.layout.index_to_pos("nihao".len() as i32).x());
        assert!(before < left && left < after);
    }

    fn words(ws: &[&str]) -> Show {
        let mut s = show(ws.len());
        for (c, w) in s.candidates.iter_mut().zip(ws) {
            c.text = (*w).into();
        }
        s.page_count = 3;
        s
    }

    #[test]
    fn short_pages_share_the_minimum_width() {
        let e = LayoutEngine::new();
        let f = fonts(16.0);
        let build = |s: &Show| e.build(s, &f, (4000.0, 400.0));
        let one = build(&words(&["绛"]));
        let five = build(&words(&["降", "酱", "浆", "僵", "疆"]));
        assert_eq!(one.w, five.w, "末页一个候选与五个单字候选同宽");
        let long = build(&words(&["江苏省", "江苏", "将军", "讲话", "姜"]));
        assert!(long.w > five.w, "内容超过最小宽度时照常变宽");
    }

    #[test]
    fn width_floor_holds_and_pager_stays_at_the_right_end() {
        let e = LayoutEngine::new();
        let f = fonts(16.0);
        let wide = e.build(
            &words(&["江苏省昆山市", "江苏省", "江苏", "将", "讲"]),
            &f,
            (4000.0, 400.0),
        );
        let narrow = words(&["绛"]);
        let held = e.build_with(&narrow, &f, (4000.0, 400.0), wide.w);
        assert_eq!(held.w, wide.w);
        assert!(held.natural_w < held.w, "保持出来的宽度可见于 natural_w");
        assert_eq!(wide.natural_w, wide.w);
        let pager_right = |l: &PanelLayout| {
            let n = l.next.as_ref().unwrap().bounds;
            n.x + n.w
        };
        assert_eq!(pager_right(&held), pager_right(&wide), "翻页按钮不动");
        assert!((pager_right(&held) - (held.w - held.metrics.pad_x)).abs() <= 1.0);
        let capped = e.build_with(&narrow, &f, (300.0, 400.0), wide.w);
        assert!(capped.w <= 300.0, "下限不越过可用宽度：w={}", capped.w);
    }

    #[test]
    fn width_grows_in_two_em_steps_not_per_glyph() {
        let e = LayoutEngine::new();
        let f = fonts(16.0);
        let step = WIDTH_STEP_EM * f.size_px;
        let build = |w: &str| {
            e.build(&words(&[w, "江苏", "将", "讲", "姜"]), &f, (4000.0, 400.0))
                .w
        };
        let grown: Vec<f64> = [
            "江苏省",
            "江苏省昆",
            "江苏省昆山",
            "江苏省昆山市",
            "江苏省昆山市人",
        ]
        .iter()
        .map(|w| build(w))
        .collect();
        for w in &grown {
            assert_eq!(w % step, 0.0, "w={w} 不在 {step}px 台阶上");
        }
        let changes = grown.windows(2).filter(|p| p[0] != p[1]).count();
        assert!(
            changes < grown.len() - 1,
            "逐字变长不应每键都改宽：{grown:?}"
        );
        let capped = e.build(&words(&["江苏省昆山市"]), &f, (301.0, 400.0));
        assert!(capped.w <= 301.0, "台阶不越过可用宽度：w={}", capped.w);
    }

    #[test]
    fn missing_families_are_reported() {
        let e = LayoutEngine::new();
        let s = Style {
            families: vec!["Definitely Not Installed Font 42".into()],
            ..Style::default()
        };
        assert_eq!(
            e.missing_families(&s),
            vec!["Definitely Not Installed Font 42".to_string()]
        );
    }

    #[test]
    fn ghost_well_reaches_the_outer_panel_edge() {
        let panel = Box2 {
            x: 0.0,
            y: 0.0,
            w: 400.0,
            h: 120.0,
        };
        let bottom = Box2 {
            x: 10.0,
            y: 84.0,
            w: 380.0,
            h: 28.0,
        };
        let band = ghost_well_band(bottom, panel);
        assert_eq!(band.x, 0.0);
        assert_eq!(band.w, panel.w);
        assert_eq!(band.y, bottom.y, "靠候选的一边留在行框上");
        assert!((band.y + band.h - panel.h).abs() < 1e-6, "贴下沿");

        let top = Box2 {
            x: 10.0,
            y: 8.0,
            w: 380.0,
            h: 28.0,
        };
        let band = ghost_well_band(top, panel);
        assert_eq!(band.y, 0.0, "贴上沿");
        assert!((band.y + band.h - (top.y + top.h)).abs() < 1e-6);
        assert_eq!(band.x, 0.0);
        assert_eq!(band.w, panel.w);
    }
}
