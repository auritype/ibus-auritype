//! 候选面板内置字体：阿里巴巴普惠体 3.0 55 Regular，外加 GB18030-2022 L3 增补。
//!
//! 两份 TTF 家族名都是 `Alibaba PuHuiTi 3.0`。基础版覆盖常用字，L3 补扩展区。
//! 只注册进本进程的 Fontconfig，不写入系统字体目录。

use std::ffi::{c_void, CString};
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::Once;

/// Fontconfig / name ID 16 的家族名。
pub const FAMILY: &str = "Alibaba PuHuiTi 3.0";
/// 安装目录。基础版在前，L3 在后。
pub const FILES: &[&str] = &[
    "AlibabaPuHuiTi-3-55-Regular.ttf",
    "AlibabaPuHuiTi-3-55-Regular-L3.ttf",
];
const INSTALLED_DIR: &str = "/usr/share/auritype/fonts";

unsafe extern "C" {
    /// `config == NULL` 表示当前进程的 Fontconfig。
    fn FcConfigAppFontAddFile(config: *mut c_void, file: *const u8) -> i32;
    fn pango_cairo_font_map_new() -> *mut pango::ffi::PangoFontMap;
}

fn load_enabled() -> bool {
    // 测试进程默认不加载约 30MB 字库：多线程排版会卡在 Fontconfig。
    // 需要验证时：AURITYPE_LOAD_BUNDLED_FONT=1 cargo test -- --test-threads=1 gb18030
    if cfg!(test) {
        std::env::var_os("AURITYPE_LOAD_BUNDLED_FONT").is_some()
    } else {
        true
    }
}

/// 查找顺序：`AURITYPE_FONT_DIR` → 安装目录 → `panel/data/fonts`。
pub fn font_dir() -> Option<PathBuf> {
    if let Some(raw) = std::env::var_os("AURITYPE_FONT_DIR") {
        let dir = PathBuf::from(raw);
        if dir_has_base(&dir) {
            return Some(dir);
        }
    }
    let installed = PathBuf::from(INSTALLED_DIR);
    if dir_has_base(&installed) {
        return Some(installed);
    }
    let dev = Path::new(env!("CARGO_MANIFEST_DIR")).join("../data/fonts");
    if dir_has_base(&dev) {
        return Some(dev);
    }
    None
}

fn dir_has_base(dir: &Path) -> bool {
    dir.join(FILES[0]).is_file()
}

/// 新建 Cairo 字体图，然后把 TTF 加进当前 Fontconfig。
/// 顺序不能反：Pango 初始化会按磁盘配置重载，把事先加的应用字体丢掉。
pub fn new_font_map() -> pango::FontMap {
    let fontmap = unsafe { glib::translate::from_glib_full(pango_cairo_font_map_new()) };
    if load_enabled() {
        register_current();
    }
    fontmap
}

static REGISTERED: Once = Once::new();

fn register_current() {
    REGISTERED.call_once(register_current_once);
}

fn register_current_once() {
    let Some(dir) = font_dir() else {
        warn!(
            "bundled fonts missing ({}); set AURITYPE_FONT_DIR or install {INSTALLED_DIR}. CJK may render as boxes",
            FILES[0]
        );
        return;
    };
    for name in FILES {
        let path = dir.join(name);
        if !path.is_file() {
            warn!("bundled font file missing: {}", path.display());
            continue;
        }
        let Ok(c_path) = CString::new(path.as_os_str().as_bytes()) else {
            warn!("bundled font path is not a C string: {}", path.display());
            continue;
        };
        let ok =
            unsafe { FcConfigAppFontAddFile(std::ptr::null_mut(), c_path.as_ptr() as *const u8) };
        if ok == 0 {
            warn!("Fontconfig rejected bundled font {}", path.display());
            continue;
        }
        info!("candidate font: {} ({})", FAMILY, path.display());
    }
}
