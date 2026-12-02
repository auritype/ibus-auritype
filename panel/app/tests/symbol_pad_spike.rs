//! P0 Spike：PangoCairo 能否完整布局 SymbolPad 目标字形（不依赖窗口）。
//!
//! 验收：布局成功、像素宽高 > 0；不要求彩色 emoji（取决于系统字体）。
//! Composition / IBus 点击路径见 docs/architecture/symbol-input-panel.md。

use pango::prelude::FontMapExt;
use pango::FontDescription;
use pangocairo::FontMap;

fn layout_extent(text: &str) -> (i32, i32) {
    let fontmap = FontMap::default();
    let ctx = fontmap.create_context();
    let layout = pango::Layout::new(&ctx);
    let mut desc = FontDescription::from_string("Sans 18");
    desc.set_size(18 * pango::SCALE);
    layout.set_font_description(Some(&desc));
    layout.set_text(text);
    layout.pixel_size()
}

#[test]
fn spike_pangocairo_layouts_symbol_pad_samples() {
    let samples = [
        ("single_emoji", "😀"),
        ("zwj_family", "👨‍👩‍👧‍👦"),
        ("heart_vs", "❤️"),
        ("skin_tone", "👍🏽"),
        ("kaomoji", r"¯\_(ツ)_/¯"),
        ("math_italic", "𝑥"),
        ("greek", "αβγπΩ"),
        ("super_sub", "x²₃"),
        ("math_ops", "≤≥∈∪∑"),
    ];
    for (name, text) in samples {
        let (w, h) = layout_extent(text);
        assert!(
            w > 0 && h > 0,
            "{name}: expected positive extent for {text:?}, got {w}x{h}"
        );
    }
}
