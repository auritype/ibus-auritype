//! XWayland / X11 override-redirect 窗口（ADR-0001 决策 3）。
//!
//! 不选择键盘事件、从不设置输入焦点；只接收指针按下与曝光。显示器模型来自 RandR 1.5
//! 与逐屏工作区 `_GTK_WORKAREAS_D<n>`（多屏下 `_NET_WORKAREA` 仅作兜底）。
//!
//! 圆角需要 32 位 ARGB，而 ARGB 只在合成器持有 `_NET_WM_CM_Sn` 时可用。开机时面板常比
//! 合成器更早连上 X，因此用 XFixes 盯住该 selection，合成器出现后再换一扇 ARGB 窗口。

use std::collections::HashMap;
use std::os::fd::{AsRawFd, RawFd};

use auri_panel_geometry::{Monitor, Rect};
use auri_panel_proto::SurfaceKind;
use x11rb::connection::{Connection, RequestConnection};
use x11rb::protocol::randr::{self, ConnectionExt as _};
use x11rb::protocol::shape::{self, ConnectionExt as _};
use x11rb::protocol::xfixes::{self, ConnectionExt as _};
use x11rb::protocol::xproto::{
    AtomEnum, ChangeWindowAttributesAux, ClipOrdering, ColormapAlloc, ConfigureWindowAux,
    ConnectionExt as _, CreateGCAux, CreateWindowAux, Drawable, EventMask, GrabMode, GrabStatus,
    ImageFormat, Pixmap, PropMode, Rectangle, StackMode, VisualClass, Window, WindowClass,
};
use x11rb::protocol::Event;
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;

use super::{DisplayHints, Surface, SurfaceError, SurfaceEvent};
use crate::display::parse_xft_dpi;
use crate::render::Frame;

x11rb::atom_manager! {
    Atoms: AtomsCookie {
        _NET_WM_WINDOW_TYPE,
        _NET_WM_WINDOW_TYPE_POPUP_MENU,
        _NET_WM_NAME,
        _NET_WORKAREA,
        _NET_CURRENT_DESKTOP,
        _NET_SUPPORTING_WM_CHECK,
        UTF8_STRING,
        _KDE_NET_WM_BLUR_BEHIND_REGION,
    }
}

/// 圆角矩形的横条近似（`[x, y, w, h]`，设备像素）。KWin 的模糊区域只收矩形，
/// 不切圆角会在四角露出方形模糊。
pub fn rounded_region(x: i32, y: i32, w: i32, h: i32, r: i32) -> Vec<[i32; 4]> {
    let r = r.clamp(0, w.min(h) / 2);
    if r == 0 {
        return vec![[x, y, w, h]];
    }
    let rf = r as f64;
    let insets: Vec<i32> = (0..r)
        .map(|i| {
            let dy = rf - i as f64 - 0.5;
            (rf - (rf * rf - dy * dy).max(0.0).sqrt()).round() as i32
        })
        .collect();
    let mut top: Vec<[i32; 4]> = Vec::new();
    for (i, &inset) in insets.iter().enumerate() {
        match top.last_mut() {
            Some(last) if last[0] == x + inset => last[3] += 1,
            _ => top.push([x + inset, y + i as i32, w - 2 * inset, 1]),
        }
    }
    let bottom = top
        .iter()
        .rev()
        .map(|s| [s[0], y + h - (s[1] - y) - s[3], s[2], s[3]]);
    let mut out = top.clone();
    if h > 2 * r {
        out.push([x, y + r, w, h - 2 * r]);
    }
    out.extend(bottom);
    out
}

fn be(e: impl std::fmt::Display) -> SurfaceError {
    SurfaceError::Backend(e.to_string())
}

/// 订阅 `_NET_WM_CM_Sn` 的 owner 变化。XFixes 2 起才有 selection 通知。
fn arm_compositor_watch(conn: &RustConnection, root: Window, cm_atom: u32) -> bool {
    let armed = (|| -> Result<(), SurfaceError> {
        if conn
            .extension_information(xfixes::X11_EXTENSION_NAME)
            .map_err(be)?
            .is_none()
        {
            return Err(SurfaceError::Unsupported("XFixes missing"));
        }
        let ver = conn
            .xfixes_query_version(2, 0)
            .map_err(be)?
            .reply()
            .map_err(be)?;
        if (ver.major_version, ver.minor_version) < (2, 0) {
            return Err(SurfaceError::Unsupported("XFixes < 2"));
        }
        let mask = xfixes::SelectionEventMask::SET_SELECTION_OWNER
            | xfixes::SelectionEventMask::SELECTION_WINDOW_DESTROY
            | xfixes::SelectionEventMask::SELECTION_CLIENT_CLOSE;
        conn.xfixes_select_selection_input(root, cm_atom, mask)
            .map_err(be)?;
        Ok(())
    })();
    match armed {
        Ok(()) => true,
        Err(e) => {
            crate::info!("x11: compositor sampled only at startup ({e})");
            false
        }
    }
}

