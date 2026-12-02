use crate::{
    Anchor, AnchorQuality, Badge, Candidate, CoordSpace, Header, LogCode, LogLevel, Msg,
    Orientation, PanelAction, Preedit, Rect, RendererKind, Show, Style, SurfaceKind,
    SymbolCategoryId, SymbolCategoryTab, SymbolGroupTab, SymbolNavAction, SymbolPadShow,
    SymbolSection, HEADER_LEN, MAGIC, MAX_FRAME, MAX_SYMBOL_CATEGORIES,
    MAX_SYMBOL_CATEGORY_LABEL_BYTES, MAX_SYMBOL_GROUPS, MAX_SYMBOL_PAGE_ITEMS, MAX_SYMBOL_RECENT,
    MAX_SYMBOL_SURFACE_BYTES, VERSION,
};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DecodeError {
    Short,
    Magic(u32),
    Version(u16),
    Length { declared: u32, actual: usize },
    TooLarge(usize),
    UnknownType(u16),
    BadValue(&'static str),
    Utf8,
}

impl std::fmt::Display for DecodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}

impl std::error::Error for DecodeError {}

/// 编码一帧。返回 `None` 表示超出 `MAX_FRAME`（协议 §2：发送方须先截断）。
pub fn encode(msg: &Msg, seq: u32) -> Option<Vec<u8>> {
    let mut w = Writer(Vec::with_capacity(128));
    w.u32(MAGIC);
    w.u16(VERSION);
    w.u16(msg.type_code());
    w.u32(0);
    w.u32(seq);
    encode_payload(msg, &mut w);
    let total = w.0.len();
    if total > MAX_FRAME {
        return None;
    }
    let len = (total - HEADER_LEN) as u32;
    w.0[8..12].copy_from_slice(&len.to_le_bytes());
    Some(w.0)
}

pub fn decode(buf: &[u8]) -> Result<(Header, Msg), DecodeError> {
    if buf.len() > MAX_FRAME {
        return Err(DecodeError::TooLarge(buf.len()));
    }
    if buf.len() < HEADER_LEN {
        return Err(DecodeError::Short);
    }
    let mut r = Reader { buf, pos: 0 };
    let magic = r.u32()?;
    if magic != MAGIC {
        return Err(DecodeError::Magic(magic));
    }
    let version = r.u16()?;
    if version != VERSION {
        return Err(DecodeError::Version(version));
    }
    let type_code = r.u16()?;
    let length = r.u32()?;
    let seq = r.u32()?;
    if length as usize != buf.len() - HEADER_LEN {
        return Err(DecodeError::Length {
            declared: length,
            actual: buf.len() - HEADER_LEN,
        });
    }
    let header = Header {
        version,
        type_code,
        length,
        seq,
    };
    let msg = decode_payload(type_code, &mut r)?;
    Ok((header, msg))
}

