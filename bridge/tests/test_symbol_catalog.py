from __future__ import annotations

from pathlib import Path

from auri.panel.symbol_catalog import (
    CATEGORY_GROUPS,
    CATEGORY_TABS,
    CAT_ARROW,
    CAT_EMOJI,
    CAT_GREEK,
    CAT_HALFWIDTH,
    CAT_KAOMOJI,
    CAT_MATH,
    CAT_ORDINAL,
    CAT_SUPERSUB,
    SymbolCatalog,
    SymbolRecent,
)
from auri.panel.symbol_pad import SymbolPadController
from auri.panel import protocol as p


ROOT = Path(__file__).resolve().parents[2]
_CANDIDATES = (
    ROOT / "bridge" / "tests" / "fixtures" / "symbol.bin",
    Path("/usr/share/auritype/symbol/symbol.bin"),
    ROOT.parent / "libauri" / "data" / "symbol" / "symbol.bin",
)
SYMBOL_BIN = next((p for p in _CANDIDATES if p.is_file()), _CANDIDATES[0])


def test_symbol_bin_browse_math() -> None:
    assert SYMBOL_BIN.is_file(), f"missing {SYMBOL_BIN}"
    cat = SymbolCatalog.load(SYMBOL_BIN)
    total, items = cat.browse(CAT_MATH, 0, 8)
    assert total >= 8
    assert items[0].surface


def test_symbol_recent_mru(tmp_path: Path) -> None:
    path = tmp_path / "symbol-recent.bin"
    recent = SymbolRecent(path)
    recent.record("a")
    recent.record("b")
    recent.record("a")
    assert recent.list() == ["a", "b"]
    reloaded = SymbolRecent(path)
    assert reloaded.list() == ["a", "b"]


