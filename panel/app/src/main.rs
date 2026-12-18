//! auritype-panel —— 自绘候选面板进程（docs/architecture/ui-native-panel.md）。
//!
//! 用法：
//!   auritype-panel --ipc-fd 3                      由 Bridge 拉起（协议 v1，socketpair 子端）
//!   auritype-panel --demo [--anchor X,Y] [--size PX]   手动目测
//!   auritype-panel --render-png OUT [--size PX] [--scale S] [--scheme S] [--backdrop-blur]
//!                                                  离屏渲染，无需显示服务器
//!
//! 退出码见协议 §8：0 正常，2 参数错误，3 协议版本不符，4 无可用 Surface，5 无可用 Renderer。

#[macro_use]
mod log;
mod app;
mod bundled_font;
mod desktop;
mod display;
mod edge;
mod ipc;
mod layout;
mod mutter;
mod render;
mod surface;
mod symbol_pad;
mod theme;

use std::cell::RefCell;
use std::os::fd::FromRawFd;
use std::rc::Rc;
use std::time::Duration;

use auri_panel_proto::{
    Anchor, AnchorQuality, Badge, Candidate, CoordSpace, Msg, Rect, Show, Style,
};

use crate::app::{App, BREATH_FRAME_INTERVAL, FRAME_INTERVAL, SETTLE_POLL, WATCHDOG_INTERVAL};

#[derive(Default)]
struct Args {
    ipc_fd: Option<i32>,
    demo: bool,
    render_png: Option<std::path::PathBuf>,
    symbol_frame: Option<std::path::PathBuf>,
    anchor: (i32, i32),
    size: Option<f32>,
    scale: f64,
    scheme: theme::Scheme,
    backdrop_blur: bool,
    flipped: bool,
}

fn usage() -> i32 {
    eprintln!(
        "usage: auritype-panel --ipc-fd N | --demo [--anchor X,Y] [--size PX] \
         | --render-png OUT [--size PX] [--scale S] [--scheme light|dark|hc] \
         [--backdrop-blur] [--flipped]"
    );
    2
}

fn parse_args() -> Result<Args, ()> {
    let mut a = Args {
        anchor: (300, 300),
        scale: 1.0,
        ..Args::default()
    };
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--ipc-fd" => a.ipc_fd = Some(it.next().and_then(|v| v.parse().ok()).ok_or(())?),
            "--demo" => a.demo = true,
            "--render-png" => a.render_png = Some(it.next().ok_or(())?.into()),
            "--symbol-frame" => a.symbol_frame = Some(it.next().ok_or(())?.into()),
            "--anchor" => {
                let v = it.next().ok_or(())?;
                let (x, y) = v.split_once(',').ok_or(())?;
                a.anchor = (
                    x.trim().parse().map_err(|_| ())?,
                    y.trim().parse().map_err(|_| ())?,
                );
            }
            "--size" => a.size = Some(it.next().and_then(|v| v.parse().ok()).ok_or(())?),
            "--scale" => a.scale = it.next().and_then(|v| v.parse().ok()).ok_or(())?,
            "--scheme" => {
                a.scheme = match it.next().ok_or(())?.as_str() {
                    "light" => theme::Scheme::Light,
                    "dark" => theme::Scheme::Dark,
                    "hc" => theme::Scheme::HighContrast,
                    _ => return Err(()),
                }
            }
            "--backdrop-blur" => a.backdrop_blur = true,
            "--flipped" => a.flipped = true,
            "--version" => {
                println!(
                    "auritype-panel {} (panel protocol v{})",
                    env!("CARGO_PKG_VERSION"),
                    auri_panel_proto::VERSION
                );
                std::process::exit(0);
            }
            _ => return Err(()),
        }
    }
    let modes = a.ipc_fd.is_some() as u8 + a.demo as u8 + a.render_png.is_some() as u8;
    if modes != 1 {
        return Err(());
    }
    Ok(a)
}

fn demo_style(a: &Args) -> Style {
    Style {
        size: a.size.unwrap_or(Style::default().size),
        ..Style::default()
    }
}

fn demo_show() -> Show {
    let words = [
        "我爱北京大学",
        "我爱北京",
        "我爱背景",
        "我爱北大",
        "北京大学",
    ];
    Show {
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
        aux: Some("，这里一直是我向往的地方。".into()),
        preedit: Some(auri_panel_proto::Preedit {
            text: "wo'ai'beijing'daxue".into(),
            cursor: 19,
            dim_from: None,
            spans: vec![],
            hint: None,
        }),
        aux_badge: Badge::Cloud,
        edge: 0,
        suggestions: Default::default(),
    }
}

