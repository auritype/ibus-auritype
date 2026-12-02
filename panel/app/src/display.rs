//! 缩放与坐标空间模型（ui-native-panel.md §5）。
//!
//! 来源优先级：Mutter `DisplayConfig` → `Xft.dpi` → 1.0。Mutter `layout-mode` 决定
//! X11 根坐标 `X` 与合成器逻辑坐标 `L` 的关系：
//! - physical：`X == L`，均为物理像素；逐屏按该屏 scale 绘制。
//! - logical 且 Xwayland 原生缩放（GNOME ≥ 47 `xwayland-native-scaling`）：`X = L × k`，
//!   `k` 为 Xwayland 的整数缩放；所有屏以 `k` 绘制，合成器再按屏缩小。
//! - logical 且未启用原生缩放：`X == L`，XWayland 窗口由合成器放大（`SCALE_LIMITATION`）。

use auri_panel_geometry::{Monitor, Rect};

pub const MAX_SCALE: f64 = 4.0;
const MIN_SCALE: f64 = 0.5;
const BASE_DPI: f64 = 96.0;

#[derive(Debug, Clone, PartialEq)]
pub struct MutterMonitor {
    /// 布局坐标：logical 模式为逻辑像素，physical 模式为物理像素。
    pub layout: Rect,
    pub scale: f64,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct MutterState {
    pub logical_layout: bool,
    pub monitors: Vec<MutterMonitor>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ScaleModel {
    /// 合成器逻辑坐标 → X11 根坐标的倍率。
    pub logical_to_x: f64,
    /// 无法清晰渲染时的说明，用于 `Log(SCALE_LIMITATION)`。
    pub limitation: Option<String>,
}

impl Default for ScaleModel {
    fn default() -> Self {
        Self {
            logical_to_x: 1.0,
            limitation: None,
        }
    }
}

/// 按缩放来源给 `monitors`（X11 根坐标）逐屏写入 scale。
pub fn apply(
    monitors: &mut [Monitor],
    mutter: Option<&MutterState>,
    xft_dpi: Option<f64>,
) -> ScaleModel {
    match mutter.filter(|m| !m.monitors.is_empty()) {
        Some(m) if m.logical_layout => apply_logical(monitors, m),
        Some(m) => {
            for mon in monitors.iter_mut() {
                mon.scale = best_overlap(&mon.geometry, &m.monitors)
                    .map_or(1.0, |mm| mm.scale)
                    .clamp(MIN_SCALE, MAX_SCALE);
            }
            ScaleModel::default()
        }
        None => {
            let s = xft_dpi.map_or(1.0, |d| (d / BASE_DPI).clamp(1.0, MAX_SCALE));
            for mon in monitors.iter_mut() {
                mon.scale = s;
            }
            ScaleModel::default()
        }
    }
}

fn apply_logical(monitors: &mut [Monitor], m: &MutterState) -> ScaleModel {
    let lw = bounds(m.monitors.iter().map(|x| x.layout)).w;
    let xw = bounds(monitors.iter().map(|x| x.geometry)).w;
    let ratio = if lw > 0 { xw as f64 / lw as f64 } else { 1.0 };
    let k = ratio.round();
    // 热插拔途中两边显示器集合可能暂时不一致，此时比值不是整数，按未缩放处理。
    let k = if k >= 2.0 && (ratio - k).abs() < 0.02 {
        k.min(MAX_SCALE)
    } else {
        1.0
    };
    for mon in monitors.iter_mut() {
        mon.scale = k;
    }
    let limitation = if k > 1.0 {
        None
    } else {
        let scaled: Vec<String> = m
            .monitors
            .iter()
            .filter(|x| x.scale > 1.0 + 1e-3)
            .map(|x| {
                format!(
                    "{}x{}+{}+{} at {}",
                    x.layout.w, x.layout.h, x.layout.x, x.layout.y, x.scale
                )
            })
            .collect();
        (!scaled.is_empty()).then(|| {
            format!(
                "compositor upscales the X11 panel on scaled monitors ({}); xwayland-native-scaling (GNOME >= 47) renders it crisply",
                scaled.join(", ")
            )
        })
    };
    ScaleModel {
        logical_to_x: k,
        limitation,
    }
}

fn best_overlap<'a>(r: &Rect, list: &'a [MutterMonitor]) -> Option<&'a MutterMonitor> {
    let area = |m: &MutterMonitor| {
        let i = r.intersect(&m.layout);
        i.w as i64 * i.h as i64
    };
    list.iter().filter(|m| area(m) > 0).max_by_key(|m| area(m))
}

