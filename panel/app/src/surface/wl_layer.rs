//! `zwlr_layer_shell_v1` overlay（ADR-0006 非 GNOME）。
//!
//! 合成器广告了该全局对象才启用。Surface 为 overlay，不接收键盘焦点，
//! 用 TOP|LEFT 锚点与边距把 `present` 给出的根坐标窗口放到对应输出上。
//! 字体、绘制、会话锁和 `place` 不在这里改。没有该全局对象时探测失败，
//! 调用方继续走 XWayland。不实现 `zwp_input_popup_surface_v2`。
//!
//! 坐标与 `monitors()` 相同，是合成器全局逻辑像素。`display::apply` 在没有
//! Mutter、也没有 `Xft.dpi` 时会把 scale 写成 1，因此缓冲区与该矩形 1:1，
//! 不另乘 `wl_output.scale`。

use std::os::fd::{AsFd, AsRawFd, BorrowedFd, RawFd};

use auri_panel_geometry::{select_monitor, Monitor, Rect};
use auri_panel_proto::SurfaceKind;
use memmap2::MmapMut;
use rustix::event::{PollFd, PollFlags, Timespec};
use rustix::fs::MemfdFlags;
use wayland_client::protocol::{
    wl_buffer, wl_compositor, wl_output, wl_pointer, wl_region, wl_registry, wl_seat, wl_shm,
    wl_shm_pool, wl_surface,
};
use wayland_client::{Connection, Dispatch, EventQueue, Proxy, QueueHandle, WEnum};
use wayland_protocols::xdg::xdg_output::zv1::client::{zxdg_output_manager_v1, zxdg_output_v1};
use wayland_protocols_wlr::layer_shell::v1::client::{zwlr_layer_shell_v1, zwlr_layer_surface_v1};

use super::{DisplayHints, Surface, SurfaceError, SurfaceEvent};
use crate::render::Frame;

/// 不让合成器为了躲开其他 exclusive zone 再挪一次。`place` 已经做了工作区避让。
/// 角锚点加上显式尺寸时，-1 只表示「不要移动」，不会把窗口拉满整屏。
pub const EXCLUSIVE_ZONE: i32 = -1;

/// `zwlr_layer_surface_v1.keyboard_interactivity.none`：合成器不得把键盘焦点交给面板。
pub const KEYBOARD_NONE: u32 = 0;

