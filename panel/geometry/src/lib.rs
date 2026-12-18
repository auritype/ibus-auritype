//! auri-panel-geometry —— 候选面板选屏与定位（纯函数，平台无关）。
//!
//! 规则见 `docs/architecture/ui-native-panel.md` §6.2。所有坐标为同一空间内的
//! 有符号整数（允许负坐标与屏缝）。

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    pub const fn new(x: i32, y: i32, w: i32, h: i32) -> Self {
        Self { x, y, w, h }
    }

    pub fn right(&self) -> i32 {
        self.x + self.w
    }

    pub fn bottom(&self) -> i32 {
        self.y + self.h
    }

    pub fn is_empty(&self) -> bool {
        self.w <= 0 || self.h <= 0
    }

    pub fn contains(&self, px: i32, py: i32) -> bool {
        px >= self.x && px < self.right() && py >= self.y && py < self.bottom()
    }

    pub fn intersect(&self, o: &Rect) -> Rect {
        let x = self.x.max(o.x);
        let y = self.y.max(o.y);
        let r = self.right().min(o.right());
        let b = self.bottom().min(o.bottom());
        if r <= x || b <= y {
            Rect::default()
        } else {
            Rect::new(x, y, r - x, b - y)
        }
    }

    fn distance_sq(&self, px: i32, py: i32) -> i64 {
        let dx = if px < self.x {
            self.x - px
        } else if px >= self.right() {
            px - (self.right() - 1)
        } else {
            0
        } as i64;
        let dy = if py < self.y {
            self.y - py
        } else if py >= self.bottom() {
            py - (self.bottom() - 1)
        } else {
            0
        } as i64;
        dx * dx + dy * dy
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Monitor {
    pub geometry: Rect,
    /// 逐屏工作区；空矩形表示未知（按 geometry 处理）。
    pub workarea: Rect,
    pub scale: f64,
    pub primary: bool,
}

impl Monitor {
    /// 有效工作区 = workarea ∩ geometry；为空时退回 geometry。
    pub fn usable(&self) -> Rect {
        let w = self.workarea.intersect(&self.geometry);
        if w.is_empty() {
            self.geometry
        } else {
            w
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Vertical {
    Below,
    Above,
}

/// 同一组合周期内的定位记忆：纵向方向与出现过的最大宽度（只增不减）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Sticky {
    pub vertical: Option<Vertical>,
    pub max_w: i32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Spacing {
    /// 内容盒与锚点之间的净空（不含阴影）。
    pub gap: i32,
    /// 首候选文本相对面板左缘的内边距，用于让候选与 preedit 左缘对齐。
    pub inset_x: i32,
    /// 内容盒上沿之外仍属于窗口的像素（阴影上边距）。面板在锚点下方时计入间距。
    pub occlude_up: i32,
    /// 内容盒下沿之外仍属于窗口的像素（阴影下边距）。面板在锚点上方时计入间距。
    pub occlude_down: i32,
}

impl Default for Spacing {
    fn default() -> Self {
        Self {
            gap: 4,
            inset_x: 0,
            occlude_up: 0,
            occlude_down: 0,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Placement {
    pub rect: Rect,
    pub monitor: usize,
    pub vertical: Vertical,
    /// 面板比工作区大，或两侧都放不下，最终位置被夹取。
    pub clamped: bool,
}

/// 选屏的参考点：锚点左下角（零高度锚点取其 y）。
fn reference_point(anchor: &Rect) -> (i32, i32) {
    (anchor.x, anchor.y + (anchor.h - 1).max(0))
}

/// 选出锚点所在显示器；锚点不在任何屏上时取最近的屏。无显示器返回 `None`。
pub fn select_monitor(anchor: &Rect, monitors: &[Monitor]) -> Option<usize> {
    let (px, py) = reference_point(anchor);
    if let Some(i) = monitors.iter().position(|m| m.geometry.contains(px, py)) {
        return Some(i);
    }
    monitors
        .iter()
        .enumerate()
        .min_by_key(|(_, m)| m.geometry.distance_sq(px, py))
        .map(|(i, _)| i)
}

/// 把锚点夹进显示器范围（REQ-1：组合起点在屏幕外时夹到最近工作区边缘）。
pub fn clamp_anchor(anchor: &Rect, area: &Rect) -> Rect {
    let h = anchor.h.clamp(0, area.h);
    let w = anchor.w.clamp(0, area.w);
    let x = anchor.x.clamp(area.x, area.right() - w.max(1));
    let y = anchor.y.clamp(area.y, area.bottom() - h.max(1));
    Rect::new(x, y, w, h)
}

/// 面板在该锚点处可用的最大尺寸：宽为工作区宽，高为上下两侧较大者。
/// 排版层据此减少可见候选数或截断（§6.2 第 3 步）。
pub fn available_size(anchor: &Rect, monitor: &Monitor, spacing: Spacing) -> (i32, i32) {
    let w = monitor.usable();
    let a = clamp_anchor(anchor, &w);
    let below = w.bottom() - a.bottom() - spacing.below_clearance();
    let above = a.y - spacing.above_clearance() - w.y;
    (w.w, below.max(above).max(0))
}

/// 无根锚点时的会话托盘（HUD）：落在指针所在显示器工作区水平居中、自上而下 2/3 处。
/// 整个组合周期只采样一次指针来选屏，之后锚点不动。没有指针时用主屏。
const FALLBACK_CARET_H: i32 = 18;

pub fn fallback_anchor(monitors: &[Monitor], pointer: Option<(i32, i32)>) -> Option<Rect> {
    let chosen = pointer.and_then(|(px, py)| {
        let probe = Rect::new(px, py, 0, FALLBACK_CARET_H);
        select_monitor(&probe, monitors).map(|i| &monitors[i])
    });
    let m = chosen
        .or_else(|| monitors.iter().find(|m| m.primary))
        .or_else(|| monitors.first())?;
    let w = m.usable();
    let x = w.x + w.w / 2;
    let y = w.y + (w.h * 2) / 3;
    Some(Rect::new(x, y, 0, FALLBACK_CARET_H))
}

/// 定位（§6.2 第 1、2、4、5、6 步）。`size` 为排版后的面板尺寸；`sticky` 跨调用保留。
pub fn place(
    anchor: &Rect,
    monitors: &[Monitor],
    size: (i32, i32),
    spacing: Spacing,
    sticky: &mut Sticky,
) -> Option<Placement> {
    let mi = select_monitor(anchor, monitors)?;
    let area = monitors[mi].usable();
    let a = clamp_anchor(anchor, &area);
    let (w, h) = (size.0.max(1), size.1.max(1));
    let mut clamped = w > area.w || h > area.h;

    let below_y = a.bottom() + spacing.below_clearance();
    let above_y = a.y - spacing.above_clearance() - h;
    let fits_below = below_y + h <= area.bottom();
    let fits_above = above_y >= area.y;

    let vertical = match sticky.vertical {
        Some(Vertical::Below) if !fits_below && fits_above => Vertical::Above,
        Some(Vertical::Above) if !fits_above && fits_below => Vertical::Below,
        Some(v) => v,
        None if fits_below => Vertical::Below,
        None if fits_above => Vertical::Above,
        None => {
            let space_below = area.bottom() - a.bottom() - spacing.below_clearance();
            let space_above = a.y - spacing.above_clearance() - area.y;
            if space_below >= space_above {
                Vertical::Below
            } else {
                Vertical::Above
            }
        }
    };
    sticky.vertical = Some(vertical);

    let want_y = match vertical {
        Vertical::Below => below_y,
        Vertical::Above => above_y,
    };
    let y = if h >= area.h {
        area.y
    } else {
        want_y.clamp(area.y, area.bottom() - h)
    };
    if y != want_y {
        clamped = true;
    }

    sticky.max_w = sticky.max_w.max(w);
    let reserve = sticky.max_w.min(area.w);
    let mut x = a.x - spacing.inset_x;
    if x + reserve > area.right() {
        x = area.right() - reserve;
    }
    x = x.max(area.x);

    Some(Placement {
        rect: Rect::new(x, y, w, h),
        monitor: mi,
        vertical,
        clamped,
    })
}

impl Spacing {
    /// 面板放在锚点下方时，内容盒上沿到锚点下沿的距离（净空 + 向上伸出的阴影）。
    fn below_clearance(self) -> i32 {
        self.gap + self.occlude_up.max(0)
    }

    /// 面板放在锚点上方时，内容盒下沿到锚点上沿的距离（净空 + 向下伸出的阴影）。
    fn above_clearance(self) -> i32 {
        self.gap + self.occlude_down.max(0)
    }
}

#[cfg(test)]
mod tests;
