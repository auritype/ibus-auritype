//! SymbolPad 独立布局规格（不沿用三行候选约束）。
//!
//! 上：最近使用两行（左列标题，右端关闭），下面一条分割线。
//! 下：左列双排分类导航（分类少时退化为单列）；右列子分类标签栏（或分类名）、固定 8×5 网格（颜文字 2×5）、翻页。
//! 左右两栏底边齐平，切换分类、最近是否为空都不改变整体尺寸，面板不会在光标下跳动。

use auri_panel_proto::{SymbolCategoryId, SymbolPadShow, MAX_SYMBOL_RECENT};
use pango::prelude::{FontFamilyExt, FontMapExt};

use crate::layout::{Box2, Fonts, Text};

/// 固定网格（8×5 = 40 格/页，与 Bridge 对齐）。
pub const GRID_COLS: usize = 8;
pub const GRID_ROWS: usize = 5;
pub const CELL_MIN: f64 = 40.0;
/// 颜文字两列五行，与 Bridge 的每页 10 条对应。
const KAOMOJI_COLS: usize = 2;
/// 分类超过单列舒适高度时排成双列，使左侧分类栏与右侧网格+翻页底边齐平。
const SINGLE_COL_MAX_CATEGORIES: usize = 6;
/// 最近使用固定两行（空也占位，避免面板跳高）。
const RECENT_ROWS: usize = 2;
const RECENT_LABEL: &str = "最近使用";
const RECENT_HINT: &str = "用过的符号会出现在这里";

/// 自然宽度超过方格这么多倍，最近使用里就给它加宽的格子。
const WIDE_RATIO: f64 = 1.15;
const MIN_TEXT_PX: f64 = 11.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SymbolHit {
    Category(usize),
    Group(usize),
    Recent(usize),
    Grid(usize),
    PagePrev,
    PageNext,
    Close,
}

pub struct SymbolPadLayout {
    pub w: f64,
    pub h: f64,
    pub categories: Vec<(Box2, Text, bool)>,
    /// 子分类跳转（表情用图标，其余分类用中文子标签）。`bool` 为当前页所在组。
    pub groups: Vec<(Box2, Text, bool)>,
    /// 不分组的分类，表头显示分类名。
    pub caption: Option<Text>,
    pub recent_label: Option<Text>,
    /// 最近使用为空时的占位说明。
    pub recent_hint: Option<Text>,
    pub recent: Vec<(Box2, Text)>,
    /// 最近使用与浏览区之间的分割线：`(x0, x1, y)`。
    pub divider: (f64, f64, f64),
    pub grid: Vec<(Box2, Text)>,
    /// 网格所占区域（翻页过渡的裁剪框）。
    pub grid_area: Box2,
    pub prev: Option<Box2>,
    pub next: Option<Box2>,
    pub prev_enabled: bool,
    pub next_enabled: bool,
    pub page_label: Option<Text>,
    pub close: Option<(Box2, Text)>,
    #[allow(dead_code)]
    pub session_id: u64,
    #[allow(dead_code)]
    pub frame_id: u64,
    pub hover: Option<SymbolHit>,
    pub pressed: Option<SymbolHit>,
    /// Bridge 下发的网格键盘焦点（D′）；与 hover 可并存。
    pub focus: Option<SymbolHit>,
    /// 点选脉冲的进度 0..1；`None` 为静态按下（桌面关闭动效时）。
    pub press_t: Option<f64>,
    /// 翻页 / 换分类后网格内容的入场：`(方向 -1/0/1, 进度 0..1)`。
    pub enter: Option<(f64, f64)>,
}

impl SymbolPadLayout {
    pub fn hit(&self, x: f64, y: f64) -> Option<SymbolHit> {
        let contains = |b: &Box2| b.contains(x, y);
        if let Some((b, _)) = &self.close {
            if contains(b) {
                return Some(SymbolHit::Close);
            }
        }
        for (i, (b, _, _)) in self.groups.iter().enumerate() {
            if contains(b) {
                return Some(SymbolHit::Group(i));
            }
        }
        for (i, (b, _, _)) in self.categories.iter().enumerate() {
            if contains(b) {
                return Some(SymbolHit::Category(i));
            }
        }
        for (i, (b, _)) in self.recent.iter().enumerate() {
            if contains(b) {
                return Some(SymbolHit::Recent(i));
            }
        }
        for (i, (b, _)) in self.grid.iter().enumerate() {
            if contains(b) {
                return Some(SymbolHit::Grid(i));
            }
        }
        if self.prev_enabled && self.prev.as_ref().is_some_and(contains) {
            return Some(SymbolHit::PagePrev);
        }
        if self.next_enabled && self.next.as_ref().is_some_and(contains) {
            return Some(SymbolHit::PageNext);
        }
        None
    }
}

