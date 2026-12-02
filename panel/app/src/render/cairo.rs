use std::f64::consts::PI;

use auri_panel_proto::RendererKind;
use cairo::LinearGradient;

use super::{Frame, RenderError, Renderer};
use crate::layout::{
    ghost_well_band, separator_spans, underline_span_bytes, Box2,
    Hit, PanelLayout, Text,
};
use crate::theme::{Margins, Rgba, Shadow, Theme};

/// 位移对齐到设备像素。边界阻尼停在峰值时，文字落在整像素上，不发虚。
fn snap_logical(v: f64, scale: f64) -> f64 {
    if !scale.is_finite() || scale <= f64::EPSILON {
        return v;
    }
    (v * scale).round() / scale
}

/// 背板（阴影 + 玻璃 + 颗粒 + 光边）只取决于这些量；动效帧之间不变。
#[derive(Clone, Copy, PartialEq)]
struct BackdropKey {
    size: (i32, i32),
    content: (i32, i32, i32, i32),
    scale: f64,
    radius: f64,
    transparent: bool,
    theme: Theme,
}

#[derive(Default)]
pub struct CairoRenderer {
    /// 上一帧的背板。动效逐帧重绘只画前景（2x 下约为整帧开销的四分之一，见 `frame_cost`）。
    backdrop: Option<(BackdropKey, cairo::ImageSurface)>,
}

pub fn probe() -> Result<Box<dyn Renderer>, RenderError> {
    cairo::ImageSurface::create(cairo::Format::ARgb32, 1, 1)
        .map_err(|e| RenderError::Backend(e.to_string()))?;
    Ok(Box::new(CairoRenderer::default()))
}

fn err(e: impl std::fmt::Display) -> RenderError {
    RenderError::Backend(e.to_string())
}

fn set(cr: &cairo::Context, c: Rgba) {
    cr.set_source_rgba(c.r, c.g, c.b, c.a);
}

fn rounded(cr: &cairo::Context, b: Box2, r: f64) {
    let r = r.min(b.w / 2.0).min(b.h / 2.0).max(0.0);
    cr.new_sub_path();
    cr.arc(b.x + b.w - r, b.y + r, r, -PI / 2.0, 0.0);
    cr.arc(b.x + b.w - r, b.y + b.h - r, r, 0.0, PI / 2.0);
    cr.arc(b.x + r, b.y + b.h - r, r, PI / 2.0, PI);
    cr.arc(b.x + r, b.y + r, r, PI, 1.5 * PI);
    cr.close_path();
}

fn paint_composition(
    cr: &cairo::Context,
    l: &PanelLayout,
    theme: &Theme,
    scale: f64,
) -> Result<(), RenderError> {
    if l.composition.is_none() {
        return Ok(());
    }
    let hair = 1.0 / scale;
    if let Some(p) = &l.preedit {
        // 浅底标的是当前候选盖住的整段拼音，不跟光标所在的单个音节走。
        if let Some(syll) = l.preedit_syllable {
            if theme.stroke_outline {
                set(cr, theme.rail_border);
                cr.set_line_width(hair);
                rounded(cr, syll, l.metrics.hl_radius);
                cr.stroke().map_err(err)?;
            } else {
                set(cr, theme.secondary.with_alpha(0.16));
                rounded(cr, syll, l.metrics.hl_radius);
                cr.fill().map_err(err)?;
            }
        }
        colorize_preedit(
            &p.layout,
            theme,
            &l.preedit_colored,
            &l.preedit_spans,
        );
        // 组合区是视线焦点，拼音与候选词同用正文色。分隔符在 colorize 里单独减淡。
        show(cr, p, theme.text);
        // Bridge 已物化 hint：原样次级色绘制，不解析质量枚举（WI-P2-1b）。
        if let Some(hint) = &l.preedit_hint {
            show(cr, hint, theme.secondary);
        }
        paint_preedit_underline(cr, p, theme, scale, &l.preedit_spans)?;
        if let Some(caret) = &l.preedit_caret {
            let breath = l.motion.caret_alpha.clamp(0.0, 1.0);
            show(cr, caret, theme.caret.with_alpha(breath));
        }
    }
    Ok(())
}

/// preedit 下方的声波式下划线段。
/// 间距取设计稿 `stroke-dasharray="2.5 3.5"`。
/// 只消费 Frame spans（DOTTED，否则 DIM）；无 spans → 不画（WI-P2-1a 收口，不猜拼音）。
fn paint_preedit_underline(
    cr: &cairo::Context,
    preedit: &Text,
    theme: &Theme,
    scale: f64,
    frame_spans: &[auri_panel_proto::PreeditSpan],
) -> Result<(), RenderError> {
    let (_, logical) = preedit.layout.extents();
    let text_w = logical.width() as f64 / pango::SCALE as f64;
    let text_h = logical.height() as f64 / pango::SCALE as f64;
    if text_w < 1.0 {
        return Ok(());
    }
    let unit = pango::SCALE as f64;
    if frame_spans.is_empty() {
        return Ok(());
    }
    let spans = underline_span_bytes(frame_spans);
    let hair = 1.0 / scale;
    let y = ((preedit.y + text_h + 1.5) * scale).round() / scale + hair / 2.0;
    let color = if theme.stroke_outline {
        theme.secondary
    } else {
        theme.secondary.with_alpha(0.65)
    };
    cr.save().map_err(err)?;
    set(cr, color);
    cr.set_line_width(1.0);
    cr.set_dash(&[2.5, 3.5], 0.0);
    let mut drawn = false;
    for (b0, b1) in spans {
        let a = preedit.layout.index_to_pos(b0 as i32);
        let b = preedit.layout.index_to_pos(b1 as i32);
        let left = (preedit.x + a.x() as f64 / unit).max(preedit.x);
        let right = (preedit.x + b.x() as f64 / unit).min(preedit.x + text_w);
        if right - left < 1.0 {
            continue;
        }
        cr.move_to(left, y);
        cr.line_to(right, y);
        drawn = true;
    }
    if drawn {
        cr.stroke().map_err(err)?;
    }
    cr.restore().map_err(err)?;
    Ok(())
}

fn paint_ghost(
    cr: &cairo::Context,
    l: &PanelLayout,
    theme: &Theme,
    _scale: f64,
) -> Result<(), RenderError> {
    let Some(row) = &l.ghost else {
        return Ok(());
    };
    for (i, slot) in row.slots.iter().enumerate() {
        if !slot.filled {
            continue;
        }
        let hovered = l.hover == Some(Hit::Suggestion(i));
        // 序号色与候选行 `theme.index` 一致；不再画键帽芯片。
        if let Some(label) = &slot.label {
            show(cr, label, theme.index);
        }
        if let Some(text) = &slot.text {
            let color = if hovered {
                theme.text
            } else {
                theme.secondary
            };
            show(cr, text, color);
        }
    }
    if let Some(src) = &row.source {
        let extra = l.motion.extra_w.max(0.0);
        let shifted = Text {
            layout: src.layout.clone(),
            x: src.x + extra,
            y: src.y,
        };
        show(cr, &shifted, theme.label);
    }
    Ok(())
}

/// Ghost / ROW3 浅槽。底色贴到面板外缘，外圆角跟面板；靠候选的一边是直边。
/// 建议还没到也留着。槽标签与正文的垂直位置由排版按整条色带居中。
fn paint_ghost_well(
    cr: &cairo::Context,
    l: &PanelLayout,
    theme: &Theme,
    scale: f64,
) -> Result<(), RenderError> {
    let Some(row) = l.ghost.as_ref() else {
        return Ok(());
    };
    let extra = l.motion.extra_w.max(0.0);
    let panel = Box2 {
        x: 0.0,
        y: 0.0,
        w: (((l.w + extra) * scale).ceil() / scale).max(1.0),
        h: ((l.h * scale).ceil() / scale).max(1.0),
    };
    let well = ghost_well_band(row.bounds, panel);
    let at_bottom = well.y > 0.5;
    cr.save().map_err(err)?;
    rounded(cr, panel, l.metrics.radius);
    cr.clip();
    cr.rectangle(well.x, well.y, well.w, well.h);
    set(cr, theme.rail_bg);
    cr.fill().map_err(err)?;
    if theme.stroke_outline {
        let hair = 1.0 / scale;
        let y = if at_bottom { well.y } else { well.y + well.h };
        let y = (y * scale).round() / scale + hair / 2.0;
        set(cr, theme.rail_border);
        cr.set_line_width(hair);
        cr.move_to(well.x, y);
        cr.line_to(well.x + well.w, y);
        cr.stroke().map_err(err)?;
    }
    cr.restore().map_err(err)?;
    Ok(())
}

/// 组合行与候选行之间的唯一分割线。翻转后仍跟着这两个区域之间的间隙走；
/// Ghost 一侧不画分割线。
fn paint_composition_divider(
    cr: &cairo::Context,
    l: &PanelLayout,
    theme: &Theme,
    scale: f64,
) -> Result<(), RenderError> {
    let Some(comp) = l.composition.as_ref().map(|row| row.bounds) else {
        return Ok(());
    };
    let candidate = l
        .items
        .first()
        .map(|it| it.bounds)
        .or_else(|| l.prev.as_ref().map(|a| a.bounds))
        .or_else(|| l.next.as_ref().map(|a| a.bounds));
    let Some(candidate) = candidate else {
        return Ok(());
    };

    let extra = l.motion.extra_w.max(0.0);
    let x = l.metrics.pad_x;
    let w = (l.w - 2.0 * l.metrics.pad_x + extra).max(1.0);
    let hair = 1.0 / scale;
    let gap_mid = if comp.y < candidate.y {
        (comp.y + comp.h + candidate.y) / 2.0
    } else {
        (candidate.y + candidate.h + comp.y) / 2.0
    };
    let y = (gap_mid * scale).round() / scale + hair / 2.0;
    set(cr, theme.rule);
    cr.set_line_width(hair);
    cr.move_to(x, y);
    cr.line_to(x + w, y);
    cr.stroke().map_err(err)?;
    Ok(())
}