fn encode_payload(msg: &Msg, w: &mut Writer) {
    match msg {
        Msg::Hello {
            proto_version,
            bridge_pid,
        } => {
            w.u16(*proto_version);
            w.u32(*bridge_pid);
        }
        Msg::SetStyle(s) => {
            w.list_str(&s.families);
            w.list_str(&s.fallback);
            w.f32(s.size);
            w.u16(s.weight);
            w.bool(s.italic);
            w.f32(s.line_height);
            w.f32(s.letter_spacing);
            match s.color {
                Some(c) => {
                    w.u8(1);
                    w.u32(c);
                }
                None => w.u8(0),
            }
            w.bool(s.scale_with_system);
            w.u8(s.orientation as u8);
        }
        Msg::SetAnchor(a) => {
            w.u64(a.epoch);
            w.rect(&a.rect);
            w.f32(a.scale);
            w.u8(a.coord_space as u8);
            w.u8(a.quality as u8);
        }
        Msg::Show(s) => {
            w.u64(s.frame_id);
            w.u64(s.epoch);
            w.i32(s.highlight);
            w.u32(s.page);
            w.u32(s.page_count);
            w.u32(s.candidates.len() as u32);
            for c in &s.candidates {
                w.str(&c.label);
                w.str(&c.text);
                w.str(&c.reading);
                w.u8(c.badge as u8);
            }
            match &s.aux {
                Some(t) => {
                    w.u8(1);
                    w.str(t);
                }
                None => w.u8(0),
            }
            match &s.preedit {
                Some(p) => {
                    w.u8(1);
                    w.str(&p.text);
                    w.u32(p.cursor);
                }
                None => w.u8(0),
            }
            w.u8(s.aux_badge as u8);
            w.i8(s.edge);
            let write_suggestions = s.suggestions.iter().any(|slot| slot.is_some());
            if let Some(preedit) = &s.preedit {
                // WI-P2-1a/b 尾部：dim_from → spans → opt hint。
                // 仅 dim：写 dim（兼容旧帧）。有 spans/hint：写 dim（可哨兵）+ n + spans + opt hint。
                // 若还要写 suggestions，须先闭合整段 preedit 尾（含 n=0 + hint=0），避免解码把槽位字节当成 spans。
                let has_spans = !preedit.spans.is_empty();
                let has_hint = preedit.hint.is_some();
                if preedit.dim_from.is_some() || has_spans || has_hint {
                    w.u32(preedit.dim_from.unwrap_or(crate::DIM_FROM_NONE));
                    if has_spans || has_hint || write_suggestions {
                        w.u32(preedit.spans.len() as u32);
                        for span in &preedit.spans {
                            w.u32(span.start);
                            w.u32(span.end);
                            w.u8(span.style);
                        }
                        match &preedit.hint {
                            Some(h) => {
                                w.u8(1);
                                w.str(h);
                            }
                            None => w.u8(0),
                        }
                    }
                } else if write_suggestions {
                    w.u32(crate::DIM_FROM_NONE);
                    w.u32(0);
                    w.u8(0);
                }
            }
            // ROW3 五槽：有任一 Some 才追加；旧帧无尾部 → 全空。每槽 u8(0) 或 u8(1)+str。
            if write_suggestions {
                for slot in &s.suggestions {
                    match slot {
                        Some(t) => {
                            w.u8(1);
                            w.str(t);
                        }
                        None => w.u8(0),
                    }
                }
            }
        }
        Msg::Hide { epoch } => w.u64(*epoch),
        Msg::Heartbeat | Msg::Shutdown | Msg::PayloadRef | Msg::Pong => {}
        Msg::ShowSymbolPad(pad) => encode_symbol_pad(pad, w),
        Msg::HideSymbolPad { session_id } => w.u64(*session_id),
        Msg::HelloAck {
            proto_version,
            renderer,
            surface,
        } => {
            w.u16(*proto_version);
            w.u8(*renderer as u8);
            w.u8(*surface as u8);
        }
        Msg::Ack {
            frame_id,
            w: width,
            h,
        } => {
            w.u64(*frame_id);
            w.u32(*width);
            w.u32(*h);
        }
        Msg::UserSelect {
            frame_id,
            page_index,
        } => {
            w.u64(*frame_id);
            w.u32(*page_index);
        }
        Msg::UserPage { frame_id, dir } => {
            w.u64(*frame_id);
            w.i8(*dir);
        }
        Msg::UserAction { frame_id, action } => {
            w.u64(*frame_id);
            w.u8(*action as u8);
        }
        Msg::UserSelectSuggestion {
            frame_id,
            slot_index,
        } => {
            w.u64(*frame_id);
            w.u32(*slot_index);
        }
        Msg::UserSelectSymbol {
            session_id,
            frame_id,
            section,
            index,
        } => {
            w.u64(*session_id);
            w.u64(*frame_id);
            w.u8(*section as u8);
            w.u32(*index);
        }
        Msg::UserSymbolNav {
            session_id,
            frame_id,
            action,
        } => {
            w.u64(*session_id);
            w.u64(*frame_id);
            encode_symbol_nav(*action, w);
        }
        Msg::Log {
            level,
            code,
            detail,
        } => {
            w.u8(*level as u8);
            w.u16(*code as u16);
            w.str(detail);
        }
    }
}