/// 当前页所在组：首页不晚于当前页的最后一组。
pub fn active_group(pad: &SymbolPadShow) -> Option<usize> {
    pad.groups.iter().rposition(|g| g.page <= pad.page)
}

pub fn build_symbol_pad(
    pad: &SymbolPadShow,
    fonts: &Fonts,
    ctx: &pango::Context,
) -> SymbolPadLayout {
    let base_px = fonts.size_px.max(14.0);
    let small_px = (base_px * 0.85).max(12.0);
    let cell = CELL_MIN.max(fonts.size_px * 2.2);
    let gap = (base_px * 0.375).round().max(4.0);
    let section = (base_px * 0.75).round().max(10.0);
    let edge = (base_px * 0.875).round().max(12.0);
    let nav_h = (cell * 0.72).max(28.0);
    let hdr_h = (base_px * 1.8).max(30.0);
    let emoji_family = color_emoji_family(ctx);

    let cat_cols = if pad.categories.len() > SINGLE_COL_MAX_CATEGORIES {
        2usize
    } else {
        1usize
    };
    let cat_gap = if cat_cols > 1 {
        (gap - 1.0).max(4.0)
    } else {
        gap
    };
    let cat_px = if cat_cols > 1 {
        (base_px * 0.90).max(13.0)
    } else {
        base_px
    };

    let mut cat_col_w = if cat_cols > 1 {
        (fonts.size_px * 3.6).max(58.0)
    } else {
        (fonts.size_px * 3.2).max(72.0)
    };
    for tab in &pad.categories {
        let (tw, _) = measure(ctx, fonts, &emoji_family, &tab.label, cat_px, false);
        let pad_x = if cat_cols > 1 {
            fonts.size_px * 1.05
        } else {
            fonts.size_px * 1.6
        };
        cat_col_w = cat_col_w.max(tw + pad_x);
    }
    let mut side_w = cat_col_w * cat_cols as f64 + cat_gap * (cat_cols.saturating_sub(1) as f64);
    {
        let (tw, _) = measure(ctx, fonts, &emoji_family, RECENT_LABEL, small_px, false);
        side_w = side_w.max(tw + fonts.size_px);
    }
    cat_col_w = (side_w - cat_gap * (cat_cols.saturating_sub(1) as f64)) / cat_cols as f64;

    let grid_w = cell * GRID_COLS as f64 + gap * (GRID_COLS.saturating_sub(1) as f64);
    let grid_h = cell * GRID_ROWS as f64 + gap * (GRID_ROWS.saturating_sub(1) as f64);
    let right_h = hdr_h + gap + grid_h + gap + nav_h;
    let grid_x = edge + side_w + section;
    let right = grid_x + grid_w;

    // 最近使用两行：左列标题，右端关闭。空也占两行高，面板尺寸始终不变。
    let top = edge;
    let recent_h = cell * RECENT_ROWS as f64 + gap * (RECENT_ROWS.saturating_sub(1) as f64);
    let close_side = cell.min(hdr_h);
    let close_bounds = Box2 {
        x: right - close_side,
        y: top + (cell - close_side) / 2.0,
        w: close_side,
        h: close_side,
    };
    let close = Some((
        close_bounds,
        place_fitted(ctx, fonts, &emoji_family, "×", close_bounds, base_px, false),
    ));
    let recent_label = {
        let layout = layout_at(ctx, fonts, &emoji_family, RECENT_LABEL, small_px, false);
        let (_, lh) = layout_size(&layout);
        Some(Text {
            layout,
            x: edge + 4.0,
            y: top + (recent_h - lh) / 2.0,
        })
    };
    let recent_right = close_bounds.x - section;
    let row_width = (recent_right - grid_x).max(cell);
    let mut recent = Vec::new();
    let mut row = 0usize;
    let mut x = grid_x;
    for surface in pad.recent.iter().take(MAX_SYMBOL_RECENT) {
        let recent_emoji = is_strict_color_emoji(surface);
        let (nw, _) = measure(ctx, fonts, &emoji_family, surface, base_px, recent_emoji);
        let slot = if nw > cell * WIDE_RATIO {
            (nw + fonts.size_px).clamp(cell * 2.0 + gap, row_width)
        } else {
            cell
        };
        if x + slot > recent_right + 0.5 {
            row += 1;
            if row >= RECENT_ROWS {
                break;
            }
            x = grid_x;
        }
        let bounds = Box2 {
            x,
            y: top + row as f64 * (cell + gap),
            w: slot,
            h: cell,
        };
        recent.push((
            bounds,
            place_fitted(
                ctx,
                fonts,
                &emoji_family,
                surface,
                bounds,
                base_px,
                recent_emoji,
            ),
        ));
        x += slot + gap;
    }
    let recent_hint = if recent.is_empty() {
        let layout = layout_at(ctx, fonts, &emoji_family, RECENT_HINT, small_px, false);
        let (_, th) = layout_size(&layout);
        Some(Text {
            layout,
            x: grid_x + 4.0,
            y: top + (recent_h - th) / 2.0,
        })
    } else {
        None
    };

    // 分割线把「最近使用」和「浏览」分成两块；分组紧贴它所控制的网格。
    let divider_y = top + recent_h + section;
    let body_top = divider_y + section;

    let active = active_group(pad);
    let mut groups = Vec::new();
    let mut caption = None;
    if pad.groups.is_empty() {
        if let Some(tab) = pad.categories.iter().find(|t| t.id == pad.active_category) {
            let layout = layout_at(ctx, fonts, &emoji_family, &tab.label, small_px, false);
            let (_, th) = layout_size(&layout);
            caption = Some(Text {
                layout,
                x: grid_x + 4.0,
                y: body_top + (hdr_h - th) / 2.0,
            });
        }
    } else {
        let icon_mode = pad.groups.iter().all(|g| !g.icon.is_empty());
        let n = pad.groups.len();
        let nf = n as f64;
        if icon_mode {
            let chip_w = ((grid_w - gap * (nf - 1.0)) / nf).max(24.0);
            for (i, g) in pad.groups.iter().enumerate() {
                let bounds = Box2 {
                    x: grid_x + i as f64 * (chip_w + gap),
                    y: body_top,
                    w: chip_w,
                    h: hdr_h,
                };
                let use_emoji = is_emoji_glyph(&g.icon);
                groups.push((
                    bounds,
                    place_fitted(
                        ctx,
                        fonts,
                        &emoji_family,
                        &g.icon,
                        bounds,
                        base_px * 1.08,
                        use_emoji,
                    ),
                    active == Some(i),
                ));
            }
        } else {
            let avail = (grid_w - gap * (nf - 1.0)).max(24.0 * nf);
            let mut wants = Vec::with_capacity(n);
            for g in &pad.groups {
                let title = if g.icon.is_empty() { &g.label } else { &g.icon };
                let (tw, _) = measure(ctx, fonts, &emoji_family, title, small_px, false);
                wants.push((tw + base_px * 1.1).max(base_px * 2.8));
            }
            let sum_want: f64 = wants.iter().sum();
            let widths: Vec<f64> = if sum_want > avail {
                let ratio = avail / sum_want;
                wants.iter().map(|w| (w * ratio).max(24.0)).collect()
            } else if n >= 5 {
                let extra = (avail - sum_want) / nf;
                wants.iter().map(|w| w + extra).collect()
            } else {
                let cap = avail / nf;
                wants
                    .iter()
                    .map(|w| (w + base_px * 0.25).min(cap))
                    .collect()
            };
            let mut gx = grid_x;
            for (i, (g, w)) in pad.groups.iter().zip(widths).enumerate() {
                let title = if g.icon.is_empty() { &g.label } else { &g.icon };
                let bounds = Box2 {
                    x: gx,
                    y: body_top,
                    w,
                    h: hdr_h,
                };
                groups.push((
                    bounds,
                    place_fitted(ctx, fonts, &emoji_family, title, bounds, small_px, false),
                    active == Some(i),
                ));
                gx += w + gap;
            }
        }
    }

    let cat_rows = pad.categories.len().div_ceil(cat_cols);
    let natural_cat_h = (base_px * 1.9).max(32.0);
    let cat_h = if cat_cols > 1 && cat_rows >= 7 {
        let fitted = (right_h - cat_gap * (cat_rows.saturating_sub(1) as f64)) / cat_rows as f64;
        fitted.clamp(28.0, natural_cat_h * 1.15)
    } else {
        natural_cat_h
    };

    let mut categories = Vec::new();
    for (i, tab) in pad.categories.iter().enumerate() {
        let col = i % cat_cols;
        let crow = i / cat_cols;
        let bounds = Box2 {
            x: edge + col as f64 * (cat_col_w + cat_gap),
            y: body_top + crow as f64 * (cat_h + cat_gap),
            w: cat_col_w,
            h: cat_h,
        };
        categories.push((
            bounds,
            place_fitted(ctx, fonts, &emoji_family, &tab.label, bounds, cat_px, false),
            tab.id == pad.active_category,
        ));
    }
    let cats_h = if cat_rows == 0 {
        0.0
    } else {
        cat_rows as f64 * cat_h + (cat_rows.saturating_sub(1) as f64) * cat_gap
    };

    let grid_top = body_top + hdr_h + gap;
    let (cols, cell_w, glyph_px) = if pad.active_category == SymbolCategoryId::Kaomoji {
        let w = (grid_w - gap * (KAOMOJI_COLS - 1) as f64) / KAOMOJI_COLS as f64;
        (KAOMOJI_COLS, w, base_px)
    } else {
        (GRID_COLS, cell, (cell * 0.62).max(base_px))
    };
    let grid_emoji_mode = pad.active_category == SymbolCategoryId::Emoji;
    let mut grid = Vec::new();
    for (i, surface) in pad.page_items.iter().take(cols * GRID_ROWS).enumerate() {
        let col = i % cols;
        let row = i / cols;
        let bounds = Box2 {
            x: grid_x + col as f64 * (cell_w + gap),
            y: grid_top + row as f64 * (cell + gap),
            w: cell_w,
            h: cell,
        };
        let use_emoji = grid_emoji_mode && is_emoji_glyph(surface);
        grid.push((
            bounds,
            place_fitted(
                ctx,
                fonts,
                &emoji_family,
                surface,
                bounds,
                glyph_px,
                use_emoji,
            ),
        ));
    }
    let grid_area = Box2 {
        x: grid_x,
        y: grid_top,
        w: grid_w,
        h: grid_h,
    };

    let nav_y = grid_top + grid_h + gap;
    let btn_w = cell * 1.2;
    let prev = Some(Box2 {
        x: grid_x,
        y: nav_y,
        w: btn_w,
        h: nav_h,
    });
    let next = Some(Box2 {
        x: right - btn_w,
        y: nav_y,
        w: btn_w,
        h: nav_h,
    });
    let pages = pad.page_count.max(1);
    let label = match active {
        Some(a) => {
            let start = pad.groups[a].page;
            let end = pad
                .groups
                .get(a + 1)
                .map(|g| g.page)
                .unwrap_or(pages)
                .max(start + 1);
            format!(
                "{}  {}/{}",
                pad.groups[a].label,
                pad.page.saturating_sub(start) + 1,
                end - start
            )
        }
        None => format!("{}/{}", pad.page + 1, pages),
    };
    let label_bounds = Box2 {
        x: grid_x + btn_w,
        y: nav_y,
        w: (grid_w - 2.0 * btn_w).max(cell),
        h: nav_h,
    };
    let page_label = Some(place_fitted(
        ctx,
        fonts,
        &emoji_family,
        &label,
        label_bounds,
        small_px,
        false,
    ));
    let lower_h = cats_h.max(right_h);
    let w = right + edge;
    let h = body_top + lower_h + edge;
    let focus = if pad.focus_index >= 0 {
        let i = pad.focus_index as usize;
        if i < grid.len() {
            Some(SymbolHit::Grid(i))
        } else {
            None
        }
    } else {
        None
    };

    SymbolPadLayout {
        w,
        h,
        categories,
        groups,
        caption,
        recent_label,
        recent_hint,
        recent,
        divider: (edge, right, divider_y),
        grid,
        grid_area,
        prev,
        next,
        prev_enabled: pad.page > 0,
        next_enabled: pad.page + 1 < pages,
        page_label,
        close,
        session_id: pad.session_id,
        frame_id: pad.frame_id,
        hover: None,
        pressed: None,
        focus,
        press_t: None,
        enter: None,
    }
}

