use super::*;

fn mon(geometry: Rect, workarea: Rect, scale: f64, primary: bool) -> Monitor {
    Monitor {
        geometry,
        workarea,
        scale,
        primary,
    }
}

/// 开发机实测布局：HDMI-1 主屏 + DP-1 右侧下移 232（`_GTK_WORKAREAS_D0`）。
fn dev_layout() -> Vec<Monitor> {
    vec![
        mon(
            Rect::new(0, 0, 1920, 1080),
            Rect::new(0, 0, 1920, 1048),
            1.0,
            true,
        ),
        mon(
            Rect::new(1920, 232, 1366, 768),
            Rect::new(1920, 232, 1366, 768),
            1.0,
            false,
        ),
    ]
}

fn left_of_primary() -> Vec<Monitor> {
    vec![
        mon(
            Rect::new(-1920, 0, 1920, 1080),
            Rect::new(-1920, 0, 1920, 1080),
            1.0,
            false,
        ),
        mon(
            Rect::new(0, 0, 1920, 1080),
            Rect::new(0, 0, 1920, 1080),
            1.0,
            true,
        ),
    ]
}

fn stacked_above_primary() -> Vec<Monitor> {
    vec![
        mon(
            Rect::new(0, -1080, 1920, 1080),
            Rect::new(0, -1080, 1920, 1080),
            1.0,
            false,
        ),
        mon(
            Rect::new(0, 0, 1920, 1080),
            Rect::new(0, 0, 1920, 1080),
            2.0,
            true,
        ),
    ]
}

struct Case {
    name: &'static str,
    monitors: Vec<Monitor>,
    anchor: Rect,
    size: (i32, i32),
    spacing: Spacing,
    sticky: Sticky,
    rect: Rect,
    monitor: usize,
    vertical: Vertical,
    clamped: bool,
}

fn case(name: &'static str, monitors: Vec<Monitor>, anchor: Rect) -> Case {
    Case {
        name,
        monitors,
        anchor,
        size: (400, 40),
        spacing: Spacing {
            gap: 4,
            ..Spacing::default()
        },
        sticky: Sticky::default(),
        rect: Rect::default(),
        monitor: 0,
        vertical: Vertical::Below,
        clamped: false,
    }
}

impl Case {
    fn expect(mut self, rect: Rect, monitor: usize, vertical: Vertical) -> Self {
        self.rect = rect;
        self.monitor = monitor;
        self.vertical = vertical;
        self
    }
    fn size(mut self, w: i32, h: i32) -> Self {
        self.size = (w, h);
        self
    }
    fn sticky(mut self, vertical: Option<Vertical>, max_w: i32) -> Self {
        self.sticky = Sticky { vertical, max_w };
        self
    }
    fn inset(mut self, inset_x: i32) -> Self {
        self.spacing.inset_x = inset_x;
        self
    }
    fn clamped(mut self) -> Self {
        self.clamped = true;
        self
    }
}