fn open_window(
    conn: &RustConnection,
    root: Window,
    depth: u8,
    visual: u32,
    atoms: &Atoms,
) -> Result<(Window, u32, u32), SurfaceError> {
    let cmap = conn.generate_id().map_err(be)?;
    conn.create_colormap(ColormapAlloc::NONE, cmap, root, visual)
        .map_err(be)?;
    let win = conn.generate_id().map_err(be)?;
    conn.create_window(
        depth,
        win,
        root,
        0,
        0,
        1,
        1,
        0,
        WindowClass::INPUT_OUTPUT,
        visual,
        &CreateWindowAux::new()
            // None：改大小时服务器不铺背景。铺 0 会先清成透明/黑，再等 PutImage，合成器能采到空帧。
            .background_pixmap(Pixmap::from(x11rb::NONE))
            .border_pixel(0)
            .override_redirect(1u32)
            .colormap(cmap)
            .event_mask(
                EventMask::BUTTON_PRESS
                    | EventMask::POINTER_MOTION
                    | EventMask::LEAVE_WINDOW
                    | EventMask::EXPOSURE,
            ),
    )
    .map_err(be)?;
    conn.change_property32(
        PropMode::REPLACE,
        win,
        atoms._NET_WM_WINDOW_TYPE,
        AtomEnum::ATOM,
        &[atoms._NET_WM_WINDOW_TYPE_POPUP_MENU],
    )
    .map_err(be)?;
    conn.change_property8(
        PropMode::REPLACE,
        win,
        atoms._NET_WM_NAME,
        atoms.UTF8_STRING,
        b"auritype-panel",
    )
    .map_err(be)?;
    conn.change_property8(
        PropMode::REPLACE,
        win,
        AtomEnum::WM_CLASS,
        AtomEnum::STRING,
        b"auritype-panel\0AuriTypePanel\0",
    )
    .map_err(be)?;
    let gc = conn.generate_id().map_err(be)?;
    conn.create_gc(gc, win, &CreateGCAux::new()).map_err(be)?;
    Ok((win, gc, cmap))
}

pub struct X11Surface {
    conn: RustConnection,
    screen_num: usize,
    root: Window,
    win: Window,
    gc: u32,
    cmap: u32,
    depth: u8,
    transparent: bool,
    /// 32 位 TrueColor。合成器晚于本进程出现时，用它重建窗口。
    argb_visual: Option<u32>,
    /// `_NET_WM_CM_S<screen>`：合成器声明自己在合成。
    cm_atom: u32,
    randr: bool,
    /// SHAPE 扩展可用：输入区收窄到内容盒，阴影外边距点击穿透给宿主。
    shape: bool,
    /// KWin blur 效果在根窗口上声明了 `_KDE_NET_WM_BLUR_BEHIND_REGION`。
    blur: bool,
    /// 已写到窗口上的模糊区域，避免每帧重复改属性。
    blur_region: Option<Vec<u32>>,
    /// 已设置的输入形状（内容盒）。形状请求每帧重发会让合成器再伤一次。
    input_rect: Option<(i16, i16, u16, u16)>,
    /// 离屏 pixmap。先把整帧画到这里，再一次 CopyArea 到窗口，避免分块 PutImage 露出半帧。
    backing: Option<(Pixmap, u16, u16)>,
    atoms: Atoms,
    mapped: bool,
    /// SymbolPad 打开时抓住指针，面板外的按下变成 `SurfaceEvent::Outside`。
    outside_grab: bool,
    /// 最近一帧的内容盒（不含阴影）。点在这之外算面板外面。
    content_box: Option<(i16, i16, u16, u16)>,
    win_w: u16,
    win_h: u16,
    last: Option<(Rect, Frame)>,
    monitors: Option<Vec<Monitor>>,
    hints: Option<DisplayHints>,
    atom_kinds: HashMap<u32, bool>,
    lost: bool,
}