fn render_png(a: &Args, out: &std::path::Path) -> i32 {
    use render::Renderer as _;
    let style = demo_style(a);
    let fonts = layout::Fonts::from_style(&style, 1.0);
    let engine = layout::LayoutEngine::new();
    let mut r = render::CairoRenderer::default();
    let mut theme = theme::Theme::for_scheme(a.scheme, None, None);
    if a.backdrop_blur {
        theme = theme.over_blur();
    }
    if let Some(frame_path) = &a.symbol_frame {
        let bytes = match std::fs::read(frame_path) {
            Ok(b) => b,
            Err(e) => {
                error!("read symbol-frame failed: {e}");
                return 2;
            }
        };
        let pad = match auri_panel_proto::decode(&bytes) {
            Ok((_, Msg::ShowSymbolPad(p))) => p,
            Ok((_, other)) => {
                error!("expected ShowSymbolPad frame, got {other:?}");
                return 2;
            }
            Err(e) => {
                error!("decode symbol-frame failed: {e}");
                return 2;
            }
        };
        let l = symbol_pad::build_symbol_pad(&pad, &fonts, engine.context());
        return match render::draw_symbol_pad(&l, &theme, a.scale, true)
            .and_then(|f| render::write_png(&f, out))
        {
            Ok(()) => 0,
            Err(e) => {
                error!("render-png failed: {e}");
                5
            }
        };
    }
    let mut l = engine.build(&demo_show(), &fonts, (1200.0, 800.0));
    if a.flipped {
        l.face_anchor_above();
    }
    match r
        .draw(&l, &theme, a.scale, true)
        .and_then(|f| render::write_png(&f, out))
    {
        Ok(()) => 0,
        Err(e) => {
            error!("render-png failed: {e}");
            5
        }
    }
}

fn main() {
    std::process::exit(run());
}

/// 关闭从引擎进程继承的多余 fd（`posix_spawn` 不做 closefrom），只留 0/1/2 与 IPC fd。
fn close_inherited_fds(keep: Option<i32>) {
    let Ok(dir) = std::fs::read_dir("/proc/self/fd") else {
        return;
    };
    let fds: Vec<i32> = dir
        .filter_map(|e| e.ok()?.file_name().to_str()?.parse().ok())
        .filter(|&fd| fd > 2 && Some(fd) != keep)
        .collect();
    for fd in fds {
        // The directory handle itself shows up in the listing and is closed by now.
        if std::fs::read_link(format!("/proc/self/fd/{fd}")).is_err() {
            continue;
        }
        // SAFETY: nothing in this process has opened files yet, so every remaining
        // fd > 2 other than `keep` is inherited and owned by no one here.
        drop(unsafe { std::os::fd::OwnedFd::from_raw_fd(fd) });
    }
}

