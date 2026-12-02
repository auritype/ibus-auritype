//! 系统外观。深浅色、对比度、主题色走门户
//! `org.freedesktop.appearance`（xdg-desktop-portal Settings）。
//! 字号缩放和门户缺失时的深浅色回退仍读 GNOME 桌面设置。

use std::rc::Rc;

use gio::prelude::*;

use crate::theme::{Rgba, Scheme};

const APPEARANCE: &str = "org.freedesktop.appearance";

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DesktopAppearance {
    pub text_scale: f64,
    pub scheme: Scheme,
    /// 门户 `accent-color`。没有该键时为 `None`，选中行用内置声波蓝。
    pub accent: Option<Rgba>,
    /// GNOME `enable-animations` 且门户未要求 `reduced-motion`。
    pub animations: bool,
}

impl Default for DesktopAppearance {
    fn default() -> Self {
        Self {
            text_scale: 1.0,
            scheme: Scheme::Light,
            accent: None,
            animations: true,
        }
    }
}

struct GnomeSettings {
    text_scale: f64,
    scheme: Scheme,
    high_contrast: bool,
    animations: bool,
}

fn open_settings(schema_id: &str) -> Option<gio::Settings> {
    let source = gio::SettingsSchemaSource::default()?;
    let schema = source.lookup(schema_id, true)?;
    Some(gio::Settings::new_full(
        &schema,
        None::<&gio::SettingsBackend>,
        None,
    ))
}

fn read_gnome(iface: &gio::Settings, a11y: Option<&gio::Settings>) -> GnomeSettings {
    let text_scale = iface.get::<f64>("text-scaling-factor").clamp(0.5, 4.0);
    let high_contrast = a11y.is_some_and(|s| s.get::<bool>("high-contrast"));
    let scheme = match iface.get::<String>("color-scheme").as_str() {
        "prefer-dark" => Scheme::Dark,
        _ => Scheme::Light,
    };
    let has_key = iface
        .settings_schema()
        .is_some_and(|s| s.has_key("enable-animations"));
    let animations = !has_key || iface.get::<bool>("enable-animations");
    GnomeSettings {
        text_scale,
        scheme,
        high_contrast,
        animations,
    }
}

/// 门户 `color-scheme`：`1` 深色，`2` 浅色，`0` 或其它值表示无偏好。
pub(crate) fn scheme_from_portal(value: u32) -> Option<Scheme> {
    match value {
        1 => Some(Scheme::Dark),
        2 => Some(Scheme::Light),
        _ => None,
    }
}

/// 门户 `contrast`：`1` 为高对比度。
pub(crate) fn contrast_is_high(value: u32) -> bool {
    value == 1
}

/// 门户 `accent-color`：sRGB 三个分量，范围 0–1。
pub(crate) fn accent_from_components(r: f64, g: f64, b: f64) -> Option<Rgba> {
    if [r, g, b].iter().any(|c| !c.is_finite()) {
        return None;
    }
    let clamp = |c: f64| c.clamp(0.0, 1.0);
    Some(Rgba {
        r: clamp(r),
        g: clamp(g),
        b: clamp(b),
        a: 1.0,
    })
}

fn setting_value(body: &glib::Variant) -> Option<glib::Variant> {
    let child = if body.n_children() == 1 {
        body.child_value(0)
    } else {
        body.clone()
    };
    child.get::<glib::Variant>().or(Some(child))
}

fn read_one(proxy: &gio::DBusProxy, key: &str) -> Option<glib::Variant> {
    let params = glib::Variant::tuple_from_iter([APPEARANCE.to_variant(), key.to_variant()]);
    let body = proxy
        .call_sync(
            "ReadOne",
            Some(&params),
            gio::DBusCallFlags::NONE,
            200,
            None::<&gio::Cancellable>,
        )
        .ok()?;
    setting_value(&body)
}