fn utf8_prefix(s: &str, max: usize) -> &[u8] {
    if s.len() <= max {
        return s.as_bytes();
    }
    let mut end = max;
    while end > 0 && !s.is_char_boundary(end) {
        end -= 1;
    }
    &s.as_bytes()[..end]
}

pub fn probe() -> Result<Box<dyn Surface>, SurfaceError> {
    X11Surface::connect().map(|s| Box::new(s) as Box<dyn Surface>)
}

impl X11Surface {
    fn connect() -> Result<Self, SurfaceError> {
        let (conn, screen_num) = x11rb::connect(None).map_err(be)?;
        let screen = conn.setup().roots[screen_num].clone();
        let root = screen.root;
        let atoms = Atoms::new(&conn).map_err(be)?.reply().map_err(be)?;

        let cm_atom = conn
            .intern_atom(false, format!("_NET_WM_CM_S{screen_num}").as_bytes())
            .map_err(be)?
            .reply()
            .map_err(be)?
            .atom;
        // 先订阅再读 owner：开机时 IBus 常早于合成器，中间那一拍的 owner 变化不能漏掉。
        let xfixes = arm_compositor_watch(&conn, root, cm_atom);
        let composited = conn
            .get_selection_owner(cm_atom)
            .map_err(be)?
            .reply()
            .map_err(be)?
            .owner
            != 0;
        let argb_visual = screen
            .allowed_depths
            .iter()
            .filter(|d| d.depth == 32)
            .flat_map(|d| d.visuals.iter())
            .find(|v| v.class == VisualClass::TRUE_COLOR)
            .map(|v| v.visual_id);
        let transparent = composited && argb_visual.is_some();
        let (depth, visual) = match (transparent, argb_visual) {
            (true, Some(v)) => (32u8, v),
            _ => (screen.root_depth, screen.root_visual),
        };
        let (win, gc, cmap) = open_window(&conn, root, depth, visual, &atoms)?;

        // RandR 1.5 的 SetMonitor/DeleteMonitor 只发根窗口 ConfigureNotify，不发 RandR 事件。
        conn.change_window_attributes(
            root,
            &ChangeWindowAttributesAux::new()
                .event_mask(EventMask::PROPERTY_CHANGE | EventMask::STRUCTURE_NOTIFY),
        )
        .map_err(be)?;
        let randr = conn
            .extension_information(randr::X11_EXTENSION_NAME)
            .map_err(be)?
            .is_some()
            && conn
                .randr_query_version(1, 5)
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some_and(|v| (v.major_version, v.minor_version) >= (1, 5));
        if randr {
            conn.randr_select_input(
                root,
                randr::NotifyMask::SCREEN_CHANGE
                    | randr::NotifyMask::CRTC_CHANGE
                    | randr::NotifyMask::OUTPUT_CHANGE,
            )
            .map_err(be)?;
        }
        let shape = conn
            .extension_information(shape::X11_EXTENSION_NAME)
            .map_err(be)?
            .is_some();
        conn.flush().map_err(be)?;
        crate::info!(
            "x11: depth {depth}, composited {composited}, xfixes {xfixes}, randr 1.5 {randr}, shape {shape}, screen {}x{}",
            screen.width_in_pixels,
            screen.height_in_pixels
        );
        let mut s = Self {
            conn,
            screen_num,
            root,
            win,
            gc,
            cmap,
            depth,
            transparent,
            argb_visual,
            cm_atom,
            randr,
            shape,
            blur: false,
            blur_region: None,
            input_rect: None,
            backing: None,
            atoms,
            mapped: false,
            outside_grab: false,
            content_box: None,
            win_w: 1,
            win_h: 1,
            last: None,
            monitors: None,
            hints: None,
            atom_kinds: HashMap::new(),
            lost: false,
        };
        s.blur = s.query_blur();
        crate::info!("x11: backdrop blur {}", s.blur);
        Ok(s)
    }

    /// 合成器晚到或中途退出时，visual 不能改，只能换一扇窗。返回是否换了。
    fn apply_compositor(&mut self, composited: bool) -> Result<bool, SurfaceError> {
        let argb = self.argb_visual;
        let want = composited && argb.is_some();
        if want == self.transparent {
            return Ok(false);
        }
        let (depth, visual) = match argb {
            Some(visual) if want => (32u8, visual),
            _ => {
                let screen = &self.conn.setup().roots[self.screen_num];
                (screen.root_depth, screen.root_visual)
            }
        };
        let (win, gc, cmap) = open_window(&self.conn, self.root, depth, visual, &self.atoms)?;
        self.free_backing();
        let _ = self.conn.free_gc(self.gc);
        let _ = self.conn.destroy_window(self.win);
        let _ = self.conn.free_colormap(self.cmap);
        self.win = win;
        self.gc = gc;
        self.cmap = cmap;
        self.depth = depth;
        self.mapped = false;
        self.blur_region = None;
        self.input_rect = None;
        self.transparent = want;
        self.blur = self.query_blur();
        if let Err(e) = self.conn.flush() {
            crate::error!("x11: flush after compositor switch: {e}");
        }
        crate::info!(
            "x11: compositor {}, depth {}, backdrop blur {}",
            if composited { "up" } else { "down" },
            self.depth,
            self.blur
        );
        Ok(true)
    }

