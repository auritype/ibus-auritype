//! 协议级合成器：确认面板在广告了 `zwlr_layer_shell_v1` 时选用 layer-shell，
//! 并且不请求键盘焦点。不代替 KDE / wlroots 实机。

use std::io::{BufRead, BufReader};
use std::os::fd::{AsRawFd, FromRawFd, IntoRawFd};
use std::os::unix::net::UnixDatagram;
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use auri_panel_proto::{
    decode, encode, Anchor, AnchorQuality, Badge, Candidate, CoordSpace, Msg, Rect, Show,
    SurfaceKind, VERSION,
};
use wayland_protocols_wlr::layer_shell::v1::server::{zwlr_layer_shell_v1, zwlr_layer_surface_v1};
use wayland_server::backend::ClientData;
use wayland_server::protocol::{
    wl_buffer, wl_callback, wl_compositor, wl_keyboard, wl_output, wl_pointer, wl_region, wl_seat,
    wl_shm, wl_shm_pool, wl_surface, wl_touch,
};
use wayland_server::{
    Client, DataInit, Dispatch, Display, DisplayHandle, GlobalDispatch, ListeningSocket, New,
    Resource, WEnum,
};

struct Shared {
    stop: AtomicBool,
    seen: Mutex<Seen>,
}

#[derive(Default)]
struct Seen {
    layer: Option<u32>,
    namespace: Option<String>,
    output: Option<String>,
    anchor: Option<u32>,
    exclusive: Option<i32>,
    keyboard: Option<u32>,
    margin: Option<(i32, i32)>,
    size: Option<(u32, u32)>,
    asked_keyboard: bool,
    acks: Vec<u32>,
    attaches: u32,
    painted: bool,
}

struct State {
    shared: Arc<Shared>,
    outputs: Vec<(String, wl_output::WlOutput)>,
}

#[derive(Clone)]
struct OutInfo {
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    name: &'static str,
}

struct PoolData {
    fd: std::os::fd::OwnedFd,
}

struct BufferData {
    fd: std::os::fd::OwnedFd,
    offset: i32,
    height: i32,
    stride: i32,
}

struct AppClient;

impl ClientData for AppClient {}

fn bits<T>(value: WEnum<T>) -> u32
where
    T: Copy + Into<u32>,
{
    match value {
        WEnum::Value(v) => v.into(),
        WEnum::Unknown(v) => v,
    }
}

fn serve(socket: ListeningSocket, shared: Arc<Shared>) {
    let mut display = Display::<State>::new().expect("display");
    let handle = display.handle();
    handle.create_global::<State, wl_compositor::WlCompositor, ()>(4, ());
    handle.create_global::<State, wl_shm::WlShm, ()>(1, ());
    handle.create_global::<State, wl_seat::WlSeat, ()>(5, ());
    handle.create_global::<State, zwlr_layer_shell_v1::ZwlrLayerShellV1, ()>(4, ());
    for info in [
        OutInfo {
            x: 0,
            y: 0,
            w: 1920,
            h: 1080,
            name: "HDMI-1",
        },
        OutInfo {
            x: 1920,
            y: 232,
            w: 1366,
            h: 768,
            name: "DP-1",
        },
    ] {
        handle.create_global::<State, wl_output::WlOutput, OutInfo>(4, info);
    }
    let mut state = State {
        shared: shared.clone(),
        outputs: Vec::new(),
    };
    while !shared.stop.load(Ordering::SeqCst) {
        while let Ok(Some(stream)) = socket.accept() {
            let _ = display.handle().insert_client(stream, Arc::new(AppClient));
        }
        let _ = display.dispatch_clients(&mut state);
        let _ = display.flush_clients();
        std::thread::sleep(Duration::from_millis(5));
    }
}