fn cases() -> Vec<Case> {
    use Vertical::*;
    vec![
        case(
            "primary middle goes below",
            dev_layout(),
            Rect::new(500, 500, 2, 20),
        )
        .expect(Rect::new(500, 524, 400, 40), 0, Below),
        case(
            "near workarea bottom goes above",
            dev_layout(),
            Rect::new(500, 1020, 2, 20),
        )
        .expect(Rect::new(500, 976, 400, 40), 0, Above),
        case(
            "right edge shifts left",
            dev_layout(),
            Rect::new(1800, 500, 2, 20),
        )
        .expect(Rect::new(1520, 524, 400, 40), 0, Below),
        case(
            "bottom-right corner (REQ-1 AC-7)",
            dev_layout(),
            Rect::new(1900, 1030, 2, 18),
        )
        .expect(Rect::new(1520, 986, 400, 40), 0, Above),
        case(
            "secondary monitor (REQ-1 AC-8)",
            dev_layout(),
            Rect::new(2000, 600, 2, 20),
        )
        .expect(Rect::new(2000, 624, 400, 40), 1, Below),
        case(
            "primary right edge never spills onto secondary",
            dev_layout(),
            Rect::new(1910, 100, 2, 20),
        )
        .expect(Rect::new(1520, 124, 400, 40), 0, Below),
        case(
            "gap left of secondary picks nearest (primary)",
            dev_layout(),
            Rect::new(2000, 100, 2, 20),
        )
        .expect(Rect::new(1520, 124, 400, 40), 0, Below),
        case(
            "gap above secondary picks nearest (secondary)",
            dev_layout(),
            Rect::new(2500, 150, 2, 20),
        )
        .expect(Rect::new(2500, 256, 400, 40), 1, Below),
        case(
            "far offscreen clamps to nearest monitor edge",
            dev_layout(),
            Rect::new(5000, 5000, 2, 20),
        )
        .expect(Rect::new(2886, 936, 400, 40), 1, Above),
        case(
            "negative-coordinate monitor left of primary",
            left_of_primary(),
            Rect::new(-300, 500, 2, 20),
        )
        .expect(Rect::new(-400, 524, 400, 40), 0, Below),
        case(
            "stacked monitor above: stays on upper monitor",
            stacked_above_primary(),
            Rect::new(100, -30, 2, 20),
        )
        .expect(Rect::new(100, -74, 400, 40), 0, Above),
        case(
            "anchor straddling stacked monitors uses bottom-left",
            stacked_above_primary(),
            Rect::new(100, -10, 2, 20),
        )
        .expect(Rect::new(100, 24, 400, 40), 1, Below),
        case(
            "sticky above is kept while below would fit",
            dev_layout(),
            Rect::new(500, 500, 2, 20),
        )
        .sticky(Some(Above), 0)
        .expect(Rect::new(500, 456, 400, 40), 0, Above),
        case(
            "sticky below flips once it no longer fits",
            dev_layout(),
            Rect::new(500, 1020, 2, 20),
        )
        .sticky(Some(Below), 0)
        .expect(Rect::new(500, 976, 400, 40), 0, Above),
        case(
            "sticky max width keeps x stable across narrower pages",
            dev_layout(),
            Rect::new(1800, 500, 2, 20),
        )
        .sticky(Some(Below), 600)
        .expect(Rect::new(1320, 524, 400, 40), 0, Below),
        case(
            "wider than workarea pins to left edge",
            dev_layout(),
            Rect::new(500, 500, 2, 20),
        )
        .size(2500, 40)
        .expect(Rect::new(0, 524, 2500, 40), 0, Below)
        .clamped(),
        case(
            "taller than both sides takes larger side and clamps",
            vec![mon(
                Rect::new(0, 0, 800, 600),
                Rect::new(0, 0, 800, 600),
                1.0,
                true,
            )],
            Rect::new(100, 280, 2, 20),
        )
        .size(400, 500)
        .expect(Rect::new(100, 100, 400, 500), 0, Below)
        .clamped(),
        case(
            "anchor under top bar is clamped into workarea",
            vec![mon(
                Rect::new(0, 0, 1920, 1080),
                Rect::new(0, 32, 1920, 1048),
                1.0,
                true,
            )],
            Rect::new(500, 10, 2, 20),
        )
        .expect(Rect::new(500, 56, 400, 40), 0, Below),
        case(
            "unknown workarea falls back to geometry",
            vec![mon(Rect::new(0, 0, 1920, 1080), Rect::default(), 1.0, true)],
            Rect::new(500, 1050, 2, 20),
        )
        .expect(Rect::new(500, 1006, 400, 40), 0, Above),
        case("zero-size anchor", dev_layout(), Rect::new(500, 500, 0, 0)).expect(
            Rect::new(500, 504, 400, 40),
            0,
            Below,
        ),
        case(
            "portrait monitor",
            vec![mon(
                Rect::new(0, 0, 1080, 1920),
                Rect::new(0, 0, 1080, 1920),
                1.0,
                true,
            )],
            Rect::new(900, 1000, 2, 20),
        )
        .expect(Rect::new(680, 1024, 400, 40), 0, Below),
        case(
            "inset aligns first candidate with preedit",
            dev_layout(),
            Rect::new(500, 500, 2, 20),
        )
        .inset(12)
        .expect(Rect::new(488, 524, 400, 40), 0, Below),
        case(
            "inset never pushes past left edge",
            dev_layout(),
            Rect::new(5, 500, 2, 20),
        )
        .inset(12)
        .expect(Rect::new(0, 524, 400, 40), 0, Below),
        case(
            "mixed scale: placement stays on scale-2 monitor",
            stacked_above_primary(),
            Rect::new(900, 900, 2, 20),
        )
        .expect(Rect::new(900, 924, 400, 40), 1, Below),
    ]
}

#[test]
fn placement_table() {
    let all = cases();
    assert!(all.len() >= 20);
    for c in all {
        let mut sticky = c.sticky;
        let got = place(&c.anchor, &c.monitors, c.size, c.spacing, &mut sticky)
            .unwrap_or_else(|| panic!("{}: no placement", c.name));
        assert_eq!(got.rect, c.rect, "{}: rect", c.name);
        assert_eq!(got.monitor, c.monitor, "{}: monitor", c.name);
        assert_eq!(got.vertical, c.vertical, "{}: vertical", c.name);
        assert_eq!(got.clamped, c.clamped, "{}: clamped", c.name);
        let area = c.monitors[got.monitor].usable();
        if got.rect.w <= area.w && got.rect.h <= area.h {
            assert_eq!(
                area.intersect(&got.rect),
                got.rect,
                "{}: must not cross monitor",
                c.name
            );
        }
        assert_eq!(
            sticky.vertical,
            Some(got.vertical),
            "{}: sticky vertical",
            c.name
        );
        assert!(sticky.max_w >= c.size.0, "{}: sticky width", c.name);
    }
}