/// 严格彩色 Emoji 判定（供「最近使用」区分彩色表情与单色符号）。
/// 不把无 VS16 的 `© ® ★ ♪ ←` 等普通字符强拉到彩色位图字体。
fn is_strict_color_emoji(s: &str) -> bool {
    if s.contains('\u{FE0E}') {
        return false;
    }
    s.chars().any(|c| {
        let u = u32::from(c);
        (0x1F000..=0x1FAFF).contains(&u)
            || u == 0xFE0F
            || u == 0x200D
            || u == 0x20E3
            || (0xE0020..=0xE007F).contains(&u)
    })
}

/// 「表情」分类内的宽泛 Emoji 字形判定。
fn is_emoji_glyph(s: &str) -> bool {
    if is_strict_color_emoji(s) {
        return true;
    }
    s.chars().any(|c| {
        let u = u32::from(c);
        (0x2600..=0x27BF).contains(&u)
            || (0x2B00..=0x2BFF).contains(&u)
            || u == 0x00A9
            || u == 0x00AE
            || (0x231A..=0x231B).contains(&u)
            || (0x23E9..=0x23FA).contains(&u)
            || u == 0x24C2
            || (0x25AA..=0x25FE).contains(&u)
            || (0x2934..=0x2935).contains(&u)
            || u == 0x3030
            || u == 0x303D
            || u == 0x3297
            || u == 0x3299
    })
}

