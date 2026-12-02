use super::{Surface, SurfaceError};

/// zwp_input_method_v2 + zwp_input_popup_surface_v2（wlroots / KDE）。
pub fn probe() -> Result<Box<dyn Surface>, SurfaceError> {
    Err(SurfaceError::Unsupported(
        "wayland input-popup backend not built",
    ))
}