    /// KWin 的 blur 效果加载时把同名属性挂到根窗口上以示支持（KWindowEffects 同样据此判断）。
    fn query_blur(&self) -> bool {
        self.transparent
            && self
                .conn
                .list_properties(self.root)
                .ok()
                .and_then(|c| c.reply().ok())
                .is_some_and(|r| r.atoms.contains(&self.atoms._KDE_NET_WM_BLUR_BEHIND_REGION))
    }

    /// 把模糊区域裁成与内容盒同形的圆角；不支持时清掉旧属性。
    fn sync_blur_region(&mut self, frame: &Frame) -> Result<(), SurfaceError> {
        let want = self.blur.then(|| {
            rounded_region(
                frame.content_x,
                frame.content_y,
                frame.content_w as i32,
                frame.content_h as i32,
                frame.corner_radius as i32,
            )
            .into_iter()
            .flatten()
            .map(|v| v.max(0) as u32)
            .collect::<Vec<u32>>()
        });
        if want == self.blur_region {
            return Ok(());
        }
        let atom = self.atoms._KDE_NET_WM_BLUR_BEHIND_REGION;
        match &want {
            Some(region) => {
                self.conn
                    .change_property32(
                        PropMode::REPLACE,
                        self.win,
                        atom,
                        AtomEnum::CARDINAL,
                        region,
                    )
                    .map_err(be)?;
            }
            None => {
                self.conn.delete_property(self.win, atom).map_err(be)?;
            }
        }
        self.blur_region = want;
        Ok(())
    }

    /// 根窗口属性频繁变化（`_NET_ACTIVE_WINDOW` 等），按 atom 缓存名称判定，避免每次往返。
    fn is_gtk_workarea(&mut self, atom: u32) -> bool {
        if let Some(&known) = self.atom_kinds.get(&atom) {
            return known;
        }
        let Some(reply) = self
            .conn
            .get_atom_name(atom)
            .ok()
            .and_then(|c| c.reply().ok())
        else {
            return false;
        };
        let known = reply.name.starts_with(b"_GTK_WORKAREAS_D");
        self.atom_kinds.insert(atom, known);
        known
    }

    fn query_hints(&self) -> DisplayHints {
        let root0 = self
            .conn
            .setup()
            .roots
            .first()
            .map_or(self.root, |s| s.root);
        let xft_dpi = self
            .conn
            .get_property(
                false,
                root0,
                AtomEnum::RESOURCE_MANAGER,
                AtomEnum::STRING,
                0,
                1 << 20,
            )
            .ok()
            .and_then(|c| c.reply().ok())
            .and_then(|r| String::from_utf8(r.value).ok())
            .and_then(|db| parse_xft_dpi(&db));
        let wm = self
            .conn
            .get_property(
                false,
                self.root,
                self.atoms._NET_SUPPORTING_WM_CHECK,
                AtomEnum::WINDOW,
                0,
                1,
            )
            .ok()
            .and_then(|c| c.reply().ok())
            .and_then(|r| r.value32().and_then(|mut v| v.next()))
            .and_then(|w| {
                self.conn
                    .get_property(
                        false,
                        w,
                        self.atoms._NET_WM_NAME,
                        self.atoms.UTF8_STRING,
                        0,
                        64,
                    )
                    .ok()
                    .and_then(|c| c.reply().ok())
            })
            .and_then(|r| String::from_utf8(r.value).ok());
        let mutter = wm
            .as_deref()
            .is_some_and(|n| n.contains("Mutter") || n.contains("GNOME Shell"));
        crate::info!("x11 window manager {wm:?}, Xft.dpi {xft_dpi:?}");
        DisplayHints { xft_dpi, mutter }
    }