fn color_emoji_family(ctx: &pango::Context) -> String {
    const PREFER: &[&str] = &[
        "Noto Color Emoji",
        "Noto Emoji",
        "JoyPixels",
        "Twitter Color Emoji",
        "Emoji One Color",
    ];
    let Some(map) = ctx.font_map() else {
        return "Noto Color Emoji".into();
    };
    let families = map.list_families();
    for name in PREFER {
        if families.iter().any(|f| f.name().as_str() == *name) {
            return (*name).to_string();
        }
    }
    for family in &families {
        let name = family.name();
        if name.contains("Color Emoji") || name.to_lowercase().contains("emoji") {
            return name.to_string();
        }
    }
    "Noto Color Emoji".into()
}

fn layout_at(
    ctx: &pango::Context,
    fonts: &Fonts,
    emoji_family: &str,
    s: &str,
    px: f64,
    prefer_emoji: bool,
) -> pango::Layout {
    let l = pango::Layout::new(ctx);
    let mut desc = if prefer_emoji {
        let mut d = fonts.text.clone();
        let family = match fonts.text.family() {
            Some(base) if !base.is_empty() => format!("{emoji_family}, {base}"),
            _ => format!("{emoji_family}, Sans"),
        };
        d.set_family(&family);
        d
    } else {
        let mut d = fonts.text.clone();
        const MONO_FALLBACK: &str = "Noto Sans Symbols, Noto Sans Symbols2, DejaVu Sans, FreeSans";
        let family = match fonts.text.family() {
            Some(base) if !base.is_empty() => format!("{base}, {MONO_FALLBACK}"),
            _ => format!("Sans, {MONO_FALLBACK}"),
        };
        d.set_family(&family);
        d
    };
    desc.set_absolute_size(px * pango::SCALE as f64);
    l.set_font_description(Some(&desc));
    if !prefer_emoji {
        let mut chars = s.chars();
        if let (Some(ch), None) = (chars.next(), chars.next()) {
            let u = u32::from(ch);
            if (0x2300..=0x2BFF).contains(&u) || (0x1F000..=0x1F0FF).contains(&u) {
                let text_pres = format!("{s}\u{FE0E}");
                l.set_text(&text_pres);
                if l.unknown_glyphs_count() == 0 {
                    return l;
                }
            }
        }
    }
    l.set_text(s);
    l
}