fn bounds(rects: impl Iterator<Item = Rect>) -> Rect {
    let mut it = rects.filter(|r| !r.is_empty());
    let Some(first) = it.next() else {
        return Rect::default();
    };
    let (mut l, mut t, mut r, mut b) = (first.x, first.y, first.right(), first.bottom());
    for x in it {
        l = l.min(x.x);
        t = t.min(x.y);
        r = r.max(x.right());
        b = b.max(x.bottom());
    }
    Rect::new(l, t, r - l, b - t)
}

/// 逻辑坐标矩形换算为 X11 根坐标。
pub fn logical_to_x(r: Rect, k: f64) -> Rect {
    if (k - 1.0).abs() < 1e-6 {
        return r;
    }
    let s = |v: i32| (v as f64 * k).round() as i32;
    Rect::new(s(r.x), s(r.y), s(r.w), s(r.h))
}

/// 从 X 资源数据库（根窗口 `RESOURCE_MANAGER`）取 `Xft.dpi`。
pub fn parse_xft_dpi(db: &str) -> Option<f64> {
    db.lines()
        .find_map(|l| l.strip_prefix("Xft.dpi:"))
        .and_then(|v| v.trim().parse::<f64>().ok())
        .filter(|d| d.is_finite() && *d > 0.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mon(x: i32, y: i32, w: i32, h: i32) -> Monitor {
        Monitor {
            geometry: Rect::new(x, y, w, h),
            workarea: Rect::default(),
            scale: 1.0,
            primary: false,
        }
    }

    fn mm(x: i32, y: i32, w: i32, h: i32, scale: f64) -> MutterMonitor {
        MutterMonitor {
            layout: Rect::new(x, y, w, h),
            scale,
        }
    }

    #[test]
    fn physical_layout_uses_per_monitor_scale() {
        let mut ms = [mon(0, 0, 3840, 2160), mon(3840, 0, 1920, 1080)];
        let state = MutterState {
            logical_layout: false,
            monitors: vec![mm(0, 0, 3840, 2160, 2.0), mm(3840, 0, 1920, 1080, 1.0)],
        };
        let model = apply(&mut ms, Some(&state), Some(192.0));
        assert_eq!(model, ScaleModel::default());
        assert_eq!((ms[0].scale, ms[1].scale), (2.0, 1.0));
    }

    #[test]
    fn logical_layout_without_native_scaling_reports_limitation() {
        // GNOME 46：Xwayland 根坐标即逻辑坐标，2× 屏上 X11 窗口被合成器放大。
        let mut ms = [mon(0, 0, 1920, 1080), mon(1920, 0, 1920, 1080)];
        let state = MutterState {
            logical_layout: true,
            monitors: vec![mm(0, 0, 1920, 1080, 2.0), mm(1920, 0, 1920, 1080, 1.0)],
        };
        let model = apply(&mut ms, Some(&state), None);
        assert_eq!(model.logical_to_x, 1.0);
        assert!(model
            .limitation
            .as_deref()
            .is_some_and(|l| l.contains("1920x1080+0+0 at 2")));
        assert_eq!((ms[0].scale, ms[1].scale), (1.0, 1.0));
    }

    #[test]
    fn logical_layout_at_100_percent_has_no_limitation() {
        let mut ms = [mon(0, 0, 1920, 1080)];
        let state = MutterState {
            logical_layout: true,
            monitors: vec![mm(0, 0, 1920, 1080, 1.0)],
        };
        assert_eq!(apply(&mut ms, Some(&state), None), ScaleModel::default());
    }

    #[test]
    fn native_xwayland_scaling_maps_logical_to_x() {
        // Xwayland 以 k = ceil(max scale) = 2 暴露 RandR：X = L × 2。
        let mut ms = [mon(0, 0, 3840, 2160), mon(3840, 0, 3840, 2160)];
        let state = MutterState {
            logical_layout: true,
            monitors: vec![mm(0, 0, 1920, 1080, 2.0), mm(1920, 0, 1920, 1080, 1.0)],
        };
        let model = apply(&mut ms, Some(&state), None);
        assert_eq!(
            model,
            ScaleModel {
                logical_to_x: 2.0,
                limitation: None
            }
        );
        assert_eq!((ms[0].scale, ms[1].scale), (2.0, 2.0));
        assert_eq!(
            logical_to_x(Rect::new(1950, 100, 2, 20), 2.0),
            Rect::new(3900, 200, 4, 40)
        );
    }

    #[test]
    fn logical_to_x_scales_negative_origins_with_global_k() {
        // 全局比例模型：负向屏原点的 L 坐标同样乘 k（非逐屏仿射）。
        assert_eq!(
            logical_to_x(Rect::new(-100, 50, 2, 18), 2.0),
            Rect::new(-200, 100, 4, 36)
        );
        assert_eq!(
            logical_to_x(Rect::new(100, -80, 8, 20), 2.0),
            Rect::new(200, -160, 16, 40)
        );
    }

    #[test]
    fn logical_anchor_then_place_uses_x11_root_pipeline() {
        // 与 app::redraw 同序：L→X → select_monitor → place（全部 X11 根）。
        use auri_panel_geometry::{place, select_monitor, Spacing, Sticky};

        let mut ms = [mon(0, 0, 3840, 2160), mon(3840, 0, 3840, 2160)];
        let state = MutterState {
            logical_layout: true,
            monitors: vec![mm(0, 0, 1920, 1080, 2.0), mm(1920, 0, 1920, 1080, 1.0)],
        };
        let model = apply(&mut ms, Some(&state), None);
        assert_eq!(model.logical_to_x, 2.0);

        // 逻辑坐标落在第二屏（L: 1950）；换算后应在 X: 3900 的第二屏。
        let logical = Rect::new(1950, 100, 2, 20);
        let x_anchor = logical_to_x(logical, model.logical_to_x);
        assert_eq!(x_anchor, Rect::new(3900, 200, 4, 40));
        let mi = select_monitor(&x_anchor, &ms).expect("monitor");
        assert_eq!(mi, 1);

        let mut sticky = Sticky::default();
        let placement = place(
            &x_anchor,
            &ms,
            (200, 80),
            Spacing {
                gap: 8,
                ..Spacing::default()
            },
            &mut sticky,
        )
        .expect("place");
        assert!(
            ms[1].geometry.contains(placement.rect.x, placement.rect.y)
                || ms[1]
                    .geometry
                    .contains(placement.rect.x + 1, placement.rect.y + 1),
            "placed panel must sit on the X11-root monitor selected after L→X: {placement:?}"
        );
        // 不得误用未换算的逻辑锚点选到第一屏。
        let wrong_mi = select_monitor(&logical, &ms).expect("logical probe");
        assert_eq!(wrong_mi, 0, "raw L coords would pick the wrong X11 monitor");
    }

    #[test]
    fn inconsistent_monitor_sets_fall_back_to_unscaled() {
        let mut ms = [mon(0, 0, 1920, 1080), mon(1920, 0, 1366, 768)];
        let state = MutterState {
            logical_layout: true,
            monitors: vec![mm(0, 0, 1920, 1080, 1.0)],
        };
        assert_eq!(apply(&mut ms, Some(&state), None).logical_to_x, 1.0);
    }

    #[test]
    fn xft_dpi_drives_scale_without_mutter() {
        let mut ms = [mon(0, 0, 2560, 1440)];
        apply(&mut ms, None, Some(144.0));
        assert_eq!(ms[0].scale, 1.5);
        apply(&mut ms, None, Some(72.0));
        assert_eq!(ms[0].scale, 1.0);
        apply(&mut ms, None, None);
        assert_eq!(ms[0].scale, 1.0);
    }

    #[test]
    fn empty_mutter_state_falls_back_to_xft() {
        let mut ms = [mon(0, 0, 2560, 1440)];
        apply(&mut ms, Some(&MutterState::default()), Some(192.0));
        assert_eq!(ms[0].scale, 2.0);
    }

    #[test]
    fn xft_dpi_is_parsed_from_resource_database() {
        assert_eq!(
            parse_xft_dpi("Xcursor.size:\t24\nXft.dpi:\t192\n"),
            Some(192.0)
        );
        assert_eq!(parse_xft_dpi("Xft.dpi: 120.5"), Some(120.5));
        assert_eq!(parse_xft_dpi("Xft.antialias:\t1\n"), None);
        assert_eq!(parse_xft_dpi("Xft.dpi:\tabc"), None);
        assert_eq!(parse_xft_dpi("Xft.dpi:\t0"), None);
    }
}
