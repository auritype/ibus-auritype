#!/usr/bin/env python3
"""候选读音：Exact 不进面板；Fuzzy/Correction 内嵌串嵌进候选 text。

* 帧里的精确读音仍要拷出（含 match_quality）；
* 引擎内嵌「随(suí)时」→ 候选 text；紧凑带调拼音不进 Preedit.hint；
* 旧帧整段括号 reading 不嵌候选。

本测试用真实 ctypes 结构体驱动 `copy_projection` / `_render_candidates` /
`_paint_copied`，不依赖真实输入法会话。
"""

from __future__ import annotations

import ctypes
import types
import unittest

from auri.abi.types import (
    AURI_CANDIDATE_BASELINE_SIZE,
    AURI_CANDIDATE_V5_SIZE,
    AURI_MATCH_QUALITY_EXACT,
    AURI_MATCH_QUALITY_FUZZY,
    AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
    auri_candidate_t,
    auri_candidates_t,
    auri_string_t,
    verify_layout,
)
from auri.abi.utils import CopiedProjection
from auri.adapters.frame_renderer import IBusFrameRenderer
from auri.panel.protocol import Preedit
from panel_fakes import FakePanelClient, fake_presenter


def _abi_string_t(text: str, keep: list) -> auri_string_t:
    raw = text.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    keep.append(buf)
    out = auri_string_t()
    out.size = ctypes.sizeof(auri_string_t)
    out.data = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint8))
    out.len = len(raw)
    return out


def _candidate_items(rows, keep: list):
    """rows = [(text, label, reading[, quality]), ...] → stride 数组地址。"""
    item_size = ctypes.sizeof(auri_candidate_t)
    buf = ctypes.create_string_buffer(item_size * max(len(rows), 1))
    keep.append(buf)
    for i, row in enumerate(rows):
        if len(row) == 4:
            text, label, reading, quality = row
        else:
            text, label, reading = row
            quality = AURI_MATCH_QUALITY_EXACT
        cand = auri_candidate_t.from_buffer(buf, i * item_size)
        cand.size = item_size
        cand.text = _abi_string_t(text, keep)
        cand.label = _abi_string_t(label, keep)
        cand.reading = _abi_string_t(reading, keep)
        cand._reserved0 = int(quality)
    return ctypes.addressof(buf), item_size


def _candidates_view(rows, *, page: int = 0, highlighted: int = 0):
    keep: list = []
    addr, item_size = _candidate_items(rows, keep)
    return types.SimpleNamespace(
        num=len(rows),
        page=page,
        highlighted=highlighted,
        items=addr,
        item_stride=item_size,
        _keepalive=keep,
    )


def _output_view(rows):
    c = auri_candidates_t()
    c.size = ctypes.sizeof(auri_candidates_t)
    view = _candidates_view(rows)
    c.items = view.items
    c.item_stride = view.item_stride
    c.num = view.num
    c.page = view.page
    c.highlighted = view.highlighted
    return types.SimpleNamespace(
        epoch=None,
        preedit=None,
        candidates=ctypes.pointer(c),
        prediction=None,
        frame_id=1,
        error=0,
        mode=0,
        execution_state=0,
        lock_obs=0,
        _keepalive=view,
    )


class _FakeEngine:
    def commit_text(self, _text) -> None:
        pass

    def update_preedit_text(self, _text, _cursor, _visible) -> None:
        pass

    def hide_preedit_text(self) -> None:
        pass


def _renderer() -> tuple[IBusFrameRenderer, FakePanelClient]:
    presenter, client = fake_presenter()
    renderer = IBusFrameRenderer(
        _FakeEngine(), session=types.SimpleNamespace(sid=1), presenter=presenter
    )
    return renderer, client


def _column(client: FakePanelClient, field: str) -> list[str]:
    return [getattr(c, field) for c in client.last_show.candidates]


def _seed_preedit(renderer: IBusFrameRenderer, text: str = "shgnhai") -> None:
    renderer._deliver_preedit(
        text,
        len(text),
        AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
    )


class CandidateLayoutTests(unittest.TestCase):
    """`auri_candidate_t` 尾部追加 `reading`（尺寸版本化 ABI）。"""

    def test_sizeof_matches_header(self) -> None:
        verify_layout()  # 导入期已跑；此处显式复验（ctypes ↔ auri.h §6.1）
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(auri_candidate_t), 80)
            # baseline = 最旧可接受步长（v5），expected = 当前 ABI 尺寸
            self.assertEqual(AURI_CANDIDATE_BASELINE_SIZE, 56)
            self.assertEqual(ctypes.sizeof(auri_candidate_t), 80)
            self.assertEqual(AURI_CANDIDATE_V5_SIZE, 56)
            self.assertEqual(auri_candidate_t.reading.offset, 56)
        else:
            self.assertEqual(ctypes.sizeof(auri_candidate_t), 68)
            self.assertEqual(AURI_CANDIDATE_V5_SIZE, 48)
        self.assertEqual(auri_candidate_t.text.offset, 8)
        self.assertEqual(auri_candidate_t.label.offset, 32)