fn run() -> i32 {
    log::init();
    let Ok(args) = parse_args() else {
        return usage();
    };
    if args.ipc_fd.is_some() {
        close_inherited_fds(args.ipc_fd);
    }
    if let Some(out) = &args.render_png {
        return render_png(&args, out);
    }

    let surface = match surface::probe() {
        Ok(s) => s,
        Err(e) => {
            error!("no usable surface: {e}");
            return 4;
        }
    };
    let renderer = match render::probe() {
        Ok(r) => r,
        Err(e) => {
            error!("no usable renderer: {e}");
            return 5;
        }
    };
    let ipc = match args.ipc_fd {
        // SAFETY: the Bridge hands us a dedicated socketpair end as this fd and never reuses it.
        Some(fd) => match unsafe { ipc::Ipc::from_raw_fd(fd) } {
            Ok(i) => Some(i),
            Err(e) => {
                error!("bad --ipc-fd {fd}: {e}");
                return 2;
            }
        },
        None => None,
    };

    let app = Rc::new(RefCell::new(App::new(ipc, surface, renderer)));
    let main_loop = glib::MainLoop::new(None, false);
    let watchdog: Rc<RefCell<Option<glib::SourceId>>> = Rc::new(RefCell::new(None));
    let animator: Rc<RefCell<Option<glib::SourceId>>> = Rc::new(RefCell::new(None));
    let pulser: Rc<RefCell<Option<glib::SourceId>>> = Rc::new(RefCell::new(None));
    let settler: Rc<RefCell<Option<glib::SourceId>>> = Rc::new(RefCell::new(None));
    let holder: Rc<RefCell<Option<glib::SourceId>>> = Rc::new(RefCell::new(None));

    let animate: Rc<dyn Fn()> = {
        let app = app.clone();
        let animator = animator.clone();
        Rc::new(move || {
            let mut an = animator.borrow_mut();
            if app.borrow().animating() && an.is_none() {
                let app = app.clone();
                let animator_inner = animator.clone();
                *an = Some(glib::timeout_add_local(FRAME_INTERVAL, move || {
                    if app.borrow_mut().anim_tick() {
                        glib::ControlFlow::Continue
                    } else {
                        animator_inner.borrow_mut().take();
                        glib::ControlFlow::Break
                    }
                }));
            }
        })
    };

    let arm_hold: Rc<RefCell<Option<Rc<dyn Fn()>>>> = Rc::new(RefCell::new(None));
    {
        let slot = arm_hold.clone();
        let app = app.clone();
        let holder = holder.clone();
        let animate = animate.clone();
        let call = arm_hold.clone();
        *slot.borrow_mut() = Some(Rc::new(move || {
            let wait = app.borrow().edge_hold_wait();
            let mut timer = holder.borrow_mut();
            if wait.is_none() {
                if let Some(id) = timer.take() {
                    id.remove();
                }
                return;
            }
            if timer.is_some() {
                return;
            }
            let wait = wait
                .unwrap_or(Duration::from_millis(1))
                .max(Duration::from_millis(1));
            let app = app.clone();
            let holder_inner = holder.clone();
            let animate = animate.clone();
            let call = call.clone();
            *timer = Some(glib::timeout_add_local(wait, move || {
                let due = app.borrow_mut().edge_hold_due();
                if due {
                    animate();
                }
                // 先摘掉旧计时再改期。正在执行的 source 要等回调返回后再 drop。
                let old = holder_inner.borrow_mut().take();
                if let Some(arm) = call.borrow().clone() {
                    arm();
                }
                drop(old);
                glib::ControlFlow::Break
            }));
        }));
    }

    let pulse: Rc<dyn Fn()> = {
        let app = app.clone();
        let pulser = pulser.clone();
        Rc::new(move || {
            let mut p = pulser.borrow_mut();
            if app.borrow().breathing() && p.is_none() {
                let app = app.clone();
                let pulser_inner = pulser.clone();
                *p = Some(glib::timeout_add_local(BREATH_FRAME_INTERVAL, move || {
                    if app.borrow_mut().breath_tick() {
                        glib::ControlFlow::Continue
                    } else {
                        pulser_inner.borrow_mut().take();
                        glib::ControlFlow::Break
                    }
                }));
            }
        })
    };

    let settle = {
        let app = app.clone();
        let main_loop = main_loop.clone();
        let watchdog = watchdog.clone();
        let settler = settler.clone();
        let animate = animate.clone();
        let pulse = pulse.clone();
        let arm_hold = arm_hold.clone();
        Rc::new(move || -> glib::ControlFlow {
            app.borrow_mut().on_surface_events();
            if app.borrow_mut().take_mutter_request() {
                let app = app.clone();
                mutter::watch(move |state| app.borrow_mut().set_mutter(state));
            }
            let (visible, quit, settle_pending) = {
                let a = app.borrow();
                (a.visible(), a.quit_code(), a.settle_pending())
            };
            animate();
            pulse();
            if let Some(arm) = arm_hold.borrow().clone() {
                arm();
            }
            {
                let mut st = settler.borrow_mut();
                if settle_pending && st.is_none() {
                    let app = app.clone();
                    let settler_inner = settler.clone();
                    let animate = animate.clone();
                    *st = Some(glib::timeout_add_local(SETTLE_POLL, move || {
                        let more = app.borrow_mut().settle_tick();
                        animate();
                        if more {
                            glib::ControlFlow::Continue
                        } else {
                            settler_inner.borrow_mut().take();
                            glib::ControlFlow::Break
                        }
                    }));
                }
            }
            let mut wd = watchdog.borrow_mut();
            if visible && wd.is_none() {
                let app = app.clone();
                let watchdog_inner = watchdog.clone();
                *wd = Some(glib::timeout_add_local(WATCHDOG_INTERVAL, move || {
                    if app.borrow_mut().watchdog_tick() {
                        glib::ControlFlow::Continue
                    } else {
                        watchdog_inner.borrow_mut().take();
                        glib::ControlFlow::Break
                    }
                }));
            } else if !visible {
                if let Some(id) = wd.take() {
                    id.remove();
                }
            }
            if quit.is_some() {
                main_loop.quit();
                glib::ControlFlow::Break
            } else {
                glib::ControlFlow::Continue
            }
        })
    };

    if let Some(fd) = app.borrow().ipc_fd() {
        let app = app.clone();
        let settle = settle.clone();
        glib_unix::unix_fd_add_local(
            fd,
            glib::IOCondition::IN | glib::IOCondition::HUP | glib::IOCondition::ERR,
            move |_, _| {
                app.borrow_mut().on_ipc_readable();
                settle()
            },
        );
    }
    {
        let fd = app.borrow().surface_fd();
        let settle = settle.clone();
        glib_unix::unix_fd_add_local(
            fd,
            glib::IOCondition::IN | glib::IOCondition::HUP | glib::IOCondition::ERR,
            move |_, _| settle(),
        );
    }

    {
        let app = app.clone();
        let pulse = pulse.clone();
        desktop::watch(move |appearance| {
            app.borrow_mut().set_desktop(appearance);
            pulse();
        });
    }

    if args.demo {
        let mut a = app.borrow_mut();
        a.handle(Msg::SetStyle(demo_style(&args)));
        a.handle(Msg::SetAnchor(Anchor {
            epoch: 1,
            rect: Rect {
                x: args.anchor.0,
                y: args.anchor.1,
                w: 2,
                h: 20,
            },
            scale: 1.0,
            coord_space: CoordSpace::X11Root,
            quality: AnchorQuality::Composition,
        }));
        a.handle(Msg::Show(demo_show()));
    }
    settle();
    main_loop.run();
    let code = app.borrow().quit_code().unwrap_or(0);
    code
}