impl GlobalDispatch<wl_compositor::WlCompositor, ()> for State {
    fn bind(
        _: &mut Self,
        _: &DisplayHandle,
        _: &Client,
        resource: New<wl_compositor::WlCompositor>,
        _: &(),
        data_init: &mut DataInit<'_, Self>,
    ) {
        data_init.init(resource, ());
    }
}

impl Dispatch<wl_compositor::WlCompositor, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_compositor::WlCompositor,
        request: wl_compositor::Request,
        _: &(),
        _: &DisplayHandle,
        data_init: &mut DataInit<'_, Self>,
    ) {
        match request {
            wl_compositor::Request::CreateSurface { id } => {
                data_init.init(id, ());
            }
            wl_compositor::Request::CreateRegion { id } => {
                data_init.init(id, ());
            }
            _ => {}
        }
    }
}

impl GlobalDispatch<wl_shm::WlShm, ()> for State {
    fn bind(
        _: &mut Self,
        _: &DisplayHandle,
        _: &Client,
        resource: New<wl_shm::WlShm>,
        _: &(),
        data_init: &mut DataInit<'_, Self>,
    ) {
        let shm = data_init.init(resource, ());
        shm.format(wl_shm::Format::Argb8888);
    }
}

impl Dispatch<wl_shm::WlShm, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_shm::WlShm,
        request: wl_shm::Request,
        _: &(),
        _: &DisplayHandle,
        data_init: &mut DataInit<'_, Self>,
    ) {
        match request {
            wl_shm::Request::CreatePool { id, fd, .. } => {
                data_init.init(id, PoolData { fd });
            }
            _ => {}
        }
    }
}

impl GlobalDispatch<wl_seat::WlSeat, ()> for State {
    fn bind(
        _: &mut Self,
        _: &DisplayHandle,
        _: &Client,
        resource: New<wl_seat::WlSeat>,
        _: &(),
        data_init: &mut DataInit<'_, Self>,
    ) {
        let seat = data_init.init(resource, ());
        seat.capabilities(wl_seat::Capability::Pointer);
        seat.name("seat0".into());
    }
}

impl Dispatch<wl_seat::WlSeat, ()> for State {
    fn request(
        state: &mut Self,
        _: &Client,
        _: &wl_seat::WlSeat,
        request: wl_seat::Request,
        _: &(),
        _: &DisplayHandle,
        data_init: &mut DataInit<'_, Self>,
    ) {
        match request {
            wl_seat::Request::GetPointer { id } => {
                data_init.init(id, ());
            }
            wl_seat::Request::GetKeyboard { id } => {
                state.shared.seen.lock().expect("seen").asked_keyboard = true;
                data_init.init(id, ());
            }
            wl_seat::Request::GetTouch { id } => {
                data_init.init(id, ());
            }
            _ => {}
        }
    }
}

impl GlobalDispatch<wl_output::WlOutput, OutInfo> for State {
    fn bind(
        state: &mut Self,
        _: &DisplayHandle,
        _: &Client,
        resource: New<wl_output::WlOutput>,
        info: &OutInfo,
        data_init: &mut DataInit<'_, Self>,
    ) {
        let output = data_init.init(resource, ());
        output.geometry(
            info.x,
            info.y,
            500,
            300,
            wl_output::Subpixel::Unknown,
            "Auri".into(),
            "Test".into(),
            wl_output::Transform::Normal,
        );
        output.mode(wl_output::Mode::Current, info.w, info.h, 60_000);
        output.scale(1);
        output.name(info.name.into());
        output.done();
        state.outputs.push((info.name.to_string(), output));
    }
}

impl Dispatch<wl_output::WlOutput, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_output::WlOutput,
        _: wl_output::Request,
        _: &(),
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
    }
}

impl GlobalDispatch<zwlr_layer_shell_v1::ZwlrLayerShellV1, ()> for State {
    fn bind(
        _: &mut Self,
        _: &DisplayHandle,
        _: &Client,
        resource: New<zwlr_layer_shell_v1::ZwlrLayerShellV1>,
        _: &(),
        data_init: &mut DataInit<'_, Self>,
    ) {
        data_init.init(resource, ());
    }
}

