"""Bridge-owned SymbolPad session / frame state (ADR-0013 UI ownership)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import protocol as p
from .symbol_catalog import (
    CATEGORY_GROUPS,
    CATEGORY_TABS,
    CAT_EMOJI,
    CAT_KAOMOJI,
    SymbolItem,
    get_catalog,
    get_recent,
)

logger = logging.getLogger(__name__)

# Fixed v1 grid capacity (8×5 standard grid; 2×5 wide kaomoji grid).
GRID_COLS = 8
GRID_ROWS = 5
PAGE_LIMIT = GRID_COLS * GRID_ROWS
# 颜文字两列五行。
KAOMOJI_COLS = 2
KAOMOJI_PAGE_LIMIT = KAOMOJI_COLS * GRID_ROWS


@dataclass
class SymbolPadState:
    session_id: int = 0
    frame_id: int = 0
    active_category: int = CAT_EMOJI
    page: int = 0
    visible: bool = False
    # Recent block mirrors on-disk MRU while open; refreshed after a pick when the
    # visible list actually changes (same top item → no new frame, so 😂😂😂 is safe).
    recent_surfaces: list[str] = field(default_factory=list)
    page_items: list[SymbolItem] = field(default_factory=list)
    page_count: int = 0
    # Grid keyboard focus (D′); not used for recent / category / group chrome.
    focus_index: int = 0
    # Last page per category for this process, so reopening / switching back
    # lands where the user left off.
    last_page: dict[int, int] = field(default_factory=dict)
    next_session: int = 1
    next_frame: int = 1


@dataclass(frozen=True)
class _Page:
    offset: int
    count: int
    group: int


class SymbolPadController:
    """Open / navigate / select; does not commit text (caller uses engine.commit_text)."""

    def __init__(self) -> None:
        self.state = SymbolPadState()

    @property
    def visible(self) -> bool:
        return self.state.visible

    def open(self, *, frame_id: int | None = None) -> p.ShowSymbolPad | None:
        cat = get_catalog()
        if cat is None:
            return None
        st = self.state
        if not st.visible:
            st.session_id = st.next_session
            st.next_session += 1
            st.page = st.last_page.get(st.active_category, 0)
            st.recent_surfaces = get_recent().list()[: p.MAX_SYMBOL_RECENT]
            st.focus_index = 0
        st.visible = True
        return self._publish(frame_id=frame_id)

    def close(self) -> p.HideSymbolPad | None:
        st = self.state
        if not st.visible:
            return None
        sid = st.session_id
        st.visible = False
        st.page_items = []
        st.recent_surfaces = []
        st.focus_index = 0
        return p.HideSymbolPad(sid)

    def navigate(
        self, msg: p.UserSymbolNav, *, frame_id: int | None = None
    ) -> p.ShowSymbolPad | None:
        st = self.state
        if (
            not st.visible
            or msg.session_id != st.session_id
            or msg.frame_id != st.frame_id
        ):
            logger.debug("drop stale UserSymbolNav")
            return None
        if msg.action == p.SYMBOL_NAV_SELECT_CATEGORY:
            if msg.category_id == st.active_category:
                return None
            st.last_page[st.active_category] = st.page
            st.active_category = msg.category_id
            st.page = st.last_page.get(msg.category_id, 0)
            st.focus_index = 0
        elif msg.action == p.SYMBOL_NAV_PREV_PAGE:
            return self.step(-1, frame_id=frame_id)
        elif msg.action == p.SYMBOL_NAV_NEXT_PAGE:
            return self.step(1, frame_id=frame_id)
        elif msg.action == p.SYMBOL_NAV_SELECT_PAGE:
            if msg.page >= st.page_count or msg.page == st.page:
                return None
            st.page = msg.page
            st.focus_index = 0
        else:
            return None
        return self._publish(frame_id=frame_id)

    def step(
        self, direction: int, *, frame_id: int | None = None
    ) -> p.ShowSymbolPad | None:
        """Previous / next page (wheel, PageUp/PageDown). No frame at either end."""
        st = self.state
        if not st.visible:
            return None
        target = st.page + (1 if direction > 0 else -1)
        if target < 0 or target >= st.page_count:
            return None
        st.page = target
        st.focus_index = 0
        return self._publish(frame_id=frame_id)

    def move_focus(
        self, dx: int, dy: int, *, frame_id: int | None = None
    ) -> p.ShowSymbolPad | None:
        """Move grid keyboard focus. ←→ wrap within the page; ↑↓ stop at edges."""
        st = self.state
        if not st.visible:
            return None
        n = len(st.page_items)
        if n == 0:
            return None
        cols = KAOMOJI_COLS if st.active_category == CAT_KAOMOJI else GRID_COLS
        # Keep focus in range before moving (e.g. after a short page).
        cur = max(0, min(st.focus_index, n - 1))
        new = cur
        if dx:
            new = (cur + int(dx)) % n
        elif dy:
            candidate = cur + int(dy) * cols
            if 0 <= candidate < n:
                new = candidate
            else:
                return None
        if new == st.focus_index:
            return None
        st.focus_index = new
        return self._publish(frame_id=frame_id)

    def commit_focus(self) -> str | None:
        """Commit the focused grid cell; same MRU path as a mouse click."""
        st = self.state
        if not st.visible or not st.page_items:
            return None
        i = max(0, min(st.focus_index, len(st.page_items) - 1))
        return self.select(
            p.UserSelectSymbol(st.session_id, st.frame_id, p.SYMBOL_SECTION_GRID, i)
        )

    def select(self, msg: p.UserSelectSymbol) -> str | None:
        """Resolve selection to surface; record MRU. Caller commits."""
        st = self.state
        if (
            not st.visible
            or msg.session_id != st.session_id
            or msg.frame_id != st.frame_id
        ):
            logger.debug("drop stale UserSelectSymbol")
            return None
        surface: str | None = None
        if msg.section == p.SYMBOL_SECTION_RECENT:
            if 0 <= msg.index < len(st.recent_surfaces):
                surface = st.recent_surfaces[msg.index]
        elif msg.section == p.SYMBOL_SECTION_GRID:
            if 0 <= msg.index < len(st.page_items):
                surface = st.page_items[msg.index].surface
                # Remember for later arrow keys; do not republish (keeps frame_id).
                st.focus_index = msg.index
        if not surface:
            return None
        get_recent().record(surface)
        return surface

    def recent_needs_refresh(self) -> bool:
        """True when on-disk MRU differs from the visible recent block."""
        st = self.state
        if not st.visible:
            return False
        return get_recent().list()[: p.MAX_SYMBOL_RECENT] != st.recent_surfaces

    def refresh_after_commit(
        self, *, frame_id: int | None = None
    ) -> p.ShowSymbolPad | None:
        """Reload recent from MRU; publish only when the visible list changes.

        Re-picking the already-first item keeps the same frame_id so rapid
        clicks (😂😂😂) are not dropped as stale.
        """
        st = self.state
        if not st.visible:
            return None
        new_recent = get_recent().list()[: p.MAX_SYMBOL_RECENT]
        if new_recent == st.recent_surfaces:
            return None
        st.recent_surfaces = new_recent
        return self._publish(frame_id=frame_id)

    def _pages(self) -> list[_Page]:
        catalog = get_catalog()
        if catalog is None:
            return []
        st = self.state
        limit = KAOMOJI_PAGE_LIMIT if st.active_category == CAT_KAOMOJI else PAGE_LIMIT
        known = CATEGORY_GROUPS.get(st.active_category, {})
        spans = catalog.group_spans(st.active_category)
        if not known:
            total = spans[-1][2] if spans else 0
            spans = [(0, 0, total)]
        pages: list[_Page] = []
        for group, start, end in spans:
            for offset in range(start, end, limit):
                pages.append(_Page(offset, min(limit, end - offset), group))
        return pages

    def _publish(self, frame_id: int | None = None) -> p.ShowSymbolPad | None:
        catalog = get_catalog()
        if catalog is None:
            return None
        st = self.state
        pages = self._pages()
        st.page_count = max(1, len(pages))
        st.page = min(max(st.page, 0), st.page_count - 1)
        st.last_page[st.active_category] = st.page
        if pages:
            cur = pages[st.page]
            _, st.page_items = catalog.browse(st.active_category, cur.offset, cur.count)
        else:
            st.page_items = []
        if not st.page_items:
            st.focus_index = -1
            focus = -1
        else:
            st.focus_index = max(0, min(st.focus_index, len(st.page_items) - 1))
            focus = st.focus_index
        # 优先用进程级 frame_id（与候选 Show 同一计数器）。每个 IBus 引擎实例
        # 自有 SymbolPadController，若只用本地 next_frame，新终端会从 1 重计，
        # 面板进程里的 last_symbol_frame_id 会把首帧当陈旧丢掉且不 Ack。
        if frame_id is None:
            st.frame_id = st.next_frame
            st.next_frame += 1
        else:
            st.frame_id = int(frame_id)
            st.next_frame = max(st.next_frame, st.frame_id + 1)
        tabs = tuple(p.SymbolCategoryTab(cid, label) for cid, label in CATEGORY_TABS)
        return p.ShowSymbolPad(
            session_id=st.session_id,
            frame_id=st.frame_id,
            active_category=st.active_category,
            categories=tabs,
            recent=tuple(st.recent_surfaces),
            page_items=tuple(i.surface for i in st.page_items),
            page=st.page,
            page_count=st.page_count,
            groups=self._groups(pages),
            focus_index=focus,
        )

    def _groups(self, pages: list[_Page]) -> tuple[p.SymbolGroupTab, ...]:
        known = CATEGORY_GROUPS.get(self.state.active_category, {})
        if not known:
            return ()
        out: list[p.SymbolGroupTab] = []
        seen: set[int] = set()
        for index, page in enumerate(pages):
            if page.group in seen or page.group not in known:
                continue
            seen.add(page.group)
            icon, label = known[page.group]
            out.append(p.SymbolGroupTab(icon, label, index))
        return tuple(out[: p.MAX_SYMBOL_GROUPS])