fn pango_u16(v: f64) -> u16 {
    (v.clamp(0.0, 1.0) * 65535.0).round() as u16
}

/// Frame spans 着色：SOLID/HIGHLIGHT → 正文色，DIM → 次级色；`'` 减淡。
/// 无 spans → 不猜拼音/汉字（整段保持默认正文色；WI-P2-1a 收口）。
fn colorize_preedit(
    layout: &pango::Layout,
    theme: &Theme,
    once: &std::cell::Cell<bool>,
    frame_spans: &[auri_panel_proto::PreeditSpan],
) {
    if once.replace(true) {
        return;
    }
    let text = layout.text();
    let attrs = layout.attributes().unwrap_or_else(pango::AttrList::new);
    let mut touched = false;
    if frame_spans.is_empty() {
        return;
    }
    for span in frame_spans {
        if span.end <= span.start {
            continue;
        }
        let color = match span.style {
            auri_panel_proto::SPAN_STYLE_UNDERLINE_SOLID
            | auri_panel_proto::SPAN_STYLE_HIGHLIGHT => theme.text,
            auri_panel_proto::SPAN_STYLE_DIM => theme.separator,
            _ => continue,
        };
        let mut attr = pango::AttrColor::new_foreground(
            pango_u16(color.r),
            pango_u16(color.g),
            pango_u16(color.b),
        );
        attr.set_start_index(span.start);
        attr.set_end_index(span.end);
        attrs.insert(attr);
        touched = true;
    }
    for (start, end) in separator_spans(&text) {
        let mut attr = pango::AttrColor::new_foreground(
            pango_u16(theme.separator.r),
            pango_u16(theme.separator.g),
            pango_u16(theme.separator.b),
        );
        attr.set_start_index(start);
        attr.set_end_index(end);
        attrs.insert(attr);
        touched = true;
    }
    if touched {
        layout.set_attributes(Some(&attrs));
    }
}

fn show(cr: &cairo::Context, t: &Text, c: Rgba) {
    set(cr, c);
    cr.move_to(t.x, t.y);
    pangocairo::functions::update_layout(cr, &t.layout);
    pangocairo::functions::show_layout(cr, &t.layout);
}

fn show_clipped(
    cr: &cairo::Context,
    t: &Text,
    bounds: Box2,
    c: Rgba,
) -> Result<(), RenderError> {
    cr.save().map_err(err)?;
    cr.rectangle(bounds.x, bounds.y, bounds.w, bounds.h);
    cr.clip();
    show(cr, t, c);
    cr.restore().map_err(err)
}

/// 裁成 `surface` 去掉圆角矩形 `content` 后的部分。
fn clip_outside(cr: &cairo::Context, surface: Box2, content: Box2, radius: f64) {
    cr.new_path();
    cr.rectangle(surface.x, surface.y, surface.w, surface.h);
    rounded(cr, content, radius);
    cr.set_fill_rule(cairo::FillRule::EvenOdd);
    cr.clip();
    cr.set_fill_rule(cairo::FillRule::Winding);
}

/// 同心圆角层叠近似高斯：边缘处总不透明度 `color.a`，向外按 (1 − d/blur)² 衰减。
fn paint_shadow(cr: &cairo::Context, content: Box2, radius: f64, s: Shadow, scale: f64) {
    if !s.visible() {
        return;
    }
    // 每设备像素约一层，避免台阶；上限保护大缩放下的绘制开销。
    let steps = ((s.blur * scale).ceil() as u32).clamp(4, 32);
    let profile = |d: f64| (1.0 - d).max(0.0).powi(2);
    for k in (1..=steps).rev() {
        let outer = k as f64 / steps as f64;
        let inner = (k - 1) as f64 / steps as f64;
        let a = s.color.a * (profile(inner) - profile(outer));
        let spread = s.blur * outer;
        let layer = Box2 {
            x: content.x - spread,
            y: content.y - spread + s.dy,
            w: content.w + spread * 2.0,
            h: content.h + spread * 2.0,
        };
        rounded(cr, layer, radius + spread);
        set(cr, s.color.with_alpha(a));
        let _ = cr.fill();
    }
}

/// 全部外投阴影，画在一张空白表面上（`cr` 已按 `scale` 缩放）。不逐层裁切（抗锯齿的
/// 镂空裁切让每层都走蒙版，开销翻几倍），画完再把内容盒整块擦掉，效果相同。
fn paint_shadows_direct(
    cr: &cairo::Context,
    theme: &Theme,
    scale: f64,
    content: Box2,
    radius: f64,
) -> Result<(), RenderError> {
    for s in theme.shadows() {
        paint_shadow(cr, content, radius, s, scale);
    }
    cr.save().map_err(err)?;
    cr.set_operator(cairo::Operator::Clear);
    rounded(cr, content, radius);
    cr.fill().map_err(err)?;
    cr.restore().map_err(err)
}

/// 九宫格阴影：各层是同心圆角矩形，弯曲部分总在内容盒圆角范围内，直边处沿边恒定。
/// 先给一个「只有四个角 + 1 像素中缝」的最小内容盒画一次阴影，再把四角原样贴出、
/// 中缝拉伸成四条边。逐像素与直接绘制一致，开销与面板宽高无关（打字时宽度每键都变）。
fn paint_shadows_sliced(
    cr: &cairo::Context,
    theme: &Theme,
    scale: f64,
    (w, h): (i32, i32),
    content: Box2,
    radius: f64,
) -> Result<(), RenderError> {
    let side = (content.x * scale).round() as i32;
    let top = (content.y * scale).round() as i32;
    let cw = (content.w * scale).round() as i32;
    let ch = (content.h * scale).round() as i32;
    let bottom = h - top - ch;
    // 弯曲段的范围：横向为圆角半径；纵向还要算上阴影的偏移（向下偏移把上角推低）。
    let extent = |v: f64| (v * scale).ceil() as i32 + 1;
    let shadows = theme.shadows();
    let visible = shadows.iter().filter(|s| s.visible());
    let down = visible.clone().map(|s| s.dy).fold(0.0, f64::max);
    let up = visible.map(|s| -s.dy).fold(0.0, f64::max);
    let (cx, ct, cb) = (extent(radius), extent(radius + down), extent(radius + up));
    let (mid_w, mid_h) = (2 * cx + 1, ct + cb + 1);
    if cw <= mid_w || ch <= mid_h {
        return paint_shadows_direct(cr, theme, scale, content, radius);
    }

    let (pw, ph) = (mid_w + 2 * side, mid_h + top + bottom);
    let proto = cairo::ImageSurface::create(cairo::Format::ARgb32, pw, ph).map_err(err)?;
    {
        let pcr = cairo::Context::new(&proto).map_err(err)?;
        pcr.scale(scale, scale);
        let pc = Box2 {
            x: content.x,
            y: content.y,
            w: mid_w as f64 / scale,
            h: mid_h as f64 / scale,
        };
        paint_shadows_direct(&pcr, theme, scale, pc, radius)?;
    }
    proto.flush();

    // 目标与原型在三段上的对应：[0, a) 原样、[a, b) 拉伸原型第 a 列/行、[b, end) 原样平移。
    let (x1, x2) = (side + cx, side + cw - cx);
    let (y1, y2) = (top + ct, top + ch - cb);
    let (px1, py1) = (side + cx, top + ct);
    let cols = [
        (0, x1, None),
        (x1, x2, Some(px1)),
        (x2, w, Some(px1 + 1 - x2)),
    ];
    let rows = [
        (0, y1, None),
        (y1, y2, Some(py1)),
        (y2, h, Some(py1 + 1 - y2)),
    ];

    cr.save().map_err(err)?;
    cr.identity_matrix();
    for (ci, &(xa, xb, cx)) in cols.iter().enumerate() {
        for (ri, &(ya, yb, ry)) in rows.iter().enumerate() {
            if (ci, ri) == (1, 1) || xb <= xa || yb <= ya {
                continue;
            }
            // 用户空间 → 原型像素：拉伸段把整段映射到原型的单个像素列/行。
            let (xx, x0) = match (ci, cx) {
                (1, Some(c)) => (
                    1.0 / (xb - xa) as f64,
                    c as f64 - xa as f64 / (xb - xa) as f64,
                ),
                (2, Some(off)) => (1.0, off as f64),
                _ => (1.0, 0.0),
            };
            let (yy, y0) = match (ri, ry) {
                (1, Some(c)) => (
                    1.0 / (yb - ya) as f64,
                    c as f64 - ya as f64 / (yb - ya) as f64,
                ),
                (2, Some(off)) => (1.0, off as f64),
                _ => (1.0, 0.0),
            };
            let pattern = cairo::SurfacePattern::create(&proto);
            pattern.set_filter(cairo::Filter::Nearest);
            pattern.set_extend(cairo::Extend::Pad);
            pattern.set_matrix(cairo::Matrix::new(xx, 0.0, 0.0, yy, x0, y0));
            cr.rectangle(xa as f64, ya as f64, (xb - xa) as f64, (yb - ya) as f64);
            cr.set_source(&pattern).map_err(err)?;
            cr.fill().map_err(err)?;
        }
    }
    cr.restore().map_err(err)
}

