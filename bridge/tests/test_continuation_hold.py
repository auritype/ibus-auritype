"""RFC R1: Linux continuation-hold capability, preedit kind and async pump."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from gi.repository import GLib

from auri.abi.types import (
    AURI_CAP_FULL,
    AURI_CAP_PREEDIT,
    AURI_CAP_UNKNOWN,
    AURI_CAP_UNSUPPORTED,
    AURI_EXEC_CONTINUATION_REQUESTING,
    AURI_PREEDIT_KIND_CONTINUATION_HOLD,
    AURI_SUCCESS,
)
from auri.abi.utils import CopiedProjection
from auri.adapters.frame_renderer import IBusFrameRenderer
from auri.adapters.host_adapter import IBusHostAdapter
from auri.adapters.platform_mapping import ibus_default_capability_levels
from panel_fakes import fake_presenter


def _hold_copy() -> CopiedProjection:
    return CopiedProjection(
        sid=1,
        frame_id=7,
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


def _empty_frame():
    """无 commit / preedit / candidates 的同步回执帧。"""

    class _Frame:
        error = AURI_SUCCESS
        disposition = 1
        commit = None
        preedit = None
        candidates = None
        prediction = None
        epoch = None
        frame_id = 0
        execution_state = 0
        mode = 0
        lock_obs = 0

    return _Frame()


class ContinuationCapabilityTests(unittest.TestCase):
    def test_preedit_capability_is_unknown_by_default(self) -> None:
        levels = ibus_default_capability_levels()
        self.assertEqual(levels[AURI_CAP_PREEDIT], AURI_CAP_UNKNOWN)

    def test_ibus_preedit_text_maps_to_full(self) -> None:
        adapter = IBusHostAdapter(MagicMock(), MagicMock())
        adapter.update_preedit_capability(True)
        self.assertEqual(adapter.capabilities.levels[AURI_CAP_PREEDIT], AURI_CAP_FULL)
        adapter.update_preedit_capability(False)
        self.assertEqual(
            adapter.capabilities.levels[AURI_CAP_PREEDIT], AURI_CAP_UNSUPPORTED
        )


class ContinuationRendererTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = MagicMock()
        self.session = MagicMock()
        self.session.accept_sync_frame.return_value = True
        presenter, self.panel = fake_presenter()
        self.renderer = IBusFrameRenderer(
            self.engine, self.session, presenter=presenter
        )

    def test_hold_clears_candidates_and_shows_in_panel_aux(self) -> None:
        with self.renderer._panel_batch():
            self.renderer._paint_copied(_hold_copy())
        self.assertTrue(self.renderer._host_hold_visible)
        self.assertIsNone(self.renderer._panel_preedit)
        self.assertEqual(self.renderer._aux_text, "杭州")
        self.assertEqual(self.renderer._cand_items, [])
        self.engine.show_preedit_text.assert_not_called()

    def test_execution_state_requesting_arms_pump_without_placeholder(self) -> None:
        """Requesting 只武装 pump，不画「续写中…」占位。

        占位会在确定性门控 / 模型判空时 40ms 内被清掉，正是面板一闪而过的来源。
        真正可见的只有 Ready 的 CONTINUATION_HOLD。
        """
        with patch.object(GLib, "timeout_add", return_value=42) as add:
            self.renderer._observe_execution_state(AURI_EXEC_CONTINUATION_REQUESTING)
            add.assert_any_call(40, self.renderer._on_async_pump)
            self.assertTrue(self.renderer._async_pending)
            self.assertEqual(self.renderer._async_source, 42)
            self.assertEqual(self.renderer._aux_text, "")
            self.assertFalse(self.renderer._host_hold_visible)
            self.assertFalse(self.panel.visible)
            self.renderer._observe_execution_state(0)
            self.assertFalse(self.renderer._async_pending)
            self.assertFalse(self.panel.visible)

    def test_requesting_bit_does_not_paint_a_placeholder(self) -> None:
        """surrounding 回声带 REQUESTING 时也不得凭空画面板。"""
        with patch.object(GLib, "timeout_add", return_value=9):
            self.renderer._observe_execution_state(AURI_EXEC_CONTINUATION_REQUESTING)
            self.renderer._observe_execution_state(AURI_EXEC_CONTINUATION_REQUESTING)
            self.assertTrue(self.renderer._async_pending)
            self.assertEqual(self.renderer._aux_text, "")
            self.assertFalse(self.panel.visible)

    def test_input_frame_requesting_bit_arms_pump(self) -> None:
        """Tab 触发续写走 apply_input_frame；只武装 pump，不弹出占位面板。"""

        class _Frame:
            error = AURI_SUCCESS
            disposition = 1
            commit = None
            preedit = None
            candidates = None
            prediction = None
            epoch = None
            frame_id = 0
            execution_state = AURI_EXEC_CONTINUATION_REQUESTING
            mode = 0
            lock_obs = 0

        with patch.object(GLib, "timeout_add", return_value=7) as add:
            self.assertTrue(self.renderer.apply_input_frame(_Frame()))
            add.assert_any_call(40, self.renderer._on_async_pump)
            self.assertTrue(self.renderer._async_pending)
            self.assertEqual(self.renderer._aux_text, "")
            self.assertFalse(self.panel.visible)

    def test_input_frame_sticky_prediction_does_not_paint_placeholder(self) -> None:
        """Tab I 帧常带粘滞 Ghost prediction；Requesting 期间也不得把它画成候选/底栏。"""

        class _Frame:
            error = AURI_SUCCESS
            disposition = 1
            commit = None
            preedit = None
            candidates = None
            # 非空指针即「粘滞 prediction」；copy_projection 被 patch 掉避免解引用。
            prediction = object()
            epoch = None
            frame_id = 0
            execution_state = AURI_EXEC_CONTINUATION_REQUESTING
            mode = 0
            lock_obs = 0

        with (
            patch.object(GLib, "timeout_add", return_value=11),
            patch(
                "auri.adapters.frame_renderer.copy_projection",
                return_value=_hold_copy(),
            ),
        ):
            self.assertTrue(self.renderer.apply_input_frame(_Frame()))
            self.assertTrue(self.renderer._async_pending)
            self.assertEqual(self.renderer._aux_text, "")
            self.assertIsNone(self.renderer._prediction)
            self.assertFalse(self.panel.visible)

    def test_ready_stays_visible_across_observation_and_key_release(self) -> None:
        """Ready 只能由权威帧清除；非 replace 的观察帧/抬起不得把面板藏掉。"""
        with self.renderer._panel_batch():
            self.renderer._paint_copied(_hold_copy())
        self.assertTrue(self.panel.visible)

        # surrounding / presented 回执：空投影不是清除。
        self.renderer.apply_observation_frame(_empty_frame())
        self.assertTrue(self.renderer._host_hold_visible)
        self.assertTrue(self.panel.visible)
        self.assertEqual(self.renderer._aux_text, "杭州")

        # Tab/空格抬起：release 不确认也不取消。
        self.assertTrue(
            self.renderer.apply_input_frame(_empty_frame(), replace_projection=False)
        )
        self.assertTrue(self.renderer._host_hold_visible)
        self.assertTrue(self.panel.visible)
        self.assertEqual(self.renderer._aux_text, "杭州")

    def test_ready_from_observation_frame_stays_visible(self) -> None:
        """pump 物化的 hold 也可能经 store_and_frame 的观察帧到达，同样要稳定显示。"""
        with patch.object(GLib, "timeout_add", return_value=3):
            self.renderer._observe_execution_state(AURI_EXEC_CONTINUATION_REQUESTING)

        class _Text:
            len = 2

        class _Preedit:
            text = _Text()
            cursor = 6
            spans = None
            num_spans = 0
            _reserved0 = AURI_PREEDIT_KIND_CONTINUATION_HOLD

        class _Frame:
            error = AURI_SUCCESS
            disposition = 0
            commit = None
            preedit = type("P", (), {"contents": _Preedit()})()
            candidates = None
            prediction = None
            epoch = None
            frame_id = 0
            execution_state = 0
            mode = 0
            lock_obs = 0

        with patch("auri.adapters.frame_renderer.string_to_py", return_value="杭州"):
            self.renderer.apply_observation_frame(_Frame(), replace_projection=True)
        self.assertTrue(self.renderer._host_hold_visible)
        self.assertTrue(self.panel.visible)
        self.assertEqual(self.renderer._aux_text, "杭州")

        # 随后的 surrounding/caret 回声不得把它藏掉。
        self.renderer.apply_observation_frame(_empty_frame())
        self.assertTrue(self.panel.visible)
        self.assertEqual(self.renderer._aux_text, "杭州")

    def test_ready_clears_on_authoritative_empty_frame(self) -> None:
        """Runtime 已提交/取消后，replace 空帧必须同步清掉 Ready。"""
        with self.renderer._panel_batch():
            self.renderer._paint_copied(_hold_copy())
        self.assertTrue(self.panel.visible)

        self.renderer.apply_observation_frame(_empty_frame(), replace_projection=True)
        self.assertFalse(self.renderer._host_hold_visible)
        self.assertEqual(self.renderer._aux_text, "")
        self.assertFalse(self.panel.visible)

    def test_late_enhancement_cannot_overwrite_ready(self) -> None:
        """迟到的精排 FrameReady 不得把 Ready 文案换成候选/建议。"""
        with self.renderer._panel_batch():
            self.renderer._paint_copied(_hold_copy())

        late = _hold_copy()
        late.frame_id = 9
        late.preedit = None
        late.preedit_kind = 0
        late.candidates = [("候", "1", "", 0)]
        late.prediction = "别的建议"
        self.renderer._paint_copied(late)

        self.assertTrue(self.renderer._host_hold_visible)
        self.assertEqual(self.renderer._aux_text, "杭州")
        self.assertEqual(self.renderer._cand_items, [])

    def test_new_composition_clears_stale_ready(self) -> None:
        """字母开始新拼音时，Runtime 的权威帧必须把 Ready 清掉，不能叠着显示。"""
        with self.renderer._panel_batch():
            self.renderer._paint_copied(_hold_copy())
        self.assertTrue(self.renderer._host_hold_visible)

        class _Preedit:
            text = type("T", (), {"len": 2})()
            cursor = 2
            spans = None
            num_spans = 0
            _reserved0 = 0

        class _Frame:
            error = AURI_SUCCESS
            disposition = 1
            commit = None
            preedit = type("P", (), {"contents": _Preedit()})()
            candidates = None
            prediction = None
            epoch = None
            frame_id = 0
            execution_state = 0
            mode = 0
            lock_obs = 0

        with (
            patch("auri.adapters.frame_renderer.string_to_py", return_value="ni"),
            patch(
                "auri.adapters.frame_renderer.copy_projection",
                return_value=_hold_copy(),
            ),
        ):
            self.renderer.apply_input_frame(_Frame())
        self.assertFalse(self.renderer._host_hold_visible)
        self.assertEqual(self.renderer._aux_text, "")
        panel_preedit = self.renderer._panel_preedit
        assert panel_preedit is not None
        self.assertEqual(panel_preedit.text, "ni")

    def test_hide_panel_clears_ready(self) -> None:
        with self.renderer._panel_batch():
            self.renderer._paint_copied(_hold_copy())
        self.renderer.hide_panel()
        self.assertFalse(self.renderer._host_hold_visible)
        self.assertEqual(self.renderer._aux_text, "")
        self.assertFalse(self.panel.visible)

    def test_capability_loss_clears_visible_hold(self) -> None:
        self.renderer._show_host_hold("杭州")
        self.assertTrue(self.renderer._host_hold_visible)
        self.renderer.set_host_preedit_capable(False)
        self.assertFalse(self.renderer._host_hold_visible)
        self.engine.hide_preedit_text.assert_called()


if __name__ == "__main__":
    unittest.main()
