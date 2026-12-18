//! 面板状态机：协议 §6/§7 的帧顺序、锚点周期、活性与点选回传。

use std::time::{Duration, Instant};

use auri_panel_geometry::{
    available_size, fallback_anchor, place, select_monitor, Monitor, Rect, Spacing, Sticky,
    Vertical,
};
use auri_panel_proto::{
    Anchor, AnchorQuality, CoordSpace, LogCode, LogLevel, Msg, PanelAction, Show, Style,
    SymbolNavAction, SymbolPadShow, SymbolSection, VERSION,
};

use crate::desktop::DesktopAppearance;
use crate::display::{self, MutterState, ScaleModel};
use crate::edge::EdgeDamping;
use crate::ipc::{Incoming, Ipc};
use crate::layout::{Box2, Fonts, Hit, LayoutEngine, Motion, PanelLayout};
use crate::render::{draw_symbol_pad, Renderer};
use crate::surface::{Surface, SurfaceEvent};
use crate::symbol_pad::{build_symbol_pad, SymbolHit, SymbolPadLayout};
use crate::theme::{Rgba, Scheme, Theme};

/// 可见时超过该时长未收到任何帧即隐藏（协议 §7）。
pub const LIVENESS_TIMEOUT: Duration = Duration::from_millis(2000);
pub const WATCHDOG_INTERVAL: Duration = Duration::from_millis(500);
/// 动效帧间隔（≈ 60 fps）。
pub const FRAME_INTERVAL: Duration = Duration::from_millis(16);
/// 选中块滑到新候选的时长。
const SLIDE: Duration = Duration::from_millis(110);
/// 翻页过渡时长与起始位移（逻辑像素）。
const PAGE: Duration = Duration::from_millis(150);
const PAGE_SHIFT: f64 = 12.0;
/// 翻页过渡起始不透明度：新页从不低于此值淡入，首帧也看得清。
const PAGE_ALPHA0: f64 = 0.35;
/// 停止输入这么久之后，保持出来的空白收回到内容宽度。连续打字（约 5 键/秒）不会触发。
const SETTLE_AFTER: Duration = Duration::from_millis(400);
/// SymbolPad 按下态停留时间：看得见，又不拖住连点。
const SYMBOL_PRESS_FLASH: Duration = Duration::from_millis(140);
/// 允许动效时，点选的强调块弹回并淡出的时长。连点时下一次按下会直接重启脉冲。
const SYMBOL_PRESS_PULSE: Duration = Duration::from_millis(220);
/// 翻页 / 换分类后网格内容滑入的时长。
const SYMBOL_ENTER: Duration = Duration::from_millis(160);
/// 等待收窄时的轮询间隔。
pub const SETTLE_POLL: Duration = Duration::from_millis(100);
/// 收窄弹簧的固有频率，和候选行边界阻尼同一条时间尺度。
/// 临界阻尼从静止出发，右缘不会在第一帧跳起。
const SHRINK_OMEGA: f64 = 62.0;
/// 剩余宽度进入这个带就吸附到终点。
const SHRINK_SNAP: f64 = 0.5;
/// 组合光标一次呼吸的时长。节奏故意慢于普通闪烁，避免持续抢注意力。
const BREATH: Duration = Duration::from_millis(1800);
/// 呼吸只需要约 30 fps；候选滑动仍走 60 fps。
pub const BREATH_FRAME_INTERVAL: Duration = Duration::from_millis(33);
/// 空白超过这么多字宽时不等停顿、立刻收窄，给最坏留白封顶。
const SLACK_CAP_EM: f64 = 6.0;

/// 本帧排版用的宽度下限：平时保持已有宽度；空白超过 `cap` 时收回到内容宽度。
/// 指针在面板上时一律保持，翻页按钮不从指针下滑走。
fn width_floor(held: f64, natural: f64, cap: f64, pointer_inside: bool) -> f64 {
    if !pointer_inside && held - natural > cap {
        natural
    } else {
        held
    }
}

#[derive(Debug, Clone, Copy)]
struct Shrink {
    /// 比排版宽度多出的部分，收向 0。
    x: f64,
    v: f64,
    /// 窗口内容区要保持的宽度。右缘在这块里面滑，不逐帧改窗口。
    span: f64,
    last: Instant,
}

impl Shrink {
    fn begin(extra: f64, span: f64, now: Instant) -> Self {
        Self {
            x: extra.max(0.0),
            v: 0.0,
            span,
            last: now,
        }
    }

    /// 积分到 `now`。越过终点时停住，避免右缘缩过内容。
    fn advance(&mut self, now: Instant) {
        let dt = now.saturating_duration_since(self.last).as_secs_f64();
        self.last = now;
        if dt <= 0.0 {
            return;
        }
        let (x, v) = shrink_flow(self.x, self.v, dt);
        if x <= 0.0 {
            self.x = 0.0;
            self.v = 0.0;
            return;
        }
        self.x = x;
        self.v = v;
        if self.x <= SHRINK_SNAP && self.v.abs() <= SHRINK_OMEGA * SHRINK_SNAP {
            self.x = 0.0;
            self.v = 0.0;
        }
    }

    fn resting(&self) -> bool {
        self.x == 0.0 && self.v == 0.0
    }

    fn reserve(&self, layout_w: f64) -> f64 {
        (self.span - layout_w - self.x).max(0.0)
    }
}