/// 冷色渐变 + 上沿高光。真·背景模糊依赖合成器，这里只负责「玻璃」质感本身。
fn paint_glass(
    cr: &cairo::Context,
    content: Box2,
    radius: f64,
    theme: &Theme,
) -> Result<(), RenderError> {
    let (top, bottom) = (theme.background, theme.background_bottom);
    rounded(cr, content, radius);
    let grad = LinearGradient::new(content.x, content.y, content.x, content.y + content.h);
    grad.add_color_stop_rgba(0.0, top.r, top.g, top.b, top.a);
    grad.add_color_stop_rgba(1.0, bottom.r, bottom.g, bottom.b, bottom.a);
    cr.set_source(&grad).map_err(err)?;
    cr.fill().map_err(err)?;

    let r = theme.glass_rim;
    if r.a > 0.0 {
        // 渐变在 rim_h 以下保持末端的全透明；直接填圆角路径，不用裁切（裁切逐像素走蒙版）。
        let rim_h = radius.max(4.0);
        let rim = LinearGradient::new(content.x, content.y, content.x, content.y + rim_h);
        rim.add_color_stop_rgba(0.0, r.r, r.g, r.b, r.a);
        rim.add_color_stop_rgba(1.0, r.r, r.g, r.b, 0.0);
        rounded(cr, content, radius);
        cr.set_source(&rim).map_err(err)?;
        cr.fill().map_err(err)?;
    }
    Ok(())
}

/// 沿圆角矩形内侧一设备像素的受光边：上沿最亮，两侧渐弱，底边几乎消失。
fn paint_edge_light(
    cr: &cairo::Context,
    b: Box2,
    radius: f64,
    c: Rgba,
    hair: f64,
) -> Result<(), RenderError> {
    if c.a <= 0.0 || b.w <= hair || b.h <= hair {
        return Ok(());
    }
    let inner = Box2 {
        x: b.x + hair / 2.0,
        y: b.y + hair / 2.0,
        w: b.w - hair,
        h: b.h - hair,
    };
    let grad = LinearGradient::new(0.0, b.y, 0.0, b.y + b.h);
    grad.add_color_stop_rgba(0.0, c.r, c.g, c.b, c.a);
    grad.add_color_stop_rgba(0.3, c.r, c.g, c.b, c.a * 0.35);
    grad.add_color_stop_rgba(1.0, c.r, c.g, c.b, c.a * 0.08);
    rounded(cr, inner, (radius - hair / 2.0).max(0.0));
    cr.set_source(&grad).map_err(err)?;
    cr.set_line_width(hair);
    cr.stroke().map_err(err)
}

const GRAIN_TILE: i32 = 96;

/// 零均值单色颗粒：一半像素提亮、一半压暗，叠上去不改变整体明度。强度直接烘进 alpha。
/// 种子固定，逐帧完全一致；动效重绘时颗粒不会闪。
fn grain_tile(strength: f64) -> Result<cairo::ImageSurface, RenderError> {
    let mut tile =
        cairo::ImageSurface::create(cairo::Format::ARgb32, GRAIN_TILE, GRAIN_TILE).map_err(err)?;
    let stride = tile.stride() as usize;
    {
        let mut data = tile.data().map_err(err)?;
        let mut s: u32 = 0x9E37_79B9;
        let mut next = || {
            s ^= s << 13;
            s ^= s >> 17;
            s ^= s << 5;
            s
        };
        for y in 0..GRAIN_TILE as usize {
            for x in 0..GRAIN_TILE as usize {
                let r = next();
                let a = ((r & 0xFF) as f64 * strength.clamp(0.0, 1.0)).round() as u8;
                let v = if r & 0x100 != 0 { a } else { 0 };
                let i = y * stride + x * 4;
                data[i..i + 4].copy_from_slice(&[v, v, v, a]);
            }
        }
    }
    tile.mark_dirty();
    Ok(tile)
}

fn paint_grain(
    cr: &cairo::Context,
    content: Box2,
    radius: f64,
    strength: f64,
    scale: f64,
) -> Result<(), RenderError> {
    if strength <= 0.0 {
        return Ok(());
    }
    let tile = grain_tile(strength)?;
    let pattern = cairo::SurfacePattern::create(&tile);
    pattern.set_extend(cairo::Extend::Repeat);
    pattern.set_filter(cairo::Filter::Nearest);
    // 一个颗粒对应一个设备像素，并钉在内容盒原点上。
    pattern.set_matrix(cairo::Matrix::new(
        scale,
        0.0,
        0.0,
        scale,
        -content.x * scale,
        -content.y * scale,
    ));
    rounded(cr, content, radius);
    cr.set_source(&pattern).map_err(err)?;
    cr.fill().map_err(err)
}

/// 左上角的品牌光源：极淡的径向光，让面板像被一束「气场」照亮。
fn paint_corner_light(
    cr: &cairo::Context,
    content: Box2,
    radius: f64,
    c: Rgba,
) -> Result<(), RenderError> {
    if c.a <= 0.0 {
        return Ok(());
    }
    let (cx, cy) = (content.x + content.w * 0.08, content.y);
    let reach = (content.h * 2.2).max(96.0);
    let grad = cairo::RadialGradient::new(cx, cy, 0.0, cx, cy, reach);
    grad.add_color_stop_rgba(0.0, c.r, c.g, c.b, c.a);
    grad.add_color_stop_rgba(1.0, c.r, c.g, c.b, 0.0);
    rounded(cr, content, radius);
    cr.set_source(&grad).map_err(err)?;
    cr.fill().map_err(err)
}

/// 选中块：聚焦光 → 声波蓝→极光紫横向渐变 → 上沿内高光。坐标相对内容盒。
fn paint_highlight(
    cr: &cairo::Context,
    pill: Box2,
    panel: Box2,
    l: &PanelLayout,
    theme: &Theme,
    scale: f64,
    transparent: bool,
) -> Result<(), RenderError> {
    let m = l.metrics;
    if transparent && theme.highlight_glow.visible() {
        cr.save().map_err(err)?;
        rounded(cr, panel, m.radius);
        cr.clip();
        paint_shadow(cr, pill, m.hl_radius, theme.highlight_glow, scale);
        cr.restore().map_err(err)?;
    }
    let (a, b) = (theme.highlight_bg, theme.highlight_bg_end);
    let grad = LinearGradient::new(pill.x, 0.0, pill.x + pill.w, 0.0);
    grad.add_color_stop_rgba(0.0, a.r, a.g, a.b, a.a);
    grad.add_color_stop_rgba(1.0, b.r, b.g, b.b, b.a);
    rounded(cr, pill, m.hl_radius);
    cr.set_source(&grad).map_err(err)?;
    cr.fill().map_err(err)?;
    paint_edge_light(cr, pill, m.hl_radius, theme.highlight_sheen, 1.0 / scale)
}

/// 悬停：克制的底色（高对比度下改为描边），只提示「可点」，不与选中块争夺视线。
fn paint_hover(
    cr: &cairo::Context,
    b: Box2,
    radius: f64,
    theme: &Theme,
    hair: f64,
) -> Result<(), RenderError> {
    if theme.hover_bg.a > 0.0 {
        rounded(cr, b, radius);
        set(cr, theme.hover_bg);
        cr.fill().map_err(err)?;
    }
    if theme.hover_border.a > 0.0 {
        let inset = Box2 {
            x: b.x + hair / 2.0,
            y: b.y + hair / 2.0,
            w: b.w - hair,
            h: b.h - hair,
        };
        rounded(cr, inset, (radius - hair / 2.0).max(0.0));
        set(cr, theme.hover_border);
        cr.set_line_width(hair);
        cr.stroke().map_err(err)?;
    }
    Ok(())
}

/// 右缘的下一词：左缘淡入，右缘被面板圆角裁掉。不跟着候选行的翻页平移走。
fn paint_peek(
    cr: &cairo::Context,
    l: &PanelLayout,
    panel: &Box2,
    theme: &Theme,
    hair: f64,
) -> Result<(), RenderError> {
    let Some(peek) = &l.peek else {
        return Ok(());
    };
    cr.save().map_err(err)?;
    rounded(cr, *panel, l.metrics.radius);
    cr.clip();
    if peek.hover {
        paint_hover(cr, peek.bounds, l.metrics.hl_radius, theme, hair)?;
    }
    cr.push_group();
    show(cr, &peek.text, theme.text);
    cr.pop_group_to_source().map_err(err)?;
    let x0 = peek.bounds.x;
    let fade = peek.fade.max(1.0);
    let mask = LinearGradient::new(x0, 0.0, x0 + fade, 0.0);
    mask.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.0);
    mask.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 1.0);
    mask.set_extend(cairo::Extend::Pad);
    cr.mask(&mask).map_err(err)?;
    cr.restore().map_err(err)?;
    Ok(())
}

