//! 渲染后端：探测顺序 Vulkan → Skia GL → Cairo（ui-native-panel.md §4）。

mod cairo;
mod skia_gl;
mod vulkan;

use auri_panel_proto::RendererKind;

use crate::layout::PanelLayout;
use crate::theme::Theme;

pub use self::cairo::{draw_symbol_pad, write_png, CairoRenderer};

/// 已栅格化的一帧：premultiplied ARGB32，本机字节序（小端即 BGRA）。
#[derive(Clone)]
pub struct Frame {
    pub width: u32,
    pub height: u32,
    pub stride: u32,
    pub data: Vec<u8>,
    /// 内容盒（设备像素）。阴影外边距使帧大于内容时原点非零；
    /// Surface 据此把指针输入限制在内容盒内。
    pub content_x: i32,
    pub content_y: i32,
    pub content_w: u32,
    pub content_h: u32,
    /// 内容盒圆角（设备像素）；Surface 据此裁出背景模糊区域。
    pub corner_radius: u32,
}

#[derive(Debug)]
pub enum RenderError {
    Unsupported(&'static str),
    Backend(String),
}

impl std::fmt::Display for RenderError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RenderError::Unsupported(why) => write!(f, "unsupported: {why}"),
            RenderError::Backend(e) => write!(f, "{e}"),
        }
    }
}

pub trait Renderer {
    fn kind(&self) -> RendererKind;
    /// `scale` 为设备像素 / 逻辑像素；`transparent` 为目标表面是否支持 alpha。
    fn draw(
        &mut self,
        layout: &PanelLayout,
        theme: &Theme,
        scale: f64,
        transparent: bool,
    ) -> Result<Frame, RenderError>;
}

type Probe = fn() -> Result<Box<dyn Renderer>, RenderError>;

pub fn probe() -> Result<Box<dyn Renderer>, RenderError> {
    let chain: [(&str, Probe); 3] = [
        ("vulkan", vulkan::probe),
        ("skia-gl", skia_gl::probe),
        ("cairo", self::cairo::probe),
    ];
    let mut last = RenderError::Unsupported("no renderer");
    for (name, p) in chain {
        match p() {
            Ok(r) => {
                crate::info!("renderer: {name}");
                return Ok(r);
            }
            Err(e) => {
                crate::debug!("renderer {name} unavailable: {e}");
                last = e;
            }
        }
    }
    Err(last)
}