impl Dispatch<zwlr_layer_shell_v1::ZwlrLayerShellV1, ()> for State {
    fn request(
        state: &mut Self,
        _: &Client,
        _: &zwlr_layer_shell_v1::ZwlrLayerShellV1,
        request: zwlr_layer_shell_v1::Request,
        _: &(),
        _: &DisplayHandle,
        data_init: &mut DataInit<'_, Self>,
    ) {
        match request {
            zwlr_layer_shell_v1::Request::GetLayerSurface {
                id,
                output,
                layer,
                namespace,
                ..
            } => {
                let layer_surface = data_init.init(id, ());
                let mut seen = state.shared.seen.lock().expect("seen");
                seen.layer = Some(bits(layer));
                seen.namespace = Some(namespace);
                if let Some(output) = output {
                    seen.output = state
                        .outputs
                        .iter()
                        .find(|(_, resource)| resource == &output)
                        .map(|(name, _)| name.clone());
                }
                drop(seen);
                layer_surface.configure(1, 0, 0);
            }
            zwlr_layer_shell_v1::Request::Destroy => {}
            _ => {}
        }
    }
}

impl Dispatch<zwlr_layer_surface_v1::ZwlrLayerSurfaceV1, ()> for State {
    fn request(
        state: &mut Self,
        _: &Client,
        _: &zwlr_layer_surface_v1::ZwlrLayerSurfaceV1,
        request: zwlr_layer_surface_v1::Request,
        _: &(),
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
        let mut seen = state.shared.seen.lock().expect("seen");
        match request {
            zwlr_layer_surface_v1::Request::SetAnchor { anchor } => {
                seen.anchor = match anchor {
                    WEnum::Value(anchor) => Some(anchor.bits()),
                    WEnum::Unknown(bits) => Some(bits),
                };
            }
            zwlr_layer_surface_v1::Request::SetExclusiveZone { zone } => {
                seen.exclusive = Some(zone);
            }
            zwlr_layer_surface_v1::Request::SetKeyboardInteractivity {
                keyboard_interactivity,
            } => {
                seen.keyboard = Some(bits(keyboard_interactivity));
            }
            zwlr_layer_surface_v1::Request::SetMargin { top, left, .. } => {
                seen.margin = Some((left, top));
            }
            zwlr_layer_surface_v1::Request::SetSize { width, height } => {
                seen.size = Some((width, height));
            }
            zwlr_layer_surface_v1::Request::AckConfigure { serial } => {
                seen.acks.push(serial);
            }
            _ => {}
        }
    }
}

impl Dispatch<wl_surface::WlSurface, ()> for State {
    fn request(
        state: &mut Self,
        _: &Client,
        _: &wl_surface::WlSurface,
        request: wl_surface::Request,
        _: &(),
        _: &DisplayHandle,
        data_init: &mut DataInit<'_, Self>,
    ) {
        match request {
            wl_surface::Request::Attach {
                buffer: Some(buffer),
                ..
            } => {
                let painted = buffer.data::<BufferData>().is_some_and(|data| {
                    let Ok(map) = (unsafe { memmap2::Mmap::map(&data.fd) }) else {
                        return false;
                    };
                    let start = data.offset.max(0) as usize;
                    let bytes =
                        (data.height.max(0) as usize).saturating_mul(data.stride.max(0) as usize);
                    let end = (start + bytes).min(map.len());
                    map[start..end]
                        .chunks(4)
                        .any(|px| px.len() == 4 && px[3] != 0)
                });
                let mut seen = state.shared.seen.lock().expect("seen");
                seen.attaches += 1;
                seen.painted |= painted;
                buffer.release();
            }
            wl_surface::Request::Frame { callback } => {
                let callback = data_init.init(callback, ());
                callback.done(0);
            }
            _ => {}
        }
    }
}