/// 翻页 chevron：矢量描边，圆头圆角，随行高缩放。`dir` 为 -1（上一页）或 +1。
fn paint_chevron(cr: &cairo::Context, b: Box2, dir: f64, c: Rgba) -> Result<(), RenderError> {
    let (cx, cy) = (b.x + b.w / 2.0, b.y + b.h / 2.0);
    let half = (b.h * 0.15).max(3.0);
    let hw = half * 0.55 * dir;
    cr.move_to(cx - hw, cy - half);
    cr.line_to(cx + hw, cy);
    cr.line_to(cx - hw, cy + half);
    set(cr, c);
    cr.set_line_width((b.h / 20.0).max(1.25));
    cr.set_line_cap(cairo::LineCap::Round);
    cr.set_line_join(cairo::LineJoin::Round);
    cr.stroke().map_err(err)
}

fn paint_preferences_icon(cr: &cairo::Context, b: Box2, c: Rgba) -> Result<(), RenderError> {
    let left = b.x + b.w * 0.27;
    let right = b.x + b.w * 0.73;
    let ys = [b.y + b.h * 0.34, b.y + b.h * 0.5, b.y + b.h * 0.66];
    let knobs = [0.62, 0.40, 0.57];
    cr.save().map_err(err)?;
    set(cr, c);
    cr.set_line_width((b.h / 18.0).max(1.1));
    cr.set_line_cap(cairo::LineCap::Round);
    for (y, t) in ys.into_iter().zip(knobs) {
        cr.move_to(left, y);
        cr.line_to(right, y);
        cr.stroke().map_err(err)?;
        cr.new_sub_path();
        cr.arc(
            left + (right - left) * t,
            y,
            (b.h / 20.0).max(0.9),
            0.0,
            2.0 * PI,
        );
        cr.fill().map_err(err)?;
    }
    cr.restore().map_err(err)
}

fn paint_utility_buttons(
    cr: &cairo::Context,
    l: &PanelLayout,
    theme: &Theme,
    scale: f64,
) -> Result<(), RenderError> {
    let extra = l.motion.extra_w.max(0.0);
    let hair = 1.0 / scale;
    if let Some(button) = l.preferences_button {
        let b = Box2 {
            x: button.x + extra,
            ..button
        };
        let hovered = l.hover == Some(Hit::OpenPreferences);
        if hovered {
            paint_hover(cr, b, l.metrics.hl_radius, theme, hair)?;
        }
        let color = if hovered {
            theme.text
        } else if theme.stroke_outline {
            theme.label
        } else {
            theme.label.with_alpha(0.72)
        };
        paint_preferences_icon(cr, b, color)?;
    }
    Ok(())
}

/// 候选文字：选中块之外用常规色，选中块之内用反白色。按选中块精确裁切，
/// 滑动途中文字颜色随选中块覆盖范围连续变化，且不会在字形边缘留下深色毛边。
fn paint_items_text(
    cr: &cairo::Context,
    l: &PanelLayout,
    panel: Box2,
    pill: Option<Box2>,
    theme: &Theme,
) -> Result<(), RenderError> {
    let draw = |hl: bool| {
        for it in &l.items {
            if let Some(lb) = &it.label {
                let c = if hl {
                    theme.highlight_text.with_alpha(0.78)
                } else {
                    theme.index
                };
                show(cr, lb, c);
            }
            show(
                cr,
                &it.text,
                if hl { theme.highlight_text } else { theme.text },
            );
        }
    };
    let Some(pill) = pill else {
        draw(false);
        return Ok(());
    };
    let r = l.metrics.hl_radius;
    cr.save().map_err(err)?;
    clip_outside(cr, panel, pill, r);
    draw(false);
    cr.restore().map_err(err)?;
    cr.save().map_err(err)?;
    rounded(cr, pill, r);
    cr.clip();
    draw(true);
    cr.restore().map_err(err)
}

/// 设备像素取整后的外边距（逻辑像素），保证内容盒落在整像素上。
fn snapped(m: Margins, scale: f64) -> Margins {
    let snap = |v: f64| (v * scale).round() / scale;
    Margins {
        side: snap(m.side),
        top: snap(m.top),
        bottom: snap(m.bottom),
    }
}

impl Renderer for CairoRenderer {
    fn kind(&self) -> RendererKind {
        RendererKind::Cairo
    }

    fn draw(
        &mut self,
        l: &PanelLayout,
        theme: &Theme,
        scale: f64,
        transparent: bool,
    ) -> Result<Frame, RenderError> {
        let scale = if scale.is_finite() && scale > 0.0 {
            scale
        } else {
            1.0
        };
        // 无合成器：没有 alpha，阴影与圆角都画不出来，改用描边界定边缘。
        let margins = if transparent {
            snapped(theme.shadow_margins(), scale)
        } else {
            Margins::default()
        };
        let stroke = theme.stroke_outline || !transparent;
        let extra = l.motion.extra_w.max(0.0);
        let reserve = l.motion.reserve_w.max(0.0);
        let content_w = (((l.w + extra) * scale).ceil() as i32).max(1);
        let content_h = ((l.h * scale).ceil() as i32).max(1);
        let content_x = (margins.side * scale).round() as i32;
        let content_y = (margins.top * scale).round() as i32;
        // 玻璃变窄时，多出来的像素留在右缘阴影之外，窗口总宽不变。
        let span_px = (((l.w + extra + reserve) * scale).ceil() as i32).max(content_w);
        let reserve_px = span_px - content_w;
        let w = content_w + 2 * content_x + reserve_px;
        let h = content_h + content_y + (margins.bottom * scale).round() as i32;
        let hair = 1.0 / scale;
        let content = Box2 {
            x: margins.side,
            y: margins.top,
            w: content_w as f64 / scale,
            h: content_h as f64 / scale,
        };
        let radius = if transparent { l.metrics.radius } else { 0.0 };

        let key = BackdropKey {
            size: (w, h),
            content: (content_x, content_y, content_w, content_h),
            scale,
            radius,
            transparent,
            theme: *theme,
        };
        let cached = matches!(&self.backdrop, Some((k, _)) if *k == key);
        if !cached {
            let bg = cairo::ImageSurface::create(cairo::Format::ARgb32, w, h).map_err(err)?;
            {
                let cr = cairo::Context::new(&bg).map_err(err)?;
                cr.set_operator(cairo::Operator::Source);
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.0);
                cr.paint().map_err(err)?;
                cr.set_operator(cairo::Operator::Over);
                cr.scale(scale, scale);
                paint_backdrop(
                    &cr,
                    theme,
                    scale,
                    transparent,
                    (w, h),
                    content,
                    radius,
                    stroke,
                )?;
            }
            bg.flush();
            self.backdrop = Some((key, bg));
        }
        let Some((_, bg)) = &self.backdrop else {
            unreachable!("backdrop was just filled");
        };