/// `x'' + 2 ω x' + ω² x = 0`，ζ = 1，平衡点在 0。
fn shrink_flow(x0: f64, v0: f64, dt: f64) -> (f64, f64) {
    let b = v0 + SHRINK_OMEGA * x0;
    let decay = (-SHRINK_OMEGA * dt).exp();
    let x = (x0 + b * dt) * decay;
    let v = (b - SHRINK_OMEGA * (x0 + b * dt)) * decay;
    (x, v)
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum AnimKind {
    /// 选中块从 `from` 滑到排版终点。
    Slide { from: Box2 },
    /// 翻页：`dir` 为 `+1` 下一页（新内容从右侧进入），`-1` 上一页。
    Page { dir: f64 },
}

#[derive(Debug, Clone, Copy)]
struct Anim {
    start: Instant,
    dur: Duration,
    kind: AnimKind,
}

fn ease_out_cubic(t: f64) -> f64 {
    1.0 - (1.0 - t.clamp(0.0, 1.0)).powi(3)
}

/// 组合光标的呼吸强度。最低仍保留约六成亮度，避免被误认成光标消失。
fn caret_breath(elapsed_secs: f64) -> f64 {
    let phase = elapsed_secs / BREATH.as_secs_f64() * std::f64::consts::TAU;
    let wave = 0.5 + 0.5 * phase.cos();
    0.62 + 0.38 * wave
}

/// 候选、页码、高亮都没变时，这一帧只携带边界阻尼。
#[derive(Debug, Clone, Copy, PartialEq)]
enum Class {
    Instant,
    Slide(Box2),
    Page(f64),
    Still,
}

/// 只有「同一组候选内移动选中」和「翻页」才有内容动效；输入导致的候选变化一律瞬时，
/// 首帧不做淡入，不给击键增加任何可感知的延迟。
fn classify(prev: &Show, next: &Show, drawn_highlight: Option<Box2>) -> Class {
    if prev.epoch != next.epoch
        || prev.candidates != next.candidates
        || prev.aux != next.aux
        || prev.preedit != next.preedit
        || prev.aux_badge != next.aux_badge
        || prev.suggestions != next.suggestions
    {
        return Class::Instant;
    }
    match plan_anim(prev, next, drawn_highlight) {
        Some(AnimKind::Slide { from }) => Class::Slide(from),
        Some(AnimKind::Page { dir }) => Class::Page(dir),
        None if prev.page == next.page && prev.highlight == next.highlight => Class::Still,
        None => Class::Instant,
    }
}

fn plan_anim(prev: &Show, next: &Show, drawn_highlight: Option<Box2>) -> Option<AnimKind> {
    if prev.epoch != next.epoch {
        return None;
    }
    if prev.page == next.page {
        let moved = prev.candidates == next.candidates
            && prev.highlight != next.highlight
            && next.highlight >= 0;
        return moved
            .then_some(drawn_highlight)
            .flatten()
            .map(|from| AnimKind::Slide { from });
    }
    let dir = if next.page > prev.page { 1.0 } else { -1.0 };
    Some(AnimKind::Page { dir })
}

fn motion_at(kind: AnimKind, t: f64, end: Option<Box2>) -> Motion {
    let e = ease_out_cubic(t);
    match kind {
        AnimKind::Slide { from } => Motion {
            highlight: end.map(|to| from.lerp(to, e)),
            ..Motion::default()
        },
        AnimKind::Page { dir } => Motion {
            items_dx: dir * PAGE_SHIFT * (1.0 - e),
            items_alpha: PAGE_ALPHA0 + (1.0 - PAGE_ALPHA0) * e,
            ..Motion::default()
        },
    }
}

pub struct App {
    ipc: Option<Ipc>,
    surface: Box<dyn Surface>,
    renderer: Box<dyn Renderer>,
    engine: LayoutEngine,
    style: Style,
    fonts: Fonts,
    scheme: Scheme,
    accent: Option<Rgba>,
    theme: Theme,
    text_scale: f64,
    anchor: Option<Anchor>,
    /// 本 epoch 第一次无根锚点时选定的托盘位置，后续重绘不再跟指针。
    hud_latch: Option<(u64, Rect)>,
    epoch: u64,
    hidden_epoch: u64,
    last_frame_id: u64,
    last_symbol_frame_id: u64,
    sticky: Sticky,
    /// 本次输入（epoch）出现过的最大面板宽度（逻辑像素）：面板只变宽、不变窄。
    floor_w: f64,
    /// 正在进行的收窄过渡。
    shrink: Option<Shrink>,
    /// 最近一次收到 `Show` 的时刻：停顿够久才收窄。
    last_show_at: Instant,
    current: Option<Show>,
    /// SymbolPad 当前帧（与候选 Show 互斥）。
    symbol_current: Option<SymbolPadShow>,
    symbol_layout: Option<(SymbolPadLayout, f64)>,
    /// 按下闪烁的起点。选中后 Bridge 不发新帧，到时由面板自己收回按下态。
    symbol_pressed_at: Option<Instant>,
    /// 网格入场过渡：起点与方向（-1 上一页、0 换分类、1 下一页）。
    symbol_enter: Option<(Instant, f64)>,
    /// 已经写到窗口名上的组合串。空表示面板自己的名字。
    composition_name: String,
    layout: Option<(PanelLayout, f64)>,
    /// 内容盒相对窗口的设备像素原点（气场阴影外边距）。
    content_origin: (i32, i32),
    /// 内容盒的放置位置（`place` 的结果），动效逐帧重绘时复用。
    placement: Option<Rect>,
    /// 指针在窗口内的设备像素位置；只由真实的指针移动设置，窗口挪走即作废。
    pointer: Option<(i32, i32)>,
    anim: Option<Anim>,
    /// 边界阻尼。和选中滑动、翻页过渡分开，避免松手回弹被下一帧清掉。
    edge: EdgeDamping,
    /// 桌面允许动效（`enable-animations` / `reduced-motion`）。
    animations: bool,
    /// 光标呼吸的相位起点。不随按键重置，避免打字时光标一亮一灭地跳。
    breath_origin: Instant,
    visible: bool,
    last_rx: Instant,
    quit: Option<i32>,
    mutter: Option<MutterState>,
    mutter_watch: MutterWatch,
    scale_model: ScaleModel,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum MutterWatch {
    Off,
    Requested,
    Started,
}

impl App {
    pub fn new(ipc: Option<Ipc>, surface: Box<dyn Surface>, renderer: Box<dyn Renderer>) -> Self {
        let style = Style::default();
        let fonts = Fonts::from_style(&style, 1.0);
        let engine = LayoutEngine::new();
        engine.warm_up(&fonts);
        let scheme = Scheme::default();
        let mut app = Self {
            ipc,
            surface,
            renderer,
            engine,
            theme: Theme::for_scheme(scheme, style.color, None),
            accent: None,
            style,
            fonts,
            scheme,
            text_scale: 1.0,
            anchor: None,
            hud_latch: None,
            epoch: 0,
            hidden_epoch: 0,
            last_frame_id: 0,
            last_symbol_frame_id: 0,
            sticky: Sticky::default(),
            floor_w: 0.0,
            shrink: None,
            last_show_at: Instant::now(),
            current: None,
            symbol_current: None,
            symbol_layout: None,
            symbol_pressed_at: None,
            symbol_enter: None,
            composition_name: String::new(),
            layout: None,
            content_origin: (0, 0),
            placement: None,
            pointer: None,
            anim: None,
            edge: EdgeDamping::new(),
            animations: true,
            breath_origin: Instant::now(),
            visible: false,
            last_rx: Instant::now(),
            quit: None,
            mutter: None,
            mutter_watch: MutterWatch::Off,
            scale_model: ScaleModel::default(),
        };
        app.check_display_source();
        app
    }

    fn check_display_source(&mut self) {
        if self.mutter_watch == MutterWatch::Off && self.surface.hints().mutter {
            self.mutter_watch = MutterWatch::Requested;
        }
    }

    /// 窗口管理器为 Mutter 且尚未订阅 `DisplayConfig` 时返回 `true`（只返回一次）。
    pub fn take_mutter_request(&mut self) -> bool {
        let requested = self.mutter_watch == MutterWatch::Requested;
        if requested {
            self.mutter_watch = MutterWatch::Started;
        }
        requested
    }

    pub fn set_mutter(&mut self, state: Option<MutterState>) {
        if self.mutter != state {
            self.mutter = state;
            if self.visible {
                self.redraw();
            }
        }
    }

    /// 系统字体缩放、深浅色、高对比度与主题色。
    pub fn set_desktop(&mut self, appearance: DesktopAppearance) {
        let scale = if appearance.text_scale.is_finite() && appearance.text_scale > 0.0 {
            appearance.text_scale
        } else {
            1.0
        };
        self.animations = appearance.animations;
        let allow = self.animations && appearance.scheme != Scheme::HighContrast;
        let now = Instant::now();
        let had_motion = self.anim.is_some() || self.edge.displaced(now);
        if !allow {
            self.anim = None;
            self.edge.cancel();
        }
        if (self.text_scale - scale).abs() < 1e-6
            && self.scheme == appearance.scheme
            && self.accent == appearance.accent
        {
            if had_motion && !allow && self.visible {
                self.paint();
            }
            return;
        }
        self.text_scale = scale;
        self.scheme = appearance.scheme;
        self.accent = appearance.accent;
        self.fonts = Fonts::from_style(&self.style, self.text_scale);
        self.floor_w = 0.0;
        self.theme = Theme::for_scheme(self.scheme, self.style.color, self.accent);
        if self.visible {
            self.redraw();
        }
    }

    /// 显示器模型（X11 根坐标）+ 逐屏 scale；缩放限制变化时回一条 `SCALE_LIMITATION`。
    fn display_monitors(&mut self) -> Vec<Monitor> {
        let mut monitors = self.surface.monitors();
        let hints = self.surface.hints();
        let mutter = if hints.mutter {
            self.mutter.as_ref()
        } else {
            None
        };
        let model = display::apply(&mut monitors, mutter, hints.xft_dpi);
        if model.limitation != self.scale_model.limitation {
            if let Some(detail) = model.limitation.clone() {
                self.report(LogLevel::Info, LogCode::ScaleLimitation, detail);
            }
        }
        self.scale_model = model;
        monitors
    }

    fn anchor_rect(&self, a: &Anchor) -> Rect {
        let r = Rect::new(a.rect.x, a.rect.y, a.rect.w.max(0), a.rect.h.max(0));
        match a.coord_space {
            CoordSpace::Logical => display::logical_to_x(r, self.scale_model.logical_to_x),
            CoordSpace::X11Root => r,
        }
    }

    pub fn ipc_fd(&self) -> Option<std::os::fd::RawFd> {
        self.ipc.as_ref().map(Ipc::fd)
    }

    pub fn surface_fd(&self) -> std::os::fd::RawFd {
        self.surface.fd()
    }

    pub fn quit_code(&self) -> Option<i32> {
        self.quit
    }

    pub fn visible(&self) -> bool {
        self.visible
    }

    fn send(&mut self, msg: Msg) {
        if let Some(ipc) = self.ipc.as_mut() {
            ipc.send(&msg);
        }
    }

    fn report(&mut self, level: LogLevel, code: LogCode, detail: String) {
        match level {
            LogLevel::Error => crate::error!("{code:?}: {detail}"),
            LogLevel::Warn => crate::warn!("{code:?}: {detail}"),
            LogLevel::Info => crate::info!("{code:?}: {detail}"),
            LogLevel::Debug => crate::debug!("{code:?}: {detail}"),
        }
        self.send(Msg::Log {
            level,
            code,
            detail,
        });
    }

    pub fn on_ipc_readable(&mut self) {
        let Some(ipc) = self.ipc.as_mut() else { return };
        let batch = ipc.recv_batch();
        if !batch.items.is_empty() {
            self.last_rx = Instant::now();
        }
        for item in batch.items {
            match item {
                Incoming::Msg(msg) => self.handle(msg),
                Incoming::Bad(auri_panel_proto::DecodeError::Version(v)) => {
                    self.report(
                        LogLevel::Error,
                        LogCode::Version,
                        format!("bridge protocol v{v}, panel v{VERSION}"),
                    );
                    self.quit = Some(3);
                }
                Incoming::Bad(e) => self.report(LogLevel::Warn, LogCode::BadFrame, e.to_string()),
            }
            if self.quit.is_some() {
                break;
            }
        }
        if batch.eof && self.quit.is_none() {
            crate::info!("bridge closed the connection");
            self.hide();
            self.quit = Some(0);
        }
    }

    pub fn handle(&mut self, msg: Msg) {
        match msg {
            Msg::Hello { proto_version, .. } => {
                if proto_version != VERSION {
                    self.report(
                        LogLevel::Error,
                        LogCode::Version,
                        format!("bridge protocol v{proto_version}, panel v{VERSION}"),
                    );
                    self.quit = Some(3);
                    return;
                }
                let (renderer, surface) = (self.renderer.kind(), self.surface.kind());
                self.send(Msg::HelloAck {
                    proto_version: VERSION,
                    renderer,
                    surface,
                });
            }
            Msg::SetStyle(style) => self.set_style(style),
            Msg::SetAnchor(a) => self.set_anchor(a),
            Msg::Show(s) => {
                self.clear_symbol_pad();
                self.show(s);
            }
            Msg::Hide { epoch } => {
                self.hidden_epoch = self.hidden_epoch.max(epoch);
                self.current = None;
                self.clear_symbol_pad();
                self.hide();
            }
            Msg::ShowSymbolPad(pad) => self.show_symbol_pad(pad),
            Msg::HideSymbolPad { session_id } => {
                if self
                    .symbol_current
                    .as_ref()
                    .is_some_and(|p| p.session_id == session_id)
                {
                    self.clear_symbol_pad();
                    self.hide();
                }
            }
            Msg::Heartbeat => self.send(Msg::Pong),
            Msg::Shutdown => {
                self.hide();
                self.quit = Some(0);
            }
            Msg::PayloadRef => self.report(
                LogLevel::Warn,
                LogCode::Unsupported,
                "PayloadRef is not supported in v1".into(),
            ),
            other => self.report(
                LogLevel::Warn,
                LogCode::BadFrame,
                format!("unexpected {:#06x}", other.type_code()),
            ),
        }
    }

    fn clear_symbol_pad(&mut self) {
        if self.symbol_current.is_some() {
            self.surface.set_outside_dismiss(false);
        }
        self.symbol_current = None;
        self.symbol_layout = None;
        self.symbol_pressed_at = None;
        self.symbol_enter = None;
    }

    fn show_symbol_pad(&mut self, pad: SymbolPadShow) {
        let current_session = self.symbol_current.as_ref().map(|p| p.session_id);
        if !accept_symbol_frame(
            current_session,
            self.last_symbol_frame_id,
            pad.session_id,
            pad.frame_id,
        ) {
            crate::debug!(
                "drop stale ShowSymbolPad session={} frame={} (last_frame={})",
                pad.session_id,
                pad.frame_id,
                self.last_symbol_frame_id
            );
            return;
        }
        let enter = match self.symbol_current.as_ref() {
            Some(old) if self.motion_allowed() && old.session_id == pad.session_id => {
                if old.active_category != pad.active_category {
                    Some(0.0)
                } else if old.page != pad.page {
                    Some(if pad.page > old.page { 1.0 } else { -1.0 })
                } else {
                    None
                }
            }
            _ => None,
        };
        self.symbol_enter = enter.map(|dir| (Instant::now(), dir));
        self.current = None;
        self.layout = None;
        self.last_symbol_frame_id = pad.frame_id;
        let frame_id = pad.frame_id;
        self.symbol_current = Some(pad);
        self.last_rx = Instant::now();
        // 与候选 Show 一样：接受后必须 Ack。绘制失败也回 0×0，避免桥端一直等 Ack
        // 把快捷键 Toggle 卡死。
        let (w, h) = self.redraw_symbol().unwrap_or_else(|| {
            crate::error!("symbol pad redraw failed frame={frame_id}; acking empty");
            self.surface.set_outside_dismiss(false);
            (0, 0)
        });
        if w > 0 && h > 0 {
            self.surface.set_outside_dismiss(true);
        }
        self.send(Msg::Ack { frame_id, w, h });
    }

    fn redraw_symbol(&mut self) -> Option<(u32, u32)> {
        let pad = self.symbol_current.clone()?;
        let monitors = self.display_monitors();
        if monitors.is_empty() {
            self.hide();
            return None;
        }
        let mut layout = build_symbol_pad(&pad, &self.fonts, self.engine.context());
        layout.enter = self.symbol_enter.map(|(_, dir)| (dir, 0.0));
        let scale = self
            .anchor
            .as_ref()
            .map(|a| {
                if a.scale.is_finite() && a.scale > 0.0 {
                    f64::from(a.scale)
                } else {
                    1.0
                }
            })
            .unwrap_or(1.0);
        let size = (
            (layout.w * scale).ceil() as i32,
            (layout.h * scale).ceil() as i32,
        );
        let base_spacing = Spacing {
            gap: (4.0 * scale).round() as i32,
            ..Spacing::default()
        };
        let anchored = self
            .anchor
            .as_ref()
            .filter(|a| a.quality != AnchorQuality::None)
            .cloned();
        let anchor = if let Some(rect) = latched_hud(self.epoch, self.hud_latch) {
            rect
        } else if let Some(a) = anchored {
            self.anchor_rect(&a)
        } else {
            let pointer = self.surface.pointer_root();
            fallback_anchor(&monitors, pointer)?
        };
        let placement = place(&anchor, &monitors, size, base_spacing, &mut self.sticky)?;
        self.symbol_layout = Some((layout, scale));
        self.symbol_pressed_at = None;
        self.placement = Some(placement.rect);
        self.paint_symbol()
    }

    fn paint_symbol(&mut self) -> Option<(u32, u32)> {
        let placement = self.placement?;
        let hover = self.pointer.and_then(|(x, y)| {
            let (layout, scale) = self.symbol_layout.as_ref()?;
            let (ox, oy) = self.content_origin;
            layout.hit((x - ox) as f64 / scale, (y - oy) as f64 / scale)
        });
        let (layout, scale) = self.symbol_layout.as_mut()?;
        layout.hover = hover;
        let theme = if self.surface.backdrop_blur() {
            self.theme.over_blur()
        } else {
            self.theme
        };
        let frame = match draw_symbol_pad(layout, &theme, *scale, self.surface.transparent()) {
            Ok(f) => f,
            Err(e) => {
                crate::error!("symbol render failed: {e}");
                return None;
            }
        };
        let (fw, fh) = (frame.width, frame.height);
        let win = Rect::new(
            placement.x - frame.content_x,
            placement.y - frame.content_y,
            fw as i32,
            fh as i32,
        );
        self.content_origin = (frame.content_x, frame.content_y);
        if let Err(e) = self.surface.present(win, frame) {
            crate::error!("symbol present failed: {e}");
            return None;
        }
        self.visible = true;
        Some((fw, fh))
    }

    fn symbol_hit_at(&self, x: i32, y: i32) -> Option<SymbolHit> {
        let (layout, scale) = self.symbol_layout.as_ref()?;
        let (ox, oy) = self.content_origin;
        layout.hit((x - ox) as f64 / scale, (y - oy) as f64 / scale)
    }

    pub fn set_style(&mut self, style: Style) {
        let style = style.clamped();
        let missing = self.engine.missing_families(&style);
        if !missing.is_empty() {
            self.report(
                LogLevel::Warn,
                LogCode::Font,
                format!("not installed, falling back: {}", missing.join(", ")),
            );
        }
        self.fonts = Fonts::from_style(&style, self.text_scale);
        self.floor_w = 0.0;
        self.theme = Theme::for_scheme(self.scheme, style.color, self.accent);
        self.style = style;
        if self.visible {
            self.redraw();
        }
    }

    fn enter_epoch(&mut self, epoch: u64) {
        if epoch > self.epoch {
            self.epoch = epoch;
            self.sticky = Sticky::default();
            self.floor_w = 0.0;
            self.hud_latch = None;
        }
    }

    fn set_anchor(&mut self, a: Anchor) {
        if a.epoch < self.epoch {
            return;
        }
        self.enter_epoch(a.epoch);
        // H0：本 epoch 已决策指针 HUD（quality=None）后，丢弃迟到的根锚点。
        // quality=Window 不是这道闩：它用自己的矩形放置，随后的 quality=Composition 替换它一次。
        let hud_decided = self
            .anchor
            .as_ref()
            .is_some_and(|prev| prev.epoch == a.epoch && prev.quality == AnchorQuality::None)
            || self.hud_latch.is_some_and(|(epoch, _)| epoch == a.epoch);
        if hud_decided && a.quality != AnchorQuality::None {
            crate::debug!(
                "H0: drop late SetAnchor quality={:?} epoch={}",
                a.quality,
                a.epoch
            );
            return;
        }
        self.anchor = Some(a);
        if self.visible {
            self.redraw();
        }
    }

    fn show(&mut self, s: Show) {
        if s.frame_id <= self.last_frame_id || s.epoch < self.hidden_epoch {
            crate::debug!("drop stale frame {} (epoch {})", s.frame_id, s.epoch);
            return;
        }
        self.last_frame_id = s.frame_id;
        self.last_show_at = Instant::now();
        self.enter_epoch(s.epoch);
        let frame_id = s.frame_id;
        let empty = s.candidates.is_empty() && s.aux.is_none() && s.preedit.is_none();
        let drawn = self.layout.as_ref().and_then(|(l, _)| l.highlight_box());
        let mut class = match &self.current {
            Some(prev) if self.visible => classify(prev, &s, drawn),
            _ => Class::Instant,
        };
        if !self.motion_allowed() && !matches!(class, Class::Still) {
            class = Class::Instant;
        }
        let now = Instant::now();
        match class {
            Class::Instant => {
                self.anim = None;
                self.edge.cancel();
            }
            Class::Slide(from) => {
                self.edge.cancel();
                self.anim = Some(Anim {
                    start: now,
                    dur: SLIDE,
                    kind: AnimKind::Slide { from },
                });
            }
            Class::Page(dir) => {
                self.edge.cancel();
                self.anim = Some(Anim {
                    start: now,
                    dur: PAGE,
                    kind: AnimKind::Page { dir },
                });
            }
            Class::Still => self.edge.signal(s.edge, now, self.motion_allowed()),
        }
        self.current = Some(s);
        let (w, h) = if empty {
            self.hide();
            (0, 0)
        } else {
            self.publish_composition_name();
            self.redraw().unwrap_or((0, 0))
        };
        self.send(Msg::Ack { frame_id, w, h });
    }

    fn hide(&mut self) {
        self.surface.set_outside_dismiss(false);
        self.surface.hide();
        self.visible = false;
        self.layout = None;
        self.placement = None;
        self.pointer = None;
        self.anim = None;
        self.edge.cancel();
        self.shrink = None;
        self.content_origin = (0, 0);
        if !self.composition_name.is_empty() {
            self.composition_name.clear();
            self.surface.set_composition_name("");
        }
    }

    /// 组合串给辅助技术看的是窗口名，不是宿主里的 preedit。
    fn publish_composition_name(&mut self) {
        let name = self
            .current
            .as_ref()
            .and_then(|s| s.preedit.as_ref())
            .filter(|p| !p.text.is_empty())
            .map(|p| p.text.as_str())
            .unwrap_or("");
        if name == self.composition_name {
            return;
        }
        self.composition_name = name.to_string();
        self.surface.set_composition_name(&self.composition_name);
    }

    pub fn animating(&self) -> bool {
        self.visible
            && (self.anim.is_some()
                || self.edge.in_flight()
                || self.shrink.is_some()
                || self.symbol_pressed_at.is_some()
                || self.symbol_enter.is_some())
    }

    /// SymbolPad 的一帧：推进点选脉冲与网格入场；静态按下只在到时那一帧重画。
    fn symbol_anim_tick(&mut self) {
        let now = Instant::now();
        let progress = |at: Instant, dur: Duration| {
            now.saturating_duration_since(at).as_secs_f64() / dur.as_secs_f64()
        };
        let Some((layout, _)) = self.symbol_layout.as_mut() else {
            self.symbol_pressed_at = None;
            self.symbol_enter = None;
            return;
        };
        let mut repaint = false;
        if let Some(at) = self.symbol_pressed_at {
            let dur = if layout.press_t.is_some() {
                SYMBOL_PRESS_PULSE
            } else {
                SYMBOL_PRESS_FLASH
            };
            let t = progress(at, dur);
            if t >= 1.0 {
                self.symbol_pressed_at = None;
                layout.pressed = None;
                layout.press_t = None;
                repaint = true;
            } else if layout.press_t.is_some() {
                layout.press_t = Some(t);
                repaint = true;
            }
        }
        if let Some((at, dir)) = self.symbol_enter {
            let t = progress(at, SYMBOL_ENTER);
            if t >= 1.0 {
                self.symbol_enter = None;
                layout.enter = None;
            } else {
                layout.enter = Some((dir, t));
            }
            repaint = true;
        }
        if repaint {
            self.paint_symbol();
        }
    }

    fn motion_allowed(&self) -> bool {
        self.animations && self.scheme != Scheme::HighContrast
    }

    /// 正在组合且桌面允许动效时，光标持续呼吸。
    pub fn breathing(&self) -> bool {
        self.animations
            && self.scheme != Scheme::HighContrast
            && self.visible
            && self
                .layout
                .as_ref()
                .is_some_and(|(l, _)| l.preedit_cursor.is_some())
    }

    /// 面板正保持着比内容更宽的宽度，等停顿后收窄。
    pub fn settle_pending(&self) -> bool {
        self.visible
            && self.shrink.is_none()
            && self
                .layout
                .as_ref()
                .is_some_and(|(l, _)| l.w > l.natural_w + 0.5)
    }

    /// 收窄的轮询：停顿够久、指针不在面板上、没有别的动效时，把宽度收回到内容宽度。
    /// 返回 `true` 表示还要继续等。
    pub fn settle_tick(&mut self) -> bool {
        if !self.settle_pending() {
            return false;
        }
        if self.pointer.is_some()
            || self.anim.is_some()
            || self.edge.busy()
            || self.last_show_at.elapsed() < SETTLE_AFTER
        {
            return true;
        }
        if let Some((l, _)) = &self.layout {
            self.floor_w = l.natural_w;
        }
        self.redraw();
        false
    }

    /// 动效的一帧：复用已排版的布局与位置，只重新栅格化。返回 `true` 表示还要继续。
    pub fn anim_tick(&mut self) -> bool {
        if !self.animating() {
            return false;
        }
        if self.symbol_current.is_some() {
            self.symbol_anim_tick();
            return self.animating();
        }
        self.paint();
        self.animating()
    }

    /// 光标呼吸的一帧。候选过渡正在重绘时不重复画；结束组合后停止计时器。
    pub fn breath_tick(&mut self) -> bool {
        if !self.breathing() {
            return false;
        }
        if !self.animating() {
            self.paint();
        }
        self.breathing()
    }

    fn sample_shrink(&mut self, layout_w: f64) -> (f64, f64) {
        let Some(mut shrink) = self.shrink else {
            return (0.0, 0.0);
        };
        shrink.advance(Instant::now());
        if shrink.resting() {
            self.shrink = None;
            return (0.0, 0.0);
        }
        let reserve = shrink.reserve(layout_w);
        let extra = shrink.x;
        self.shrink = Some(shrink);
        (extra, reserve)
    }

    /// 当前时刻的动效取值；到点即清掉动效、回到静止终态。
    fn motion_now(&mut self) -> Motion {
        let layout_w = self.layout.as_ref().map(|(l, _)| l.w).unwrap_or(0.0);
        let (extra_w, reserve_w) = self.sample_shrink(layout_w);
        Motion {
            extra_w,
            reserve_w,
            caret_alpha: self.caret_alpha_now(),
            ..self.items_motion()
        }
    }

    fn caret_alpha_now(&self) -> f64 {
        if self.breathing() {
            caret_breath(self.breath_origin.elapsed().as_secs_f64())
        } else {
            1.0
        }
    }

    fn items_motion(&mut self) -> Motion {
        let mut motion = self.content_motion();
        let dx = self.edge.sample(Instant::now());
        if dx.abs() >= 0.05 && motion.items_dx.abs() < 0.05 {
            motion.items_dx = dx;
            motion.items_alpha = 1.0;
        }
        motion
    }

    fn content_motion(&mut self) -> Motion {
        let Some(a) = self.anim else {
            return Motion::default();
        };
        let t = a.start.elapsed().as_secs_f64() / a.dur.as_secs_f64().max(1e-6);
        if t >= 1.0 {
            self.anim = None;
            return Motion::default();
        }
        let end = self.layout.as_ref().and_then(|(l, _)| l.highlight_bounds());
        motion_at(a.kind, t, end)
    }

    /// 栅格化已排版的布局并提交到窗口。返回帧的设备像素尺寸。
    fn paint(&mut self) -> Option<(u32, u32)> {
        if self.symbol_current.is_some() {
            return self.paint_symbol();
        }
        let motion = self.motion_now();
        let hover = self.pointer.and_then(|(x, y)| self.hit_at(x, y));
        let placement = self.placement?;
        let (layout, scale) = self.layout.as_mut()?;
        layout.motion = motion;
        layout.hover = hover;
        let theme = if self.surface.backdrop_blur() {
            self.theme.over_blur()
        } else {
            self.theme
        };
        let frame = match self
            .renderer
            .draw(layout, &theme, *scale, self.surface.transparent())
        {
            Ok(f) => f,
            Err(e) => {
                crate::error!("render failed: {e}");
                return None;
            }
        };
        let (fw, fh) = (frame.width, frame.height);
        // place() uses the content box; the frame may include aura shadow margins.
        let win = Rect::new(
            placement.x - frame.content_x,
            placement.y - frame.content_y,
            fw as i32,
            fh as i32,
        );
        self.content_origin = (frame.content_x, frame.content_y);
        if let Err(e) = self.surface.present(win, frame) {
            crate::error!("present failed: {e}");
            return None;
        }
        Some((fw, fh))
    }

    /// 排版 → 定位 → 栅格化 → 提交。返回设备像素尺寸。
    fn redraw(&mut self) -> Option<(u32, u32)> {
        if self.symbol_current.is_some() {
            return self.redraw_symbol();
        }
        let show = self.current.clone()?;
        let t0 = Instant::now();
        let monitors = self.display_monitors();
        if monitors.is_empty() {
            self.report(
                LogLevel::Warn,
                LogCode::Display,
                "no monitor available".into(),
            );
            self.hide();
            return None;
        }
        let anchored = self
            .anchor
            .as_ref()
            .filter(|a| a.quality != AnchorQuality::None)
            .cloned();
        // §5.3.2：本 epoch 已 PLACED_HUD 后，不再改用根锚点（即使 set_anchor 里还留着）。
        let (anchor, place_note) = if let Some(rect) = latched_hud(self.epoch, self.hud_latch) {
            if anchored.is_some() {
                crate::debug!(
                    "PLACED_HUD sticks epoch={}; ignore stored root anchor",
                    self.epoch
                );
            }
            (rect, "hud_latch".into())
        } else if let Some(a) = anchored {
            let x = self.anchor_rect(&a);
            let note = format!(
                "root space={:?} k={:.3} raw=({},{}) → x=({},{})",
                a.coord_space, self.scale_model.logical_to_x, a.rect.x, a.rect.y, x.x, x.y
            );
            (x, note)
        } else {
            let pointer = self.surface.pointer_root();
            let hud = fallback_anchor(&monitors, pointer)?;
            self.hud_latch = Some((self.epoch, hud));
            crate::debug!("session hud {hud:?} on pointer={pointer:?}");
            (hud, "hud_fallback".into())
        };
        let mi = select_monitor(&anchor, &monitors)?;
        let scale = monitors[mi].scale.max(0.5);
        // 无合成器的 X11 窗口没有 alpha，渲染器不会画阴影外边距；定位也不能为
        // 不存在的阴影预留净空，否则翻到锚点上方时会多出一段空隙。
        let shade = if self.surface.transparent() {
            self.theme.shadow_margins()
        } else {
            Default::default()
        };
        let base_spacing = Spacing {
            gap: (4.0 * scale).round() as i32,
            // 贴底翻到锚点上方时，下沿阴影会盖住预编辑。放在下方时不把上沿虚影算进间距，
            // 否则候选框会离开这一行。
            occlude_up: 0,
            occlude_down: (shade.bottom * scale).round() as i32,
            ..Spacing::default()
        };
        let (aw, ah) = available_size(&anchor, &monitors[mi], base_spacing);
        let max = (aw as f64 / scale, ah as f64 / scale);
        let mut layout = self
            .engine
            .build_with(&show, &self.fonts, max, self.floor_w);
        let floor = width_floor(
            layout.w,
            layout.natural_w,
            SLACK_CAP_EM * self.fonts.size_px,
            self.pointer.is_some(),
        );
        if floor < layout.w {
            layout = self.engine.build_with(&show, &self.fonts, max, floor);
        }
        self.floor_w = layout.w;
        // 变宽瞬时。变窄时右缘从当前玻璃宽度滑向新宽度，窗口先保持原尺寸。
        let glass = self.layout.as_ref().map(|(l, _)| l.w + l.motion.extra_w);
        self.shrink = match glass {
            Some(d) if self.animations && d > layout.w + 0.5 => {
                let now = Instant::now();
                let mut next = Shrink::begin(
                    d - layout.w,
                    d.max(self.shrink.map(|s| s.span).unwrap_or(d)),
                    now,
                );
                if let Some(prev) = self.shrink {
                    next.v = prev.v;
                }
                Some(next)
            }
            _ => None,
        };
        let size = (
            (layout.w * scale).ceil() as i32,
            (layout.h * scale).ceil() as i32,
        );
        let spacing = Spacing {
            inset_x: (layout.inset_x() * scale).round() as i32,
            ..base_spacing
        };
        let placement = place(&anchor, &monitors, size, spacing, &mut self.sticky)?;
        if placement.vertical == Vertical::Above {
            layout.face_anchor_above();
        }
        let t_layout = t0.elapsed();
        let dropped = layout.dropped;

        let moved = self
            .placement
            .is_none_or(|p| (p.x, p.y) != (placement.rect.x, placement.rect.y));
        if moved {
            self.pointer = None;
        }
        self.layout = Some((layout, scale));
        self.placement = Some(placement.rect);
        let Some(size) = self.paint() else {
            self.layout = None;
            self.placement = None;
            return None;
        };
        let total = t0.elapsed();
        let paint = total.saturating_sub(t_layout);
        if total.as_micros() >= 16_667 {
            crate::warn!(
                "frame {} over 60fps budget: layout {t_layout:?}, render+present {paint:?}, total {total:?}",
                show.frame_id,
            );
        }
        // PLACE_ROOT：实机 L→X 核对用（RFC §16.7）；与 Bridge W0_OUTCOME 分行。
        crate::debug!(
            "PLACE_ROOT frame={} mon={} panel={:?} {} layout {:?} paint {:?} dropped {}",
            show.frame_id,
            mi,
            placement.rect,
            place_note,
            t_layout,
            paint,
            dropped
        );
        self.visible = true;
        Some(size)
    }

    pub fn on_surface_events(&mut self) {
        for ev in self.surface.dispatch() {
            match ev {
                SurfaceEvent::Press { x, y } => self.on_press(x, y),
                SurfaceEvent::Motion { x, y } => self.on_pointer(Some((x, y))),
                SurfaceEvent::Leave => self.on_pointer(None),
                SurfaceEvent::Outside => self.dismiss_symbol_pad(),
                SurfaceEvent::Scroll(dir) if self.symbol_current.is_some() => {
                    self.symbol_scroll(dir)
                }
                SurfaceEvent::Scroll(dir) => self.page(dir),
                SurfaceEvent::DisplayChanged => {
                    self.check_display_source();
                    if self.visible {
                        self.redraw();
                    }
                }
                SurfaceEvent::Lost => self.quit = Some(4),
            }
        }
    }

    /// 窗口内设备像素 → 布局命中。
    fn hit_at(&self, x: i32, y: i32) -> Option<Hit> {
        let (layout, scale) = self.layout.as_ref()?;
        let (ox, oy) = self.content_origin;
        layout.hit((x - ox) as f64 / scale, (y - oy) as f64 / scale)
    }

    /// 悬停只改前景，目标不变时不重绘。
    fn on_pointer(&mut self, pos: Option<(i32, i32)>) {
        self.pointer = pos;
        if self.symbol_current.is_some() {
            let hover = pos.and_then(|(x, y)| self.symbol_hit_at(x, y));
            let drawn = self.symbol_layout.as_ref().and_then(|(l, _)| l.hover);
            if self.visible && hover != drawn {
                self.paint_symbol();
            }
            return;
        }
        let hover = pos.and_then(|(x, y)| self.hit_at(x, y));
        let drawn = self.layout.as_ref().and_then(|(l, _)| l.hover);
        if self.visible && hover != drawn {
            self.paint();
        }
    }

    fn on_press(&mut self, x: i32, y: i32) {
        if self.symbol_current.is_some() {
            self.on_symbol_press(x, y);
            return;
        }
        if let Some(dir) = self.blocked_arrow_at(x, y) {
            self.bump_edge(dir);
            return;
        }
        let hit = self.hit_at(x, y);
        let frame_id = self.last_frame_id;
        match hit {
            Some(Hit::Candidate(i)) => self.send(Msg::UserSelect {
                frame_id,
                page_index: i as u32,
            }),
            Some(Hit::Suggestion(i)) => self.send(Msg::UserSelectSuggestion {
                frame_id,
                slot_index: i as u32,
            }),
            Some(Hit::PagePrev) => self.page(-1),
            Some(Hit::PageNext) => self.page(1),
            Some(Hit::OpenPreferences) => self.send(Msg::UserAction {
                frame_id,
                action: PanelAction::OpenPreferences,
            }),
            None => {}
        }
    }

    /// 滚轮翻页。到头不发；同一帧内的连滚由 Bridge 按 frame_id 丢弃，不会冲过头。
    fn symbol_scroll(&mut self, dir: i8) {
        let Some(pad) = self.symbol_current.clone() else {
            return;
        };
        let enabled = self
            .symbol_layout
            .as_ref()
            .map(|(l, _)| {
                if dir < 0 {
                    l.prev_enabled
                } else {
                    l.next_enabled
                }
            })
            .unwrap_or(false);
        if dir == 0 || !enabled {
            return;
        }
        self.send(Msg::UserSymbolNav {
            session_id: pad.session_id,
            frame_id: pad.frame_id,
            action: if dir < 0 {
                SymbolNavAction::PreviousPage
            } else {
                SymbolNavAction::NextPage
            },
        });
    }

    fn dismiss_symbol_pad(&mut self) {
        let Some(pad) = self.symbol_current.clone() else {
            return;
        };
        self.send(Msg::UserSymbolNav {
            session_id: pad.session_id,
            frame_id: pad.frame_id,
            action: SymbolNavAction::Close,
        });
    }

    fn on_symbol_press(&mut self, x: i32, y: i32) {
        let Some(hit) = self.symbol_hit_at(x, y) else {
            return;
        };
        let Some(pad) = self.symbol_current.clone() else {
            return;
        };
        let pulse =
            self.motion_allowed() && matches!(hit, SymbolHit::Recent(_) | SymbolHit::Grid(_));
        if let Some((layout, _)) = self.symbol_layout.as_mut() {
            layout.pressed = Some(hit);
            layout.press_t = pulse.then_some(0.0);
        }
        self.symbol_pressed_at = Some(Instant::now());
        self.paint_symbol();
        let session_id = pad.session_id;
        let frame_id = pad.frame_id;
        match hit {
            SymbolHit::Recent(i) => self.send(Msg::UserSelectSymbol {
                session_id,
                frame_id,
                section: SymbolSection::Recent,
                index: i as u32,
            }),
            SymbolHit::Grid(i) => self.send(Msg::UserSelectSymbol {
                session_id,
                frame_id,
                section: SymbolSection::Grid,
                index: i as u32,
            }),
            SymbolHit::Category(i) => {
                if let Some(tab) = pad.categories.get(i) {
                    self.send(Msg::UserSymbolNav {
                        session_id,
                        frame_id,
                        action: SymbolNavAction::SelectCategory {
                            category_id: tab.id,
                        },
                    });
                }
            }
            SymbolHit::PagePrev => self.send(Msg::UserSymbolNav {
                session_id,
                frame_id,
                action: SymbolNavAction::PreviousPage,
            }),
            SymbolHit::PageNext => self.send(Msg::UserSymbolNav {
                session_id,
                frame_id,
                action: SymbolNavAction::NextPage,
            }),
            SymbolHit::Group(i) => {
                if let Some(g) = pad.groups.get(i) {
                    self.send(Msg::UserSymbolNav {
                        session_id,
                        frame_id,
                        action: SymbolNavAction::SelectPage { page: g.page },
                    });
                }
            }
            SymbolHit::Close => self.send(Msg::UserSymbolNav {
                session_id,
                frame_id,
                action: SymbolNavAction::Close,
            }),
        }
    }

    fn page(&mut self, dir: i8) {
        if self.visible {
            if self.at_page_edge(dir) {
                self.bump_edge(dir);
            }
            let frame_id = self.last_frame_id;
            self.send(Msg::UserPage { frame_id, dir });
        }
    }

    /// 已经知道没有更多页。`page_count == 0` 是未知页数，下一页仍交给引擎。
    fn at_page_edge(&self, dir: i8) -> bool {
        let Some(show) = &self.current else {
            return false;
        };
        if show.candidates.is_empty() || dir == 0 {
            return false;
        }
        if dir < 0 {
            show.page == 0
        } else {
            show.page_count > 0 && show.page + 1 >= show.page_count
        }
    }

    fn blocked_arrow_at(&self, x: i32, y: i32) -> Option<i8> {
        let (layout, scale) = self.layout.as_ref()?;
        let (ox, oy) = self.content_origin;
        layout.blocked_page((x - ox) as f64 / scale, (y - oy) as f64 / scale)
    }

    fn bump_edge(&mut self, dir: i8) {
        if self
            .edge
            .pointer(dir, Instant::now(), self.motion_allowed())
            && self.visible
        {
            self.paint();
        }
    }

    /// 键盘张紧的松手兜底还要多久。
    pub fn edge_hold_wait(&self) -> Option<Duration> {
        self.edge.hold_wait(Instant::now())
    }

    /// 兜底到期。返回 `true` 表示开始了回弹，调用方要接上逐帧计时。
    pub fn edge_hold_due(&mut self) -> bool {
        if !self.edge.hold_due(Instant::now(), self.motion_allowed()) {
            return false;
        }
        if self.visible {
            self.paint();
        }
        self.animating()
    }

    /// 返回 `true` 表示仍需继续看门狗（面板可见）。
    pub fn watchdog_tick(&mut self) -> bool {
        if self.visible && self.ipc.is_some() && self.last_rx.elapsed() > LIVENESS_TIMEOUT {
            crate::warn!(
                "no frame from bridge for {:?}, hiding",
                self.last_rx.elapsed()
            );
            self.hide();
        }
        self.visible
    }
}

/// 本 epoch 已闩住的 HUD 矩形。其它 epoch 的闩无效，调用方改用根锚点。
fn latched_hud(epoch: u64, hud_latch: Option<(u64, Rect)>) -> Option<Rect> {
    hud_latch.and_then(|(latched, rect)| (latched == epoch).then_some(rect))
}

/// 是否接受这一帧 `ShowSymbolPad`。
///
/// 新 `session_id`（含面板当前无 Pad）一律接受：IBus 多引擎时每个实例曾从 1
/// 重计 frame_id，若只按全局 `last_symbol_frame_id` 丢弃，新终端首帧无 Ack。
/// 同 session 内仍要求 `frame_id` 严格递增。
fn accept_symbol_frame(
    current_session: Option<u64>,
    last_frame: u64,
    session_id: u64,
    frame_id: u64,
) -> bool {
    let new_session = current_session.map(|s| s != session_id).unwrap_or(true);
    new_session || frame_id > last_frame
}

#[cfg(test)]
mod tests {
    use super::*;
    use auri_panel_proto::{Badge, Candidate};

    #[test]
    fn placed_hud_sticks_over_stored_root_anchor() {
        let hud = Rect::new(960, 698, 0, 18);
        assert_eq!(latched_hud(3, Some((3, hud))), Some(hud));
        assert_eq!(latched_hud(4, Some((3, hud))), None);
        assert_eq!(latched_hud(3, None), None);
    }

    #[test]
    fn symbol_pad_accepts_new_session_even_with_lower_frame_id() {
        // 面板刚画过 session=1 frame=9；新终端新引擎 session=2 frame=1 必须收下。
        assert!(accept_symbol_frame(Some(1), 9, 2, 1));
        assert!(accept_symbol_frame(None, 9, 1, 1));
        assert!(accept_symbol_frame(Some(2), 1, 2, 2));
        assert!(!accept_symbol_frame(Some(2), 2, 2, 2));
        assert!(!accept_symbol_frame(Some(2), 5, 2, 3));
    }

    fn show(words: &[&str], highlight: i32, page: u32) -> Show {
        Show {
            frame_id: 1,
            epoch: 7,
            highlight,
            page,
            page_count: 3,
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
            aux: None,
            preedit: None,
            aux_badge: Badge::None,
            edge: 0,
            suggestions: Default::default(),
        }
    }

    const PILL: Box2 = Box2 {
        x: 10.0,
        y: 8.0,
        w: 60.0,
        h: 30.0,
    };

    #[test]
    fn caret_breath_starts_bright_and_stays_visible() {
        assert!((caret_breath(0.0) - 1.0).abs() < 1e-9);
        let dim = caret_breath(BREATH.as_secs_f64() / 2.0);
        assert!((dim - 0.62).abs() < 1e-9, "{dim}");
        let back = caret_breath(BREATH.as_secs_f64());
        assert!((back - 1.0).abs() < 1e-6, "{back}");
    }

    #[test]
    fn only_moving_the_highlight_slides() {
        let a = show(&["江苏", "将"], 0, 0);
        let b = show(&["江苏", "将"], 1, 0);
        assert_eq!(
            plan_anim(&a, &b, Some(PILL)),
            Some(AnimKind::Slide { from: PILL })
        );
        assert_eq!(plan_anim(&a, &a, Some(PILL)), None, "same frame");
        assert_eq!(plan_anim(&a, &b, None), None, "nothing drawn to slide from");
        let typed = show(&["江", "将"], 1, 0);
        assert_eq!(plan_anim(&a, &typed, Some(PILL)), None, "typing is instant");
        let other_epoch = Show { epoch: 8, ..b };
        assert_eq!(plan_anim(&a, &other_epoch, Some(PILL)), None);
    }

    #[test]
    fn edge_signal_does_not_restart_content_motion() {
        let a = show(&["江苏", "将"], 0, 0);
        let nudged = Show {
            edge: 1,
            ..a.clone()
        };
        assert_eq!(classify(&a, &nudged, Some(PILL)), Class::Still);
        let typed = show(&["江", "将"], 0, 0);
        assert_eq!(classify(&a, &typed, Some(PILL)), Class::Instant);
        let paged = Show {
            page: 1,
            ..a.clone()
        };
        assert_eq!(classify(&a, &paged, Some(PILL)), Class::Page(1.0));
    }

    #[test]
    fn blank_is_capped_unless_the_pointer_is_on_the_panel() {
        let cap = 6.0 * 16.0;
        assert_eq!(
            width_floor(400.0, 352.0, cap, false),
            400.0,
            "小空白保持到停顿"
        );
        assert_eq!(
            width_floor(560.0, 352.0, cap, false),
            352.0,
            "大空白立即收回"
        );
        assert_eq!(
            width_floor(560.0, 352.0, cap, true),
            560.0,
            "指针在面板上：翻页按钮不滑走"
        );
    }

    #[test]
    fn shrink_leaves_rest_and_settles_without_a_first_frame_jump() {
        let t0 = Instant::now();
        let mut shrink = Shrink::begin(96.0, 400.0, t0);
        assert!(shrink.v.abs() < 1e-9);
        shrink.advance(t0 + Duration::from_millis(16));
        let moved = 96.0 - shrink.x;
        assert!(moved > 8.0 && moved < 32.0, "{moved}");
        assert!(shrink.v < -1.0, "{}", shrink.v);
        assert!((shrink.reserve(304.0) - (400.0 - 304.0 - shrink.x)).abs() < 1e-6);

        let mut prev = shrink.x;
        let mut t = t0 + Duration::from_millis(16);
        for _ in 0..10 {
            t += Duration::from_millis(16);
            shrink.advance(t);
            assert!(shrink.x <= prev + 1e-9, "{} -> {}", prev, shrink.x);
            prev = shrink.x;
        }
        assert!(shrink.resting(), "x={} v={}", shrink.x, shrink.v);
        assert_eq!(shrink.reserve(304.0), 400.0 - 304.0);
    }

    #[test]
    fn paging_transitions_from_the_paging_side() {
        let p0 = show(&["江苏", "将"], 0, 0);
        let p1 = show(&["讲", "姜"], 0, 1);
        assert_eq!(
            plan_anim(&p0, &p1, Some(PILL)),
            Some(AnimKind::Page { dir: 1.0 })
        );
        assert_eq!(
            plan_anim(&p1, &p0, Some(PILL)),
            Some(AnimKind::Page { dir: -1.0 })
        );
    }

    #[test]
    fn motion_starts_where_it_was_and_settles_exactly() {
        let to = Box2 { x: 90.0, ..PILL };
        let slide = AnimKind::Slide { from: PILL };
        assert_eq!(motion_at(slide, 0.0, Some(to)).highlight, Some(PILL));
        assert_eq!(motion_at(slide, 1.0, Some(to)).highlight, Some(to));
        let mid = motion_at(slide, 0.5, Some(to)).highlight.unwrap();
        assert!(
            mid.x > 50.0 && mid.x < 90.0,
            "ease-out is past halfway at t=0.5"
        );

        let page = AnimKind::Page { dir: 1.0 };
        let first = motion_at(page, 0.0, None);
        assert_eq!(first.items_dx, PAGE_SHIFT);
        assert!(
            first.items_alpha >= PAGE_ALPHA0,
            "first frame stays readable"
        );
        let last = motion_at(page, 1.0, None);
        assert_eq!((last.items_dx, last.items_alpha), (0.0, 1.0));
    }
}
