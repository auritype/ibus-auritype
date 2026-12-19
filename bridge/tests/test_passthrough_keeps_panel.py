#!/usr/bin/env python3
"""PassThrough 空帧（裸 Ctrl 等）不得清掉组合中的候选窗。"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from auri.abi.types import AURI_DISPO_CONSUMED, AURI_DISPO_PASSED_THROUGH
from auri.adapters.frame_renderer import IBusFrameRenderer
from auri.adapters.input_adapter import should_replace_key_projection
from auri.panel.presenter import CandidateItem
from panel_fakes import fake_presenter


class _Frame:
    def __init__(self, disposition: int = AURI_DISPO_PASSED_THROUGH) -> None:
        self.commit = None
        self.preedit = None
        self.candidates = None
        self.prediction = None
        self.disposition = disposition


class ReplaceProjectionPolicyTests(unittest.TestCase):
    def test_key_release_never_replaces(self) -> None:
        frame = MagicMock(preedit=None, candidates=None, commit=None)
        self.assertFalse(
            should_replace_key_projection(False, AURI_DISPO_CONSUMED, frame)
        )

    def test_passthrough_empty_keeps_mirror(self) -> None:
        """裸 Ctrl 按下：PassThrough + 空投影 → 不得 replace。"""
        frame = MagicMock(preedit=None, candidates=None, commit=None)
        self.assertFalse(
            should_replace_key_projection(True, AURI_DISPO_PASSED_THROUGH, frame)
        )

    def test_consumed_always_replaces(self) -> None:
        frame = MagicMock(preedit=None, candidates=None, commit=None)
        self.assertTrue(should_replace_key_projection(True, AURI_DISPO_CONSUMED, frame))

    def test_passthrough_with_paint_replaces(self) -> None:
        frame = MagicMock(preedit=object(), candidates=None, commit=None)
        self.assertTrue(
            should_replace_key_projection(True, AURI_DISPO_PASSED_THROUGH, frame)
        )

    def test_forced_passthrough_empty_replaces(self) -> None:
        """Caps flush：PassThrough + 空投影，但这是真实清屏。"""
        frame = MagicMock(preedit=None, candidates=None, commit=None)
        self.assertTrue(
            should_replace_key_projection(
                True, AURI_DISPO_PASSED_THROUGH, frame, force=True
            )
        )

    def test_force_never_overrides_key_release(self) -> None:
        frame = MagicMock(preedit=None, candidates=None, commit=None)
        self.assertFalse(
            should_replace_key_projection(
                False, AURI_DISPO_PASSED_THROUGH, frame, force=True
            )
        )


class PassthroughKeepsPanelTests(unittest.TestCase):
    def test_empty_passthrough_press_keeps_candidates(self) -> None:
        engine = MagicMock()
        presenter, client = fake_presenter()
        renderer = IBusFrameRenderer(
            engine, session=MagicMock(sid=1), presenter=presenter
        )
        renderer._set_candidates(
            [CandidateItem("你好"), CandidateItem("拟好")],
            highlighted=0,
            page=0,
            page_size=10,
        )
        renderer._set_aux("ni'hao")
        self.assertTrue(client.visible)

        empty = _Frame(AURI_DISPO_PASSED_THROUGH)
        replace = should_replace_key_projection(True, empty.disposition, empty)
        self.assertFalse(replace, "Ctrl 等 PassThrough 空帧不得全量替换")
        # 只验证 paint 策略；presented 回执需真实 ABI 帧，此处跳过。
        with renderer._panel_batch():
            if replace:
                renderer._paint_preedit_candidates_from_frame(empty)
            else:
                renderer._paint_present_fields_if_any(empty)

        self.assertTrue(client.visible, "候选窗应保持可见")
        self.assertEqual(
            [c.text for c in client.last_show.candidates], ["你好", "拟好"]
        )
        self.assertEqual(client.last_show.aux, "ni'hao")

    def test_forced_empty_passthrough_clears_candidates(self) -> None:
        """Caps 按下 flush 后：空 PassThrough 帧必须清掉组合窗。"""
        engine = MagicMock()
        presenter, client = fake_presenter()
        renderer = IBusFrameRenderer(
            engine, session=MagicMock(sid=1), presenter=presenter
        )
        renderer._set_candidates(
            [CandidateItem("你好")], highlighted=0, page=0, page_size=10
        )
        renderer._set_aux("ni'hao")
        self.assertTrue(client.visible)

        empty = _Frame(AURI_DISPO_PASSED_THROUGH)
        replace = should_replace_key_projection(
            True, empty.disposition, empty, force=True
        )
        self.assertTrue(replace, "Caps 空 PassThrough 帧必须全量替换")
        with renderer._panel_batch():
            renderer._paint_preedit_candidates_from_frame(empty)

        self.assertFalse(client.visible, "候选窗应被清空")

    def test_empty_consumed_clears_candidates(self) -> None:
        engine = MagicMock()
        presenter, client = fake_presenter()
        renderer = IBusFrameRenderer(
            engine, session=MagicMock(sid=1), presenter=presenter
        )
        renderer._set_candidates(
            [CandidateItem("你好")], highlighted=0, page=0, page_size=10
        )
        renderer._set_aux("ni")
        empty = _Frame(AURI_DISPO_CONSUMED)
        replace = should_replace_key_projection(True, empty.disposition, empty)
        self.assertTrue(replace)
        # FakeSession 跳过 copy_projection；直接走 paint 路径验证清窗。
        with renderer._panel_batch():
            renderer._paint_preedit_candidates_from_frame(empty)
        self.assertFalse(client.visible)


if __name__ == "__main__":
    unittest.main()
