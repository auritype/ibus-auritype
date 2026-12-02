//! Mutter `org.gnome.Mutter.DisplayConfig`：逻辑显示器布局与缩放（ui-native-panel.md §5、§6.3）。

use std::rc::Rc;

use auri_panel_geometry::Rect;

use crate::display::{MutterMonitor, MutterState};

const NAME: &str = "org.gnome.Mutter.DisplayConfig";
const PATH: &str = "/org/gnome/Mutter/DisplayConfig";
const STATE_TYPE: &str = "(ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv})";
const CALL_TIMEOUT_MS: i32 = 1000;
const LAYOUT_LOGICAL: u32 = 1;

fn lookup<T: glib::variant::FromVariant>(asv: &glib::Variant, key: &str) -> Option<T> {
    glib::VariantDict::new(Some(asv))
        .lookup_value(key, None)?
        .get()
}

/// 解析 `GetCurrentState` 回复；布局尺寸 = 当前模式尺寸（旋转 90°/270° 交换宽高），
/// logical 模式再除以该屏 scale。
pub fn parse_current_state(v: &glib::Variant) -> Option<MutterState> {
    if v.n_children() != 4 {
        return None;
    }
    let logical_layout = lookup::<u32>(&v.child_value(3), "layout-mode") == Some(LAYOUT_LOGICAL);

    let mut modes: Vec<(String, i32, i32)> = Vec::new();
    for m in v.child_value(1).iter() {
        let Some(connector) = m.child_value(0).child_value(0).str().map(str::to_owned) else {
            continue;
        };
        let current = m
            .child_value(1)
            .iter()
            .find(|mode| lookup::<bool>(&mode.child_value(6), "is-current") == Some(true));
        if let Some(mode) = current {
            if let (Some(w), Some(h)) = (
                mode.child_value(1).get::<i32>(),
                mode.child_value(2).get::<i32>(),
            ) {
                modes.push((connector, w, h));
            }
        }
    }

    let mut monitors = Vec::new();
    for lm in v.child_value(2).iter() {
        let (Some(x), Some(y), Some(scale), Some(transform)) = (
            lm.child_value(0).get::<i32>(),
            lm.child_value(1).get::<i32>(),
            lm.child_value(2).get::<f64>(),
            lm.child_value(3).get::<u32>(),
        ) else {
            continue;
        };
        let connector = lm
            .child_value(5)
            .iter()
            .next()
            .and_then(|spec| spec.child_value(0).str().map(str::to_owned));
        let Some(&(_, w, h)) = connector.and_then(|c| modes.iter().find(|m| m.0 == c)) else {
            continue;
        };
        let (w, h) = if transform % 2 == 1 { (h, w) } else { (w, h) };
        let (w, h) = if logical_layout && scale > 0.0 {
            (
                (w as f64 / scale).round() as i32,
                (h as f64 / scale).round() as i32,
            )
        } else {
            (w, h)
        };
        monitors.push(MutterMonitor {
            layout: Rect::new(x, y, w, h),
            scale,
        });
    }
    Some(MutterState {
        logical_layout,
        monitors,
    })
}

fn query(conn: &gio::DBusConnection, on_state: Rc<dyn Fn(Option<MutterState>)>) {
    conn.call(
        Some(NAME),
        PATH,
        NAME,
        "GetCurrentState",
        None,
        glib::VariantTy::new(STATE_TYPE).ok(),
        gio::DBusCallFlags::NONE,
        CALL_TIMEOUT_MS,
        None::<&gio::Cancellable>,
        move |res| match res {
            Ok(v) => {
                let state = parse_current_state(&v);
                crate::debug!("mutter display state: {state:?}");
                on_state(state)
            }
            Err(e) => {
                crate::warn!("mutter GetCurrentState failed: {e}");
                on_state(None)
            }
        },
    );
}

