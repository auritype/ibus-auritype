#!/usr/bin/env python3
"""Panel Protocol v1：Python codec 必须与 Rust golden vectors 逐字节一致。"""

from __future__ import annotations

import math
import unittest
from pathlib import Path

from auri.panel import protocol as p

GOLDEN = Path(__file__).resolve().parents[2] / "panel" / "proto" / "tests" / "golden"

CASES: list[tuple[str, p.Msg, int]] = [
    ("hello", p.Hello(1, 4242), 1),
    (
        "set_style",
        p.SetStyle(
            p.Style(
                families=("Noto Sans CJK SC", "思源黑体"),
                fallback=("Droid Sans Fallback",),
                size=20.0,
                weight=700,
                italic=True,
                line_height=1.5,
                letter_spacing=0.5,
                color=0x112233FF,
                scale_with_system=False,
                orientation=p.ORIENT_VERTICAL,
            )
        ),
        2,
    ),
    ("set_style_default", p.SetStyle(p.Style()), 3),
    (
        "set_anchor",
        p.SetAnchor(
            7, p.Rect(-1920, 232, 2, 18), 1.25, p.COORD_X11_ROOT, p.QUALITY_CARET
        ),
        4,
    ),
    (
        "set_anchor_window",
        p.SetAnchor(
            8, p.Rect(1968, 304, 0, 18), 1.0, p.COORD_LOGICAL, p.QUALITY_WINDOW
        ),
        10,
    ),
    (
        "show",
        p.Show(
            frame_id=0x0102030405060708,
            epoch=7,
            highlight=1,
            page=2,
            page_count=5,
            candidates=(
                p.Candidate("1", "江苏省", "jiāng sū shěng", p.BADGE_NONE),
                p.Candidate("2", "将", "", p.BADGE_CLOUD),
            ),
            aux="jiang'su'sheng",
            preedit=p.Preedit("jiangsusheng", 5),
            aux_badge=p.BADGE_CLOUD,
        ),
        5,
    ),
    ("show_minimal", p.Show(1, 1, -1, 0, 0), 6),
    (
        "show_with_spans",
        p.Show(
            frame_id=42,
            epoch=3,
            highlight=0,
            page=0,
            page_count=1,
            candidates=(p.Candidate("1", "你好", "", p.BADGE_NONE),),
            aux=None,
            preedit=p.Preedit(
                "你好ni",
                4,
                dim_from=2,
                spans=(
                    p.PreeditSpan(
                        0, len("你好".encode()), p.SPAN_STYLE_UNDERLINE_SOLID
                    ),
                    p.PreeditSpan(
                        len("你好".encode()),
                        len("你好ni".encode()),
                        p.SPAN_STYLE_UNDERLINE_DOTTED,
                    ),
                    p.PreeditSpan(
                        len("你好".encode()),
                        len("你好ni".encode()),
                        p.SPAN_STYLE_DIM,
                    ),
                ),
            ),
            aux_badge=p.BADGE_NONE,
        ),
        11,
    ),
    (
        "show_with_hint",
        p.Show(
            frame_id=43,
            epoch=4,
            highlight=0,
            page=0,
            page_count=1,
            candidates=(p.Candidate("1", "上海", "", p.BADGE_NONE),),
            aux=None,
            preedit=p.Preedit("shgnhai", 7, hint=" -> Shànghǎi"),
            aux_badge=p.BADGE_NONE,
        ),
        12,
    ),
    ("hide", p.Hide(7), 7),
    (
        "show_symbol_pad",
        p.ShowSymbolPad(
            session_id=11,
            frame_id=22,
            active_category=p.SYMBOL_CAT_MATH,
            categories=(
                p.SymbolCategoryTab(p.SYMBOL_CAT_EMOJI, "表情"),
                p.SymbolCategoryTab(p.SYMBOL_CAT_MATH, "数学"),
            ),
            recent=("π", "😀"),
            page_items=("≤", "≥", "α"),
            page=0,
            page_count=2,
            groups=(
                p.SymbolGroupTab("😀", "笑脸", 0),
                p.SymbolGroupTab("🐶", "动物", 1),
            ),
            focus_index=0,
        ),
        20,
    ),
    ("hide_symbol_pad", p.HideSymbolPad(11), 21),
    (
        "user_select_symbol",
        p.UserSelectSymbol(11, 22, p.SYMBOL_SECTION_GRID, 1),
        22,
    ),
    (
        "user_symbol_nav",
        p.UserSymbolNav(
            11,
            22,
            p.SYMBOL_NAV_SELECT_CATEGORY,
            category_id=p.SYMBOL_CAT_GREEK,
        ),
        23,
    ),
    ("heartbeat", p.Heartbeat(), 8),
    ("shutdown", p.Shutdown(), 9),
    ("hello_ack", p.HelloAck(1, 0, 0), 1),
    ("ack", p.Ack(99, 412, 38), 2),
    ("user_select", p.UserSelect(99, 3), 3),
    ("user_page", p.UserPage(99, -1), 4),
    ("user_action", p.UserAction(99, p.ACTION_OPEN_PREFERENCES), 7),
    ("user_select_suggestion", p.UserSelectSuggestion(99, 2), 8),
    ("pong", p.Pong(), 5),
    ("log", p.Log(2, p.LOG_SCALE_LIMITATION, "HDMI-1 scale 2"), 6),
    (
        "show_with_suggestions",
        p.Show(
            frame_id=50,
            epoch=5,
            highlight=0,
            page=0,
            page_count=1,
            candidates=(p.Candidate("1", "你好", "", p.BADGE_NONE),),
            aux="您好",
            preedit=p.Preedit("nihao", 5),
            aux_badge=p.BADGE_NEURAL,
            suggestions=("您好", None, "你好呀", None, None),
        ),
        13,
    ),
]