fn encode_symbol_pad(pad: &SymbolPadShow, w: &mut Writer) {
    w.u64(pad.session_id);
    w.u64(pad.frame_id);
    w.u16(pad.active_category as u16);
    w.u32(pad.categories.len() as u32);
    for tab in &pad.categories {
        w.u16(tab.id as u16);
        w.str(&tab.label);
    }
    w.u32(pad.recent.len() as u32);
    for s in &pad.recent {
        w.str(s);
    }
    w.u32(pad.page_items.len() as u32);
    for s in &pad.page_items {
        w.str(s);
    }
    w.u32(pad.page);
    w.u32(pad.page_count);
    w.u32(pad.groups.len() as u32);
    for g in &pad.groups {
        w.str(&g.icon);
        w.str(&g.label);
        w.u32(g.page);
    }
    w.i32(pad.focus_index);
}

fn encode_symbol_nav(action: SymbolNavAction, w: &mut Writer) {
    match action {
        SymbolNavAction::SelectCategory { category_id } => {
            w.u8(1);
            w.u16(category_id as u16);
        }
        SymbolNavAction::PreviousPage => w.u8(2),
        SymbolNavAction::NextPage => w.u8(3),
        SymbolNavAction::SelectPage { page } => {
            w.u8(4);
            w.u32(page);
        }
        SymbolNavAction::Close => w.u8(5),
    }
}

fn decode_symbol_pad(r: &mut Reader) -> Result<SymbolPadShow, DecodeError> {
    let session_id = r.u64()?;
    let frame_id = r.u64()?;
    let active_category = SymbolCategoryId::from_u16(r.u16()?)
        .ok_or(DecodeError::BadValue("symbol_category"))?;
    let n_cat = r.u32()? as usize;
    if n_cat > MAX_SYMBOL_CATEGORIES {
        return Err(DecodeError::BadValue("symbol_categories"));
    }
    let mut categories = Vec::with_capacity(n_cat);
    for _ in 0..n_cat {
        let id = SymbolCategoryId::from_u16(r.u16()?)
            .ok_or(DecodeError::BadValue("symbol_category"))?;
        let label = r.str()?;
        if label.len() > MAX_SYMBOL_CATEGORY_LABEL_BYTES {
            return Err(DecodeError::BadValue("symbol_category_label"));
        }
        categories.push(SymbolCategoryTab { id, label });
    }
    let n_recent = r.u32()? as usize;
    if n_recent > MAX_SYMBOL_RECENT {
        return Err(DecodeError::BadValue("symbol_recent"));
    }
    let mut recent = Vec::with_capacity(n_recent);
    for _ in 0..n_recent {
        let s = r.str()?;
        if s.len() > MAX_SYMBOL_SURFACE_BYTES {
            return Err(DecodeError::BadValue("symbol_surface"));
        }
        recent.push(s);
    }
    let n_items = r.u32()? as usize;
    if n_items > MAX_SYMBOL_PAGE_ITEMS {
        return Err(DecodeError::BadValue("symbol_page_items"));
    }
    let mut page_items = Vec::with_capacity(n_items);
    for _ in 0..n_items {
        let s = r.str()?;
        if s.len() > MAX_SYMBOL_SURFACE_BYTES {
            return Err(DecodeError::BadValue("symbol_surface"));
        }
        page_items.push(s);
    }
    let page = r.u32()?;
    let page_count = r.u32()?;
    let n_groups = r.u32()? as usize;
    if n_groups > MAX_SYMBOL_GROUPS {
        return Err(DecodeError::BadValue("symbol_groups"));
    }
    let mut groups = Vec::with_capacity(n_groups);
    for _ in 0..n_groups {
        let icon = r.str()?;
        let label = r.str()?;
        if icon.len() > MAX_SYMBOL_CATEGORY_LABEL_BYTES
            || label.len() > MAX_SYMBOL_CATEGORY_LABEL_BYTES
        {
            return Err(DecodeError::BadValue("symbol_group_label"));
        }
        groups.push(SymbolGroupTab {
            icon,
            label,
            page: r.u32()?,
        });
    }
    // 同主版本配套升级；缺字节的旧帧按无键盘焦点。
    let focus_index = if r.remaining() >= 4 { r.i32()? } else { -1 };
    Ok(SymbolPadShow {
        session_id,
        frame_id,
        active_category,
        categories,
        recent,
        page_items,
        page,
        page_count,
        groups,
        focus_index,
    })
}

