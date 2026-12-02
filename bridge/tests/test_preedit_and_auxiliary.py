#!/usr/bin/env python3
"""Tests for preedit underline and the candidate-panel auxiliary line."""

from __future__ import annotations

import ctypes
import unittest
from unittest.mock import MagicMock

from auri.abi.types import (
    AURI_DISPO_CONSUMED,
    AURI_PREEDIT_KIND_CONTINUATION_HOLD,
    AURI_PREEDIT_KIND_TEXT,
    AURI_PREEDIT_SURFACE_HOST,
    AURI_PREEDIT_SURFACE_PANEL_AUX,
    AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
    AURI_SPAN_STYLE_DIM,
    AURI_SPAN_STYLE_UNDERLINE_DOTTED,
    AURI_SPAN_STYLE_UNDERLINE_SOLID,
    AURI_SUCCESS,
    auri_epoch_t,
    auri_output_t,
    auri_preedit_t,
    auri_span_t,
    auri_string_t,
    preedit_surfaces_for_kind,
)
from auri.abi.utils import CopiedProjection, copy_projection, resolve_preedit_surfaces
from auri.adapters.frame_renderer import IBusFrameRenderer
from auri.domain.syllables import format_auxiliary_text, split_raw_syllables
from auri.panel import protocol as panel_proto
from panel_fakes import fake_presenter


class SyllableSegmentationTests(unittest.TestCase):
    def test_empty(self) -> None:
        self.assertEqual(format_auxiliary_text(""), "")
        self.assertEqual(split_raw_syllables(""), [])

    def test_single_syllable(self) -> None:
        self.assertEqual(format_auxiliary_text("shan"), "shan")
        self.assertEqual(format_auxiliary_text("xian"), "xian")

    def test_shanzhen(self) -> None:
        self.assertEqual(format_auxiliary_text("shanzhen"), "shan'zhen")
        self.assertEqual(format_auxiliary_text("shan'zhen"), "shan'zhen")

    def test_wo_ai_beijing_daxue(self) -> None:
        # User entered explicit apostrophes
        self.assertEqual(
            format_auxiliary_text("wo'ai'beijing'daxue"),
            "wo'ai'beijing'daxue",
        )
        # Automatic greedy segmentation when without apostrophes
        self.assertEqual(
            format_auxiliary_text("woaibeijingdaxue"),
            "wo'ai'bei'jing'da'xue",
        )

    def test_compound_and_vowel_initials(self) -> None:
        self.assertEqual(format_auxiliary_text("fangan"), "fang'an")
        self.assertEqual(format_auxiliary_text("changan"), "chang'an")
        self.assertEqual(format_auxiliary_text("tiananmen"), "tian'an'men")
        self.assertEqual(format_auxiliary_text("xi'an"), "xi'an")

    def test_backtracking_syllables(self) -> None:
        self.assertEqual(split_raw_syllables("jinguo"), ["jin", "guo"])
        self.assertEqual(format_auxiliary_text("jinguo"), "jin'guo")
        self.assertEqual(split_raw_syllables("sanguo"), ["san", "guo"])
        self.assertEqual(format_auxiliary_text("sanguo"), "san'guo")
        self.assertEqual(split_raw_syllables("hanguo"), ["han", "guo"])
        self.assertEqual(format_auxiliary_text("hanguo"), "han'guo")

    def test_incomplete_prefixes(self) -> None:
        self.assertEqual(format_auxiliary_text("shanzh"), "shan'zh")
        self.assertEqual(format_auxiliary_text("nih"), "ni'h")
        self.assertEqual(format_auxiliary_text("w"), "w")

    def test_mixed_chinese_and_pinyin(self) -> None:
        self.assertEqual(format_auxiliary_text("山zhen"), "山'zhen")
        self.assertEqual(
            format_auxiliary_text("江苏省kunshanshiyushanzhen"),
            "江苏省'kun'shan'shi'yu'shan'zhen",
        )


class FrameRendererPreeditAndAuxiliaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = MagicMock()
        self.session = MagicMock()
        self.session.accept_sync_frame.return_value = True
        self.session.frame_is_applicable.return_value = True
        self.session.sid = 1
        presenter, self.panel = fake_presenter()
        self.renderer = IBusFrameRenderer(
            self.engine, self.session, presenter=presenter
        )

    def test_format_aux_is_suggestion_text_only(self) -> None:
        self.assertEqual(IBusFrameRenderer._format_aux("泥"), "泥")
        self.assertEqual(IBusFrameRenderer._format_aux(None), "")
        self.assertEqual(
            IBusFrameRenderer._suggestion_badge(1), panel_proto.BADGE_NEURAL
        )
        self.assertEqual(
            IBusFrameRenderer._suggestion_badge(2), panel_proto.BADGE_CLOUD
        )
        self.assertEqual(IBusFrameRenderer._suggestion_badge(0), panel_proto.BADGE_USER)

    def test_hold_preedit_stays_in_panel_and_suppresses_host_preedit(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="杭州",
            preedit_kind=AURI_PREEDIT_KIND_CONTINUATION_HOLD,
            preedit_cursor=len("杭州"),
            candidates=[],
            prediction=None,
        )
        self.renderer._paint_copied(copied)
        self.engine.show_preedit_text.assert_not_called()
        self.assertIsNone(self.renderer._panel_preedit)
        self.assertEqual(self.renderer._aux_text, "杭州")
        self.assertTrue(self.renderer._host_hold_visible)
        self.engine.hide_preedit_text.assert_called()

    def test_clear_preedit_clears_visible_hold_explicitly(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="杭州",
            preedit_kind=AURI_PREEDIT_KIND_CONTINUATION_HOLD,
            preedit_cursor=len("杭州"),
            candidates=[],
        )
        self.renderer._paint_copied(copied)
        self.renderer.clear_preedit_on_ibus()
        self.assertFalse(self.renderer._host_hold_visible)
        self.assertEqual(self.renderer._aux_text, "")
        self.engine.hide_preedit_text.assert_called()

    def test_paint_copied_shows_prediction_in_auxiliary(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="ni",
            preedit_cursor=2,
            preedit_spans=[],
            prediction="泥",
            prediction_mode=0,
            enhancement_provenance=2,
        )
        self.renderer._paint_copied(copied)
        self.assertEqual(self.panel.last_show.aux, "泥")
        self.assertEqual(self.panel.last_show.aux_badge, panel_proto.BADGE_CLOUD)

    def test_paint_copied_updates_preedit_and_auxiliary(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="shanzhen",
            preedit_cursor=8,
            preedit_spans=[(0, 8, AURI_SPAN_STYLE_UNDERLINE_DOTTED)],
        )

        self.renderer._paint_copied(copied)

        pre_arg, cursor_arg, visible_arg = self.engine.update_preedit_text.call_args[0]
        self.assertEqual(pre_arg.get_text(), "")
        self.assertEqual(cursor_arg, 0)
        self.assertFalse(visible_arg)

        shows = self.panel.of(panel_proto.Show)
        self.assertEqual(
            shows[-1].preedit,
            panel_proto.Preedit(
                "shanzhen",
                8,
                spans=(
                    panel_proto.PreeditSpan(
                        0, 8, panel_proto.SPAN_STYLE_UNDERLINE_DOTTED
                    ),
                ),
            ),
        )
        self.engine.update_auxiliary_text.assert_not_called()
        self.engine.update_lookup_table.assert_not_called()

    def test_clear_preedit_hides_preedit_and_auxiliary(self) -> None:
        # First paint
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="wo'ai'beijing'daxue",
            preedit_cursor=19,
        )
        self.renderer._paint_copied(copied)
        self.assertTrue(self.panel.visible, "只有拼音时面板 header 仍然出现")
        self.assertEqual(
            self.panel.last_show.preedit,
            panel_proto.Preedit("wo'ai'beijing'daxue", 19),
        )

        # Now clear
        self.renderer.clear_preedit_on_ibus()
        self.assertFalse(self.panel.visible, "无候选也无辅助行 → 面板隐藏")
        self.engine.hide_preedit_text.assert_called_once()
        self.engine.hide_auxiliary_text.assert_not_called()

    def test_copy_projection_extracts_preedit_spans(self) -> None:
        # Construct raw auri_output_t with preedit and spans
        span = auri_span_t(
            size=ctypes.sizeof(auri_span_t),
            start=0,
            end=8,
            style=AURI_SPAN_STYLE_UNDERLINE_DOTTED,
        )
        span_buf = (auri_span_t * 1)(span)

        raw_text = b"shanzhen"
        c_text = (ctypes.c_uint8 * len(raw_text)).from_buffer_copy(raw_text)

        pre = auri_preedit_t(
            size=ctypes.sizeof(auri_preedit_t),
            text=auri_string_t(
                data=ctypes.cast(c_text, ctypes.POINTER(ctypes.c_uint8)),
                len=len(raw_text),
                _pad_tail=0,
            ),
            cursor=len(raw_text),
            spans=ctypes.cast(span_buf, ctypes.c_void_p),
            span_stride=ctypes.sizeof(auri_span_t),
            num_spans=1,
        )

        epoch = auri_epoch_t(
            size=ctypes.sizeof(auri_epoch_t),
            session_uid=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
        )

        out = auri_output_t(
            size=ctypes.sizeof(auri_output_t),
            disposition=AURI_DISPO_CONSUMED,
            preedit=ctypes.pointer(pre),
            epoch=ctypes.pointer(epoch),
            error=AURI_SUCCESS,
        )

        copied = copy_projection(1, out)
        self.assertEqual(copied.preedit, "shanzhen")
        self.assertEqual(copied.preedit_cursor, 8)
        self.assertEqual(
            copied.preedit_spans, [(0, 8, AURI_SPAN_STYLE_UNDERLINE_DOTTED)]
        )

    def test_converted_sentence_stays_in_host_preedit(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="你好世界",
            preedit_cursor=len("你好世界".encode()),
            preedit_spans=[(0, len("你好".encode()), AURI_SPAN_STYLE_UNDERLINE_SOLID)],
            composing="nihaoshijie",
        )
        self.renderer._paint_copied(copied)
        pre_arg, _cursor, visible = self.engine.update_preedit_text.call_args[0]
        self.assertEqual(pre_arg.get_text(), "")
        self.assertFalse(visible)
        self.assertEqual(
            self.panel.last_show.preedit,
            panel_proto.Preedit(
                "你好世界",
                len("你好世界"),
                spans=(
                    panel_proto.PreeditSpan(
                        0,
                        len("你好".encode()),
                        panel_proto.SPAN_STYLE_UNDERLINE_SOLID,
                    ),
                ),
            ),
        )

    def test_surface_defaults_by_kind(self) -> None:
        self.assertEqual(
            preedit_surfaces_for_kind(AURI_PREEDIT_KIND_TEXT),
            AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
        )
        self.assertEqual(
            preedit_surfaces_for_kind(AURI_PREEDIT_KIND_CONTINUATION_HOLD),
            AURI_PREEDIT_SURFACE_PANEL_AUX,
        )
        self.assertEqual(
            resolve_preedit_surfaces(AURI_PREEDIT_KIND_TEXT, 0),
            AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
        )
        self.assertEqual(
            resolve_preedit_surfaces(
                AURI_PREEDIT_KIND_TEXT, AURI_PREEDIT_SURFACE_HOST
            ),
            AURI_PREEDIT_SURFACE_HOST,
        )

    def test_panel_composition_surface_suppresses_host(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="ni",
            preedit_kind=AURI_PREEDIT_KIND_TEXT,
            preedit_surfaces=AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
            preedit_cursor=2,
        )
        self.renderer._paint_copied(copied)
        self.engine.show_preedit_text.assert_not_called()
        self.assertEqual(
            self.panel.last_show.preedit, panel_proto.Preedit("ni", 2)
        )
        self.engine.hide_preedit_text.assert_called()

    def test_frame_spans_forwarded_to_panel_preedit(self) -> None:
        """WI-P2-1a：Bridge 把 Frame spans 原样打进 Panel Preedit。"""
        han = len("你好".encode())
        spans = [
            (0, han, AURI_SPAN_STYLE_UNDERLINE_SOLID),
            (han, han + 2, AURI_SPAN_STYLE_UNDERLINE_DOTTED),
            (han, han + 2, AURI_SPAN_STYLE_DIM),
        ]
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="你好ni",
            preedit_kind=AURI_PREEDIT_KIND_TEXT,
            preedit_surfaces=AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
            preedit_cursor=4,
            preedit_spans=spans,
        )
        self.renderer._paint_copied(copied)
        pre = self.panel.last_show.preedit
        self.assertIsNotNone(pre)
        assert pre is not None
        self.assertEqual(pre.text, "你好ni")
        self.assertEqual(pre.dim_from, 2)
        self.assertEqual(
            pre.spans,
            (
                panel_proto.PreeditSpan(0, han, panel_proto.SPAN_STYLE_UNDERLINE_SOLID),
                panel_proto.PreeditSpan(
                    han, han + 2, panel_proto.SPAN_STYLE_UNDERLINE_DOTTED
                ),
                panel_proto.PreeditSpan(han, han + 2, panel_proto.SPAN_STYLE_DIM),
            ),
        )

    def test_hold_panel_aux_surface(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="杭州",
            preedit_kind=AURI_PREEDIT_KIND_CONTINUATION_HOLD,
            preedit_surfaces=AURI_PREEDIT_SURFACE_PANEL_AUX,
            preedit_cursor=len("杭州"),
            candidates=[],
        )
        self.renderer._paint_copied(copied)
        self.assertIsNone(self.renderer._panel_preedit)
        self.assertEqual(self.renderer._aux_text, "杭州")
        self.assertTrue(self.renderer._host_hold_visible)

    def test_host_only_surface_writes_ibus_not_panel_composition(self) -> None:
        copied = CopiedProjection(
            sid=1,
            frame_id=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
            error=AURI_SUCCESS,
            mode=0,
            execution_state=0,
            preedit="host",
            preedit_kind=AURI_PREEDIT_KIND_TEXT,
            preedit_surfaces=AURI_PREEDIT_SURFACE_HOST,
            preedit_cursor=4,
        )
        self.renderer._paint_copied(copied)
        pre_arg, cursor_arg, visible = self.engine.update_preedit_text.call_args[0]
        self.assertEqual(pre_arg.get_text(), "host")
        self.assertEqual(cursor_arg, 4)
        self.assertTrue(visible)
        self.engine.show_preedit_text.assert_called()
        self.assertIsNone(self.renderer._panel_preedit)

    def test_copy_projection_resolves_legacy_zero_surfaces(self) -> None:
        raw_text = b"ni"
        c_text = (ctypes.c_uint8 * len(raw_text)).from_buffer_copy(raw_text)
        pre = auri_preedit_t(
            size=ctypes.sizeof(auri_preedit_t),
            _reserved0=AURI_PREEDIT_KIND_TEXT,
            _reserved1=0,
            text=auri_string_t(
                data=ctypes.cast(c_text, ctypes.POINTER(ctypes.c_uint8)),
                len=len(raw_text),
                _pad_tail=0,
            ),
            cursor=2,
        )
        epoch = auri_epoch_t(
            size=ctypes.sizeof(auri_epoch_t),
            session_uid=1,
            context_generation=1,
            composition_generation=1,
            monotonic_seq=1,
        )
        out = auri_output_t(
            size=ctypes.sizeof(auri_output_t),
            disposition=AURI_DISPO_CONSUMED,
            preedit=ctypes.pointer(pre),
            epoch=ctypes.pointer(epoch),
            error=AURI_SUCCESS,
        )
        copied = copy_projection(1, out)
        self.assertEqual(
            copied.preedit_surfaces, AURI_PREEDIT_SURFACE_PANEL_COMPOSITION
        )