        let surface = cairo::ImageSurface::create(cairo::Format::ARgb32, w, h).map_err(err)?;
        {
            let cr = cairo::Context::new(&surface).map_err(err)?;
            cr.set_operator(cairo::Operator::Source);
            cr.set_source_surface(bg, 0.0, 0.0).map_err(err)?;
            cr.paint().map_err(err)?;
            cr.set_operator(cairo::Operator::Over);
            cr.scale(scale, scale);

            // 排版坐标相对内容盒。
            cr.translate(content.x, content.y);
            let panel = Box2 {
                x: 0.0,
                y: 0.0,
                w: content.w,
                h: content.h,
            };

            paint_composition(&cr, l, theme, scale)?;
            paint_composition_divider(&cr, l, theme, scale)?;
            paint_ghost_well(&cr, l, theme, scale)?;
            paint_ghost(&cr, l, theme, scale)?;
            paint_utility_buttons(&cr, l, theme, scale)?;

            // 候选与选中块作为一组，裁在面板内。翻页平移并淡入；边界阻尼只平移。
            let motion = l.motion;
            let fading = motion.items_alpha < 1.0;
            cr.save().map_err(err)?;
            rounded(&cr, panel, radius);
            cr.clip();
            if fading {
                cr.push_group();
            }
            // 翻页在淡入，亚像素平移没问题。阻尼不改不透明度，停住时必须落在设备像素上，否则文字发虚。
            let dx = if fading {
                motion.items_dx
            } else {
                snap_logical(motion.items_dx, scale)
            };
            cr.translate(dx, 0.0);
            if let Some(Hit::Candidate(i)) = l.hover {
                if l.highlight != Some(i) {
                    if let Some(it) = l.items.get(i) {
                        paint_hover(&cr, it.bounds, l.metrics.hl_radius, theme, hair)?;
                    }
                }
            }
            let pill = l.highlight_box();
            if let Some(pill) = pill {
                paint_highlight(&cr, pill, panel, l, theme, scale, transparent)?;
            }
            paint_items_text(&cr, l, panel, pill, theme)?;
            if fading {
                cr.pop_group_to_source().map_err(err)?;
                cr.paint_with_alpha(motion.items_alpha.clamp(0.0, 1.0))
                    .map_err(err)?;
            }
            cr.restore().map_err(err)?;

            paint_peek(&cr, l, &panel, theme, hair)?;

            for (a, dir, hit) in [
                (&l.prev, -1.0, Hit::PagePrev),
                (&l.next, 1.0, Hit::PageNext),
            ] {
                let Some(a) = a else { continue };
                let b = Box2 {
                    x: a.bounds.x + extra,
                    ..a.bounds
                };
                if a.enabled && l.hover == Some(hit) {
                    paint_hover(&cr, b, l.metrics.hl_radius, theme, hair)?;
                }
                let c = if a.enabled {
                    theme.label
                } else {
                    theme.disabled
                };
                paint_chevron(&cr, b, dir, c)?;
            }
        }
        surface.flush();
        let stride = surface.stride() as u32;
        let data = surface.take_data().map_err(err)?;
        Ok(Frame {
            width: w as u32,
            height: h as u32,
            stride,
            data: data.to_vec(),
            content_x,
            content_y,
            content_w: content_w as u32,
            content_h: content_h as u32,
            corner_radius: if transparent {
                (l.metrics.radius * scale).round() as u32
            } else {
                0
            },
        })
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum WellKind {
    Rest,
    Hover,
    Active,
    Pressed,
}

fn symbol_well_kind(
    hit: crate::symbol_pad::SymbolHit,
    active: bool,
    hover: Option<crate::symbol_pad::SymbolHit>,
    pressed: Option<crate::symbol_pad::SymbolHit>,
    focus: Option<crate::symbol_pad::SymbolHit>,
) -> WellKind {
    if pressed == Some(hit) {
        WellKind::Pressed
    } else if active {
        WellKind::Active
    } else if hover == Some(hit) {
        WellKind::Hover
    } else if focus == Some(hit) {
        // Keyboard focus reuses Hover fill so the ring reads like a pointed cell.
        WellKind::Hover
    } else {
        WellKind::Rest
    }
}

fn eased(t: f64) -> f64 {
    1.0 - (1.0 - t.clamp(0.0, 1.0)).powi(3)
}

fn shrunk(b: Box2, k: f64) -> Box2 {
    Box2 {
        x: b.x + b.w * (1.0 - k) / 2.0,
        y: b.y + b.h * (1.0 - k) / 2.0,
        w: b.w * k,
        h: b.h * k,
    }
}

fn hairline_box(b: Box2, hair: f64) -> Box2 {
    Box2 {
        x: b.x + hair / 2.0,
        y: b.y + hair / 2.0,
        w: (b.w - hair).max(1.0),
        h: (b.h - hair).max(1.0),
    }
}

/// 内容格（最近、网格）。静止只有一层淡底，没有逐格描边，四十多个格子不会织成一张网；
/// 悬停明显更重。高对比度主题没有底色可用，改用边框区分。
fn paint_cell_well(
    cr: &cairo::Context,
    b: Box2,
    radius: f64,
    theme: &Theme,
    hair: f64,
    hovered: bool,
) -> Result<(), RenderError> {
    if theme.hover_bg.a > 0.0 {
        let mut fill = theme.hover_bg;
        fill.a = (fill.a * if hovered { 2.2 } else { 0.6 }).clamp(0.02, 0.3);
        rounded(cr, b, radius);
        set(cr, fill);
        cr.fill().map_err(err)?;
        return Ok(());
    }
    let border = if hovered { theme.hover_border } else { theme.border };
    let border = Rgba {
        a: border.a * if hovered { 1.0 } else { 0.45 },
        ..border
    };
    rounded(cr, hairline_box(b, hair), (radius - hair / 2.0).max(0.0));
    set(cr, border);
    cr.set_line_width(if hovered { hair * 1.5 } else { hair });
    cr.stroke().map_err(err)?;
    Ok(())
}

/// 导航（分类、分组、翻页、关闭）：静止透明，悬停才出底，与内容格拉开层级。
fn paint_nav_well(
    cr: &cairo::Context,
    b: Box2,
    radius: f64,
    theme: &Theme,
    hair: f64,
    kind: WellKind,
) -> Result<(), RenderError> {
    match kind {
        WellKind::Rest => Ok(()),
        WellKind::Hover => paint_cell_well(cr, b, radius, theme, hair, true),
        WellKind::Active => {
            rounded(cr, b, radius);
            set(cr, theme.highlight_bg);
            cr.fill().map_err(err)?;
            Ok(())
        }
        WellKind::Pressed => {
            rounded(cr, shrunk(b, 0.94), radius);
            set(cr, theme.highlight_bg);
            cr.fill().map_err(err)?;
            Ok(())
        }
    }
}

/// 当前分组：淡色强调底加一条底部指示条，比实心块轻，不和当前分类抢。
fn paint_active_group(
    cr: &cairo::Context,
    b: Box2,
    radius: f64,
    theme: &Theme,
) -> Result<(), RenderError> {
    let tint = Rgba {
        a: if theme.hover_bg.a > 0.0 { 0.16 } else { 0.0 },
        ..theme.highlight_bg
    };
    if tint.a > 0.0 {
        rounded(cr, b, radius);
        set(cr, tint);
        cr.fill().map_err(err)?;
    }
    let bar_w = (b.w * 0.42).max(10.0);
    let bar = Box2 {
        x: b.x + (b.w - bar_w) / 2.0,
        y: b.y + b.h - 3.0,
        w: bar_w,
        h: 3.0,
    };
    rounded(cr, bar, 1.5);
    set(cr, theme.highlight_bg);
    cr.fill().map_err(err)?;
    Ok(())
}

/// 按下的内容格：`t` 为脉冲进度时，强调块从 0.9 倍弹回原大并淡出，字形同步缩放；
/// `None` 为静态按下（关闭动效时）。返回字形的缩放与是否反色。
fn paint_press(
    cr: &cairo::Context,
    b: Box2,
    radius: f64,
    theme: &Theme,
    hair: f64,
    t: Option<f64>,
) -> Result<(f64, bool), RenderError> {
    let Some(t) = t else {
        rounded(cr, shrunk(b, 0.92), radius);
        set(cr, theme.highlight_bg);
        cr.fill().map_err(err)?;
        return Ok((1.0, true));
    };
    let e = eased(t);
    let k = 0.9 + 0.1 * e;
    let alpha = 1.0 - e;
    paint_cell_well(cr, b, radius, theme, hair, true)?;
    rounded(cr, shrunk(b, k), radius);
    set(
        cr,
        Rgba {
            a: theme.highlight_bg.a * alpha,
            ..theme.highlight_bg
        },
    );
    cr.fill().map_err(err)?;
    Ok((k, alpha > 0.5))
}

fn show_scaled(
    cr: &cairo::Context,
    t: &Text,
    b: Box2,
    k: f64,
    color: Rgba,
) -> Result<(), RenderError> {
    if (k - 1.0).abs() < 1e-3 {
        return show_clipped(cr, t, b, color);
    }
    let (cx, cy) = (b.x + b.w / 2.0, b.y + b.h / 2.0);
    cr.save().map_err(err)?;
    cr.translate(cx, cy);
    cr.scale(k, k);
    cr.translate(-cx, -cy);
    let r = show_clipped(cr, t, b, color);
    cr.restore().map_err(err)?;
    r
}

/// SymbolPad 独立绘制（Cairo 壳 + Pango 文本）。
pub fn draw_symbol_pad(
    l: &crate::symbol_pad::SymbolPadLayout,
    theme: &Theme,
    scale: f64,
    transparent: bool,
) -> Result<Frame, RenderError> {
    use crate::layout::Metrics;
    use crate::symbol_pad::SymbolHit;

    let scale = if scale.is_finite() && scale > 0.0 {
        scale
    } else {
        1.0
    };
    let metrics = Metrics::for_size(16.0);
    let margins = if transparent {
        snapped(theme.shadow_margins(), scale)
    } else {
        Margins::default()
    };
    let stroke = theme.stroke_outline || !transparent;
    let content_w = ((l.w * scale).ceil() as i32).max(1);
    let content_h = ((l.h * scale).ceil() as i32).max(1);
    let content_x = (margins.side * scale).round() as i32;
    let content_y = (margins.top * scale).round() as i32;
    let w = content_w + 2 * content_x;
    let h = content_h + content_y + (margins.bottom * scale).round() as i32;
    let hair = 1.0 / scale;
    let content = Box2 {
        x: margins.side,
        y: margins.top,
        w: content_w as f64 / scale,
        h: content_h as f64 / scale,
    };
    let radius = if transparent { metrics.radius } else { 0.0 };

    let surface = cairo::ImageSurface::create(cairo::Format::ARgb32, w, h).map_err(err)?;
    {
        let cr = cairo::Context::new(&surface).map_err(err)?;
        cr.set_operator(cairo::Operator::Source);
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.0);
        cr.paint().map_err(err)?;
        cr.set_operator(cairo::Operator::Over);
        cr.scale(scale, scale);
        paint_backdrop(
            &cr,
            theme,
            scale,
            transparent,
            (w, h),
            content,
            radius,
            stroke,
        )?;
        cr.translate(content.x, content.y);
        let radius = metrics.hl_radius;
        let on = |inverted: bool| if inverted { theme.highlight_text } else { theme.text };

        if let Some(t) = &l.recent_label {
            show(&cr, t, theme.label);
        }
        if let Some(t) = &l.recent_hint {
            show(&cr, t, theme.label);
        }
        if let Some(t) = &l.caption {
            show(&cr, t, theme.label);
        }
        let (x0, x1, y) = l.divider;
        let y = (y * scale).round() / scale + hair / 2.0;
        cr.move_to(x0, y);
        cr.line_to(x1, y);
        set(&cr, theme.border);
        cr.set_line_width(hair);
        cr.stroke().map_err(err)?;

        if let Some((b, text)) = &l.close {
            let kind = symbol_well_kind(SymbolHit::Close, false, l.hover, l.pressed, l.focus);
            paint_nav_well(&cr, *b, radius, theme, hair, kind)?;
            let color = match kind {
                WellKind::Rest => theme.label,
                WellKind::Hover => theme.text,
                _ => theme.highlight_text,
            };
            show_clipped(&cr, text, *b, color)?;
        }
        for (i, (b, text, active)) in l.groups.iter().enumerate() {
            let kind = symbol_well_kind(SymbolHit::Group(i), false, l.hover, l.pressed, l.focus);
            if *active && kind != WellKind::Pressed {
                paint_active_group(&cr, *b, radius, theme)?;
            } else {
                paint_nav_well(&cr, *b, radius, theme, hair, kind)?;
            }
            let color = match kind {
                WellKind::Pressed => theme.highlight_text,
                WellKind::Hover => theme.text,
                _ if *active => theme.text,
                _ => theme.label,
            };
            show_clipped(&cr, text, *b, color)?;
        }
        for (i, (b, text, active)) in l.categories.iter().enumerate() {
            let kind =
                symbol_well_kind(SymbolHit::Category(i), *active, l.hover, l.pressed, l.focus);
            paint_nav_well(&cr, *b, radius, theme, hair, kind)?;
            let color = match kind {
                WellKind::Active | WellKind::Pressed => theme.highlight_text,
                WellKind::Hover => theme.text,
                WellKind::Rest => theme.label,
            };
            show_clipped(&cr, text, *b, color)?;
        }

        let cell = |hit: SymbolHit, b: Box2| -> Result<(f64, bool), RenderError> {
            match symbol_well_kind(hit, false, l.hover, l.pressed, l.focus) {
                WellKind::Pressed => paint_press(&cr, b, radius, theme, hair, l.press_t),
                kind => {
                    paint_cell_well(&cr, b, radius, theme, hair, kind == WellKind::Hover)?;
                    Ok((1.0, false))
                }
            }
        };
        for (i, (b, text)) in l.recent.iter().enumerate() {
            let (k, inv) = cell(SymbolHit::Recent(i), *b)?;
            show_scaled(&cr, text, *b, k, on(inv))?;
        }
        let mut looks = Vec::with_capacity(l.grid.len());
        for (i, (b, _)) in l.grid.iter().enumerate() {
            looks.push(cell(SymbolHit::Grid(i), *b)?);
        }
        // 翻页时格子不动，只有内容沿翻页方向滑入并淡入；换分类只淡入。
        let entering = l.enter.map(|(dir, t)| (dir, eased(t)));
        if let Some((dir, e)) = entering {
            let a = l.grid_area;
            cr.save().map_err(err)?;
            cr.rectangle(a.x - 2.0, a.y - 2.0, a.w + 4.0, a.h + 4.0);
            cr.clip();
            cr.push_group();
            cr.translate(dir * (1.0 - e) * 16.0, 0.0);
        }
        for ((b, text), (k, inv)) in l.grid.iter().zip(looks) {
            show_scaled(&cr, text, *b, k, on(inv))?;
        }
        if let Some((_, e)) = entering {
            cr.pop_group_to_source().map_err(err)?;
            cr.paint_with_alpha(0.15 + 0.85 * e).map_err(err)?;
            cr.restore().map_err(err)?;
        }

        for (bounds, enabled, hit, dir) in [
            (l.prev, l.prev_enabled, SymbolHit::PagePrev, -1.0),
            (l.next, l.next_enabled, SymbolHit::PageNext, 1.0),
        ] {
            let Some(b) = bounds else { continue };
            let color = if enabled {
                let kind = symbol_well_kind(hit, false, l.hover, l.pressed, l.focus);
                paint_nav_well(&cr, b, radius, theme, hair, kind)?;
                if kind == WellKind::Pressed {
                    theme.highlight_text
                } else {
                    theme.label
                }
            } else {
                theme.disabled
            };
            paint_chevron(&cr, b, dir, color)?;
        }
        if let Some(t) = &l.page_label {
            show(&cr, t, theme.label);
        }
    }
    surface.flush();
    let stride = surface.stride() as u32;
    let data = surface.take_data().map_err(err)?;
    Ok(Frame {
        width: w as u32,
        height: h as u32,
        stride,
        data: data.to_vec(),
        content_x,
        content_y,
        content_w: content_w as u32,
        content_h: content_h as u32,
        corner_radius: if transparent {
            (radius * scale).round() as u32
        } else {
            0
        },
    })
}