struct PortalView {
    scheme: Option<Scheme>,
    high_contrast: bool,
    accent: Option<Rgba>,
    /// 门户 `reduced-motion`：`1` 为减少动效。旧门户没有该键。
    reduced_motion: bool,
}

fn read_portal(proxy: &gio::DBusProxy) -> PortalView {
    let scheme = read_one(proxy, "color-scheme")
        .and_then(|v| v.get::<u32>())
        .and_then(scheme_from_portal);
    let high_contrast = read_one(proxy, "contrast")
        .and_then(|v| v.get::<u32>())
        .is_some_and(contrast_is_high);
    let accent = read_one(proxy, "accent-color").and_then(|v| {
        let (r, g, b) = v.get::<(f64, f64, f64)>()?;
        accent_from_components(r, g, b)
    });
    let reduced_motion = read_one(proxy, "reduced-motion").and_then(|v| v.get::<u32>()) == Some(1);
    PortalView {
        scheme,
        high_contrast,
        accent,
        reduced_motion,
    }
}

fn merge(gnome: GnomeSettings, portal: Option<PortalView>) -> DesktopAppearance {
    let (portal_scheme, portal_high, accent, reduced_motion) = match portal {
        Some(p) => (p.scheme, p.high_contrast, p.accent, p.reduced_motion),
        None => (None, false, None, false),
    };
    let high = portal_high || gnome.high_contrast;
    let scheme = if high {
        Scheme::HighContrast
    } else {
        portal_scheme.unwrap_or(gnome.scheme)
    };
    DesktopAppearance {
        text_scale: gnome.text_scale,
        scheme,
        accent: if high { None } else { accent },
        animations: gnome.animations && !reduced_motion,
    }
}

fn open_portal() -> Option<gio::DBusProxy> {
    gio::DBusProxy::for_bus_sync(
        gio::BusType::Session,
        gio::DBusProxyFlags::NONE,
        None,
        "org.freedesktop.portal.Desktop",
        "/org/freedesktop/portal/desktop",
        "org.freedesktop.portal.Settings",
        None::<&gio::Cancellable>,
    )
    .ok()
}