fn measure(
    ctx: &pango::Context,
    fonts: &Fonts,
    emoji_family: &str,
    s: &str,
    px: f64,
    prefer_emoji: bool,
) -> (f64, f64) {
    layout_size(&layout_at(ctx, fonts, emoji_family, s, px, prefer_emoji))
}

/// 字号往下收到格子里。彩色表情少缩，颜文字与多字符符号收到仍可读的下限。
fn place_fitted(
    ctx: &pango::Context,
    fonts: &Fonts,
    emoji_family: &str,
    s: &str,
    bounds: Box2,
    base_px: f64,
    prefer_emoji: bool,
) -> Text {
    let min_px = if prefer_emoji {
        (base_px * 0.72).max(14.0)
    } else {
        MIN_TEXT_PX
    };
    let max_w = (bounds.w - 8.0).max(8.0);
    let max_h = (bounds.h - 6.0).max(8.0);
    let mut px = base_px.max(min_px);
    let mut layout = layout_at(ctx, fonts, emoji_family, s, px, prefer_emoji);
    let (mut tw, mut th) = layout_size(&layout);
    while (tw > max_w || th > max_h) && px > min_px + 0.4 {
        px = (px * 0.84).max(min_px);
        layout = layout_at(ctx, fonts, emoji_family, s, px, prefer_emoji);
        (tw, th) = layout_size(&layout);
    }
    Text {
        layout,
        x: bounds.x + (bounds.w - tw) / 2.0,
        y: bounds.y + (bounds.h - th) / 2.0,
    }
}

