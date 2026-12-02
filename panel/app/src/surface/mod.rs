//! 窗口后端：探测顺序 Wayland input-popup → Wayland layer-shell → X11（ui-native-panel.md §4）。

mod wl_layer;
mod wl_popup;
mod x11;

use std::os::fd::RawFd;

use auri_panel_geometry::{Monitor, Rect};
use auri_panel_proto::SurfaceKind;

use crate::render::Frame;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SurfaceEvent {
    /// 主键按下，窗口内设备像素坐标。
    Press { x: i32, y: i32 },
    /// 指针在窗口内移动（同一批事件只保留最后一个），窗口内设备像素坐标。
    Motion { x: i32, y: i32 },
    /// 指针离开窗口。
    Leave,
    /// 指针按在窗口内容以外。SymbolPad 用来关掉自己。
    Outside,
    /// 滚轮：`-1` 向上（上一页），`+1` 向下（下一页）。
    Scroll(i8),
    /// 显示器布局、工作区或缩放变化。
    DisplayChanged,
    /// 显示服务器连接断开；面板无法继续工作。
    Lost,
}

/// 显示服务器提供的缩放线索（display.rs 据此选择缩放来源）。
#[derive(Debug, Clone, Default, PartialEq)]
pub struct DisplayHints {
    /// X 资源 `Xft.dpi`；无 Mutter 时的缩放来源。
    pub xft_dpi: Option<f64>,
    /// 窗口管理器是 Mutter（GNOME Shell）：缩放与布局以 Mutter `DisplayConfig` 为准。
    pub mutter: bool,
}

#[derive(Debug)]
pub enum SurfaceError {
    Unsupported(&'static str),
    Backend(String),
}

impl std::fmt::Display for SurfaceError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            SurfaceError::Unsupported(why) => write!(f, "unsupported: {why}"),
            SurfaceError::Backend(e) => write!(f, "{e}"),
        }
    }
}

pub trait Surface {
    fn kind(&self) -> SurfaceKind;
    /// 是否支持逐像素 alpha（圆角与半透明背景）。
    fn transparent(&self) -> bool;
    /// 合成器会模糊窗口背后的内容（目前只有 KWin 的 blur 效果）。
    fn backdrop_blur(&self) -> bool {
        false
    }
    /// 当前显示器模型（窗口放置坐标空间）；scale 由 display.rs 写入。
    fn monitors(&mut self) -> Vec<Monitor>;
    fn hints(&mut self) -> DisplayHints;
    /// 根窗口坐标系下的指针位置；不可用时返回 `None`（ADR-0002 降级锚点）。
    fn pointer_root(&mut self) -> Option<(i32, i32)> {
        None
    }
    /// 放置并显示一帧；`rect` 为窗口放置坐标空间内的位置与尺寸。
    fn present(&mut self, rect: Rect, frame: Frame) -> Result<(), SurfaceError>;
    /// 组合串的辅助技术名称。空串恢复面板自己的名字。不写进宿主文本。
    fn set_composition_name(&mut self, _name: &str) {}
    fn hide(&mut self);
    /// SymbolPad 可见时抓住指针，使面板外的按下也能回到本进程。
    /// Wayland 没有对应事件，默认什么都不做。
    fn set_outside_dismiss(&mut self, _on: bool) {}
    fn fd(&self) -> RawFd;
    /// 处理已到达的事件（含连接内部已缓冲的事件）。
    fn dispatch(&mut self) -> Vec<SurfaceEvent>;
}

type Probe = fn() -> Result<Box<dyn Surface>, SurfaceError>;

pub fn probe() -> Result<Box<dyn Surface>, SurfaceError> {
    let chain: [(&str, Probe); 3] = [
        ("wayland-popup", wl_popup::probe),
        ("wayland-layer", wl_layer::probe),
        ("x11", x11::probe),
    ];
    let mut last = SurfaceError::Unsupported("no surface");
    for (name, p) in chain {
        match p() {
            Ok(s) => {
                crate::info!("surface: {name}");
                return Ok(s);
            }
            Err(e) => {
                crate::debug!("surface {name} unavailable: {e}");
                last = e;
            }
        }
    }
    Err(last)
}