impl Dispatch<wl_region::WlRegion, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_region::WlRegion,
        _: wl_region::Request,
        _: &(),
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
    }
}

impl Dispatch<wl_shm_pool::WlShmPool, PoolData> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_shm_pool::WlShmPool,
        request: wl_shm_pool::Request,
        data: &PoolData,
        _: &DisplayHandle,
        data_init: &mut DataInit<'_, Self>,
    ) {
        if let wl_shm_pool::Request::CreateBuffer {
            id,
            offset,
            height,
            stride,
            ..
        } = request
        {
            let raw = unsafe { libc::dup(data.fd.as_raw_fd()) };
            assert!(raw >= 0, "dup shm pool");
            let fd = unsafe { std::os::fd::OwnedFd::from_raw_fd(raw) };
            data_init.init(
                id,
                BufferData {
                    fd,
                    offset,
                    height,
                    stride,
                },
            );
        }
    }
}

impl Dispatch<wl_buffer::WlBuffer, BufferData> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_buffer::WlBuffer,
        _: wl_buffer::Request,
        _: &BufferData,
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
    }
}

impl Dispatch<wl_pointer::WlPointer, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_pointer::WlPointer,
        _: wl_pointer::Request,
        _: &(),
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
    }
}

impl Dispatch<wl_keyboard::WlKeyboard, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_keyboard::WlKeyboard,
        _: wl_keyboard::Request,
        _: &(),
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
    }
}

impl Dispatch<wl_touch::WlTouch, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_touch::WlTouch,
        _: wl_touch::Request,
        _: &(),
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
    }
}

impl Dispatch<wl_callback::WlCallback, ()> for State {
    fn request(
        _: &mut Self,
        _: &Client,
        _: &wl_callback::WlCallback,
        _: wl_callback::Request,
        _: &(),
        _: &DisplayHandle,
        _: &mut DataInit<'_, Self>,
    ) {
    }
}