    fn cardinals(&self, atom: u32) -> Option<Vec<u32>> {
        let reply = self
            .conn
            .get_property(false, self.root, atom, AtomEnum::CARDINAL, 0, 4096)
            .ok()?
            .reply()
            .ok()?;
        let values: Vec<u32> = reply.value32()?.collect();
        Some(values)
    }

    fn rects(values: &[u32]) -> Vec<Rect> {
        values
            .chunks_exact(4)
            .map(|c| Rect::new(c[0] as i32, c[1] as i32, c[2] as i32, c[3] as i32))
            .collect()
    }

    fn query_monitors(&self) -> Vec<Monitor> {
        let screen = &self.conn.setup().roots[self.screen_num];
        let mut geoms: Vec<(Rect, bool)> = Vec::new();
        if self.randr {
            if let Some(reply) = self
                .conn
                .randr_get_monitors(self.root, true)
                .ok()
                .and_then(|c| c.reply().ok())
            {
                for m in reply.monitors {
                    geoms.push((
                        Rect::new(m.x as i32, m.y as i32, m.width as i32, m.height as i32),
                        m.primary,
                    ));
                }
            }
        }
        if geoms.is_empty() {
            geoms.push((
                Rect::new(
                    0,
                    0,
                    screen.width_in_pixels as i32,
                    screen.height_in_pixels as i32,
                ),
                true,
            ));
        }
        if !geoms.iter().any(|g| g.1) {
            geoms[0].1 = true;
        }

        let desktop = self
            .cardinals(self.atoms._NET_CURRENT_DESKTOP)
            .and_then(|v| v.first().copied())
            .unwrap_or(0);
        let gtk = self
            .conn
            .intern_atom(true, format!("_GTK_WORKAREAS_D{desktop}").as_bytes())
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|r| r.atom)
            .filter(|&a| a != 0)
            .and_then(|a| self.cardinals(a))
            .map(|v| Self::rects(&v));
        let net = self
            .cardinals(self.atoms._NET_WORKAREA)
            .map(|v| Self::rects(&v))
            .and_then(|v| v.get(desktop as usize).or(v.first()).copied());
        let rects: Vec<Rect> = geoms.iter().map(|g| g.0).collect();
        let workareas = assign_workareas(&rects, gtk.as_deref(), net);
        geoms
            .into_iter()
            .zip(workareas)
            .map(|((geometry, primary), workarea)| Monitor {
                geometry,
                workarea,
                scale: 1.0,
                primary,
            })
            .collect()
    }

    fn free_backing(&mut self) {
        if let Some((pm, _, _)) = self.backing.take() {
            let _ = self.conn.free_pixmap(pm);
        }
    }

    fn ensure_backing(&mut self, w: u16, h: u16) -> Result<Pixmap, SurfaceError> {
        if let Some((pm, pw, ph)) = self.backing {
            if pw == w && ph == h {
                return Ok(pm);
            }
            let _ = self.conn.free_pixmap(pm);
            self.backing = None;
        }
        let pm = self.conn.generate_id().map_err(be)?;
        self.conn
            .create_pixmap(self.depth, pm, self.win, w, h)
            .map_err(be)?;
        self.backing = Some((pm, w, h));
        Ok(pm)
    }

    /// 整帧写入 `drawable`。大图会把连接缓冲写满并自动 flush；调用方不要把可见窗口当目标。
    fn put(&self, drawable: Drawable, frame: &Frame) -> Result<(), SurfaceError> {
        let stride = frame.stride as usize;
        let max = self
            .conn
            .maximum_request_bytes()
            .saturating_sub(64)
            .max(stride);
        let rows_per = (max / stride).clamp(1, u16::MAX as usize);
        let mut y = 0usize;
        let h = frame.height as usize;
        while y < h {
            let rows = rows_per.min(h - y);
            let chunk = &frame.data[y * stride..(y + rows) * stride];
            self.conn
                .put_image(
                    ImageFormat::Z_PIXMAP,
                    drawable,
                    self.gc,
                    frame.width as u16,
                    rows as u16,
                    0,
                    y as i16,
                    0,
                    self.depth,
                    chunk,
                )
                .map_err(be)?;
            y += rows;
        }
        Ok(())
    }

    fn sync_input_shape(&mut self, frame: &Frame) -> Result<(), SurfaceError> {
        if !self.shape {
            return Ok(());
        }
        let input = (
            frame.content_x as i16,
            frame.content_y as i16,
            frame.content_w.max(1) as u16,
            frame.content_h.max(1) as u16,
        );
        if self.input_rect == Some(input) {
            return Ok(());
        }
        self.conn
            .shape_rectangles(
                shape::SO::SET,
                shape::SK::INPUT,
                ClipOrdering::UNSORTED,
                self.win,
                0,
                0,
                &[Rectangle {
                    x: input.0,
                    y: input.1,
                    width: input.2,
                    height: input.3,
                }],
            )
            .map_err(be)?;
        self.input_rect = Some(input);
        Ok(())
    }
}