fn decode_symbol_nav(r: &mut Reader) -> Result<SymbolNavAction, DecodeError> {
    match r.u8()? {
        1 => {
            let category_id = SymbolCategoryId::from_u16(r.u16()?)
                .ok_or(DecodeError::BadValue("symbol_category"))?;
            Ok(SymbolNavAction::SelectCategory { category_id })
        }
        2 => Ok(SymbolNavAction::PreviousPage),
        3 => Ok(SymbolNavAction::NextPage),
        4 => Ok(SymbolNavAction::SelectPage { page: r.u32()? }),
        5 => Ok(SymbolNavAction::Close),
        _ => Err(DecodeError::BadValue("symbol_nav")),
    }
}

fn decode_payload(type_code: u16, r: &mut Reader) -> Result<Msg, DecodeError> {
    Ok(match type_code {
        0x0001 => Msg::Hello {
            proto_version: r.u16()?,
            bridge_pid: r.u32()?,
        },
        0x0002 => {
            let families = r.list_str()?;
            let fallback = r.list_str()?;
            let size = r.f32()?;
            let weight = r.u16()?;
            let italic = r.bool()?;
            let line_height = r.f32()?;
            let letter_spacing = r.f32()?;
            let color = if r.opt()? { Some(r.u32()?) } else { None };
            let scale_with_system = r.bool()?;
            let orientation = match r.u8()? {
                0 => Orientation::Horizontal,
                1 => Orientation::Vertical,
                _ => return Err(DecodeError::BadValue("orientation")),
            };
            Msg::SetStyle(Style {
                families,
                fallback,
                size,
                weight,
                italic,
                line_height,
                letter_spacing,
                color,
                scale_with_system,
                orientation,
            })
        }
        0x0003 => {
            let epoch = r.u64()?;
            let rect = r.rect()?;
            let scale = r.f32()?;
            let coord_space = match r.u8()? {
                0 => CoordSpace::Logical,
                1 => CoordSpace::X11Root,
                _ => return Err(DecodeError::BadValue("coord_space")),
            };
            let quality = match r.u8()? {
                0 => AnchorQuality::Composition,
                1 => AnchorQuality::Caret,
                2 => AnchorQuality::None,
                3 => AnchorQuality::Window,
                _ => return Err(DecodeError::BadValue("quality")),
            };
            Msg::SetAnchor(Anchor {
                epoch,
                rect,
                scale,
                coord_space,
                quality,
            })
        }
        0x0004 => {
            let frame_id = r.u64()?;
            let epoch = r.u64()?;
            let highlight = r.i32()?;
            let page = r.u32()?;
            let page_count = r.u32()?;
            let n = r.u32()? as usize;
            let mut candidates = Vec::with_capacity(n.min(64));
            for _ in 0..n {
                candidates.push(Candidate {
                    label: r.str()?,
                    text: r.str()?,
                    reading: r.str()?,
                    badge: Badge::from_u8(r.u8()?),
                });
            }
            let aux = if r.opt()? { Some(r.str()?) } else { None };
            let mut preedit = if r.opt()? {
                Some(Preedit {
                    text: r.str()?,
                    cursor: r.u32()?,
                    dim_from: None,
                    spans: Vec::new(),
                    hint: None,
                })
            } else {
                None
            };
            // 旧帧停在 preedit。多出来的第一字节是建议来源，第二字节是边界阻尼。
            // 再往后 dim_from → spans → opt hint。更旧的帧没有这些段。
            let aux_badge = if r.has_remaining() {
                Badge::from_u8(r.u8()?)
            } else {
                Badge::None
            };
            let edge = if r.has_remaining() {
                let v = r.i8()?;
                if (-2..=2).contains(&v) {
                    v
                } else {
                    0
                }
            } else {
                0
            };
            if preedit.is_some() && r.remaining() >= 4 {
                if let Some(pre) = preedit.as_mut() {
                    let dim = r.u32()?;
                    pre.dim_from = if dim == crate::DIM_FROM_NONE {
                        None
                    } else {
                        Some(dim)
                    };
                    if r.remaining() >= 4 {
                        let n = r.u32()? as usize;
                        let n = n.min(256);
                        pre.spans.reserve(n);
                        for _ in 0..n {
                            if r.remaining() < 9 {
                                break;
                            }
                            pre.spans.push(crate::PreeditSpan {
                                start: r.u32()?,
                                end: r.u32()?,
                                style: r.u8()?,
                            });
                        }
                        if r.has_remaining() {
                            pre.hint = if r.opt()? {
                                Some(r.str()?)
                            } else {
                                None
                            };
                        }
                    }
                }
            }
            let mut suggestions: [Option<String>; crate::SUGGESTION_SLOTS] =
                [None, None, None, None, None];
            // 可选尾部：固定 5 槽。旧帧无此段 → 全空。
            if r.has_remaining() {
                for slot in suggestions.iter_mut() {
                    if !r.has_remaining() {
                        break;
                    }
                    *slot = if r.opt()? {
                        Some(r.str()?)
                    } else {
                        None
                    };
                }
            }
            Msg::Show(Show {
                frame_id,
                epoch,
                highlight,
                page,
                page_count,
                candidates,
                aux,
                preedit,
                aux_badge,
                edge,
                suggestions,
            })
        }
        0x0005 => Msg::Hide { epoch: r.u64()? },
        0x0006 => Msg::Heartbeat,
        0x0007 => Msg::Shutdown,
        0x0008 => Msg::PayloadRef,
        0x0009 => Msg::ShowSymbolPad(decode_symbol_pad(r)?),
        0x000A => Msg::HideSymbolPad {
            session_id: r.u64()?,
        },
        0x0101 => {
            let proto_version = r.u16()?;
            let renderer = match r.u8()? {
                0 => RendererKind::Cairo,
                1 => RendererKind::SkiaGl,
                2 => RendererKind::Vulkan,
                _ => return Err(DecodeError::BadValue("renderer")),
            };
            let surface = match r.u8()? {
                0 => SurfaceKind::X11,
                1 => SurfaceKind::WaylandPopup,
                2 => SurfaceKind::WaylandLayer,
                _ => return Err(DecodeError::BadValue("surface")),
            };
            Msg::HelloAck {
                proto_version,
                renderer,
                surface,
            }
        }
        0x0102 => Msg::Ack {
            frame_id: r.u64()?,
            w: r.u32()?,
            h: r.u32()?,
        },
        0x0103 => Msg::UserSelect {
            frame_id: r.u64()?,
            page_index: r.u32()?,
        },
        0x0104 => Msg::UserPage {
            frame_id: r.u64()?,
            dir: r.i8()?,
        },
        0x0105 => Msg::Pong,
        0x0106 => {
            let level = match r.u8()? {
                0 => LogLevel::Debug,
                1 => LogLevel::Info,
                2 => LogLevel::Warn,
                3 => LogLevel::Error,
                _ => return Err(DecodeError::BadValue("level")),
            };
            let code = match r.u16()? {
                1 => LogCode::Version,
                2 => LogCode::Unsupported,
                3 => LogCode::BadFrame,
                4 => LogCode::Font,
                5 => LogCode::Display,
                6 => LogCode::AnchorFallback,
                7 => LogCode::ScaleLimitation,
                _ => return Err(DecodeError::BadValue("code")),
            };
            Msg::Log {
                level,
                code,
                detail: r.str()?,
            }
        }
        0x0107 => {
            let frame_id = r.u64()?;
            let action = match r.u8()? {
                0 => PanelAction::OpenEmoji,
                1 => PanelAction::OpenPreferences,
                _ => return Err(DecodeError::BadValue("panel_action")),
            };
            Msg::UserAction { frame_id, action }
        }
        0x0108 => Msg::UserSelectSuggestion {
            frame_id: r.u64()?,
            slot_index: r.u32()?,
        },
        0x0109 => {
            let session_id = r.u64()?;
            let frame_id = r.u64()?;
            let section = SymbolSection::from_u8(r.u8()?)
                .ok_or(DecodeError::BadValue("symbol_section"))?;
            Msg::UserSelectSymbol {
                session_id,
                frame_id,
                section,
                index: r.u32()?,
            }
        }
        0x010A => {
            let session_id = r.u64()?;
            let frame_id = r.u64()?;
            let action = decode_symbol_nav(r)?;
            Msg::UserSymbolNav {
                session_id,
                frame_id,
                action,
            }
        }
        other => return Err(DecodeError::UnknownType(other)),
    })
}