#[test]
fn composition_cycle_is_stable_across_pages() {
    let monitors = dev_layout();
    let anchor = Rect::new(1700, 500, 2, 20);
    let mut sticky = Sticky::default();
    let wide = place(
        &anchor,
        &monitors,
        (500, 40),
        Spacing::default(),
        &mut sticky,
    )
    .unwrap();
    let narrow = place(
        &anchor,
        &monitors,
        (300, 40),
        Spacing::default(),
        &mut sticky,
    )
    .unwrap();
    let taller = place(
        &anchor,
        &monitors,
        (300, 80),
        Spacing::default(),
        &mut sticky,
    )
    .unwrap();
    assert_eq!(
        wide.rect.x, narrow.rect.x,
        "narrower page must not jump right"
    );
    assert_eq!(narrow.rect.x, taller.rect.x);
    assert_eq!(wide.vertical, taller.vertical);
}

#[test]
fn shadow_below_content_does_not_cover_the_caret_line() {
    // 终端贴工作区底：锚点 (978, h=18)，面板 74px，只能翻到上方。
    // 下沿阴影 20px 必须算进间距，否则会压住预编辑和光标。
    let monitors = dev_layout();
    let anchor = Rect::new(453, 978, 0, 18);
    let mut sticky = Sticky::default();
    let spacing = Spacing {
        gap: 4,
        occlude_up: 12,
        occlude_down: 20,
        ..Spacing::default()
    };
    let p = place(&anchor, &monitors, (384, 74), spacing, &mut sticky).unwrap();
    assert_eq!(p.vertical, Vertical::Above);
    assert_eq!(
        p.rect.bottom(),
        anchor.y - spacing.gap - spacing.occlude_down
    );
    assert!(p.rect.bottom() + spacing.occlude_down <= anchor.y - spacing.gap);
}

#[test]
fn new_cycle_resets_sticky() {
    let monitors = dev_layout();
    let mut sticky = Sticky::default();
    place(
        &Rect::new(500, 1020, 2, 20),
        &monitors,
        (400, 40),
        Spacing::default(),
        &mut sticky,
    )
    .unwrap();
    assert_eq!(sticky.vertical, Some(Vertical::Above));
    let mut fresh = Sticky::default();
    let p = place(
        &Rect::new(500, 500, 2, 20),
        &monitors,
        (400, 40),
        Spacing::default(),
        &mut fresh,
    )
    .unwrap();
    assert_eq!(p.vertical, Vertical::Below);
}

#[test]
fn no_monitors_yields_none() {
    let mut sticky = Sticky::default();
    assert!(place(
        &Rect::new(0, 0, 1, 1),
        &[],
        (10, 10),
        Spacing::default(),
        &mut sticky
    )
    .is_none());
    assert!(select_monitor(&Rect::new(0, 0, 1, 1), &[]).is_none());
    assert!(fallback_anchor(&[], None).is_none());
}

#[test]
fn fallback_anchor_is_stable_hud_on_pointer_monitor() {
    let mut monitors = dev_layout();
    // 主屏工作区 1920×1048：水平居中，自上而下 2/3。指针只用来选屏。
    assert_eq!(
        fallback_anchor(&monitors, Some((500, 400))),
        Some(Rect::new(960, 698, 0, 18))
    );
    assert_eq!(
        fallback_anchor(&monitors, None),
        Some(Rect::new(960, 698, 0, 18))
    );
    // 指针在副屏：托盘留在副屏，不飞回主屏。
    assert_eq!(
        fallback_anchor(&monitors, Some((2000, 400))),
        Some(Rect::new(1920 + 683, 232 + 512, 0, 18))
    );
    monitors[0].primary = false;
    monitors[1].primary = true;
    assert_eq!(
        fallback_anchor(&monitors, None),
        Some(Rect::new(1920 + 683, 232 + 512, 0, 18))
    );
}

#[test]
fn available_size_uses_larger_side() {
    let monitors = dev_layout();
    let s = Spacing::default();
    assert_eq!(
        available_size(&Rect::new(500, 100, 2, 20), &monitors[0], s),
        (1920, 924)
    );
    assert_eq!(
        available_size(&Rect::new(500, 900, 2, 20), &monitors[0], s),
        (1920, 896)
    );
}

#[test]
fn rect_intersection() {
    let a = Rect::new(0, 0, 10, 10);
    assert_eq!(a.intersect(&Rect::new(5, 5, 10, 10)), Rect::new(5, 5, 5, 5));
    assert!(a.intersect(&Rect::new(10, 0, 5, 5)).is_empty());
    assert!(a.contains(9, 9));
    assert!(!a.contains(10, 9));
}