/// 阴影、玻璃底、品牌光源、颗粒、光边与（必要时的）描边。坐标为逻辑像素、相对整个表面。
#[allow(clippy::too_many_arguments)]
fn paint_backdrop(
    cr: &cairo::Context,
    theme: &Theme,
    scale: f64,
    transparent: bool,
    (w, h): (i32, i32),
    content: Box2,
    radius: f64,
    stroke: bool,
) -> Result<(), RenderError> {
    let hair = 1.0 / scale;
    if transparent {
        paint_shadows_sliced(cr, theme, scale, (w, h), content, radius)?;
    }

    if theme.frosted && transparent {
        paint_glass(cr, content, radius, theme)?;
        paint_corner_light(cr, content, radius, theme.corner_light)?;
        paint_grain(cr, content, radius, theme.grain, scale)?;
        paint_edge_light(cr, content, radius, theme.edge_light, hair)?;
    } else {
        let mut bg = theme.background;
        bg.a = if transparent { bg.a } else { 1.0 };
        rounded(cr, content, radius);
        set(cr, bg);
        cr.fill().map_err(err)?;
    }
    if stroke {
        // 描边落在内容盒内侧半像素，线宽恰好一个设备像素。
        let inner = Box2 {
            x: content.x + hair / 2.0,
            y: content.y + hair / 2.0,
            w: content.w - hair,
            h: content.h - hair,
        };
        rounded(cr, inner, (radius - hair / 2.0).max(0.0));
        set(cr, theme.border);
        cr.set_line_width(hair);
        cr.stroke().map_err(err)?;
    }
    Ok(())
}