/// 查询一次并订阅 `MonitorsChanged`；每次得到新状态（失败为 `None`）都回调 `on_state`。
pub fn watch(on_state: impl Fn(Option<MutterState>) + 'static) {
    let on_state: Rc<dyn Fn(Option<MutterState>)> = Rc::new(on_state);
    gio::bus_get(
        gio::BusType::Session,
        None::<&gio::Cancellable>,
        move |res| {
            let conn = match res {
                Ok(c) => c,
                Err(e) => {
                    crate::warn!("session bus unavailable, mutter display config ignored: {e}");
                    return;
                }
            };
            let subscription = {
                let conn = conn.clone();
                let on_state = on_state.clone();
                conn.clone().subscribe_to_signal(
                    Some(NAME),
                    Some(NAME),
                    Some("MonitorsChanged"),
                    Some(PATH),
                    None,
                    gio::DBusSignalFlags::NONE,
                    move |_| query(&conn, on_state.clone()),
                )
            };
            // 订阅随进程存活。
            Box::leak(Box::new(subscription));
            query(&conn, on_state);
        },
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(text: &str) -> Option<MutterState> {
        let v = glib::Variant::parse(glib::VariantTy::new(STATE_TYPE).ok(), text)
            .expect("valid GVariant text");
        parse_current_state(&v)
    }

    #[test]
    fn parses_dev_machine_physical_layout() {
        // 开发机 GNOME 46 实测（裁剪非当前模式）。
        let s = state(
            "(uint32 1, [(('DP-1', 'LEN', 'LEN LI1963wA', '0x0000e58c'), \
               [('1366x768@59.790', 1366, 768, 59.79, 1.0, [1.0], {'is-current': <true>}), \
                ('1024x768@60.004', 1024, 768, 60.0, 1.0, [1.0], {})], {}), \
              (('HDMI-1', 'PHL', 'PHL 243V7', '0x0000a554'), \
               [('1920x1080@60.000', 1920, 1080, 60.0, 1.0, [1.0, 2.0], {'is-current': <true>})], {})], \
             [(0, 0, 1.0, uint32 0, true, [('HDMI-1', 'PHL', 'PHL 243V7', '0x0000a554')], @a{sv} {}), \
              (1920, 232, 1.0, 0, false, [('DP-1', 'LEN', 'LEN LI1963wA', '0x0000e58c')], {})], \
             {'renderer': <'native'>, 'layout-mode': <uint32 2>, 'legacy-ui-scaling-factor': <1>})",
        )
        .unwrap();
        assert!(!s.logical_layout);
        assert_eq!(
            s.monitors,
            vec![
                MutterMonitor {
                    layout: Rect::new(0, 0, 1920, 1080),
                    scale: 1.0
                },
                MutterMonitor {
                    layout: Rect::new(1920, 232, 1366, 768),
                    scale: 1.0
                },
            ]
        );
    }

    #[test]
    fn logical_layout_divides_by_scale_and_rotation_swaps() {
        let s = state(
            "(uint32 7, [(('eDP-1', 'BOE', 'x', '0'), \
               [('2880x1800@60', 2880, 1800, 60.0, 2.0, [1.0, 2.0], {'is-current': <true>})], {}), \
              (('DP-2', 'DEL', 'y', '1'), \
               [('2560x1440@60', 2560, 1440, 60.0, 1.0, [1.0], {'is-current': <true>})], {})], \
             [(0, 0, 1.5, uint32 0, true, [('eDP-1', 'BOE', 'x', '0')], @a{sv} {}), \
              (1920, 0, 1.0, 1, false, [('DP-2', 'DEL', 'y', '1')], {})], \
             {'layout-mode': <uint32 1>})",
        )
        .unwrap();
        assert!(s.logical_layout);
        assert_eq!(
            s.monitors[0],
            MutterMonitor {
                layout: Rect::new(0, 0, 1920, 1200),
                scale: 1.5
            }
        );
        assert_eq!(
            s.monitors[1],
            MutterMonitor {
                layout: Rect::new(1920, 0, 1440, 2560),
                scale: 1.0
            }
        );
    }

    #[test]
    fn monitors_without_current_mode_are_skipped() {
        let s = state(
            "(uint32 1, [(('DP-1', 'a', 'b', 'c'), [('800x600', 800, 600, 60.0, 1.0, [1.0], {})], {})], \
             [(0, 0, 1.0, uint32 0, true, [('DP-1', 'a', 'b', 'c')], @a{sv} {})], @a{sv} {})",
        )
        .unwrap();
        assert!(s.monitors.is_empty());
        assert!(!s.logical_layout);
    }
}
