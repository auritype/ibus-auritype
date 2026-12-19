"""Panel Protocol v1 codec (docs/specs/protocols/panel-protocol.md).

Wire truth is shared with the Rust crate ``auri-panel-proto`` through the
golden vectors in ``panel/proto/tests/golden``.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Union

MAGIC = 0x4E505541
VERSION = 1
HEADER_LEN = 16
MAX_FRAME = 65536

_HEADER = struct.Struct("<IHHII")

COORD_LOGICAL = 0
COORD_X11_ROOT = 1

QUALITY_COMPOSITION = (
    0  # FirstLockedAnchor（历史枚举名 Composition；见 panel-protocol）
)
QUALITY_CARET = 1
QUALITY_NONE = 2
QUALITY_WINDOW = 3  # 焦点窗口内的降级点；不是组合锁，可被一次 quality=0 替换

# quality=2 规范占位（panel-protocol.md）：须为解码器已支持的合法编码，无定位语义。
HUD_PLACEHOLDER_COORD = COORD_X11_ROOT
HUD_PLACEHOLDER_SCALE = 1.0

ORIENT_HORIZONTAL = 0
ORIENT_VERTICAL = 1

BADGE_NONE = 0
BADGE_CLOUD = 1
BADGE_NEURAL = 2
BADGE_USER = 3

ACTION_OPEN_EMOJI = 0  # OpenSymbolPad（Open 语义；历史名 OpenEmoji）
ACTION_OPEN_PREFERENCES = 1

# SymbolPad 稳定分类 ID（非 Tab 下标）
SYMBOL_CAT_EMOJI = 1
SYMBOL_CAT_KAOMOJI = 2
SYMBOL_CAT_MATH = 3
SYMBOL_CAT_GREEK = 4
SYMBOL_CAT_SUPERSUB = 5
SYMBOL_CAT_OTHER = 6
SYMBOL_CAT_ARROW = 7
SYMBOL_CAT_BOX = 8
SYMBOL_CAT_ORDINAL = 9
SYMBOL_CAT_IPA = 10
SYMBOL_CAT_BRAILLE = 11
SYMBOL_CAT_FULLWIDTH = 12
SYMBOL_CAT_HALFWIDTH = 13
SYMBOL_CAT_UNIT = 14
SYMBOL_CAT_PINYIN = 15
SYMBOL_CAT_SCRIPT = 16
_SYMBOL_CATEGORIES = frozenset(
    {
        SYMBOL_CAT_EMOJI,
        SYMBOL_CAT_KAOMOJI,
        SYMBOL_CAT_MATH,
        SYMBOL_CAT_GREEK,
        SYMBOL_CAT_SUPERSUB,
        SYMBOL_CAT_OTHER,
        SYMBOL_CAT_ARROW,
        SYMBOL_CAT_BOX,
        SYMBOL_CAT_ORDINAL,
        SYMBOL_CAT_IPA,
        SYMBOL_CAT_BRAILLE,
        SYMBOL_CAT_FULLWIDTH,
        SYMBOL_CAT_HALFWIDTH,
        SYMBOL_CAT_UNIT,
        SYMBOL_CAT_PINYIN,
        SYMBOL_CAT_SCRIPT,
    }
)

SYMBOL_SECTION_RECENT = 0
SYMBOL_SECTION_GRID = 1

SYMBOL_NAV_SELECT_CATEGORY = 1
SYMBOL_NAV_PREV_PAGE = 2
SYMBOL_NAV_NEXT_PAGE = 3
SYMBOL_NAV_SELECT_PAGE = 4
SYMBOL_NAV_CLOSE = 5

MAX_SYMBOL_CATEGORIES = 16
MAX_SYMBOL_RECENT = 16
MAX_SYMBOL_PAGE_ITEMS = 64
MAX_SYMBOL_SURFACE_BYTES = 256
MAX_SYMBOL_GROUPS = 16
MAX_SYMBOL_LABEL_BYTES = 64

LOG_DEBUG = 0
LOG_INFO = 1
LOG_WARN = 2
LOG_ERROR = 3

LOG_VERSION = 1
LOG_UNSUPPORTED = 2
LOG_BAD_FRAME = 3
LOG_FONT = 4
LOG_DISPLAY = 5
LOG_ANCHOR_FALLBACK = 6
LOG_SCALE_LIMITATION = 7


class PanelDecodeError(ValueError):
    pass


@dataclass(frozen=True)
class Rect:
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0


@dataclass(frozen=True)
class Style:
    families: tuple[str, ...] = ()
    fallback: tuple[str, ...] = ()
    size: float = 16.0
    weight: int = 400
    italic: bool = False
    line_height: float = 1.2
    letter_spacing: float = 0.0
    color: int | None = None
    scale_with_system: bool = True
    # 线格式保留。面板忽略该值，只做横排。
    orientation: int = ORIENT_HORIZONTAL


@dataclass(frozen=True)
class Candidate:
    label: str
    text: str
    reading: str = ""
    badge: int = BADGE_NONE


# 与 AURI_SPAN_STYLE_* / auri_panel_proto 对齐（WI-P2-1a）。
SPAN_STYLE_NONE = 0
SPAN_STYLE_UNDERLINE_SOLID = 1
SPAN_STYLE_UNDERLINE_DOTTED = 2
SPAN_STYLE_HIGHLIGHT = 3
SPAN_STYLE_DIM = 4
# 有 spans、无 dim 时写入的哨兵；解码为 dim_from=None。
DIM_FROM_NONE = 0xFFFFFFFF


@dataclass(frozen=True)
class PreeditSpan:
    start: int  # UTF-8 字节起点（含）
    end: int  # UTF-8 字节终点（不含）
    style: int  # SPAN_STYLE_*


@dataclass(frozen=True)
class Preedit:
    text: str
    cursor: int
    # 字符下标：无 spans 时面板浅底前缀（KNOWN_DEBT）。None = 整段前缀。
    # 线格式在 edge 之后；无 dim 但有 spans 时写 DIM_FROM_NONE。着色不读此字段。
    dim_from: int | None = None
    # Frame style runs（字节区间）。空 = 不着色/不下划线（不猜拼音）。
    spans: tuple[PreeditSpan, ...] = ()
    # Bridge 已物化的组合区次级文案（含「 -> 」前缀）。Panel 原样绘制（WI-P2-1b）。
    hint: str | None = None


@dataclass(frozen=True)
class Hello:
    proto_version: int
    bridge_pid: int


@dataclass(frozen=True)
class SetStyle:
    style: Style


@dataclass(frozen=True)
class SetAnchor:
    epoch: int
    rect: Rect
    scale: float
    coord_space: int
    quality: int


SUGGESTION_SLOTS = 5


@dataclass(frozen=True)
class Show:
    frame_id: int
    epoch: int
    highlight: int
    page: int
    page_count: int
    candidates: tuple[Candidate, ...] = field(default_factory=tuple)
    aux: str | None = None
    preedit: Preedit | None = None
    # 建议来源。线格式在 preedit 之后；缺字节时为 BADGE_NONE。
    aux_badge: int = BADGE_NONE
    # 边界阻尼。0 松手或无关，±1 键盘按住，±2 一次撞击。缺字节时为 0。
    edge: int = 0
    # ROW3 五槽；None/缺省 = 空位。线格式 optional 尾部；缺字节 = 全空。
    suggestions: tuple[str | None, ...] = field(
        default_factory=lambda: (None,) * SUGGESTION_SLOTS
    )


@dataclass(frozen=True)
class Hide:
    epoch: int


@dataclass(frozen=True)
class Heartbeat:
    pass


@dataclass(frozen=True)
class Shutdown:
    pass


@dataclass(frozen=True)
class PayloadRef:
    pass


@dataclass(frozen=True)
class HelloAck:
    proto_version: int
    renderer: int
    surface: int


@dataclass(frozen=True)
class Ack:
    frame_id: int
    w: int
    h: int


@dataclass(frozen=True)
class UserSelect:
    frame_id: int
    page_index: int


@dataclass(frozen=True)
class UserPage:
    frame_id: int
    dir: int


@dataclass(frozen=True)
class UserAction:
    frame_id: int
    action: int


@dataclass(frozen=True)
class UserSelectSuggestion:
    frame_id: int
    slot_index: int


@dataclass(frozen=True)
class SymbolCategoryTab:
    id: int
    label: str


@dataclass(frozen=True)
class SymbolGroupTab:
    icon: str
    label: str
    page: int


@dataclass(frozen=True)
class ShowSymbolPad:
    session_id: int
    frame_id: int
    active_category: int
    categories: tuple[SymbolCategoryTab, ...]
    recent: tuple[str, ...]
    page_items: tuple[str, ...]
    page: int
    page_count: int
    groups: tuple[SymbolGroupTab, ...] = ()
    # 网格键盘焦点；-1 = 无（空页）。仅 page_items，不进最近/分类。
    focus_index: int = 0


@dataclass(frozen=True)
class HideSymbolPad:
    session_id: int


@dataclass(frozen=True)
class UserSelectSymbol:
    session_id: int
    frame_id: int
    section: int
    index: int


@dataclass(frozen=True)
class UserSymbolNav:
    session_id: int
    frame_id: int
    action: int
    category_id: int = 0
    page: int = 0


@dataclass(frozen=True)
class Pong:
    pass


@dataclass(frozen=True)
class Log:
    level: int
    code: int
    detail: str


Msg = Union[
    Hello,
    SetStyle,
    SetAnchor,
    Show,
    Hide,
    Heartbeat,
    Shutdown,
    PayloadRef,
    ShowSymbolPad,
    HideSymbolPad,
    HelloAck,
    Ack,
    UserSelect,
    UserPage,
    UserAction,
    UserSelectSuggestion,
    UserSelectSymbol,
    UserSymbolNav,
    Pong,
    Log,
]

_TYPE_CODES: dict[type, int] = {
    Hello: 0x0001,
    SetStyle: 0x0002,
    SetAnchor: 0x0003,
    Show: 0x0004,
    Hide: 0x0005,
    Heartbeat: 0x0006,
    Shutdown: 0x0007,
    PayloadRef: 0x0008,
    ShowSymbolPad: 0x0009,
    HideSymbolPad: 0x000A,
    HelloAck: 0x0101,
    Ack: 0x0102,
    UserSelect: 0x0103,
    UserPage: 0x0104,
    Pong: 0x0105,
    Log: 0x0106,
    UserAction: 0x0107,
    UserSelectSuggestion: 0x0108,
    UserSelectSymbol: 0x0109,
    UserSymbolNav: 0x010A,
}


def _suggestions_present(suggestions: tuple[str | None, ...] | None) -> bool:
    if not suggestions:
        return False
    return any(s is not None for s in suggestions)


def _normalize_suggestions(
    suggestions: tuple[str | None, ...] | None,
) -> tuple[str | None, ...]:
    slots = list(suggestions or ())
    if len(slots) < SUGGESTION_SLOTS:
        slots.extend([None] * (SUGGESTION_SLOTS - len(slots)))
    return tuple(slots[:SUGGESTION_SLOTS])


class _Writer:
    def __init__(self) -> None:
        self.buf = bytearray()

    def pack(self, fmt: str, *values) -> None:
        self.buf += struct.pack("<" + fmt, *values)

    def str_(self, s: str) -> None:
        data = s.encode("utf-8")
        self.pack("I", len(data))
        self.buf += data

    def list_str(self, items: tuple[str, ...]) -> None:
        self.pack("I", len(items))
        for s in items:
            self.str_(s)

    def opt(self, present: bool) -> None:
        self.pack("B", 1 if present else 0)


class _Reader:
    def __init__(self, buf: bytes, pos: int) -> None:
        self.buf = buf
        self.pos = pos

    def unpack(self, fmt: str):
        st = struct.Struct("<" + fmt)
        end = self.pos + st.size
        if end > len(self.buf):
            raise PanelDecodeError("short")
        values = st.unpack_from(self.buf, self.pos)
        self.pos = end
        return values if len(values) > 1 else values[0]

    def bool_(self, what: str = "bool") -> bool:
        v = self.unpack("B")
        if v not in (0, 1):
            raise PanelDecodeError(f"bad {what}")
        return v == 1

    def str_(self) -> str:
        n = self.unpack("I")
        end = self.pos + n
        if end > len(self.buf):
            raise PanelDecodeError("short")
        raw = self.buf[self.pos : end]
        self.pos = end
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as e:
            raise PanelDecodeError("utf8") from e

    def list_str(self) -> tuple[str, ...]:
        n = self.unpack("I")
        return tuple(self.str_() for _ in range(n))

    def enum(self, fmt: str, allowed: range, what: str) -> int:
        v = self.unpack(fmt)
        if v not in allowed:
            raise PanelDecodeError(f"bad {what}")
        return v


def encode(msg: Msg, seq: int) -> bytes | None:
    """Encode one frame; ``None`` when it would exceed ``MAX_FRAME``."""
    w = _Writer()
    _encode_payload(msg, w)
    total = HEADER_LEN + len(w.buf)
    if total > MAX_FRAME:
        return None
    header = _HEADER.pack(
        MAGIC, VERSION, _TYPE_CODES[type(msg)], len(w.buf), seq & 0xFFFFFFFF
    )
    return header + bytes(w.buf)


def decode(buf: bytes) -> tuple[int, Msg]:
    """Decode one frame; returns ``(seq, msg)``."""
    if len(buf) > MAX_FRAME:
        raise PanelDecodeError("too large")
    if len(buf) < HEADER_LEN:
        raise PanelDecodeError("short")
    magic, version, type_code, length, seq = _HEADER.unpack_from(buf, 0)
    if magic != MAGIC:
        raise PanelDecodeError("magic")
    if version != VERSION:
        raise PanelDecodeError(f"version {version}")
    if length != len(buf) - HEADER_LEN:
        raise PanelDecodeError("length")
    return seq, _decode_payload(type_code, _Reader(buf, HEADER_LEN))


def _encode_payload(msg: Msg, w: _Writer) -> None:
    if isinstance(msg, Hello):
        w.pack("HI", msg.proto_version, msg.bridge_pid)
    elif isinstance(msg, SetStyle):
        s = msg.style
        w.list_str(s.families)
        w.list_str(s.fallback)
        w.pack(
            "fHBff", s.size, s.weight, int(s.italic), s.line_height, s.letter_spacing
        )
        w.opt(s.color is not None)
        if s.color is not None:
            w.pack("I", s.color)
        w.pack("BB", int(s.scale_with_system), s.orientation)
    elif isinstance(msg, SetAnchor):
        r = msg.rect
        w.pack(
            "QiiiifBB",
            msg.epoch,
            r.x,
            r.y,
            r.w,
            r.h,
            msg.scale,
            msg.coord_space,
            msg.quality,
        )
    elif isinstance(msg, Show):
        w.pack(
            "QQiIII",
            msg.frame_id,
            msg.epoch,
            msg.highlight,
            msg.page,
            msg.page_count,
            len(msg.candidates),
        )
        for c in msg.candidates:
            w.str_(c.label)
            w.str_(c.text)
            w.str_(c.reading)
            w.pack("B", c.badge)
        w.opt(msg.aux is not None)
        if msg.aux is not None:
            w.str_(msg.aux)
        w.opt(msg.preedit is not None)
        if msg.preedit is not None:
            w.str_(msg.preedit.text)
            w.pack("I", msg.preedit.cursor)
        w.pack("B", msg.aux_badge if 0 <= msg.aux_badge <= 3 else 0)
        edge = msg.edge if msg.edge in (-2, -1, 0, 1, 2) else 0
        w.pack("b", edge)
        if msg.preedit is not None:
            pre = msg.preedit
            spans = tuple(pre.spans or ())
            hint = pre.hint
            if pre.dim_from is not None or spans or hint:
                dim = DIM_FROM_NONE if pre.dim_from is None else int(pre.dim_from)
                w.pack("I", dim)
                if spans or hint or _suggestions_present(msg.suggestions):
                    w.pack("I", len(spans))
                    for sp in spans:
                        w.pack(
                            "IIB",
                            int(sp.start),
                            int(sp.end),
                            int(sp.style) & 0xFF,
                        )
                    if hint is not None:
                        w.opt(True)
                        w.str_(hint)
                    else:
                        w.opt(False)
            elif _suggestions_present(msg.suggestions):
                w.pack("I", DIM_FROM_NONE)
                w.pack("I", 0)
                w.opt(False)
        if _suggestions_present(msg.suggestions):
            slots = _normalize_suggestions(msg.suggestions)
            for slot in slots:
                if slot is not None:
                    w.opt(True)
                    w.str_(slot)
                else:
                    w.opt(False)
    elif isinstance(msg, Hide):
        w.pack("Q", msg.epoch)
    elif isinstance(msg, ShowSymbolPad):
        w.pack("QQH", msg.session_id, msg.frame_id, msg.active_category)
        w.pack("I", len(msg.categories))
        for tab in msg.categories:
            w.pack("H", tab.id)
            w.str_(tab.label)
        w.pack("I", len(msg.recent))
        for text in msg.recent:
            w.str_(text)
        w.pack("I", len(msg.page_items))
        for text in msg.page_items:
            w.str_(text)
        w.pack("II", msg.page, msg.page_count)
        w.pack("I", len(msg.groups))
        for g in msg.groups:
            w.str_(g.icon)
            w.str_(g.label)
            w.pack("I", g.page)
        w.pack("i", msg.focus_index)
    elif isinstance(msg, HideSymbolPad):
        w.pack("Q", msg.session_id)
    elif isinstance(msg, (Heartbeat, Shutdown, PayloadRef, Pong)):
        pass
    elif isinstance(msg, HelloAck):
        w.pack("HBB", msg.proto_version, msg.renderer, msg.surface)
    elif isinstance(msg, Ack):
        w.pack("QII", msg.frame_id, msg.w, msg.h)
    elif isinstance(msg, UserSelect):
        w.pack("QI", msg.frame_id, msg.page_index)
    elif isinstance(msg, UserPage):
        w.pack("Qb", msg.frame_id, msg.dir)
    elif isinstance(msg, UserAction):
        w.pack("QB", msg.frame_id, msg.action)
    elif isinstance(msg, UserSelectSuggestion):
        w.pack("QI", msg.frame_id, msg.slot_index)
    elif isinstance(msg, UserSelectSymbol):
        w.pack("QQBI", msg.session_id, msg.frame_id, msg.section, msg.index)
    elif isinstance(msg, UserSymbolNav):
        w.pack("QQ", msg.session_id, msg.frame_id)
        w.pack("B", msg.action)
        if msg.action == SYMBOL_NAV_SELECT_CATEGORY:
            w.pack("H", msg.category_id)
        elif msg.action == SYMBOL_NAV_SELECT_PAGE:
            w.pack("I", msg.page)
    elif isinstance(msg, Log):
        w.pack("BH", msg.level, msg.code)
        w.str_(msg.detail)
    else:  # pragma: no cover - exhaustive over Msg
        raise TypeError(type(msg))


def _decode_payload(type_code: int, r: _Reader) -> Msg:
    if type_code == 0x0001:
        return Hello(*r.unpack("HI"))
    if type_code == 0x0002:
        families = r.list_str()
        fallback = r.list_str()
        size = r.unpack("f")
        weight = r.unpack("H")
        italic = r.bool_()
        line_height, letter_spacing = r.unpack("ff")
        color = r.unpack("I") if r.bool_("opt") else None
        scale_with_system = r.bool_()
        orientation = r.enum("B", range(2), "orientation")
        return SetStyle(
            Style(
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
            )
        )
    if type_code == 0x0003:
        epoch, x, y, w_, h, scale = r.unpack("Qiiiif")
        coord = r.enum("B", range(2), "coord_space")
        quality = r.enum("B", range(4), "quality")
        return SetAnchor(epoch, Rect(x, y, w_, h), scale, coord, quality)
    if type_code == 0x0004:
        frame_id, epoch, highlight, page, page_count, n = r.unpack("QQiIII")
        cands = []
        for _ in range(n):
            label, text, reading = r.str_(), r.str_(), r.str_()
            badge = r.unpack("B")
            cands.append(Candidate(label, text, reading, badge if badge <= 3 else 0))
        aux = r.str_() if r.bool_("opt") else None
        preedit = None
        if r.bool_("opt"):
            ptext = r.str_()
            preedit = Preedit(ptext, r.unpack("I"))
        aux_badge = 0
        if r.pos < len(r.buf):
            raw = r.unpack("B")
            aux_badge = raw if raw <= 3 else 0
        edge = 0
        if r.pos < len(r.buf):
            raw_edge = r.unpack("b")
            edge = raw_edge if raw_edge in (-2, -1, 0, 1, 2) else 0
        if preedit is not None and r.pos + 4 <= len(r.buf):
            dim = r.unpack("I")
            dim_from = None if dim == DIM_FROM_NONE else dim
            spans: list[PreeditSpan] = []
            hint = None
            if r.pos + 4 <= len(r.buf):
                n = min(r.unpack("I"), 256)
                for _ in range(n):
                    if r.pos + 9 > len(r.buf):
                        break
                    start, end = r.unpack("II")
                    style = r.unpack("B")
                    spans.append(PreeditSpan(start, end, style))
                if r.pos < len(r.buf):
                    hint = r.str_() if r.bool_("opt") else None
            preedit = Preedit(
                preedit.text, preedit.cursor, dim_from, tuple(spans), hint
            )
        suggestions: list[str | None] = [None] * SUGGESTION_SLOTS
        if r.pos < len(r.buf):
            for i in range(SUGGESTION_SLOTS):
                if r.pos >= len(r.buf):
                    break
                suggestions[i] = r.str_() if r.bool_("opt") else None
        return Show(
            frame_id,
            epoch,
            highlight,
            page,
            page_count,
            tuple(cands),
            aux,
            preedit,
            aux_badge,
            edge,
            tuple(suggestions),
        )
    if type_code == 0x0005:
        return Hide(r.unpack("Q"))
    if type_code == 0x0006:
        return Heartbeat()
    if type_code == 0x0007:
        return Shutdown()
    if type_code == 0x0008:
        return PayloadRef()
    if type_code == 0x0009:
        session_id, frame_id, active = r.unpack("QQH")
        if active not in _SYMBOL_CATEGORIES:
            raise PanelDecodeError("symbol_category")
        n_cat = r.unpack("I")
        if n_cat > MAX_SYMBOL_CATEGORIES:
            raise PanelDecodeError("symbol_categories")
        categories = []
        for _ in range(n_cat):
            cid = r.unpack("H")
            if cid not in _SYMBOL_CATEGORIES:
                raise PanelDecodeError("symbol_category")
            categories.append(SymbolCategoryTab(cid, r.str_()))
        n_recent = r.unpack("I")
        if n_recent > MAX_SYMBOL_RECENT:
            raise PanelDecodeError("symbol_recent")
        recent = tuple(r.str_() for _ in range(n_recent))
        n_items = r.unpack("I")
        if n_items > MAX_SYMBOL_PAGE_ITEMS:
            raise PanelDecodeError("symbol_page_items")
        page_items = tuple(r.str_() for _ in range(n_items))
        page, page_count = r.unpack("II")
        n_groups = r.unpack("I")
        if n_groups > MAX_SYMBOL_GROUPS:
            raise PanelDecodeError("symbol_groups")
        groups = []
        for _ in range(n_groups):
            icon = r.str_()
            label = r.str_()
            if (
                len(icon.encode("utf-8")) > MAX_SYMBOL_LABEL_BYTES
                or len(label.encode("utf-8")) > MAX_SYMBOL_LABEL_BYTES
            ):
                raise PanelDecodeError("symbol_group_label")
            groups.append(SymbolGroupTab(icon, label, r.unpack("I")))
        focus_index = r.unpack("i") if r.pos + 4 <= len(r.buf) else -1
        return ShowSymbolPad(
            session_id,
            frame_id,
            active,
            tuple(categories),
            recent,
            page_items,
            page,
            page_count,
            tuple(groups),
            focus_index,
        )
    if type_code == 0x000A:
        return HideSymbolPad(r.unpack("Q"))
    if type_code == 0x0101:
        ver = r.unpack("H")
        return HelloAck(
            ver, r.enum("B", range(3), "renderer"), r.enum("B", range(3), "surface")
        )
    if type_code == 0x0102:
        return Ack(*r.unpack("QII"))
    if type_code == 0x0103:
        return UserSelect(*r.unpack("QI"))
    if type_code == 0x0104:
        return UserPage(*r.unpack("Qb"))
    if type_code == 0x0105:
        return Pong()
    if type_code == 0x0106:
        level = r.enum("B", range(4), "level")
        code = r.enum("H", range(1, 8), "code")
        return Log(level, code, r.str_())
    if type_code == 0x0107:
        frame_id = r.unpack("Q")
        action = r.enum("B", range(2), "panel_action")
        return UserAction(frame_id, action)
    if type_code == 0x0108:
        return UserSelectSuggestion(*r.unpack("QI"))
    if type_code == 0x0109:
        session_id, frame_id, section, index = r.unpack("QQBI")
        if section not in (SYMBOL_SECTION_RECENT, SYMBOL_SECTION_GRID):
            raise PanelDecodeError("symbol_section")
        return UserSelectSymbol(session_id, frame_id, section, index)
    if type_code == 0x010A:
        session_id, frame_id = r.unpack("QQ")
        action = r.unpack("B")
        category_id = 0
        page = 0
        if action == SYMBOL_NAV_SELECT_CATEGORY:
            category_id = r.unpack("H")
            if category_id not in _SYMBOL_CATEGORIES:
                raise PanelDecodeError("symbol_category")
        elif action == SYMBOL_NAV_SELECT_PAGE:
            page = r.unpack("I")
        elif action not in (
            SYMBOL_NAV_PREV_PAGE,
            SYMBOL_NAV_NEXT_PAGE,
            SYMBOL_NAV_CLOSE,
        ):
            raise PanelDecodeError("symbol_nav")
        return UserSymbolNav(session_id, frame_id, action, category_id, page)
    raise PanelDecodeError(f"unknown type 0x{type_code:04x}")