/// 订阅外观。首次与每次变更都回调。两边都没有时保持浅色、无主题色。
pub fn watch(on_change: impl Fn(DesktopAppearance) + 'static) {
    let gnome = open_settings("org.gnome.desktop.interface");
    let a11y = open_settings("org.gnome.desktop.a11y.interface");
    let portal = open_portal();
    if gnome.is_none() && portal.is_none() {
        crate::info!("desktop settings unavailable; using light theme, text scale 1.0");
        return;
    }
    let on_change: Rc<dyn Fn(DesktopAppearance)> = Rc::new(on_change);
    let emit = {
        let gnome = gnome.clone();
        let a11y = a11y.clone();
        let portal = portal.clone();
        let on_change = on_change.clone();
        Rc::new(move || {
            let gnome = gnome
                .as_ref()
                .map(|iface| read_gnome(iface, a11y.as_ref()))
                .unwrap_or(GnomeSettings {
                    text_scale: 1.0,
                    scheme: Scheme::Light,
                    high_contrast: false,
                    animations: true,
                });
            let portal = portal.as_ref().map(read_portal);
            let appearance = merge(gnome, portal);
            crate::debug!("desktop appearance: {appearance:?}");
            on_change(appearance);
        }) as Rc<dyn Fn()>
    };
    emit();
    if let Some(iface) = gnome {
        for key in ["text-scaling-factor", "color-scheme", "enable-animations"] {
            let emit = emit.clone();
            iface.connect_changed(Some(key), move |_, _| emit());
        }
        Box::leak(Box::new(iface));
    }
    if let Some(a11y) = a11y {
        let emit = emit.clone();
        a11y.connect_changed(Some("high-contrast"), move |_, _| emit());
        Box::leak(Box::new(a11y));
    }
    if let Some(portal) = portal {
        let emit = emit.clone();
        portal.connect_local("g-signal", false, move |args| {
            let name = args
                .get(2)
                .and_then(|v| v.get::<String>().ok())
                .unwrap_or_default();
            if name != "SettingChanged" {
                return None;
            }
            let params = args.get(3).and_then(|v| v.get::<glib::Variant>().ok());
            let namespace = params
                .as_ref()
                .map(|p| p.child_value(0).get::<String>().unwrap_or_default());
            if namespace.as_deref() == Some(APPEARANCE) {
                emit();
            }
            None
        });
        Box::leak(Box::new(portal));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn portal_scheme_and_contrast() {
        assert_eq!(scheme_from_portal(1), Some(Scheme::Dark));
        assert_eq!(scheme_from_portal(2), Some(Scheme::Light));
        assert_eq!(scheme_from_portal(0), None);
        assert!(contrast_is_high(1));
        assert!(!contrast_is_high(0));
    }

    #[test]
    fn accent_components_are_clamped_srgb() {
        let c = accent_from_components(1.4, -0.2, 0.5).unwrap();
        assert_eq!((c.r, c.g, c.b), (1.0, 0.0, 0.5));
        assert!(accent_from_components(f64::NAN, 0.0, 0.0).is_none());
    }

    #[test]
    fn high_contrast_drops_accent_and_portal_scheme_wins() {
        let gnome = GnomeSettings {
            text_scale: 1.25,
            scheme: Scheme::Light,
            high_contrast: false,
            animations: true,
        };
        let yellow = Rgba::rgb(0xF5C211);
        let merged = merge(
            gnome,
            Some(PortalView {
                scheme: Some(Scheme::Dark),
                high_contrast: false,
                accent: Some(yellow),
                reduced_motion: false,
            }),
        );
        assert_eq!(merged.scheme, Scheme::Dark);
        assert_eq!(merged.accent, Some(yellow));
        assert!((merged.text_scale - 1.25).abs() < 1e-9);
        assert!(merged.animations);

        let gnome = GnomeSettings {
            text_scale: 1.0,
            scheme: Scheme::Dark,
            high_contrast: true,
            animations: true,
        };
        let merged = merge(
            gnome,
            Some(PortalView {
                scheme: Some(Scheme::Light),
                high_contrast: false,
                accent: Some(yellow),
                reduced_motion: false,
            }),
        );
        assert_eq!(merged.scheme, Scheme::HighContrast);
        assert_eq!(merged.accent, None);
    }

    #[test]
    fn either_desktop_switch_turns_animations_off() {
        let gnome = |animations| GnomeSettings {
            text_scale: 1.0,
            scheme: Scheme::Light,
            high_contrast: false,
            animations,
        };
        let portal = |reduced_motion| PortalView {
            scheme: None,
            high_contrast: false,
            accent: None,
            reduced_motion,
        };
        assert!(merge(gnome(true), None).animations);
        assert!(!merge(gnome(false), None).animations);
        assert!(!merge(gnome(true), Some(portal(true))).animations);
        assert!(merge(gnome(true), Some(portal(false))).animations);
    }

    #[test]
    fn live_portal_values_decode_when_the_bus_has_them() {
        let Some(proxy) = open_portal() else { return };
        let view = read_portal(&proxy);
        if let Some(raw) = read_one(&proxy, "color-scheme") {
            let value = raw.get::<u32>();
            assert!(value.is_some(), "color-scheme variant {}", raw.type_());
            assert_eq!(view.scheme, value.and_then(scheme_from_portal));
        }
        if let Some(raw) = read_one(&proxy, "contrast") {
            assert!(
                raw.get::<u32>().is_some(),
                "contrast variant {}",
                raw.type_()
            );
        }
        if let Some(raw) = read_one(&proxy, "accent-color") {
            assert!(
                view.accent.is_some(),
                "accent-color variant {}",
                raw.type_()
            );
        }
    }
}
