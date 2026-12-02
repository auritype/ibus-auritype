//! stderr 日志（由引擎进程转存）。级别取自 `AURI_PANEL_LOG`：debug / info / warn / error。

use std::sync::atomic::{AtomicU8, Ordering};

pub const DEBUG: u8 = 0;
pub const INFO: u8 = 1;
pub const WARN: u8 = 2;
pub const ERROR: u8 = 3;

static LEVEL: AtomicU8 = AtomicU8::new(WARN);

pub fn init() {
    let level = match std::env::var("AURI_PANEL_LOG").as_deref() {
        Ok("debug") => DEBUG,
        Ok("info") => INFO,
        Ok("error") => ERROR,
        _ => WARN,
    };
    LEVEL.store(level, Ordering::Relaxed);
}

pub fn enabled(level: u8) -> bool {
    level >= LEVEL.load(Ordering::Relaxed)
}

pub fn name(level: u8) -> &'static str {
    match level {
        DEBUG => "debug",
        INFO => "info",
        WARN => "warn",
        _ => "error",
    }
}

#[macro_export]
macro_rules! log_at {
    ($lvl:expr, $($arg:tt)*) => {
        if $crate::log::enabled($lvl) {
            eprintln!("auritype-panel[{}]: {}", $crate::log::name($lvl), format_args!($($arg)*));
        }
    };
}

#[macro_export]
macro_rules! debug { ($($arg:tt)*) => { $crate::log_at!($crate::log::DEBUG, $($arg)*) }; }
#[macro_export]
macro_rules! info { ($($arg:tt)*) => { $crate::log_at!($crate::log::INFO, $($arg)*) }; }
#[macro_export]
macro_rules! warn { ($($arg:tt)*) => { $crate::log_at!($crate::log::WARN, $($arg)*) }; }
#[macro_export]
macro_rules! error { ($($arg:tt)*) => { $crate::log_at!($crate::log::ERROR, $($arg)*) }; }