struct Writer(Vec<u8>);

impl Writer {
    fn u8(&mut self, v: u8) {
        self.0.push(v);
    }
    fn i8(&mut self, v: i8) {
        self.0.push(v as u8);
    }
    fn bool(&mut self, v: bool) {
        self.0.push(v as u8);
    }
    fn u16(&mut self, v: u16) {
        self.0.extend_from_slice(&v.to_le_bytes());
    }
    fn u32(&mut self, v: u32) {
        self.0.extend_from_slice(&v.to_le_bytes());
    }
    fn i32(&mut self, v: i32) {
        self.0.extend_from_slice(&v.to_le_bytes());
    }
    fn u64(&mut self, v: u64) {
        self.0.extend_from_slice(&v.to_le_bytes());
    }
    fn f32(&mut self, v: f32) {
        self.0.extend_from_slice(&v.to_le_bytes());
    }
    fn str(&mut self, s: &str) {
        self.u32(s.len() as u32);
        self.0.extend_from_slice(s.as_bytes());
    }
    fn list_str(&mut self, v: &[String]) {
        self.u32(v.len() as u32);
        for s in v {
            self.str(s);
        }
    }
    fn rect(&mut self, r: &Rect) {
        self.i32(r.x);
        self.i32(r.y);
        self.i32(r.w);
        self.i32(r.h);
    }
}