fn layout_size(l: &pango::Layout) -> (f64, f64) {
    let (w, h) = l.pixel_size();
    (w as f64, h as f64)
}

#[cfg(test)]
mod tests {
    use auri_panel_proto::{Style, SymbolCategoryId, SymbolCategoryTab, SymbolGroupTab};

    use super::*;
    use crate::layout::LayoutEngine;

    fn sample(active: SymbolCategoryId, recent: Vec<String>, page: Vec<String>) -> SymbolPadShow {
        let tabs = [
            (SymbolCategoryId::Emoji, "表情"),
            (SymbolCategoryId::Kaomoji, "颜文字"),
            (SymbolCategoryId::Fullwidth, "全角"),
            (SymbolCategoryId::Halfwidth, "半角"),
            (SymbolCategoryId::Other, "特殊"),
            (SymbolCategoryId::Ordinal, "序号"),
            (SymbolCategoryId::Math, "数学"),
            (SymbolCategoryId::Unit, "单位"),
            (SymbolCategoryId::SuperSub, "角标"),
            (SymbolCategoryId::Arrow, "箭头"),
            (SymbolCategoryId::Box, "制表"),
            (SymbolCategoryId::Pinyin, "拼音"),
            (SymbolCategoryId::Greek, "希腊"),
            (SymbolCategoryId::Script, "外文"),
            (SymbolCategoryId::Ipa, "音标"),
            (SymbolCategoryId::Braille, "盲文"),
        ];
        SymbolPadShow {
            session_id: 1,
            frame_id: 1,
            active_category: active,
            categories: tabs
                .into_iter()
                .map(|(id, label)| SymbolCategoryTab {
                    id,
                    label: label.into(),
                })
                .collect(),
            recent,
            page_items: page,
            page: 0,
            page_count: 1,
            groups: vec![],
            focus_index: 0,
        }
    }

