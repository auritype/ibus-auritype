//! auri-panel-proto —— 候选面板协议 v1 的消息类型与编解码。
//!
//! 线格式的唯一权威是 `docs/specs/protocols/panel-protocol.md`。本 crate 不依赖任何
//! 平台或 IME 框架；Bridge 与面板两端共用。

mod codec;

pub use codec::{decode, encode, DecodeError};

pub const MAGIC: u32 = 0x4E50_5541;
pub const VERSION: u16 = 1;
pub const HEADER_LEN: usize = 16;
pub const MAX_FRAME: usize = 65_536;

pub const SIZE_MIN: f32 = 8.0;
pub const SIZE_MAX: f32 = 72.0;
pub const WEIGHT_MIN: u16 = 100;
pub const WEIGHT_MAX: u16 = 900;
pub const LINE_HEIGHT_MIN: f32 = 1.0;
pub const LINE_HEIGHT_MAX: f32 = 3.0;
pub const LETTER_SPACING_MIN: f32 = -2.0;
pub const LETTER_SPACING_MAX: f32 = 10.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum CoordSpace {
    Logical = 0,
    X11Root = 1,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum AnchorQuality {
    Composition = 0,
    Caret = 1,
    None = 2,
    /// 焦点窗口表面内的降级点。不是组合锁，同一 epoch 可被一次 Composition 替换。
    Window = 3,
}

/// 线格式保留。面板忽略该值，只做横排。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Orientation {
    Horizontal = 0,
    Vertical = 1,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Badge {
    None = 0,
    Cloud = 1,
    Neural = 2,
    User = 3,
}

impl Badge {
    pub fn from_u8(v: u8) -> Self {
        match v {
            1 => Badge::Cloud,
            2 => Badge::Neural,
            3 => Badge::User,
            _ => Badge::None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum RendererKind {
    Cairo = 0,
    SkiaGl = 1,
    Vulkan = 2,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum SurfaceKind {
    X11 = 0,
    WaylandPopup = 1,
    WaylandLayer = 2,
}

/// 候选面板里的低频工具动作。由 Bridge 执行平台相关行为，面板不直接拉起外部程序。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum PanelAction {
    /// 打开 AuriType SymbolPad（Open 语义，非 Toggle）。历史线格式名 OpenEmoji。
    OpenEmoji = 0,
    OpenPreferences = 1,
}

/// SymbolPad 分类（稳定枚举；非 Tab 下标）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u16)]
pub enum SymbolCategoryId {
    Emoji = 1,
    Kaomoji = 2,
    Math = 3,
    Greek = 4,
    SuperSub = 5,
    Other = 6,
    Arrow = 7,
    Box = 8,
    Ordinal = 9,
    Ipa = 10,
    Braille = 11,
    Fullwidth = 12,
    Halfwidth = 13,
    Unit = 14,
    Pinyin = 15,
    Script = 16,
}

impl SymbolCategoryId {
    pub fn from_u16(v: u16) -> Option<Self> {
        match v {
            1 => Some(Self::Emoji),
            2 => Some(Self::Kaomoji),
            3 => Some(Self::Math),
            4 => Some(Self::Greek),
            5 => Some(Self::SuperSub),
            6 => Some(Self::Other),
            7 => Some(Self::Arrow),
            8 => Some(Self::Box),
            9 => Some(Self::Ordinal),
            10 => Some(Self::Ipa),
            11 => Some(Self::Braille),
            12 => Some(Self::Fullwidth),
            13 => Some(Self::Halfwidth),
            14 => Some(Self::Unit),
            15 => Some(Self::Pinyin),
            16 => Some(Self::Script),
            _ => None,
        }
    }
}

/// SymbolPad 点选分区。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum SymbolSection {
    Recent = 0,
    Grid = 1,
}

impl SymbolSection {
    pub fn from_u8(v: u8) -> Option<Self> {
        match v {
            0 => Some(Self::Recent),
            1 => Some(Self::Grid),
            _ => None,
        }
    }
}

/// SymbolPad 导航动作。`5` = Close，无附加字段。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SymbolNavAction {
    SelectCategory {
        category_id: SymbolCategoryId,
    },
    PreviousPage,
    NextPage,
    SelectPage {
        page: u32,
    },
    /// 关闭按钮，或 X11 上点在面板外面。
    Close,
}

/// SymbolPad 协议上限（与 panel-protocol.md 同步）。
pub const MAX_SYMBOL_CATEGORIES: usize = 16;
pub const MAX_SYMBOL_RECENT: usize = 16;
pub const MAX_SYMBOL_PAGE_ITEMS: usize = 64;
pub const MAX_SYMBOL_SURFACE_BYTES: usize = 256;
pub const MAX_SYMBOL_CATEGORY_LABEL_BYTES: usize = 64;
pub const MAX_SYMBOL_GROUPS: usize = 16;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SymbolCategoryTab {
    pub id: SymbolCategoryId,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SymbolPadShow {
    pub session_id: u64,
    pub frame_id: u64,
    pub active_category: SymbolCategoryId,
    pub categories: Vec<SymbolCategoryTab>,
    pub recent: Vec<String>,
    pub page_items: Vec<String>,
    pub page: u32,
    pub page_count: u32,
    /// 当前分类内的分组（如表情的「笑脸」「动物」），按首页升序。空表示不分组。
    pub groups: Vec<SymbolGroupTab>,
    /// 网格内键盘焦点下标；`-1` 表示无焦点（空页）。仅作用于 `page_items`，不进最近/分类。
    pub focus_index: i32,
}

/// 分组跳转：`page` 是该组第一页。Bridge 保证每页只含一个组。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SymbolGroupTab {
    pub icon: String,
    pub label: String,
    pub page: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum LogLevel {
    Debug = 0,
    Info = 1,
    Warn = 2,
    Error = 3,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u16)]
pub enum LogCode {
    Version = 1,
    Unsupported = 2,
    BadFrame = 3,
    Font = 4,
    Display = 5,
    AnchorFallback = 6,
    ScaleLimitation = 7,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Style {
    pub families: Vec<String>,
    pub fallback: Vec<String>,
    pub size: f32,
    pub weight: u16,
    pub italic: bool,
    pub line_height: f32,
    pub letter_spacing: f32,
    /// `0xRRGGBBAA`；`None` 跟随主题。
    pub color: Option<u32>,
    pub scale_with_system: bool,
    /// 线格式保留。面板忽略该值，只做横排。
    pub orientation: Orientation,
}

impl Default for Style {
    fn default() -> Self {
        Self {
            families: Vec::new(),
            fallback: Vec::new(),
            size: 16.0,
            weight: 400,
            italic: false,
            line_height: 1.2,
            letter_spacing: 0.0,
            color: None,
            scale_with_system: true,
            orientation: Orientation::Horizontal,
        }
    }
}

impl Style {
    /// 夹取到协议 §5.3 规定的范围；非有限值回默认。
    pub fn clamped(&self) -> Style {
        let d = Style::default();
        let fin = |v: f32, def: f32| if v.is_finite() { v } else { def };
        Style {
            size: fin(self.size, d.size).clamp(SIZE_MIN, SIZE_MAX),
            weight: self.weight.clamp(WEIGHT_MIN, WEIGHT_MAX),
            line_height: fin(self.line_height, d.line_height)
                .clamp(LINE_HEIGHT_MIN, LINE_HEIGHT_MAX),
            letter_spacing: fin(self.letter_spacing, d.letter_spacing)
                .clamp(LETTER_SPACING_MIN, LETTER_SPACING_MAX),
            ..self.clone()
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Anchor {
    pub epoch: u64,
    pub rect: Rect,
    pub scale: f32,
    pub coord_space: CoordSpace,
    pub quality: AnchorQuality,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Candidate {
    pub label: String,
    pub text: String,
    pub reading: String,
    pub badge: Badge,
}

/// 与 `AURI_SPAN_STYLE_*` 对齐的面板 preedit 样式（WI-P2-1a）。
pub const SPAN_STYLE_NONE: u8 = 0;
pub const SPAN_STYLE_UNDERLINE_SOLID: u8 = 1;
pub const SPAN_STYLE_UNDERLINE_DOTTED: u8 = 2;
pub const SPAN_STYLE_HIGHLIGHT: u8 = 3;
pub const SPAN_STYLE_DIM: u8 = 4;

/// 线格式哨兵：有 spans、无 dim 时写入，旧面板读成「不 dim」。
pub const DIM_FROM_NONE: u32 = u32::MAX;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PreeditSpan {
    /// UTF-8 字节起点（含）。
    pub start: u32,
    /// UTF-8 字节终点（不含）。
    pub end: u32,
    /// [`SPAN_STYLE_*`](SPAN_STYLE_UNDERLINE_SOLID)。
    pub style: u8,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Preedit {
    pub text: String,
    /// 字符下标。
    pub cursor: u32,
    /// 字符下标：无 spans 时浅底前缀（KNOWN_DEBT）。`None` = 整段前缀。
    /// 线格式在 `edge` 之后；无 dim 但有 spans 时写 [`DIM_FROM_NONE`]。着色不读此字段。
    pub dim_from: Option<u32>,
    /// Frame 下发的 style runs（字节区间）。空 = 不着色/不下划线（不猜拼音）。
    pub spans: Vec<PreeditSpan>,
    /// Bridge 已物化的组合区次级文案（含 ` -> ` 前缀）。Panel 原样绘制（WI-P2-1b）。
    pub hint: Option<String>,
}

impl Default for Preedit {
    fn default() -> Self {
        Self {
            text: String::new(),
            cursor: 0,
            dim_from: None,
            spans: Vec::new(),
            hint: None,
        }
    }
}

/// ROW3 建议槽数（键 6/7/8/9/0）。
pub const SUGGESTION_SLOTS: usize = 5;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Show {
    pub frame_id: u64,
    pub epoch: u64,
    /// 页内高亮；`-1` 无高亮。
    pub highlight: i32,
    pub page: u32,
    pub page_count: u32,
    pub candidates: Vec<Candidate>,
    /// 兼容：首个已填建议正文。空则底栏仍占位、不画正文。来源在 `aux_badge`。
    pub aux: Option<String>,
    pub preedit: Option<Preedit>,
    /// 建议来源。线格式在 `preedit` 之后；缺字节时为 `None`。
    pub aux_badge: Badge,
    /// 边界阻尼。`0` 松手或无关，`±1` 键盘按住，`±2` 一次撞击。缺字节时为 `0`。
    pub edge: i8,
    /// ROW3 五槽；`None`/空串 = 空位（不移位）。线格式在 optional 尾部；缺字节 = 全空。
    pub suggestions: [Option<String>; SUGGESTION_SLOTS],
}

impl Show {
    /// 从 `suggestions` 推导兼容 `aux`：首个非空槽文本。
    pub fn first_filled_suggestion(&self) -> Option<&str> {
        self.suggestions
            .iter()
            .find_map(|s| s.as_deref().filter(|t| !t.is_empty()))
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Msg {
    Hello {
        proto_version: u16,
        bridge_pid: u32,
    },
    SetStyle(Style),
    SetAnchor(Anchor),
    Show(Show),
    Hide {
        epoch: u64,
    },
    Heartbeat,
    Shutdown,
    PayloadRef,
    /// Bridge → Panel：显示独立 SymbolPad（与候选 Show 互斥）。
    ShowSymbolPad(SymbolPadShow),
    /// Bridge → Panel：隐藏 SymbolPad（不隐式影响候选窗）。
    HideSymbolPad {
        session_id: u64,
    },
    HelloAck {
        proto_version: u16,
        renderer: RendererKind,
        surface: SurfaceKind,
    },
    Ack {
        frame_id: u64,
        w: u32,
        h: u32,
    },
    UserSelect {
        frame_id: u64,
        page_index: u32,
    },
    UserPage {
        frame_id: u64,
        dir: i8,
    },
    UserAction {
        frame_id: u64,
        action: PanelAction,
    },
    /// ROW3 建议槽点选（`slot_index` 0..4 → 键 6/7/8/9/0）。
    UserSelectSuggestion {
        frame_id: u64,
        slot_index: u32,
    },
    /// Panel → Bridge：SymbolPad 点选。
    UserSelectSymbol {
        session_id: u64,
        frame_id: u64,
        section: SymbolSection,
        index: u32,
    },
    /// Panel → Bridge：SymbolPad 导航。
    UserSymbolNav {
        session_id: u64,
        frame_id: u64,
        action: SymbolNavAction,
    },
    Pong,
    Log {
        level: LogLevel,
        code: LogCode,
        detail: String,
    },
}

impl Msg {
    pub fn type_code(&self) -> u16 {
        match self {
            Msg::Hello { .. } => 0x0001,
            Msg::SetStyle(_) => 0x0002,
            Msg::SetAnchor(_) => 0x0003,
            Msg::Show(_) => 0x0004,
            Msg::Hide { .. } => 0x0005,
            Msg::Heartbeat => 0x0006,
            Msg::Shutdown => 0x0007,
            Msg::PayloadRef => 0x0008,
            Msg::ShowSymbolPad(_) => 0x0009,
            Msg::HideSymbolPad { .. } => 0x000A,
            Msg::HelloAck { .. } => 0x0101,
            Msg::Ack { .. } => 0x0102,
            Msg::UserSelect { .. } => 0x0103,
            Msg::UserPage { .. } => 0x0104,
            Msg::Pong => 0x0105,
            Msg::Log { .. } => 0x0106,
            Msg::UserAction { .. } => 0x0107,
            Msg::UserSelectSuggestion { .. } => 0x0108,
            Msg::UserSelectSymbol { .. } => 0x0109,
            Msg::UserSymbolNav { .. } => 0x010A,
        }
    }
}

/// 解码后的帧头（`seq` 仅诊断用）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Header {
    pub version: u16,
    pub type_code: u16,
    pub length: u32,
    pub seq: u32,
}