struct Reader<'a> {
    buf: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    fn has_remaining(&self) -> bool {
        self.pos < self.buf.len()
    }

    fn remaining(&self) -> usize {
        self.buf.len().saturating_sub(self.pos)
    }

    fn take(&mut self, n: usize) -> Result<&'a [u8], DecodeError> {
        let end = self.pos.checked_add(n).ok_or(DecodeError::Short)?;
        let s = self.buf.get(self.pos..end).ok_or(DecodeError::Short)?;
        self.pos = end;
        Ok(s)
    }
    fn arr<const N: usize>(&mut self) -> Result<[u8; N], DecodeError> {
        let mut a = [0u8; N];
        a.copy_from_slice(self.take(N)?);
        Ok(a)
    }
    fn u8(&mut self) -> Result<u8, DecodeError> {
        Ok(self.take(1)?[0])
    }
    fn i8(&mut self) -> Result<i8, DecodeError> {
        Ok(self.take(1)?[0] as i8)
    }
    fn bool(&mut self) -> Result<bool, DecodeError> {
        match self.u8()? {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err(DecodeError::BadValue("bool")),
        }
    }
    fn opt(&mut self) -> Result<bool, DecodeError> {
        match self.u8()? {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err(DecodeError::BadValue("opt")),
        }
    }
    fn u16(&mut self) -> Result<u16, DecodeError> {
        Ok(u16::from_le_bytes(self.arr()?))
    }
    fn u32(&mut self) -> Result<u32, DecodeError> {
        Ok(u32::from_le_bytes(self.arr()?))
    }
    fn i32(&mut self) -> Result<i32, DecodeError> {
        Ok(i32::from_le_bytes(self.arr()?))
    }
    fn u64(&mut self) -> Result<u64, DecodeError> {
        Ok(u64::from_le_bytes(self.arr()?))
    }
    fn f32(&mut self) -> Result<f32, DecodeError> {
        Ok(f32::from_le_bytes(self.arr()?))
    }
    fn str(&mut self) -> Result<String, DecodeError> {
        let n = self.u32()? as usize;
        let bytes = self.take(n)?;
        std::str::from_utf8(bytes)
            .map(str::to_owned)
            .map_err(|_| DecodeError::Utf8)
    }
    fn list_str(&mut self) -> Result<Vec<String>, DecodeError> {
        let n = self.u32()? as usize;
        let mut v = Vec::with_capacity(n.min(32));
        for _ in 0..n {
            v.push(self.str()?);
        }
        Ok(v)
    }
    fn rect(&mut self) -> Result<Rect, DecodeError> {
        Ok(Rect {
            x: self.i32()?,
            y: self.i32()?,
            w: self.i32()?,
            h: self.i32()?,
        })
    }
}