#[test]
fn layer_shell_panel_stays_off_the_keyboard() {
    let runtime = std::env::var("XDG_RUNTIME_DIR").expect("XDG_RUNTIME_DIR");
    let name = format!("auritype-ls-{}", std::process::id());
    let socket = ListeningSocket::bind(&name).expect("bind layer-shell socket");
    assert!(
        std::path::Path::new(&runtime).join(&name).exists(),
        "socket was not created in the runtime dir"
    );
    let shared = Arc::new(Shared {
        stop: AtomicBool::new(false),
        seen: Mutex::new(Seen::default()),
    });
    let server = {
        let shared = shared.clone();
        std::thread::spawn(move || serve(socket, shared))
    };

    let (parent, child_sock) = UnixDatagram::pair().expect("socketpair");
    let child_fd = child_sock.into_raw_fd();
    let mut command = Command::new(env!("CARGO_BIN_EXE_auritype-panel"));
    command
        .args(["--ipc-fd", "3"])
        .env("WAYLAND_DISPLAY", &name)
        .env("AURI_PANEL_LOG", "info")
        .env_remove("DISPLAY")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped());
    unsafe {
        command.pre_exec(move || {
            if libc::dup2(child_fd, 3) == -1 {
                return Err(std::io::Error::last_os_error());
            }
            if child_fd != 3 {
                libc::close(child_fd);
            }
            Ok(())
        });
    }
    let mut child = command.spawn().expect("spawn panel");
    let stderr = child.stderr.take().expect("stderr");
    let log = Arc::new(Mutex::new(String::new()));
    let reader = {
        let log = log.clone();
        std::thread::spawn(move || {
            let mut lines = BufReader::new(stderr);
            let mut line = String::new();
            while lines.read_line(&mut line).unwrap_or(0) > 0 {
                log.lock().expect("log").push_str(&line);
                line.clear();
            }
        })
    };

    let mut seq = 0u32;
    let send = |seq: &mut u32, msg: &Msg| {
        let frame = encode(msg, *seq).expect("frame");
        *seq += 1;
        parent.send(&frame).expect("send");
    };
    send(
        &mut seq,
        &Msg::Hello {
            proto_version: VERSION,
            bridge_pid: 0,
        },
    );
    parent
        .set_read_timeout(Some(Duration::from_secs(3)))
        .expect("timeout");
    let mut buf = [0u8; 8192];
    let surface_kind = loop {
        let n = parent.recv(&mut buf).expect("hello ack");
        match decode(&buf[..n]) {
            Ok((_, Msg::HelloAck { surface, .. })) => break surface,
            Ok(_) => continue,
            Err(e) => panic!("bad ack: {e}"),
        }
    };
    assert_eq!(surface_kind, SurfaceKind::WaylandLayer);
    let anchor = Msg::SetAnchor(Anchor {
        epoch: 1,
        rect: Rect {
            x: 2000,
            y: 400,
            w: 2,
            h: 20,
        },
        scale: 1.0,
        coord_space: CoordSpace::X11Root,
        quality: AnchorQuality::Composition,
    });
    let show = |frame: u64| {
        Msg::Show(Show {
            frame_id: frame,
            epoch: 1,
            highlight: 0,
            page: 0,
            page_count: 1,
            candidates: vec![Candidate {
                label: "1".into(),
                text: "江苏省".into(),
                reading: String::new(),
                badge: Badge::None,
            }],
            aux: None,
            preedit: None,
            aux_badge: Badge::None,
            edge: 0,
            suggestions: Default::default(),
        })
    };
    send(&mut seq, &anchor);
    send(&mut seq, &show(1));

    let start = Instant::now();
    let mut sent_second = false;
    let ready = loop {
        let seen = shared.seen.lock().expect("seen");
        if !sent_second && seen.attaches >= 1 && seen.painted {
            drop(seen);
            send(&mut seq, &show(2));
            sent_second = true;
            continue;
        }
        if sent_second && seen.attaches >= 2 {
            break true;
        }
        if start.elapsed() > Duration::from_secs(8) {
            break false;
        }
        drop(seen);
        let _ = parent.send(&encode(&Msg::Heartbeat, seq).expect("heartbeat"));
        seq += 1;
        std::thread::sleep(Duration::from_millis(20));
    };
    shared.stop.store(true, Ordering::SeqCst);
    let _ = child.kill();
    let _ = child.wait();
    let _ = server.join();
    let _ = reader.join();

    let text = log.lock().expect("log").clone();
    let seen = shared.seen.lock().expect("seen");
    assert!(
        ready,
        "panel did not present twice on layer-shell\n{text}\nacks={:?} attaches={} painted={}",
        seen.acks, seen.attaches, seen.painted
    );
    assert!(text.contains("surface: wayland-layer"), "{text}");
    assert!(!text.contains("surface: x11"), "{text}");
    assert_eq!(seen.layer, Some(zwlr_layer_shell_v1::Layer::Overlay as u32));
    assert_eq!(seen.namespace.as_deref(), Some("auritype-panel"));
    assert_eq!(seen.output.as_deref(), Some("DP-1"));
    assert_eq!(seen.anchor, Some(1 | 4), "top|left");
    assert_eq!(seen.exclusive, Some(-1));
    assert_eq!(seen.keyboard, Some(0));
    assert!(!seen.asked_keyboard);
    assert_eq!(
        seen.acks,
        vec![1],
        "a second frame must not ack the same configure"
    );
    assert!(seen.attaches >= 2, "attaches {}", seen.attaches);
    assert!(seen.painted, "shm buffer had no painted pixels");
    let (left, top) = seen.margin.expect("margin");
    assert!((0..1366).contains(&left), "left {left}");
    assert!((0..768).contains(&top), "top {top}");
    assert!(seen.size.is_some_and(|(w, h)| w > 0 && h > 0));
}