    #[test]
    fn recent_above_grid_two_column_categories_flush_with_pager() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let pad = sample(
            SymbolCategoryId::Math,
            vec!["😀".into()],
            vec!["≤".into(), "≥".into()],
        );
        let layout = build_symbol_pad(&pad, &fonts, engine.context());
        let recent = layout.recent[0].0;
        let grid = layout.grid[0].0;
        let c0 = layout.categories[0].0;
        let c1 = layout.categories[1].0;
        let c2 = layout.categories[2].0;
        assert!(
            recent.y < grid.y,
            "recent block sits above the default grid"
        );
        assert_eq!(recent.x, grid.x, "recent block lines up with the grid");
        assert!(
            c0.x < grid.x && c1.x + c1.w < grid.x,
            "category rail stays left of grid"
        );
        assert_eq!(c0.y, c1.y, "first two categories share row 0 in 2-col rail");
        assert!(c1.x > c0.x, "second category sits in right rail column");
        assert!(c2.y > c0.y, "third category starts row 1");
        assert!(layout.categories[6].2, "math tab is active");
        let last_cat = layout.categories.last().unwrap().0;
        let prev = layout.prev.unwrap();
        assert!(
            ((last_cat.y + last_cat.h) - (prev.y + prev.h)).abs() < 1.0,
            "16-category 2-col rail bottom-aligns with pager (zero dead space)"
        );
        assert!(!layout.prev_enabled && !layout.next_enabled);
        assert!(layout.recent_label.is_some());
        assert!(layout.caption.is_some(), "ungrouped category names itself");
        let (close, _) = layout.close.as_ref().expect("close control");
        assert!(close.x + close.w > grid.x);
        let (tw, _) = layout.categories[1].1.layout.pixel_size();
        assert!(
            layout.categories[1].1.x + tw as f64 <= c1.x + c1.w - 2.0,
            "颜文字 stays inside its button"
        );
        let hit = layout.hit(close.x + close.w / 2.0, close.y + close.h / 2.0);
        assert_eq!(hit, Some(SymbolHit::Close));
    }

    #[test]
    fn kaomoji_two_columns_five_rows() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let shrug = "(╯°□°）╯︵ ┻━┻".to_string();
        let pad = sample(
            SymbolCategoryId::Kaomoji,
            vec![shrug.clone()],
            vec![shrug.clone(); 10],
        );
        let layout = build_symbol_pad(&pad, &fonts, engine.context());
        assert_eq!(layout.grid.len(), 10);
        let (a, b) = (layout.grid[0].0, layout.grid[1].0);
        assert!(a.w > a.h * 2.0, "kaomoji cell is wider than a square");
        assert_eq!(a.y, b.y, "two kaomoji share a row");
        assert!(layout.recent[0].0.w > CELL_MIN * 1.5);
        let (gw, _) = layout.grid[0].1.layout.pixel_size();
        assert!(gw as f64 <= a.w - 4.0, "kaomoji is scaled into its cell");
    }

    #[test]
    fn empty_recent_keeps_the_block_and_the_size() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let used = build_symbol_pad(
            &sample(
                SymbolCategoryId::Emoji,
                vec!["😀".into()],
                vec!["😀".into()],
            ),
            &fonts,
            engine.context(),
        );
        let empty = build_symbol_pad(
            &sample(SymbolCategoryId::Emoji, vec![], vec!["😀".into()]),
            &fonts,
            engine.context(),
        );
        assert!(empty.recent.is_empty());
        assert!(empty.recent_hint.is_some() && used.recent_hint.is_none());
        assert!(empty.recent_label.is_some() && empty.close.is_some());
        assert_eq!(
            empty.recent_label.as_ref().unwrap().layout.text().as_str(),
            "最近使用"
        );
        assert_eq!((empty.w, empty.h), (used.w, used.h));
    }

    #[test]
    fn recent_wraps_onto_two_rows() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let pad = sample(
            SymbolCategoryId::Emoji,
            (0..16).map(|i| format!("{i}")).collect(),
            vec!["😀".into()],
        );
        let layout = build_symbol_pad(&pad, &fonts, engine.context());
        assert!(layout.recent.len() > 8, "two rows hold more than one row");
        let first = layout.recent[0].0;
        let wrapped = layout
            .recent
            .iter()
            .map(|(b, _)| *b)
            .find(|b| (b.y - first.y).abs() > 1.0);
        assert!(
            wrapped.is_some(),
            "overflow spills to the second recent row"
        );
        let second = wrapped.unwrap();
        assert!((second.y - (first.y + first.h)).abs() < fonts.size_px);
        assert!(layout.divider.2 > second.y + second.h);
    }

    #[test]
    fn divider_separates_recent_from_browsing_with_breathing_room() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let pad = sample(
            SymbolCategoryId::Emoji,
            vec!["😀".into(); 20],
            vec!["😀".into(); 40],
        );
        let l = build_symbol_pad(&pad, &fonts, engine.context());
        let (x0, x1, y) = l.divider;
        let recent = l.recent[0].0;
        let first_cat = l.categories[0].0;
        let caption = l.caption.as_ref().unwrap();
        assert!(recent.y + recent.h < y && y < first_cat.y && y < caption.y);
        assert!(x0 <= first_cat.x && x1 >= l.grid[7].0.x + l.grid[7].0.w - 0.5);
        assert!(recent.x >= 12.0 && recent.y >= 12.0, "outer padding");
        let last = l.grid.last().unwrap().0;
        assert!(l.w - (last.x + last.w) >= 12.0);
        let (close, _) = l.close.as_ref().unwrap();
        let tail = l.recent.last().unwrap().0;
        assert!(tail.x + tail.w < close.x, "recent stops before close");
        assert!(close.y < y, "close sits in the top row");
    }

    #[test]
    fn same_size_across_categories() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let recent = vec!["😀".to_string()];
        let emoji = build_symbol_pad(
            &sample(
                SymbolCategoryId::Emoji,
                recent.clone(),
                vec!["😀".into(); 40],
            ),
            &fonts,
            engine.context(),
        );
        let kao = build_symbol_pad(
            &sample(SymbolCategoryId::Kaomoji, recent, vec!["(◕‿◕)".into(); 10]),
            &fonts,
            engine.context(),
        );
        assert_eq!((emoji.w, emoji.h), (kao.w, kao.h));
    }

    #[test]
    fn focus_index_marks_the_grid_cell() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let mut pad = sample(
            SymbolCategoryId::Math,
            vec![],
            vec!["α".into(), "β".into(), "γ".into()],
        );
        pad.focus_index = 2;
        let layout = build_symbol_pad(&pad, &fonts, engine.context());
        assert_eq!(layout.focus, Some(SymbolHit::Grid(2)));
        pad.focus_index = -1;
        let empty = build_symbol_pad(&pad, &fonts, engine.context());
        assert_eq!(empty.focus, None);
    }

    #[test]
    fn groups_support_emoji_icons_and_text_subtabs() {
        let engine = LayoutEngine::new();
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let mut pad = sample(SymbolCategoryId::Emoji, vec![], vec!["🐶".into()]);
        pad.groups = vec![
            SymbolGroupTab {
                icon: "😀".into(),
                label: "笑脸".into(),
                page: 0,
            },
            SymbolGroupTab {
                icon: "🐶".into(),
                label: "动物".into(),
                page: 6,
            },
        ];
        pad.page = 7;
        pad.page_count = 10;
        let layout = build_symbol_pad(&pad, &fonts, engine.context());
        assert!(!layout.groups[0].2 && layout.groups[1].2);
        assert!(layout.caption.is_none());
        let label = layout.page_label.as_ref().unwrap().layout.text();
        assert_eq!(label.as_str(), "动物  2/4");
        let chip = layout.groups[1].0;
        assert_eq!(
            layout.hit(chip.x + chip.w / 2.0, chip.y + chip.h / 2.0),
            Some(SymbolHit::Group(1))
        );
        let grid = layout.grid[0].0;
        assert!(chip.y + chip.h <= grid.y && grid.y - (chip.y + chip.h) < 12.0);
        assert!(
            chip.y > layout.divider.2,
            "chips sit with the grid they control"
        );

        // Text sub-tabs (empty icon → display label text).
        let mut math = sample(SymbolCategoryId::Math, vec![], vec!["±".into()]);
        math.groups = vec![
            SymbolGroupTab {
                icon: String::new(),
                label: "算术".into(),
                page: 0,
            },
            SymbolGroupTab {
                icon: String::new(),
                label: "微积分".into(),
                page: 2,
            },
        ];
        let mlayout = build_symbol_pad(&math, &fonts, engine.context());
        assert_eq!(mlayout.groups[0].1.layout.text().as_str(), "算术");
        assert_eq!(mlayout.groups[1].1.layout.text().as_str(), "微积分");
        assert!(mlayout.groups[0].2 && !mlayout.groups[1].2);
    }
}