def _float_equal(a: p.Msg, b: p.Msg) -> bool:
    """Golden floats are f32; compare after f32 rounding."""
    if isinstance(a, p.SetStyle) and isinstance(b, p.SetStyle):
        sa, sb = a.style, b.style
        return all(
            math.isclose(getattr(sa, f), getattr(sb, f), rel_tol=1e-6)
            for f in ("size", "line_height", "letter_spacing")
        ) and (sa.families, sa.fallback, sa.weight, sa.italic, sa.color) == (
            sb.families,
            sb.fallback,
            sb.weight,
            sb.italic,
            sb.color,
        )
    if isinstance(a, p.SetAnchor) and isinstance(b, p.SetAnchor):
        return math.isclose(a.scale, b.scale, rel_tol=1e-6) and (
            a.epoch,
            a.rect,
            a.coord_space,
            a.quality,
        ) == (b.epoch, b.rect, b.coord_space, b.quality)
    return a == b


class GoldenVectorTests(unittest.TestCase):
    def test_encode_matches_rust_golden(self) -> None:
        for name, msg, seq in CASES:
            with self.subTest(name=name):
                golden = (GOLDEN / f"{name}.bin").read_bytes()
                self.assertEqual(p.encode(msg, seq), golden)

    def test_decode_rust_golden(self) -> None:
        for name, msg, seq in CASES:
            with self.subTest(name=name):
                golden = (GOLDEN / f"{name}.bin").read_bytes()
                got_seq, got = p.decode(golden)
                self.assertEqual(got_seq, seq)
                self.assertTrue(_float_equal(got, msg), f"{got!r} != {msg!r}")

    def test_every_golden_file_is_covered(self) -> None:
        names = {n for n, _m, _s in CASES}
        files = {f.stem for f in GOLDEN.glob("*.bin")}
        self.assertEqual(files, names)


class ErrorPathTests(unittest.TestCase):
    def test_symbol_nav_close_roundtrip(self) -> None:
        msg = p.UserSymbolNav(11, 22, p.SYMBOL_NAV_CLOSE)
        raw = p.encode(msg, 30)
        assert raw is not None
        seq, got = p.decode(raw)
        self.assertEqual(seq, 30)
        self.assertEqual(got, msg)

    def test_rejects_bad_header(self) -> None:
        good = p.encode(p.Hide(1), 0)
        assert good is not None
        with self.assertRaises(p.PanelDecodeError):
            p.decode(b"\x00" + good[1:])
        with self.assertRaises(p.PanelDecodeError):
            p.decode(good[:4] + b"\x02\x00" + good[6:])
        with self.assertRaises(p.PanelDecodeError):
            p.decode(good + b"\x00")
        with self.assertRaises(p.PanelDecodeError):
            p.decode(good[:10])

    def test_rejects_unknown_type(self) -> None:
        good = p.encode(p.Heartbeat(), 0)
        assert good is not None
        with self.assertRaises(p.PanelDecodeError):
            p.decode(good[:6] + (0x7777).to_bytes(2, "little") + good[8:])

    def test_oversized_frame_returns_none(self) -> None:
        big = p.Candidate("1", "字" * 30000)
        self.assertIsNone(p.encode(p.Show(1, 1, 0, 0, 1, (big,)), 0))

    def test_show_without_aux_badge_byte_decodes_as_none(self) -> None:
        good = p.encode(p.Show(1, 1, 0, 0, 0, aux="您好", aux_badge=p.BADGE_NEURAL), 1)
        assert good is not None
        payload = good[16:-2]
        frame = good[:8] + len(payload).to_bytes(4, "little") + good[12:16] + payload
        show = p.decode(frame)[1]
        assert isinstance(show, p.Show)
        self.assertEqual(show.aux, "您好")
        self.assertEqual(show.aux_badge, p.BADGE_NONE)
        self.assertEqual(show.edge, 0)

    def test_show_edge_roundtrip_and_missing_byte(self) -> None:
        good = p.encode(p.Show(1, 1, 0, 1, 3, edge=-1), 1)
        assert good is not None
        show = p.decode(good)[1]
        assert isinstance(show, p.Show)
        self.assertEqual(show.edge, -1)
        payload = good[16:-1]
        frame = good[:8] + len(payload).to_bytes(4, "little") + good[12:16] + payload
        rested = p.decode(frame)[1]
        assert isinstance(rested, p.Show)
        self.assertEqual(rested.edge, 0)
        unknown = bytearray(good)
        unknown[-1] = 9
        weird = p.decode(bytes(unknown))[1]
        assert isinstance(weird, p.Show)
        self.assertEqual(weird.edge, 0)

    def test_trailing_bytes_ignored(self) -> None:
        good = p.encode(p.Hide(3), 0)
        assert good is not None
        payload = good[16:] + b"\x01\x02"
        frame = good[:8] + len(payload).to_bytes(4, "little") + good[12:16] + payload
        self.assertEqual(p.decode(frame)[1], p.Hide(3))


if __name__ == "__main__":
    unittest.main()