/// 把逐屏工作区分配给显示器：取与该屏交集最大的 `_GTK_WORKAREAS` 矩形；
/// 缺失时用 `_NET_WORKAREA ∩ 屏`；都没有则留空（geometry 兜底）。
pub fn assign_workareas(geoms: &[Rect], gtk: Option<&[Rect]>, net: Option<Rect>) -> Vec<Rect> {
    geoms
        .iter()
        .map(|g| {
            let area = |r: &Rect| {
                let i = g.intersect(r);
                i.w as i64 * i.h as i64
            };
            gtk.and_then(|list| {
                list.iter()
                    .filter(|r| area(r) > 0)
                    .max_by_key(|r| area(r))
                    .map(|r| g.intersect(r))
            })
            .or_else(|| net.map(|n| g.intersect(&n)).filter(|r| !r.is_empty()))
            .unwrap_or_default()
        })
        .collect()
}

impl X11Surface {
    fn inside_content(&self, x: i32, y: i32) -> bool {
        let Some((cx, cy, cw, ch)) = self.content_box else {
            return x >= 0 && y >= 0 && x < i32::from(self.win_w) && y < i32::from(self.win_h);
        };
        x >= i32::from(cx)
            && y >= i32::from(cy)
            && x < i32::from(cx) + i32::from(cw)
            && y < i32::from(cy) + i32::from(ch)
    }
}

impl Surface for X11Surface {
    fn kind(&self) -> SurfaceKind {
        SurfaceKind::X11
    }

    fn transparent(&self) -> bool {
        self.transparent
    }

    fn backdrop_blur(&self) -> bool {
        self.blur
    }

    fn monitors(&mut self) -> Vec<Monitor> {
        if self.monitors.is_none() {
            let m = self.query_monitors();
            crate::debug!("x11 monitors: {m:?}");
            self.monitors = Some(m);
        }
        self.monitors.clone().unwrap_or_default()
    }

    fn hints(&mut self) -> DisplayHints {
        if self.hints.is_none() {
            self.hints = Some(self.query_hints());
        }
        self.hints.clone().unwrap_or_default()
    }

    fn pointer_root(&mut self) -> Option<(i32, i32)> {
        let reply = self.conn.query_pointer(self.root).ok()?.reply().ok()?;
        Some((i32::from(reply.root_x), i32::from(reply.root_y)))
    }

    fn set_composition_name(&mut self, name: &str) {
        let shown = if name.is_empty() {
            "auritype-panel"
        } else {
            name
        };
        let bytes = utf8_prefix(shown, 240);
        if self
            .conn
            .change_property8(
                PropMode::REPLACE,
                self.win,
                self.atoms._NET_WM_NAME,
                self.atoms.UTF8_STRING,
                bytes,
            )
            .is_err()
        {
            return;
        }
        let _ = self.conn.flush();
    }

    fn present(&mut self, rect: Rect, frame: Frame) -> Result<(), SurfaceError> {
        let w = frame.width.max(1);
        let h = frame.height.max(1);
        let wu = u16::try_from(w).map_err(|_| SurfaceError::Backend("frame too wide".into()))?;
        let hu = u16::try_from(h).map_err(|_| SurfaceError::Backend("frame too tall".into()))?;
        // 像素先进入离屏 pixmap。PutImage 分块时会自动 flush，不能直接打到可见窗口上。
        let pixmap = self.ensure_backing(wu, hu)?;
        self.put(pixmap, &frame)?;
        let geometry_changed = self.last.as_ref().is_none_or(|(prev, prev_frame)| {
            prev.x != rect.x || prev.y != rect.y || prev_frame.width != w || prev_frame.height != h
        });
        if geometry_changed || !self.mapped {
            self.conn
                .configure_window(
                    self.win,
                    &ConfigureWindowAux::new()
                        .x(rect.x)
                        .y(rect.y)
                        .width(w)
                        .height(h)
                        .stack_mode(StackMode::ABOVE),
                )
                .map_err(be)?;
        }
        self.sync_input_shape(&frame)?;
        self.sync_blur_region(&frame)?;
        // 与 ConfigureWindow 放在同一次 flush：窗口在有像素之后才映射，改大小时也不会先露出空背景。
        self.conn
            .copy_area(pixmap, self.win, self.gc, 0, 0, 0, 0, wu, hu)
            .map_err(be)?;
        if !self.mapped {
            self.conn.map_window(self.win).map_err(be)?;
            self.mapped = true;
        }
        self.conn.flush().map_err(be)?;
        self.win_w = wu;
        self.win_h = hu;
        self.content_box = Some((
            i16::try_from(frame.content_x).unwrap_or(0),
            i16::try_from(frame.content_y).unwrap_or(0),
            u16::try_from(frame.content_w).unwrap_or(wu),
            u16::try_from(frame.content_h).unwrap_or(hu),
        ));
        self.last = Some((rect, frame));
        Ok(())
    }