class WiP21cCompositionConsistencyTests(unittest.TestCase):
    """WI-P2-1c：同一 Frame 下 HostPreedit 与 PanelComposition 不得矛盾。

    合法：两侧同文；或一侧为空（未置位 / 宿主无能力 = 抑制）。
    """

    def setUp(self) -> None:
        self.engine = MagicMock()
        self.session = MagicMock()
        self.session.accept_sync_frame.return_value = True
        self.session.frame_is_applicable.return_value = True
        self.session.sid = 1
        presenter, self.panel = fake_presenter()
        self.renderer = IBusFrameRenderer(
            self.engine, self.session, presenter=presenter
        )

    def _paint(self, text: str, surfaces: int, *, cursor: int | None = None) -> None:
        self.renderer._paint_copied(
            CopiedProjection(
                sid=1,
                frame_id=1,
                context_generation=1,
                composition_generation=1,
                monotonic_seq=1,
                error=AURI_SUCCESS,
                mode=0,
                execution_state=0,
                preedit=text,
                preedit_kind=AURI_PREEDIT_KIND_TEXT,
                preedit_surfaces=surfaces,
                preedit_cursor=len(text) if cursor is None else cursor,
            )
        )

    def _host_text(self) -> str:
        if not self.engine.update_preedit_text.called:
            return ""
        pre_arg, _cursor, visible = self.engine.update_preedit_text.call_args[0]
        if not visible:
            return ""
        return pre_arg.get_text()

    def _panel_text(self) -> str:
        pe = self.renderer._panel_preedit
        return pe.text if pe else ""

    def _assert_consistent(self) -> None:
        host, panel = self._host_text(), self._panel_text()
        if host and panel:
            self.assertEqual(
                host,
                panel,
                "HOST 与 PANEL_COMPOSITION 同时非空时正文必须一致（WI-P2-1c）",
            )

    def test_both_surfaces_share_frame_text(self) -> None:
        text = "nihao"
        self._paint(
            text,
            AURI_PREEDIT_SURFACE_HOST | AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
        )
        self._assert_consistent()
        self.assertEqual(self._host_text(), text)
        self.assertEqual(self._panel_text(), text)

    def test_panel_only_suppresses_host(self) -> None:
        self._paint("shgnhai", AURI_PREEDIT_SURFACE_PANEL_COMPOSITION)
        self._assert_consistent()
        self.assertEqual(self._panel_text(), "shgnhai")
        self.assertEqual(self._host_text(), "")

    def test_host_only_clears_panel_composition(self) -> None:
        self._paint("host", AURI_PREEDIT_SURFACE_HOST)
        self._assert_consistent()
        self.assertEqual(self._host_text(), "host")
        self.assertEqual(self._panel_text(), "")

    def test_incapable_host_with_both_bits_panel_only(self) -> None:
        """Frame 置 HOST|PANEL，但宿主无 PREEDIT_TEXT → 仅面板有文，合法抑制。"""
        self.renderer.set_host_preedit_capable(False)
        text = "nihao"
        self._paint(
            text,
            AURI_PREEDIT_SURFACE_HOST | AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
        )
        self._assert_consistent()
        self.assertEqual(self._panel_text(), text)
        self.assertEqual(self._host_text(), "")
        self.engine.update_preedit_text.assert_not_called()

    def test_switch_both_to_panel_only_drops_stale_host(self) -> None:
        both = AURI_PREEDIT_SURFACE_HOST | AURI_PREEDIT_SURFACE_PANEL_COMPOSITION
        self._paint("alpha", both)
        self.assertEqual(self._host_text(), "alpha")
        self.assertEqual(self._panel_text(), "alpha")
        self.engine.reset_mock()
        self._paint("beta", AURI_PREEDIT_SURFACE_PANEL_COMPOSITION)
        self._assert_consistent()
        self.assertEqual(self._panel_text(), "beta")
        # 宿主须被抑制，不得残留与面板冲突的「alpha」
        self.assertNotEqual(self._host_text(), "alpha")
        self.assertEqual(self._host_text(), "")

    def test_switch_panel_to_both_keeps_same_text(self) -> None:
        self._paint("gamma", AURI_PREEDIT_SURFACE_PANEL_COMPOSITION)
        self._paint(
            "gamma",
            AURI_PREEDIT_SURFACE_HOST | AURI_PREEDIT_SURFACE_PANEL_COMPOSITION,
        )
        self._assert_consistent()
        self.assertEqual(self._host_text(), "gamma")
        self.assertEqual(self._panel_text(), "gamma")

    def test_empty_preedit_clears_both_composition_surfaces(self) -> None:
        both = AURI_PREEDIT_SURFACE_HOST | AURI_PREEDIT_SURFACE_PANEL_COMPOSITION
        self._paint("delta", both)
        self.engine.reset_mock()
        # CopiedProjection 空串在 _paint_copied 里是 falsy；直接走交付入口验清屏。
        self.renderer._deliver_preedit("", 0, both)
        self._assert_consistent()
        self.assertEqual(self._panel_text(), "")
        self.assertEqual(self._host_text(), "")


if __name__ == "__main__":
    unittest.main()
