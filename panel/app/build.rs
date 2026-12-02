fn main() {
    // 面板把内置 TTF 注册进自己的 Fontconfig，需要直接链接这两个库。
    println!("cargo:rustc-link-lib=pangocairo-1.0");
    println!("cargo:rustc-link-lib=fontconfig");
}