const NAMESPACE: &str = "auritype-panel";
const BTN_LEFT: u32 = 0x110;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OutputBox {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LayerSpot {
    pub output: usize,
    pub left: i32,
    pub top: i32,
    pub width: i32,
    pub height: i32,
}

/// 根坐标矩形落到哪块输出上，以及相对该输出原点的边距。
/// 选屏与 `place` 相同：先看左上角落在哪块屏，否则取最近的屏。
pub fn spot(rect: Rect, outputs: &[OutputBox]) -> Option<LayerSpot> {
    if rect.w <= 0 || rect.h <= 0 || outputs.is_empty() {
        return None;
    }
    let monitors: Vec<Monitor> = outputs
        .iter()
        .map(|o| Monitor {
            geometry: Rect::new(o.x, o.y, o.w, o.h),
            workarea: Rect::default(),
            scale: 1.0,
            primary: false,
        })
        .collect();
    let index = select_monitor(&rect, &monitors)?;
    let origin = &outputs[index];
    Some(LayerSpot {
        output: index,
        left: rect.x - origin.x,
        top: rect.y - origin.y,
        width: rect.w,
        height: rect.h,
    })
}

struct Output {
    registry_name: u32,
    output: wl_output::WlOutput,
    xdg: Option<zxdg_output_v1::ZxdgOutputV1>,
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    logical: bool,
    done: bool,
    gx: i32,
    gy: i32,
    scale: i32,
    mode_w: i32,
    mode_h: i32,
    name: String,
    published: Option<Rect>,
}

struct XdgToken(wayland_client::backend::ObjectId);

struct Shell {
    surface: wl_surface::WlSurface,
    layer: zwlr_layer_surface_v1::ZwlrLayerSurfaceV1,
    output_id: wayland_client::backend::ObjectId,
}

struct Buffer {
    buffer: wl_buffer::WlBuffer,
    /// 池必须比缓冲区活得久，否则 shm 对象先被销毁。
    pool: wl_shm_pool::WlShmPool,
    map: MmapMut,
    width: i32,
    height: i32,
    busy: bool,
}

struct Wheel {
    value120: i32,
    discrete: i32,
    continuous: f64,
    saw_120: bool,
    saw_discrete: bool,
}

impl Wheel {
    fn take_step(&mut self) -> Option<i8> {
        let step = if self.saw_120 {
            self.value120.signum()
        } else if self.saw_discrete {
            self.discrete.signum()
        } else if self.continuous.abs() >= 1.0 {
            self.continuous.signum() as i32
        } else {
            0
        };
        *self = Wheel {
            value120: 0,
            discrete: 0,
            continuous: 0.0,
            saw_120: false,
            saw_discrete: false,
        };
        (step != 0).then_some(step as i8)
    }
}

struct LayerState {
    compositor: Option<wl_compositor::WlCompositor>,
    shm: Option<wl_shm::WlShm>,
    layer_shell: Option<zwlr_layer_shell_v1::ZwlrLayerShellV1>,
    xdg_output: Option<zxdg_output_manager_v1::ZxdgOutputManagerV1>,
    seat: Option<wl_seat::WlSeat>,
    pointer: Option<wl_pointer::WlPointer>,
    pointer_xy: (f64, f64),
    wheel: Wheel,
    outputs: Vec<Output>,
    shell: Option<Shell>,
    buffers: Vec<Buffer>,
    configured: Option<u32>,
    acked: Option<u32>,
    placed: Option<LayerSpot>,
    argb: bool,
    live: bool,
    lost: bool,
    events: Vec<SurfaceEvent>,
}

pub struct LayerSurface {
    conn: Connection,
    queue: EventQueue<LayerState>,
    state: LayerState,
}

pub fn probe() -> Result<Box<dyn Surface>, SurfaceError> {
    LayerSurface::connect().map(|s| Box::new(s) as Box<dyn Surface>)
}

fn be(e: impl std::fmt::Display) -> SurfaceError {
    SurfaceError::Backend(e.to_string())
}

fn ver(advertised: u32, max: u32) -> u32 {
    advertised.min(max).max(1)
}

fn split_dispatch(
    queue: &mut EventQueue<LayerState>,
    state: &mut LayerState,
) -> Result<(), SurfaceError> {
    queue.dispatch_pending(state).map_err(be)?;
    Ok(())
}

fn readable(fd: BorrowedFd<'_>) -> bool {
    let mut fds = [PollFd::new(&fd, PollFlags::IN)];
    let timeout = Timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    rustix::event::poll(&mut fds, Some(&timeout)).unwrap_or(0) > 0
}

fn drain(
    conn: &Connection,
    queue: &mut EventQueue<LayerState>,
    state: &mut LayerState,
) -> Result<(), SurfaceError> {
    loop {
        split_dispatch(queue, state)?;
        let Some(guard) = queue.prepare_read() else {
            continue;
        };
        queue.flush().map_err(be)?;
        if !readable(conn.as_fd()) {
            drop(guard);
            break;
        }
        if let Err(e) = guard.read() {
            state.lost = true;
            state.events.push(SurfaceEvent::Lost);
            return Err(be(e));
        }
    }
    Ok(())
}

impl Drop for Buffer {
    fn drop(&mut self) {
        self.buffer.destroy();
        self.pool.destroy();
    }
}

impl LayerSurface {
    fn connect() -> Result<Self, SurfaceError> {
        let conn = Connection::connect_to_env().map_err(be)?;
        let mut queue = conn.new_event_queue();
        let qh = queue.handle();
        let mut state = LayerState::new();
        let _registry = conn.display().get_registry(&qh, ());
        queue.roundtrip(&mut state).map_err(be)?;
        if state.layer_shell.is_none() {
            return Err(SurfaceError::Unsupported(
                "zwlr_layer_shell_v1 not advertised",
            ));
        }
        if state.compositor.is_none() || state.shm.is_none() {
            return Err(SurfaceError::Unsupported(
                "wayland compositor or wl_shm missing",
            ));
        }
        state.bind_xdg_outputs(&qh);
        queue.roundtrip(&mut state).map_err(be)?;
        state.fallback_geometry();
        if !state.argb {
            return Err(SurfaceError::Unsupported("wl_shm ARGB8888 missing"));
        }
        if !state.outputs.iter().any(|o| o.done && o.w > 0 && o.h > 0) {
            return Err(SurfaceError::Unsupported("no wl_output"));
        }
        state.events.clear();
        state.live = true;
        let names: Vec<&str> = state.outputs.iter().map(|o| o.name.as_str()).collect();
        crate::info!(
            "layer-shell: {} output(s) {:?}, keyboard interactivity none",
            state.outputs.len(),
            names
        );
        Ok(Self { conn, queue, state })
    }
}

impl LayerState {
    fn new() -> Self {
        Self {
            compositor: None,
            shm: None,
            layer_shell: None,
            xdg_output: None,
            seat: None,
            pointer: None,
            pointer_xy: (0.0, 0.0),
            wheel: Wheel {
                value120: 0,
                discrete: 0,
                continuous: 0.0,
                saw_120: false,
                saw_discrete: false,
            },
            outputs: Vec::new(),
            shell: None,
            buffers: Vec::new(),
            configured: None,
            acked: None,
            placed: None,
            argb: false,
            live: false,
            lost: false,
            events: Vec::new(),
        }
    }

    fn bind_xdg_outputs(&mut self, qh: &QueueHandle<Self>) {
        let Some(manager) = self.xdg_output.clone() else {
            return;
        };
        for output in &mut self.outputs {
            if output.xdg.is_some() {
                continue;
            }
            let token = XdgToken(output.output.id());
            output.xdg = Some(manager.get_xdg_output(&output.output, qh, token));
        }
    }

    fn fallback_geometry(&mut self) {
        for output in &mut self.outputs {
            if output.logical || output.mode_w <= 0 || output.mode_h <= 0 {
                continue;
            }
            let scale = output.scale.max(1);
            output.x = output.gx;
            output.y = output.gy;
            output.w = (output.mode_w / scale).max(1);
            output.h = (output.mode_h / scale).max(1);
            output.done = true;
        }
    }

    fn output_boxes(&self) -> Vec<OutputBox> {
        self.outputs
            .iter()
            .filter(|o| o.done && o.w > 0 && o.h > 0)
            .map(|o| OutputBox {
                x: o.x,
                y: o.y,
                w: o.w,
                h: o.h,
            })
            .collect()
    }

    fn note_geometry(&mut self, index: usize) {
        if !self.live {
            return;
        }
        let output = &mut self.outputs[index];
        if !(output.done && output.w > 0 && output.h > 0) {
            return;
        }
        let rect = Rect::new(output.x, output.y, output.w, output.h);
        if output.published == Some(rect) {
            return;
        }
        output.published = Some(rect);
        self.events.push(SurfaceEvent::DisplayChanged);
    }

    fn push_motion(&mut self, x: i32, y: i32) {
        let motion = SurfaceEvent::Motion { x, y };
        match self.events.last_mut() {
            Some(last @ SurfaceEvent::Motion { .. }) => *last = motion,
            _ => self.events.push(motion),
        }
    }

    fn unmap(&mut self) {
        if let Some(shell) = self.shell.take() {
            shell.layer.destroy();
            shell.surface.destroy();
        }
        self.configured = None;
        self.acked = None;
        self.placed = None;
    }

    fn ensure_shell(
        &mut self,
        qh: &QueueHandle<Self>,
        output: &wl_output::WlOutput,
    ) -> Result<(), SurfaceError> {
        if self
            .shell
            .as_ref()
            .is_some_and(|shell| shell.output_id == output.id())
        {
            return Ok(());
        }
        self.unmap();
        let compositor = self
            .compositor
            .clone()
            .ok_or(SurfaceError::Unsupported("wl_compositor missing"))?;
        let layer_shell = self.layer_shell.clone().ok_or(SurfaceError::Unsupported(
            "zwlr_layer_shell_v1 not advertised",
        ))?;
        let surface = compositor.create_surface(qh, ());
        let layer = layer_shell.get_layer_surface(
            &surface,
            Some(output),
            zwlr_layer_shell_v1::Layer::Overlay,
            NAMESPACE.to_string(),
            qh,
            (),
        );
        layer.set_anchor(zwlr_layer_surface_v1::Anchor::Top | zwlr_layer_surface_v1::Anchor::Left);
        layer.set_exclusive_zone(EXCLUSIVE_ZONE);
        debug_assert_eq!(
            zwlr_layer_surface_v1::KeyboardInteractivity::None as u32,
            KEYBOARD_NONE
        );
        layer.set_keyboard_interactivity(zwlr_layer_surface_v1::KeyboardInteractivity::None);
        self.configured = None;
        self.shell = Some(Shell {
            surface,
            layer,
            output_id: output.id(),
        });
        Ok(())
    }

    fn alloc_buffer(
        &mut self,
        qh: &QueueHandle<Self>,
        width: i32,
        height: i32,
    ) -> Result<usize, SurfaceError> {
        if let Some(index) = self
            .buffers
            .iter()
            .position(|b| !b.busy && b.width == width && b.height == height)
        {
            return Ok(index);
        }
        let shm = self
            .shm
            .clone()
            .ok_or(SurfaceError::Unsupported("wl_shm missing"))?;
        let stride = width
            .checked_mul(4)
            .ok_or_else(|| SurfaceError::Backend("buffer stride overflow".into()))?;
        let len = stride
            .checked_mul(height)
            .ok_or_else(|| SurfaceError::Backend("buffer length overflow".into()))?;
        let fd = rustix::fs::memfd_create(c"auritype-panel", MemfdFlags::CLOEXEC).map_err(be)?;
        rustix::fs::ftruncate(&fd, len as u64).map_err(be)?;
        let map = unsafe { MmapMut::map_mut(&fd) }.map_err(be)?;
        let pool = shm.create_pool(fd.as_fd(), len, qh, ());
        let buffer = pool.create_buffer(0, width, height, stride, wl_shm::Format::Argb8888, qh, ());
        self.buffers.push(Buffer {
            buffer,
            pool,
            map,
            width,
            height,
            busy: false,
        });
        Ok(self.buffers.len() - 1)
    }

    fn set_input(&mut self, qh: &QueueHandle<Self>, frame: &Frame) {
        let Some(compositor) = self.compositor.clone() else {
            return;
        };
        let Some(shell) = self.shell.as_ref() else {
            return;
        };
        let region = compositor.create_region(qh, ());
        let (x, y, w, h) = content_box(frame);
        region.add(x, y, w, h);
        shell.surface.set_input_region(Some(&region));
        region.destroy();
    }
}

impl Surface for LayerSurface {
    fn kind(&self) -> SurfaceKind {
        SurfaceKind::WaylandLayer
    }

    fn transparent(&self) -> bool {
        true
    }

    fn monitors(&mut self) -> Vec<Monitor> {
        let mut monitors: Vec<Monitor> = self
            .state
            .output_boxes()
            .into_iter()
            .map(|o| Monitor {
                geometry: Rect::new(o.x, o.y, o.w, o.h),
                workarea: Rect::default(),
                scale: 1.0,
                primary: false,
            })
            .collect();
        let primary = monitors
            .iter()
            .position(|m| m.geometry.x == 0 && m.geometry.y == 0)
            .unwrap_or(0);
        if let Some(primary) = monitors.get_mut(primary) {
            primary.primary = true;
        }
        monitors
    }

    fn hints(&mut self) -> DisplayHints {
        DisplayHints::default()
    }

    fn present(&mut self, rect: Rect, frame: Frame) -> Result<(), SurfaceError> {
        if self.state.lost {
            return Err(SurfaceError::Backend("wayland connection lost".into()));
        }
        drain(&self.conn, &mut self.queue, &mut self.state)?;
        let qh = self.queue.handle();
        let spot = spot(rect, &self.state.output_boxes())
            .ok_or(SurfaceError::Backend("no output for layer surface".into()))?;
        let output = self
            .state
            .outputs
            .iter()
            .filter(|o| o.done && o.w > 0 && o.h > 0)
            .nth(spot.output)
            .map(|o| o.output.clone())
            .ok_or_else(|| SurfaceError::Backend("output disappeared".into()))?;
        let reuse = self.state.placed == Some(spot)
            && self.state.acked.is_some()
            && self
                .state
                .shell
                .as_ref()
                .is_some_and(|shell| shell.output_id == output.id());
        // 尺寸变化必须先 commit set_size、等 configure、再 ack 才能挂新尺寸的 buffer。
        // 像素在这次往返之前写好，ack 之后立刻 attach，缩短中间那一帧空表面的时间。
        let index = self.state.alloc_buffer(&qh, spot.width, spot.height)?;
        copy_frame(
            &mut self.state.buffers[index].map,
            &frame,
            spot.width,
            spot.height,
        )?;
        if !reuse {
            self.state.ensure_shell(&qh, &output)?;
            {
                let shell = self
                    .state
                    .shell
                    .as_ref()
                    .ok_or_else(|| SurfaceError::Backend("layer surface missing".into()))?;
                shell.layer.set_margin(spot.top, 0, 0, spot.left);
                shell.layer.set_size(spot.width as u32, spot.height as u32);
            }
            self.state.set_input(&qh, &frame);
            let shell = self
                .state
                .shell
                .as_ref()
                .ok_or_else(|| SurfaceError::Backend("layer surface missing".into()))?;
            shell.surface.commit();
            self.queue.roundtrip(&mut self.state).map_err(be)?;
            let serial = self
                .state
                .configured
                .ok_or_else(|| SurfaceError::Backend("layer surface configure missing".into()))?;
            let shell = self
                .state
                .shell
                .as_ref()
                .ok_or_else(|| SurfaceError::Backend("layer surface closed".into()))?;
            if self.state.acked != Some(serial) {
                shell.layer.ack_configure(serial);
                self.state.acked = Some(serial);
            }
            self.state.placed = Some(spot);
        } else {
            self.state.set_input(&qh, &frame);
        }
        let shell = self
            .state
            .shell
            .as_ref()
            .ok_or_else(|| SurfaceError::Backend("layer surface closed".into()))?;
        let buffer = &self.state.buffers[index].buffer;
        shell.surface.attach(Some(buffer), 0, 0);
        if shell.surface.version() >= 4 {
            shell.surface.damage_buffer(0, 0, spot.width, spot.height);
        } else {
            shell.surface.damage(0, 0, spot.width, spot.height);
        }
        shell.surface.commit();
        self.state.buffers[index].busy = true;
        self.queue.flush().map_err(be)?;
        Ok(())
    }

    fn hide(&mut self) {
        self.state.unmap();
        let _ = self.queue.flush();
    }

    fn fd(&self) -> RawFd {
        self.conn.as_fd().as_raw_fd()
    }

    fn dispatch(&mut self) -> Vec<SurfaceEvent> {
        if self.state.lost {
            return std::mem::take(&mut self.state.events);
        }
        if let Err(e) = drain(&self.conn, &mut self.queue, &mut self.state) {
            crate::error!("layer-shell dispatch: {e}");
            if !self.state.lost {
                self.state.lost = true;
                self.state.events.push(SurfaceEvent::Lost);
            }
        }
        if let Some(step) = self.state.wheel.take_step() {
            self.state.events.push(SurfaceEvent::Scroll(step));
        }
        std::mem::take(&mut self.state.events)
    }
}

fn content_box(frame: &Frame) -> (i32, i32, i32, i32) {
    let w = frame.content_w.max(1) as i32;
    let h = frame.content_h.max(1) as i32;
    (frame.content_x, frame.content_y, w, h)
}

fn copy_frame(map: &mut [u8], frame: &Frame, width: i32, height: i32) -> Result<(), SurfaceError> {
    let width = width as usize;
    let height = height as usize;
    let row = width * 4;
    let stride = frame.stride as usize;
    if stride < row || frame.data.len() < stride.saturating_mul(height) {
        return Err(SurfaceError::Backend(
            "frame shorter than the layer buffer".into(),
        ));
    }
    if map.len() < row * height {
        return Err(SurfaceError::Backend(
            "shm buffer shorter than the frame".into(),
        ));
    }
    for y in 0..height {
        let src = y * stride;
        let dst = y * row;
        map[dst..dst + row].copy_from_slice(&frame.data[src..src + row]);
    }
    Ok(())
}

fn vertical(axis: WEnum<wl_pointer::Axis>) -> bool {
    matches!(axis.into_result(), Ok(wl_pointer::Axis::VerticalScroll))
}

impl Dispatch<wl_registry::WlRegistry, ()> for LayerState {
    fn event(
        state: &mut Self,
        registry: &wl_registry::WlRegistry,
        event: wl_registry::Event,
        _: &(),
        _: &Connection,
        qh: &QueueHandle<Self>,
    ) {
        let wl_registry::Event::Global {
            name,
            interface,
            version,
        } = event
        else {
            if let wl_registry::Event::GlobalRemove { name } = event {
                if let Some(index) = state
                    .outputs
                    .iter()
                    .position(|output| output.registry_name == name)
                {
                    let output = state.outputs.remove(index);
                    if state
                        .shell
                        .as_ref()
                        .is_some_and(|shell| shell.output_id == output.output.id())
                    {
                        state.unmap();
                    }
                    if let Some(xdg) = output.xdg {
                        xdg.destroy();
                    }
                    if output.output.version() >= 3 {
                        output.output.release();
                    }
                    if state.live {
                        state.events.push(SurfaceEvent::DisplayChanged);
                    }
                }
            }
            return;
        };
        match interface.as_str() {
            "wl_compositor" if state.compositor.is_none() => {
                state.compositor = Some(registry.bind(name, ver(version, 4), qh, ()));
            }
            "wl_shm" if state.shm.is_none() => {
                state.shm = Some(registry.bind(name, ver(version, 1), qh, ()));
            }
            "zwlr_layer_shell_v1" if state.layer_shell.is_none() => {
                state.layer_shell = Some(registry.bind(name, ver(version, 4), qh, ()));
            }
            "zxdg_output_manager_v1" if state.xdg_output.is_none() => {
                state.xdg_output = Some(registry.bind(name, ver(version, 3), qh, ()));
                state.bind_xdg_outputs(qh);
            }
            "wl_output" => {
                let output = registry.bind(name, ver(version, 4), qh, ());
                state.outputs.push(Output {
                    registry_name: name,
                    output,
                    xdg: None,
                    x: 0,
                    y: 0,
                    w: 0,
                    h: 0,
                    logical: false,
                    done: false,
                    gx: 0,
                    gy: 0,
                    scale: 1,
                    mode_w: 0,
                    mode_h: 0,
                    name: String::new(),
                    published: None,
                });
                state.bind_xdg_outputs(qh);
            }
            "wl_seat" if state.seat.is_none() => {
                state.seat = Some(registry.bind(name, ver(version, 8), qh, ()));
            }
            _ => {}
        }
    }
}

impl Dispatch<wl_output::WlOutput, ()> for LayerState {
    fn event(
        state: &mut Self,
        proxy: &wl_output::WlOutput,
        event: wl_output::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        let Some(index) = state.outputs.iter().position(|o| o.output == *proxy) else {
            return;
        };
        match event {
            wl_output::Event::Geometry { x, y, .. } => {
                let output = &mut state.outputs[index];
                output.gx = x;
                output.gy = y;
                if !output.logical {
                    output.x = x;
                    output.y = y;
                }
            }
            wl_output::Event::Mode { width, height, .. } => {
                let output = &mut state.outputs[index];
                output.mode_w = width;
                output.mode_h = height;
            }
            wl_output::Event::Scale { factor } => {
                state.outputs[index].scale = factor.max(1);
            }
            wl_output::Event::Name { name } => {
                state.outputs[index].name = name;
            }
            wl_output::Event::Done => {
                let output = &mut state.outputs[index];
                if !output.logical && output.mode_w > 0 && output.mode_h > 0 {
                    let scale = output.scale.max(1);
                    output.w = (output.mode_w / scale).max(1);
                    output.h = (output.mode_h / scale).max(1);
                }
                output.done = output.w > 0 && output.h > 0;
                state.note_geometry(index);
            }
            _ => {}
        }
    }
}

impl Dispatch<zxdg_output_v1::ZxdgOutputV1, XdgToken> for LayerState {
    fn event(
        state: &mut Self,
        _: &zxdg_output_v1::ZxdgOutputV1,
        event: zxdg_output_v1::Event,
        token: &XdgToken,
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        let Some(index) = state.outputs.iter().position(|o| o.output.id() == token.0) else {
            return;
        };
        match event {
            zxdg_output_v1::Event::LogicalPosition { x, y } => {
                let output = &mut state.outputs[index];
                output.logical = true;
                output.x = x;
                output.y = y;
            }
            zxdg_output_v1::Event::LogicalSize { width, height } => {
                let output = &mut state.outputs[index];
                output.logical = true;
                output.w = width.max(1);
                output.h = height.max(1);
                output.done = true;
                state.note_geometry(index);
            }
            zxdg_output_v1::Event::Name { name } => {
                if state.outputs[index].name.is_empty() {
                    state.outputs[index].name = name;
                }
            }
            _ => {}
        }
    }
}

impl Dispatch<wl_seat::WlSeat, ()> for LayerState {
    fn event(
        state: &mut Self,
        seat: &wl_seat::WlSeat,
        event: wl_seat::Event,
        _: &(),
        _: &Connection,
        qh: &QueueHandle<Self>,
    ) {
        if let wl_seat::Event::Capabilities { capabilities } = event {
            let caps = capabilities
                .into_result()
                .unwrap_or(wl_seat::Capability::empty());
            if caps.contains(wl_seat::Capability::Pointer) && state.pointer.is_none() {
                state.pointer = Some(seat.get_pointer(qh, ()));
            }
        }
    }
}

impl Dispatch<wl_pointer::WlPointer, ()> for LayerState {
    fn event(
        state: &mut Self,
        _: &wl_pointer::WlPointer,
        event: wl_pointer::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        match event {
            wl_pointer::Event::Enter {
                surface_x,
                surface_y,
                ..
            }
            | wl_pointer::Event::Motion {
                surface_x,
                surface_y,
                ..
            } => {
                state.pointer_xy = (surface_x, surface_y);
                state.push_motion(surface_x.round() as i32, surface_y.round() as i32);
            }
            wl_pointer::Event::Leave { .. } => state.events.push(SurfaceEvent::Leave),
            wl_pointer::Event::Button {
                button,
                state: button_state,
                ..
            } => {
                if button == BTN_LEFT
                    && matches!(
                        button_state.into_result(),
                        Ok(wl_pointer::ButtonState::Pressed)
                    )
                {
                    state.events.push(SurfaceEvent::Press {
                        x: state.pointer_xy.0.round() as i32,
                        y: state.pointer_xy.1.round() as i32,
                    });
                }
            }
            wl_pointer::Event::Axis { axis, value, .. } if vertical(axis) => {
                state.wheel.continuous += value;
            }
            wl_pointer::Event::AxisDiscrete { axis, discrete } if vertical(axis) => {
                state.wheel.saw_discrete = true;
                state.wheel.discrete += discrete;
            }
            wl_pointer::Event::AxisValue120 { axis, value120 } if vertical(axis) => {
                state.wheel.saw_120 = true;
                state.wheel.value120 += value120;
            }
            wl_pointer::Event::Frame => {
                if let Some(step) = state.wheel.take_step() {
                    state.events.push(SurfaceEvent::Scroll(step));
                }
            }
            _ => {}
        }
    }
}

impl Dispatch<wl_shm::WlShm, ()> for LayerState {
    fn event(
        state: &mut Self,
        _: &wl_shm::WlShm,
        event: wl_shm::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        if let wl_shm::Event::Format { format } = event {
            if matches!(format.into_result(), Ok(wl_shm::Format::Argb8888)) {
                state.argb = true;
            }
        }
    }
}

impl Dispatch<wl_buffer::WlBuffer, ()> for LayerState {
    fn event(
        state: &mut Self,
        proxy: &wl_buffer::WlBuffer,
        event: wl_buffer::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        if matches!(event, wl_buffer::Event::Release) {
            if let Some(buffer) = state.buffers.iter_mut().find(|b| b.buffer == *proxy) {
                buffer.busy = false;
            }
        }
    }
}

impl Dispatch<zwlr_layer_surface_v1::ZwlrLayerSurfaceV1, ()> for LayerState {
    fn event(
        state: &mut Self,
        proxy: &zwlr_layer_surface_v1::ZwlrLayerSurfaceV1,
        event: zwlr_layer_surface_v1::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        match event {
            zwlr_layer_surface_v1::Event::Configure { serial, .. } => {
                state.configured = Some(serial);
            }
            zwlr_layer_surface_v1::Event::Closed => {
                if state
                    .shell
                    .as_ref()
                    .is_some_and(|shell| shell.layer == *proxy)
                {
                    state.unmap();
                    if state.live {
                        state.events.push(SurfaceEvent::DisplayChanged);
                    }
                }
            }
            _ => {}
        }
    }
}

macro_rules! ignore {
    ($($iface:ty),+ $(,)?) => {$(
        impl Dispatch<$iface, ()> for LayerState {
            fn event(
                _: &mut Self,
                _: &$iface,
                _: <$iface as Proxy>::Event,
                _: &(),
                _: &Connection,
                _: &QueueHandle<Self>,
            ) {
            }
        }
    )+};
}

ignore!(
    wl_compositor::WlCompositor,
    wl_shm_pool::WlShmPool,
    wl_surface::WlSurface,
    wl_region::WlRegion,
    zwlr_layer_shell_v1::ZwlrLayerShellV1,
    zxdg_output_manager_v1::ZxdgOutputManagerV1,
);

#[cfg(test)]
mod tests {
    use super::*;

    fn dev() -> Vec<OutputBox> {
        vec![
            OutputBox {
                x: 0,
                y: 0,
                w: 1920,
                h: 1080,
            },
            OutputBox {
                x: 1920,
                y: 232,
                w: 1366,
                h: 768,
            },
        ]
    }

    #[test]
    fn top_left_margin_is_relative_to_the_output_origin() {
        let placed = spot(Rect::new(2000, 400, 384, 74), &dev()).unwrap();
        assert_eq!(
            placed,
            LayerSpot {
                output: 1,
                left: 80,
                top: 168,
                width: 384,
                height: 74,
            }
        );
        let primary = spot(Rect::new(12, 40, 100, 20), &dev()).unwrap();
        assert_eq!(primary.output, 0);
        assert_eq!((primary.left, primary.top), (12, 40));
    }

    #[test]
    fn offscreen_anchor_uses_the_nearest_output() {
        let placed = spot(Rect::new(4000, 100, 10, 10), &dev()).unwrap();
        assert_eq!(placed.output, 1);
        assert_eq!((placed.left, placed.top), (4000 - 1920, 100 - 232));
    }

    #[test]
    fn empty_outputs_have_no_spot() {
        assert!(spot(Rect::new(0, 0, 10, 10), &[]).is_none());
    }

    #[test]
    fn overlay_does_not_take_keyboard_focus() {
        assert_eq!(
            zwlr_layer_surface_v1::KeyboardInteractivity::None as u32,
            KEYBOARD_NONE
        );
        assert_eq!(EXCLUSIVE_ZONE, -1);
        let anchor = zwlr_layer_surface_v1::Anchor::Top | zwlr_layer_surface_v1::Anchor::Left;
        assert!(anchor.contains(zwlr_layer_surface_v1::Anchor::Top));
        assert!(anchor.contains(zwlr_layer_surface_v1::Anchor::Left));
        assert!(!anchor.contains(zwlr_layer_surface_v1::Anchor::Bottom));
        assert!(!anchor.contains(zwlr_layer_surface_v1::Anchor::Right));
    }

    #[test]
    fn gnome_without_the_global_does_not_claim_layer_shell() {
        if std::env::var_os("WAYLAND_DISPLAY").is_none() {
            return;
        }
        match probe() {
            Err(SurfaceError::Unsupported(why)) => {
                assert!(
                    why.contains("zwlr_layer_shell"),
                    "GNOME 46 should fail the probe before creating a surface: {why}"
                );
                if std::env::var_os("DISPLAY").is_some() {
                    let surface = super::super::probe().expect("x11 fallback");
                    assert_eq!(surface.kind(), SurfaceKind::X11);
                }
            }
            Ok(surface) => {
                assert_eq!(surface.kind(), SurfaceKind::WaylandLayer);
            }
            Err(other) => panic!("{other}"),
        }
    }
}