    fn set_outside_dismiss(&mut self, on: bool) {
        if on == self.outside_grab {
            return;
        }
        if on {
            let grabbed = self
                .conn
                .grab_pointer(
                    true,
                    self.win,
                    EventMask::BUTTON_PRESS,
                    GrabMode::ASYNC,
                    GrabMode::ASYNC,
                    x11rb::NONE,
                    x11rb::NONE,
                    x11rb::CURRENT_TIME,
                )
                .ok()
                .and_then(|cookie| cookie.reply().ok())
                .is_some_and(|reply| reply.status == GrabStatus::SUCCESS);
            if grabbed {
                self.outside_grab = true;
            } else {
                crate::warn!("x11: pointer grab failed; SymbolPad outside-click dismiss is off");
            }
        } else if self
            .conn
            .ungrab_pointer(x11rb::CURRENT_TIME)
            .is_ok()
        {
            self.outside_grab = false;
        }
        let _ = self.conn.flush();
    }

    fn hide(&mut self) {
        if self.outside_grab {
            let _ = self.conn.ungrab_pointer(x11rb::CURRENT_TIME);
            self.outside_grab = false;
        }
        if self.mapped {
            let _ = self.conn.unmap_window(self.win);
            let _ = self.conn.flush();
            self.mapped = false;
        }
        self.last = None;
    }

    fn fd(&self) -> RawFd {
        self.conn.stream().as_raw_fd()
    }