def test_symbol_pad_stale_select_rejected(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AURI_SYMBOL_PATH", str(SYMBOL_BIN))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    # Force reload
    import auri.panel.symbol_catalog as sc

    sc._catalog = None
    sc._recent = None
    ctl = SymbolPadController()
    show = ctl.open()
    assert show is not None
    stale = p.UserSelectSymbol(
        session_id=show.session_id,
        frame_id=show.frame_id + 1,
        section=p.SYMBOL_SECTION_GRID,
        index=0,
    )
    assert ctl.select(stale) is None
    ok = p.UserSelectSymbol(
        session_id=show.session_id,
        frame_id=show.frame_id,
        section=p.SYMBOL_SECTION_GRID,
        index=0,
    )
    surface = ctl.select(ok)
    assert surface


def _fresh_controller(monkeypatch, tmp_path: Path) -> SymbolPadController:
    monkeypatch.setenv("AURI_SYMBOL_PATH", str(SYMBOL_BIN))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    import auri.panel.symbol_catalog as sc

    sc._catalog = None
    sc._recent = None
    return SymbolPadController()


def test_emoji_opens_on_faces_with_group_jumps(monkeypatch, tmp_path: Path) -> None:
    ctl = _fresh_controller(monkeypatch, tmp_path)
    show = ctl.open()
    assert show is not None
    assert show.active_category == CAT_EMOJI
    assert show.page_items[0] == "😀"
    labels = [g.label for g in show.groups]
    assert labels[0] == "笑脸" and "旗帜" in labels
    animals = next(g for g in show.groups if g.label == "动物")
    jump = ctl.navigate(
        p.UserSymbolNav(
            show.session_id, show.frame_id, p.SYMBOL_NAV_SELECT_PAGE, page=animals.page
        )
    )
    assert jump is not None and jump.page == animals.page
    # Every page belongs to one group, so the jump lands on the group's first glyph.
    assert jump.page_items[0] == "🐵"


def test_recent_updates_live_but_same_top_keeps_frame(
    monkeypatch, tmp_path: Path
) -> None:
    ctl = _fresh_controller(monkeypatch, tmp_path)
    show = ctl.open()
    assert show is not None and show.recent == ()
    pick = p.UserSelectSymbol(show.session_id, show.frame_id, p.SYMBOL_SECTION_GRID, 0)
    assert ctl.select(pick) == "😀"
    refreshed = ctl.refresh_after_commit(frame_id=show.frame_id + 1)
    assert refreshed is not None
    assert refreshed.recent[0] == "😀"
    assert refreshed.frame_id == show.frame_id + 1
    # Re-picking the already-first item: no new frame (😂😂😂 stays on same frame_id).
    again = p.UserSelectSymbol(
        refreshed.session_id, refreshed.frame_id, p.SYMBOL_SECTION_GRID, 0
    )
    assert ctl.select(again) == "😀"
    assert ctl.refresh_after_commit(frame_id=refreshed.frame_id + 1) is None
    other = p.UserSelectSymbol(
        refreshed.session_id, refreshed.frame_id, p.SYMBOL_SECTION_GRID, 1
    )
    second = ctl.select(other)
    assert second == refreshed.page_items[1]
    live = ctl.refresh_after_commit(frame_id=refreshed.frame_id + 1)
    assert live is not None and live.recent[:2] == (second, "😀")


def test_grid_focus_moves_and_wraps(monkeypatch, tmp_path: Path) -> None:
    ctl = _fresh_controller(monkeypatch, tmp_path)
    show = ctl.open()
    assert show is not None and show.focus_index == 0
    right = ctl.move_focus(1, 0)
    assert right is not None and right.focus_index == 1
    # Left from 0 wraps to last cell on the page.
    ctl.state.focus_index = 0
    wrapped = ctl.move_focus(-1, 0)
    assert wrapped is not None and wrapped.focus_index == len(wrapped.page_items) - 1
    # Up from first row stops (no frame).
    ctl.state.focus_index = 0
    assert ctl.move_focus(0, -1) is None
    down = ctl.move_focus(0, 1)
    assert down is not None and down.focus_index == 8  # emoji 8 columns
    page = ctl.step(1)
    assert page is not None and page.focus_index == 0
    surface = ctl.commit_focus()
    assert surface == page.page_items[0]


def test_reopen_returns_to_last_category_and_page(monkeypatch, tmp_path: Path) -> None:
    ctl = _fresh_controller(monkeypatch, tmp_path)
    show = ctl.open()
    assert show is not None
    show = ctl.navigate(
        p.UserSymbolNav(show.session_id, show.frame_id, p.SYMBOL_NAV_NEXT_PAGE)
    )
    assert show is not None and show.page == 1
    math = ctl.navigate(
        p.UserSymbolNav(
            show.session_id,
            show.frame_id,
            p.SYMBOL_NAV_SELECT_CATEGORY,
            category_id=CAT_MATH,
        )
    )
    assert math is not None and math.page == 0
    assert [g.label for g in math.groups] == [
        "算术",
        "关系",
        "集合",
        "分析",
        "几何",
        "数集",
    ]
    back = ctl.navigate(
        p.UserSymbolNav(
            math.session_id,
            math.frame_id,
            p.SYMBOL_NAV_SELECT_CATEGORY,
            category_id=CAT_EMOJI,
        )
    )
    assert back is not None and back.page == 1
    ctl.close()
    reopened = ctl.open()
    assert reopened is not None
    assert (reopened.active_category, reopened.page) == (CAT_EMOJI, 1)
    assert ctl.step(-1) is not None
    assert ctl.step(-1) is None, "no frame past the first page"


def test_all_sixteen_categories_are_complete_pure_and_grouped() -> None:
    cat = SymbolCatalog.load(SYMBOL_BIN)
    assert len(CATEGORY_TABS) == 16
    for cid, label in CATEGORY_TABS:
        total, _ = cat.browse(cid, 0, 1)
        assert total > 0, f"{label} ({cid}) is empty"
        items = [it.surface for it in cat._by_cat[cid]]
        assert len(items) == len(set(items)), f"duplicate surface in {label}"
        spans = cat.group_spans(cid)
        expected_groups = sorted(CATEGORY_GROUPS[cid].keys())
        assert [g for g, _, _ in spans] == expected_groups, f"group mismatch in {label}"

    greek = {it.surface for it in cat._by_cat[CAT_GREEK]}
    assert {"Α", "Ω", "α", "ω", "ς", "ε", "ψ"} <= greek

    ordinal = {it.surface for it in cat._by_cat[CAT_ORDINAL]}
    assert {"⓪", "①", "㊿", "Ⅰ", "Ⅿ", "ⅰ", "ⅿ", "Ⓐ", "⒵"} <= ordinal
    assert "½" not in ordinal

    supersub = {it.surface for it in cat._by_cat[CAT_SUPERSUB]}
    assert {"⁰", "₉", "ᴬ", "ᵂ", "ᵃ", "ᶻ", "½"} <= supersub
    assert not ({"™", "®", "©"} & supersub)

    arrows = {it.surface for it in cat._by_cat[CAT_ARROW]}
    assert {"←", "↑", "→", "↓", "⬅", "⬆", "➡", "⬇"} <= arrows
    assert not ({"«", "»", "☇"} & arrows)

    halfwidth = {it.surface for it in cat._by_cat[CAT_HALFWIDTH]}
    assert " " not in halfwidth and "½" not in halfwidth

    kaomoji_total, _ = cat.browse(CAT_KAOMOJI, 0, 1)
    assert kaomoji_total >= 100