/// 把一帧写成 PNG（`--render-png` 离屏渲染与回归测试用）。
pub fn write_png(frame: &Frame, path: &std::path::Path) -> Result<(), RenderError> {
    let surface = cairo::ImageSurface::create_for_data(
        frame.data.clone(),
        cairo::Format::ARgb32,
        frame.width as i32,
        frame.height as i32,
        frame.stride as i32,
    )
    .map_err(err)?;
    let mut f = std::fs::File::create(path).map_err(err)?;
    surface.write_to_png(&mut f).map_err(err)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::layout::{Fonts, LayoutEngine};
    use crate::theme::Scheme;
    use auri_panel_proto::{Badge, Candidate, Show, Style};

    fn sample_show() -> Show {
        Show {
            frame_id: 1,
            epoch: 1,
            highlight: 0,
            page: 0,
            page_count: 2,
            candidates: ["江苏省", "江苏", "将"]
                .iter()
                .enumerate()
                .map(|(i, w)| Candidate {
                    label: format!("{}", i + 1),
                    text: (*w).into(),
                    reading: String::new(),
                    badge: Badge::None,
                })
                .collect(),
            aux: Some("您好".into()),
            preedit: None,
            aux_badge: Badge::Neural,
            edge: 0,
            suggestions: Default::default(),
        }
    }

    fn layout() -> PanelLayout {
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        LayoutEngine::new().build(&sample_show(), &fonts, (1200.0, 400.0))
    }

    fn pixel(f: &Frame, x: i32, y: i32) -> [u8; 4] {
        let i = y as usize * f.stride as usize + x as usize * 4;
        [f.data[i], f.data[i + 1], f.data[i + 2], f.data[i + 3]]
    }

    /// 右缘露出下一词的效果图。
    /// `AURI_PANEL_PEEK=out.png cargo test --bin auritype-panel -- --ignored peek_effect`
    #[test]
    #[ignore]
    fn peek_effect() {
        let path = std::env::var_os("AURI_PANEL_PEEK")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| std::path::PathBuf::from("peek-effect.png"));
        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent).unwrap();
            }
        }
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let engine = LayoutEngine::new();
        let cand = |words: &[&str]| -> Vec<Candidate> {
            words
                .iter()
                .enumerate()
                .map(|(i, w)| Candidate {
                    label: format!("{}", i + 1),
                    text: (*w).into(),
                    reading: String::new(),
                    badge: Badge::None,
                })
                .collect()
        };
        let show = |words: &[&str], pages: u32| Show {
            frame_id: 1,
            epoch: 1,
            highlight: 0,
            page: 0,
            page_count: pages,
            candidates: cand(words),
            aux: Some("您好".into()),
            preedit: Some(auri_panel_proto::Preedit {
                text: "jiang".into(),
                cursor: 5,
                dim_from: None,
            spans: vec![],
            hint: None,
            }),
            aux_badge: Badge::Neural,
            edge: 0,
            suggestions: Default::default(),
        };
        let max = (1200.0, 400.0);
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let draw = |l: &PanelLayout| CairoRenderer::default().draw(l, &theme, 2.0, true).unwrap();
        let now = engine.build(&show(&["江苏省", "江苏", "将", "讲", "姜"], 3), &fonts, max);
        let mut home = engine.build(&show(&["江苏省", "江苏", "将", "讲", "姜"], 1), &fonts, max);
        engine.attach_peek(&mut home, &fonts, "降", false);
        let held = home.w;
        let mut home_hover = engine.build_with(
            &show(&["江苏省", "江苏", "将", "讲", "姜"], 1),
            &fonts,
            max,
            held,
        );
        engine.attach_peek(&mut home_hover, &fonts, "降", true);
        let mut middle =
            engine.build_with(&show(&["降", "酱", "浆", "僵", "疆"], 1), &fonts, max, held);
        engine.attach_peek(&mut middle, &fonts, "绛", false);
        let last = engine.build_with(&show(&["绛"], 1), &fonts, max, held);
        let shots = [
            ("现在 · 右缘是一对箭头", draw(&now)),
            ("提案 · 首页，右缘露出下一页的「降」", draw(&home)),
            ("提案 · 指针停在这一截上", draw(&home_hover)),
            ("提案 · 第二页，右缘露出「绛」", draw(&middle)),
            ("提案 · 末页，没有下一词", draw(&last)),
        ];

        let mut cap_font = fonts.small.clone();
        cap_font.set_absolute_size(22.0 * f64::from(pango::SCALE));
        let caption_h = 44.0;
        let gap = 36.0;
        let margin = 40.0;
        let sheet_w = shots
            .iter()
            .map(|(_, f)| f.width as f64)
            .fold(0.0, f64::max)
            + margin * 2.0;
        let sheet_h = shots
            .iter()
            .map(|(_, f)| f.height as f64 + caption_h + gap)
            .sum::<f64>()
            + margin;
        let w = sheet_w.ceil() as i32;
        let h = sheet_h.ceil() as i32;
        let surface = cairo::ImageSurface::create(cairo::Format::ARgb32, w, h).unwrap();
        {
            let cr = cairo::Context::new(&surface).unwrap();
            cr.set_source_rgb(0.90, 0.91, 0.93);
            cr.paint().unwrap();
            let mut y = margin;
            for (label, frame) in &shots {
                let layout = engine.caption(&cap_font, label);
                cr.set_source_rgb(0.16, 0.18, 0.22);
                cr.move_to(margin, y);
                pangocairo::functions::show_layout(&cr, &layout);
                y += caption_h;
                let image = cairo::ImageSurface::create_for_data(
                    frame.data.clone(),
                    cairo::Format::ARgb32,
                    frame.width as i32,
                    frame.height as i32,
                    frame.stride as i32,
                )
                .unwrap();
                cr.set_source_surface(&image, margin, y).unwrap();
                cr.paint().unwrap();
                y += frame.height as f64 + gap;
            }
        }
        surface.flush();
        let stride = surface.stride() as u32;
        let data = surface.take_data().unwrap().to_vec();
        write_png(
            &Frame {
                width: w as u32,
                height: h as u32,
                stride,
                data,
                content_x: 0,
                content_y: 0,
                content_w: w as u32,
                content_h: h as u32,
                corner_radius: 0,
            },
            &path,
        )
        .unwrap();
    }

    /// 官网用的模糊音标注静帧。
    /// `AURI_PANEL_FUZZY=out.png cargo test --bin auritype-panel -- --ignored fuzzy_reading_website`
    #[test]
    #[ignore]
    fn fuzzy_reading_website() {
        use auri_panel_proto::Preedit;
        let path = std::env::var_os("AURI_PANEL_FUZZY")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| std::path::PathBuf::from("fuzzy-reading.png"));
        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent).unwrap();
            }
        }
        let words = ["湖(hú)南", "扶南", "富楠", "符南", "傅楠"];
        let show = Show {
            frame_id: 1,
            epoch: 1,
            highlight: 0,
            page: 0,
            page_count: 2,
            candidates: words
                .iter()
                .enumerate()
                .map(|(i, w)| Candidate {
                    label: format!("{}", i + 1),
                    text: (*w).into(),
                    reading: String::new(),
                    badge: Badge::None,
                })
                .collect(),
            aux: Some("的省会是长沙。".into()),
            preedit: Some(Preedit {
                text: "fu'nan".into(),
                cursor: 6,
                dim_from: None,
            spans: vec![],
            hint: None,
            }),
            aux_badge: Badge::Neural,
            edge: 0,
            suggestions: Default::default(),
        };
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let layout = LayoutEngine::new().build(&show, &fonts, (1200.0, 400.0));
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let frame = CairoRenderer::default()
            .draw(&layout, &theme, 2.0, true)
            .unwrap();
        write_png(&frame, &path).unwrap();
    }

    /// 设计评审用的状态图集：`AURI_PANEL_GALLERY=<dir> cargo test -- --ignored gallery`。
    #[test]
    #[ignore]
    fn gallery() {
        use auri_panel_proto::Preedit;
        let Some(dir) = std::env::var_os("AURI_PANEL_GALLERY") else {
            return;
        };
        let dir = std::path::PathBuf::from(dir);
        std::fs::create_dir_all(&dir)
            .unwrap_or_else(|e| panic!("cannot create {}: {e}", dir.display()));
        let cand = |words: &[&str]| -> Vec<Candidate> {
            words
                .iter()
                .enumerate()
                .map(|(i, w)| Candidate {
                    label: format!("{}", i + 1),
                    text: (*w).into(),
                    reading: String::new(),
                    badge: Badge::None,
                })
                .collect()
        };
        let base = Show {
            frame_id: 1,
            epoch: 1,
            highlight: 0,
            page: 0,
            page_count: 3,
            candidates: cand(&["江苏省", "江苏", "将", "讲", "姜"]),
            aux: Some("您好".into()),
            preedit: None,
            aux_badge: Badge::Neural,
            edge: 0,
            suggestions: Default::default(),
        };
        let cases: Vec<(&str, Show, (f64, f64))> = vec![
            ("horizontal", base.clone(), (1200.0, 400.0)),
            (
                "page2",
                Show {
                    page: 1,
                    highlight: 2,
                    candidates: cand(&["降", "酱", "浆", "僵", "疆"]),
                    ..base.clone()
                },
                (1200.0, 400.0),
            ),
            (
                "preedit",
                Show {
                    preedit: Some(Preedit {
                        text: "jiang su sheng".into(),
                        cursor: 14,
                        dim_from: None,
                    spans: vec![],
                    hint: None,
                    }),
                    aux: None,
                    ..base.clone()
                },
                (1200.0, 400.0),
            ),
            (
                "long",
                Show {
                    candidates: cand(&["中华人民共和国国务院新闻办公室发布会", "中华", "中"]),
                    ..base.clone()
                },
                (360.0, 400.0),
            ),
            (
                "last_page_no_aux",
                Show {
                    page: 2,
                    aux: None,
                    candidates: cand(&["绛"]),
                    ..base.clone()
                },
                (1200.0, 400.0),
            ),
            (
                "held",
                Show {
                    page: 2,
                    candidates: cand(&["绛"]),
                    ..base.clone()
                },
                (1200.0, 400.0),
            ),
        ];
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let engine = LayoutEngine::new();
        // 「held」：同一次输入里先出现过首页，末页沿用首页的宽度。
        let first_page_w = engine.build(&base, &fonts, (1200.0, 400.0)).w;
        for (name, show, max) in cases {
            for (sname, scheme) in [
                ("light", Scheme::Light),
                ("dark", Scheme::Dark),
                ("hc", Scheme::HighContrast),
            ] {
                let min_w = if name == "held" { first_page_w } else { 0.0 };
                let mut l = engine.build_with(&show, &fonts, max, min_w);
                l.hover = match name {
                    "horizontal" => Some(Hit::Candidate(2)),
                    "page2" => Some(Hit::PagePrev),
                    _ => None,
                };
                let theme = Theme::for_scheme(scheme, None, None);
                let f = CairoRenderer::default()
                    .draw(&l, &theme, 2.0, true)
                    .unwrap();
                write_png(&f, &dir.join(format!("{name}_{sname}.png"))).unwrap();
            }
        }
    }

    #[test]
    fn shadow_margins_wrap_the_content_box() {
        let l = layout();
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let f = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        let m = theme.shadow_margins();
        assert_eq!((f.content_x, f.content_y), (m.side as i32, m.top as i32));
        assert_eq!(f.width, f.content_w + 2 * m.side as u32);
        assert_eq!(f.height, f.content_h + (m.top + m.bottom) as u32);
        // 表面四角完全透明；下缘阴影比上缘重（光从上方来）。
        assert_eq!(pixel(&f, 0, 0)[3], 0);
        let cx = f.content_x + f.content_w as i32 / 2;
        let above = pixel(&f, cx, f.content_y - 3)[3];
        let below = pixel(&f, cx, f.content_y + f.content_h as i32 + 2)[3];
        assert!(below > above, "below {below} above {above}");
    }

    #[test]
    fn shadow_does_not_tint_the_panel_interior() {
        let l = layout();
        let theme = Theme::for_scheme(Scheme::Dark, None, None);
        let f = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        // 面板内部空白处的 alpha 只来自玻璃底色本身（≈ 0.93–0.95），不被阴影叠加到更不透明。
        let x = f.content_x + f.content_w as i32 - 4;
        let y = f.content_y + f.content_h as i32 / 2;
        let a = pixel(&f, x, y)[3] as f64 / 255.0;
        assert!((0.90..=0.97).contains(&a), "interior alpha {a}");
    }

    /// 「|」是字库里的竖线，跟拼音同一字号，不是放大后的方块。
    #[test]
    fn preedit_caret_draws_the_bar() {
        use auri_panel_proto::Preedit;
        let mut show = sample_show();
        show.preedit = Some(Preedit {
            text: "ni".into(),
            cursor: 2,
            dim_from: None,
        spans: vec![],
        hint: None,
        });
        show.aux = None;
        let fonts = Fonts::from_style(&Style::default(), 1.0);
        let l = LayoutEngine::new().build(&show, &fonts, (800.0, 400.0));
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let f = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        let caret = l.preedit_caret.as_ref().expect("caret");
        assert_eq!(caret.layout.text().as_str(), "|");
        let (ink, _) = caret.layout.extents();
        let unit = pango::SCALE as f64;
        let x0 = (caret.x + ink.x() as f64 / unit - 1.0).floor() as i32;
        let y0 = (caret.y + ink.y() as f64 / unit).floor() as i32;
        let x1 = (caret.x + (ink.x() + ink.width()) as f64 / unit + 1.0).ceil() as i32;
        let y1 = (caret.y + (ink.y() + ink.height()) as f64 / unit).ceil() as i32;
        let mut min_x = i32::MAX;
        let mut max_x = i32::MIN;
        let mut min_y = i32::MAX;
        let mut max_y = i32::MIN;
        let mut inked = 0;
        for y in y0..=y1 {
            for x in x0..=x1 {
                let px = at(&f, x as f64, y as f64);
                let b = i32::from(px[0]);
                let r = i32::from(px[2]);
                if b > r + 40 && px[3] > 160 {
                    inked += 1;
                    min_x = min_x.min(x);
                    max_x = max_x.max(x);
                    min_y = min_y.min(y);
                    max_y = max_y.max(y);
                }
            }
        }
        assert!(inked > 4, "竖线应有可见像素，实际 {inked}");
        assert!(
            max_y - min_y >= 8 && max_x - min_x <= 4,
            "应是一条竖线，而不是方块：x {min_x}..={max_x} y {min_y}..={max_y}"
        );
    }

    /// 内容盒坐标（逻辑像素）→ 帧内像素。
    fn at(f: &Frame, x: f64, y: f64) -> [u8; 4] {
        pixel(
            f,
            f.content_x + x.round() as i32,
            f.content_y + y.round() as i32,
        )
    }

    #[test]
    fn sliced_shadows_match_direct_drawing() {
        for (scheme, scale) in [
            (Scheme::Light, 1.0),
            (Scheme::Dark, 2.0),
            (Scheme::Dark, 1.5),
        ] {
            let theme = Theme::for_scheme(scheme, None, None);
            let m = snapped(theme.shadow_margins(), scale);
            let (cw, ch) = ((431.0 * scale).ceil(), (77.0 * scale).ceil());
            let content = Box2 {
                x: m.side,
                y: m.top,
                w: cw / scale,
                h: ch / scale,
            };
            let w = cw as i32 + 2 * (m.side * scale).round() as i32;
            let h = ch as i32 + ((m.top + m.bottom) * scale).round() as i32;
            let render = |sliced: bool| {
                let s = cairo::ImageSurface::create(cairo::Format::ARgb32, w, h).unwrap();
                {
                    let cr = cairo::Context::new(&s).unwrap();
                    cr.scale(scale, scale);
                    if sliced {
                        paint_shadows_sliced(&cr, &theme, scale, (w, h), content, 10.0).unwrap();
                    } else {
                        paint_shadows_direct(&cr, &theme, scale, content, 10.0).unwrap();
                    }
                }
                s.flush();
                let stride = s.stride() as usize;
                let data = s.take_data().unwrap().to_vec();
                (data, stride)
            };
            let ((a, stride), (b, _)) = (render(false), render(true));
            let mut worst = (0u8, 0, 0);
            for y in 0..h as usize {
                for x in 0..(w as usize * 4) {
                    let i = y * stride + x;
                    let d = a[i].abs_diff(b[i]);
                    if d > worst.0 {
                        worst = (d, x / 4, y);
                    }
                }
            }
            assert!(
                worst.0 <= 2,
                "{scheme:?}@{scale}: max channel diff {} at {:?} of {w}x{h}, content {content:?}",
                worst.0,
                (worst.1, worst.2)
            );
        }
    }

    #[test]
    fn grain_is_identical_frame_to_frame() {
        let l = layout();
        let theme = Theme::for_scheme(Scheme::Dark, None, None);
        let mut r = CairoRenderer::default();
        let fresh = r.draw(&l, &theme, 2.0, true).unwrap();
        let cached = r.draw(&l, &theme, 2.0, true).unwrap();
        let other = CairoRenderer::default()
            .draw(&l, &theme, 2.0, true)
            .unwrap();
        assert!(
            fresh.data == cached.data,
            "cached backdrop matches a fresh one"
        );
        assert!(
            fresh.data == other.data,
            "animation frames must not shimmer"
        );
        let light = Theme::for_scheme(Scheme::Light, None, None);
        let switched = r.draw(&l, &light, 2.0, true).unwrap();
        assert!(
            switched.data != cached.data,
            "theme change invalidates the backdrop"
        );
    }

    #[test]
    fn highlight_runs_from_sonic_blue_to_aurora_purple() {
        let l = layout();
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let f = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        let pill = l.highlight_box().unwrap();
        let cy = pill.y + pill.h / 2.0;
        // 序号前、文字后的内边距里只有选中块底色；像素为 BGRA。
        let left = at(&f, pill.x + 2.0, cy);
        let right = at(&f, pill.x + pill.w - 2.0, cy);
        assert!(
            right[2] > left[2] + 30,
            "red rises toward purple: {left:?} → {right:?}"
        );
        assert!(left[1] > right[1], "green falls: {left:?} → {right:?}");
    }

    #[test]
    fn motion_moves_the_highlight_and_recolors_text_under_it() {
        let mut l = layout();
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let second = l.items[1].bounds;
        let probe = (second.x + 2.0, second.y + second.h / 2.0);
        let rest = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        l.motion.highlight = Some(second);
        let moved = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        let (before, after) = (at(&rest, probe.0, probe.1), at(&moved, probe.0, probe.1));
        assert!(
            before[0] > 200 && before[2] > 200,
            "glass before: {before:?}"
        );
        assert!(after[0] > after[2] + 60, "highlight blue after: {after:?}");
    }

    #[test]
    fn shrinking_moves_the_right_edge_and_pager_but_not_the_text() {
        let mut l = layout();
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let rest = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        l.motion.extra_w = 40.0;
        let wide = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        assert_eq!(wide.content_w, rest.content_w + 40);
        let darkest = |f: &Frame, b: Box2| {
            let mut min = 255u8;
            for y in b.y as i32..(b.y + b.h) as i32 {
                for x in b.x as i32..(b.x + b.w) as i32 {
                    min = min.min(at(f, x as f64, y as f64)[1]);
                }
            }
            min
        };
        let pager = l.next.as_ref().unwrap().bounds;
        let moved = Box2 {
            x: pager.x + 40.0,
            ..pager
        };
        assert!(darkest(&rest, pager) < 160, "chevron drawn at rest");
        assert!(darkest(&wide, moved) < 160, "chevron follows the edge");
        let prev = l.prev.as_ref().unwrap().bounds;
        assert!(darkest(&rest, prev) < 200, "prev chevron drawn at rest");
        assert!(darkest(&wide, prev) > 200, "old pager spot has no chevron");
        let text = l.items[0].bounds;
        assert_eq!(
            darkest(&rest, l.items[1].bounds),
            darkest(&wide, l.items[1].bounds),
            "candidate text does not move"
        );
        assert!(text.x >= 0.0);
    }

    #[test]
    fn shrinking_keeps_the_frame_width_while_the_glass_narrows() {
        let mut l = layout();
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        l.motion.extra_w = 40.0;
        let wide = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        l.motion.extra_w = 12.0;
        l.motion.reserve_w = 28.0;
        let mid = CairoRenderer::default()
            .draw(&l, &theme, 1.0, true)
            .unwrap();
        assert_eq!(mid.width, wide.width, "window width stays put");
        assert_eq!(mid.content_w, wide.content_w - 28);
        let edge = mid.content_x + mid.content_w as i32 + 24;
        assert!(edge < mid.width as i32);
        assert_eq!(
            pixel(&mid, mid.width as i32 - 2, mid.height as i32 / 2)[3],
            0
        );
    }

    /// 动效逐帧重绘的开销。`cargo test --release -- --ignored --nocapture frame_cost`。
    #[test]
    #[ignore]
    fn frame_cost() {
        let mut l = layout();
        let theme = Theme::for_scheme(Scheme::Dark, None, None);
        l.motion.items_alpha = 0.5;
        let n = 60;
        CairoRenderer::default()
            .draw(&l, &theme, 2.0, true)
            .unwrap();
        let t = std::time::Instant::now();
        for _ in 0..n {
            CairoRenderer::default()
                .draw(&l, &theme, 2.0, true)
                .unwrap();
        }
        eprintln!("scale 2 new-size frame: {:?}", t.elapsed() / n);
        let mut r = CairoRenderer::default();
        r.draw(&l, &theme, 2.0, true).unwrap();
        let t = std::time::Instant::now();
        for _ in 0..n {
            r.draw(&l, &theme, 2.0, true).unwrap();
        }
        eprintln!("scale 2 animation frame: {:?}", t.elapsed() / n);
    }

    #[test]
    fn opaque_surface_has_no_margin_and_a_border() {
        let l = layout();
        let theme = Theme::for_scheme(Scheme::Light, None, None);
        let f = CairoRenderer::default()
            .draw(&l, &theme, 1.0, false)
            .unwrap();
        assert_eq!((f.content_x, f.content_y), (0, 0));
        assert_eq!((f.width, f.height), (f.content_w, f.content_h));
        let edge = pixel(&f, f.width as i32 / 2, 0);
        let inside = pixel(&f, f.width as i32 / 2, 2);
        assert_ne!(
            edge, inside,
            "1px border defines the edge without a compositor"
        );
    }
}