    fn dispatch(&mut self) -> Vec<SurfaceEvent> {
        let mut out = Vec::new();
        if self.lost {
            return out;
        }
        loop {
            let ev = match self.conn.poll_for_event() {
                Ok(Some(ev)) => ev,
                Ok(None) => break,
                Err(e) => {
                    crate::error!("x11 connection lost: {e}");
                    self.lost = true;
                    out.push(SurfaceEvent::Lost);
                    break;
                }
            };
            match ev {
                Event::ButtonPress(e) if e.event == self.win || self.outside_grab => match e.detail {
                    1 => {
                        let x = i32::from(e.event_x);
                        let y = i32::from(e.event_y);
                        if e.event == self.win && self.inside_content(x, y) {
                            out.push(SurfaceEvent::Press { x, y });
                        } else if self.outside_grab {
                            out.push(SurfaceEvent::Outside);
                        }
                    }
                    4 if e.event == self.win => out.push(SurfaceEvent::Scroll(-1)),
                    5 if e.event == self.win => out.push(SurfaceEvent::Scroll(1)),
                    _ => {}
                },
                Event::MotionNotify(e) if e.event == self.win => {
                    let m = SurfaceEvent::Motion {
                        x: e.event_x as i32,
                        y: e.event_y as i32,
                    };
                    match out.last_mut() {
                        Some(last @ SurfaceEvent::Motion { .. }) => *last = m,
                        _ => out.push(m),
                    }
                }
                Event::LeaveNotify(e) if e.event == self.win => out.push(SurfaceEvent::Leave),
                Event::Expose(e) if e.window == self.win && e.count == 0 => {
                    if let Some((pm, w, h)) = self.backing {
                        let _ = self.conn.copy_area(pm, self.win, self.gc, 0, 0, 0, 0, w, h);
                        let _ = self.conn.flush();
                    }
                }
                Event::RandrScreenChangeNotify(_) | Event::RandrNotify(_) => {
                    self.monitors = None;
                    out.push(SurfaceEvent::DisplayChanged);
                }
                Event::ConfigureNotify(e) if e.window == self.root => {
                    self.monitors = None;
                    out.push(SurfaceEvent::DisplayChanged);
                }
                Event::XfixesSelectionNotify(e) if e.selection == self.cm_atom => {
                    let owner = self
                        .conn
                        .get_selection_owner(self.cm_atom)
                        .map_err(be)
                        .and_then(|c| c.reply().map_err(be));
                    match owner {
                        Ok(reply) => match self.apply_compositor(reply.owner != 0) {
                            Ok(true) => out.push(SurfaceEvent::DisplayChanged),
                            Ok(false) => {}
                            Err(err) => crate::error!("x11: switch compositor visual: {err}"),
                        },
                        Err(err) => crate::error!("x11: compositor selection: {err}"),
                    }
                }
                Event::PropertyNotify(e)
                    if e.window == self.root
                        && e.atom == self.atoms._KDE_NET_WM_BLUR_BEHIND_REGION =>
                {
                    let blur = self.query_blur();
                    if blur != self.blur {
                        crate::info!("x11: backdrop blur {blur}");
                        self.blur = blur;
                        out.push(SurfaceEvent::DisplayChanged);
                    }
                }
                Event::PropertyNotify(e) if e.window == self.root => {
                    let is_workarea = e.atom == self.atoms._NET_WORKAREA
                        || e.atom == self.atoms._NET_CURRENT_DESKTOP
                        || self.is_gtk_workarea(e.atom);
                    let is_hint = e.atom == u32::from(AtomEnum::RESOURCE_MANAGER)
                        || e.atom == self.atoms._NET_SUPPORTING_WM_CHECK;
                    if is_hint {
                        self.hints = None;
                    }
                    if is_workarea || is_hint {
                        self.monitors = None;
                        out.push(SurfaceEvent::DisplayChanged);
                    }
                }
                _ => {}
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gtk_workareas_are_matched_per_monitor_by_overlap() {
        // 开发机：HDMI-1 主屏 + DP-1 右侧下移 232；_GTK_WORKAREAS_D0 顺序与 RandR 顺序相反也须正确。
        let geoms = [Rect::new(0, 0, 1920, 1080), Rect::new(1920, 232, 1366, 768)];
        let gtk = [Rect::new(1920, 232, 1366, 768), Rect::new(0, 0, 1920, 1048)];
        let net = Some(Rect::new(0, 0, 3286, 1048));
        assert_eq!(
            assign_workareas(&geoms, Some(&gtk), net),
            vec![Rect::new(0, 0, 1920, 1048), Rect::new(1920, 232, 1366, 768)]
        );
    }

    #[test]
    fn net_workarea_is_clipped_per_monitor_when_gtk_missing() {
        let geoms = [Rect::new(0, 0, 1920, 1080), Rect::new(1920, 232, 1366, 768)];
        let net = Some(Rect::new(0, 0, 3286, 1048));
        assert_eq!(
            assign_workareas(&geoms, None, net),
            vec![Rect::new(0, 0, 1920, 1048), Rect::new(1920, 232, 1366, 768)]
        );
    }

    #[test]
    fn blur_region_follows_rounded_corners() {
        assert_eq!(rounded_region(5, 6, 100, 40, 0), vec![[5, 6, 100, 40]]);
        let (x, y, w, h, r) = (16, 12, 400, 80, 20);
        let region = rounded_region(x, y, w, h, r);
        let rows: i32 = region.iter().map(|s| s[3]).sum();
        assert_eq!(rows, h, "strips tile every row exactly once");
        let mut next_y = y;
        for s in &region {
            assert_eq!(s[1], next_y, "strips are contiguous top to bottom");
            assert!(s[0] >= x && s[0] + s[2] <= x + w);
            assert_eq!(s[0] - x, x + w - (s[0] + s[2]), "left/right symmetric");
            next_y += s[3];
        }
        let first = region.first().unwrap();
        let last = region.last().unwrap();
        assert!(first[0] - x >= r / 2, "top row is inset by the corner");
        assert_eq!(
            (first[0], first[2]),
            (last[0], last[2]),
            "top/bottom mirrored"
        );
        let area: i64 = region.iter().map(|s| s[2] as i64 * s[3] as i64).sum();
        let ideal = (w * h) as f64 - (4.0 - std::f64::consts::PI) * (r * r) as f64;
        assert!(
            (area as f64 - ideal).abs() / ideal < 0.01,
            "area {area} vs {ideal}"
        );
    }

    #[test]
    fn no_workarea_hints_leave_geometry_fallback() {
        let geoms = [Rect::new(0, 0, 800, 600)];
        assert_eq!(assign_workareas(&geoms, None, None), vec![Rect::default()]);
    }
}