class CopyProjectionReadingTests(unittest.TestCase):
    def test_reading_is_copied_out_of_the_borrowed_frame(self) -> None:
        from auri.abi.utils import copy_projection

        o = _output_view(
            [
                # 整词命中：有读音
                ("中国", "1", "zhōngguó"),
                # 组合路径：无读音 → 零长
                ("中", "2", ""),
            ]
        )
        cp = copy_projection(1, o)
        self.assertEqual(
            cp.candidates,
            [
                ("中国", "1", "zhōngguó", AURI_MATCH_QUALITY_EXACT),
                ("中", "2", "", AURI_MATCH_QUALITY_EXACT),
            ],
            "reading + match_quality 必须与 text/label 一起拷出借用帧",
        )

    def test_match_quality_is_copied_from_reserved0(self) -> None:
        from auri.abi.utils import copy_projection

        o = _output_view(
            [("上海", "1", "shànghǎi", AURI_MATCH_QUALITY_FUZZY)]
        )
        cp = copy_projection(1, o)
        self.assertEqual(
            cp.candidates,
            [("上海", "1", "shànghǎi", AURI_MATCH_QUALITY_FUZZY)],
        )


class CandidateReadingColumnTests(unittest.TestCase):
    """精确/紧凑读音不进面板；内嵌「随(suí)时」嵌进候选 text。"""

    ROWS = [
        ("中国", "1", "zhōngguó"),
        ("中", "2", ""),
    ]

    def test_exact_reading_stays_off_the_panel(self) -> None:
        renderer, client = _renderer()
        renderer._render_candidates(_candidates_view(self.ROWS))
        self.assertEqual(_column(client, "text"), ["中国", "中"])
        self.assertEqual(_column(client, "label"), ["1", "2"])
        self.assertEqual(_column(client, "reading"), ["", ""])

    def test_missing_labels_fall_back_to_slot_ordinals(self) -> None:
        renderer, client = _renderer()
        renderer._render_candidates(
            _candidates_view([("中", "", ""), ("国", "", "guó")])
        )
        self.assertEqual(_column(client, "label"), ["1", "2"])
        self.assertEqual(_column(client, "text"), ["中", "国"])
        self.assertEqual(_column(client, "reading"), ["", ""])

    def test_compact_fuzzy_reading_stays_off_preedit_hint(self) -> None:
        """紧凑拼音 Fuzzy 焦点：候选 text 保持词条；组合区无 hint。"""
        renderer, client = _renderer()
        _seed_preedit(renderer)
        renderer._render_candidates(
            _candidates_view(
                [
                    ("上海", "1", "shànghǎi", AURI_MATCH_QUALITY_FUZZY),
                    ("水源", "2", "shuǐyuán", AURI_MATCH_QUALITY_EXACT),
                ]
            )
        )
        self.assertEqual(_column(client, "text"), ["上海", "水源"])
        self.assertEqual(_column(client, "reading"), ["", ""])
        self.assertEqual(client.last_show.preedit, Preedit("shgnhai", 7))

    def test_exact_focus_has_no_hint(self) -> None:
        renderer, client = _renderer()
        _seed_preedit(renderer)
        renderer._render_candidates(
            _candidates_view(
                [("上海", "1", "shànghǎi", AURI_MATCH_QUALITY_EXACT)]
            )
        )
        self.assertEqual(_column(client, "text"), ["上海"])
        self.assertEqual(client.last_show.preedit, Preedit("shgnhai", 7))

    def test_legacy_paren_reading_is_not_inlined(self) -> None:
        """旧帧整段括号不嵌进 text，也不进 hint。"""
        renderer, client = _renderer()
        _seed_preedit(renderer)
        renderer._render_candidates(
            _candidates_view(
                [("随缘", "1", "(suí yuán)", AURI_MATCH_QUALITY_FUZZY)]
            )
        )
        self.assertEqual(_column(client, "text"), ["随缘"])
        self.assertEqual(client.last_show.preedit, Preedit("shgnhai", 7))

    def test_inline_annotated_reading_becomes_candidate_text(self) -> None:
        """引擎内嵌「随(suí)时」写进候选 text；不依赖 match_quality。"""
        renderer, client = _renderer()
        _seed_preedit(renderer)
        # Exact quality：模拟链路丢失 match_quality 时仍应嵌读音。
        renderer._render_candidates(
            _candidates_view(
                [("随时", "1", "随(suí)时", AURI_MATCH_QUALITY_EXACT)]
            )
        )
        self.assertEqual(_column(client, "text"), ["随(suí)时"])
        self.assertEqual(_column(client, "reading"), [""])
        self.assertEqual(client.last_show.preedit, Preedit("shgnhai", 7))

    def test_paint_copied_compact_fuzzy_has_no_hint(self) -> None:
        renderer, client = _renderer()
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=0,
            mode=0,
            execution_state=0,
            preedit="shgnhai",
            preedit_cursor=7,
            preedit_surfaces=AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
            candidates=[
                ("上海", "1", "shànghǎi", AURI_MATCH_QUALITY_FUZZY),
                ("中国", "2", "zhōngguó", AURI_MATCH_QUALITY_EXACT),
            ],
            highlighted=0,
        )
        renderer._paint_copied(copied)
        self.assertEqual(_column(client, "text"), ["上海", "中国"])
        self.assertEqual(_column(client, "reading"), ["", ""])
        self.assertEqual(client.last_show.preedit, Preedit("shgnhai", 7))


if __name__ == "__main__":
    unittest.main()
