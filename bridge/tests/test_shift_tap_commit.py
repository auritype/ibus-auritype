#!/usr/bin/env python3
"""Shift Native→Direct 组合中断：须上屏 raw preedit 并全量替换投影。"""

from __future__ import annotations

import types
import unittest
from unittest import mock

from auri.adapters import input_adapter as ia
from auri.adapters.input_adapter import IBusInputAdapter


class ShiftTapTimeoutProjectionTests(unittest.TestCase):
    def _adapter(self) -> IBusInputAdapter:
        adapter = IBusInputAdapter.__new__(IBusInputAdapter)
        adapter._shift_tap_timer_id = None
        adapter._session = mock.MagicMock()
        adapter._session.process_lock.return_value.__enter__ = mock.Mock()
        adapter._session.process_lock.return_value.__exit__ = mock.Mock(
            return_value=False
        )
        adapter._properties = mock.MagicMock()
        adapter._renderer = mock.MagicMock()
        return adapter

    def test_timeout_with_commit_uses_replace_projection(self) -> None:
        """有 Commit 的 advance 帧必须 replace_projection=True（清候选 + 上屏拼音）。"""
        adapter = self._adapter()
        commit = types.SimpleNamespace(
            contents=types.SimpleNamespace(text=types.SimpleNamespace(len=2))
        )
        frame_contents = types.SimpleNamespace(
            commit=commit,
            mode=0,
            lock_obs=0,
        )
        out = types.SimpleNamespace(contents=frame_contents)
        adapter._session.advance_raw.return_value = out

        with mock.patch.object(ia, "safe_auri_output") as safe:
            safe.return_value.__enter__ = mock.Mock(return_value=out)
            safe.return_value.__exit__ = mock.Mock(return_value=False)
            result = adapter._on_shift_tap_timeout()

        self.assertEqual(result, ia.GLib.SOURCE_REMOVE)
        adapter._renderer.apply_observation_frame.assert_called_once_with(
            frame_contents,
            report_presented=True,
            replace_projection=True,
        )

    def test_timeout_without_commit_keeps_projection(self) -> None:
        """无 toggle 的空帧不得清组合窗。"""
        adapter = self._adapter()
        frame_contents = types.SimpleNamespace(commit=None, mode=0, lock_obs=0)
        out = types.SimpleNamespace(contents=frame_contents)
        adapter._session.advance_raw.return_value = out

        with mock.patch.object(ia, "safe_auri_output") as safe:
            safe.return_value.__enter__ = mock.Mock(return_value=out)
            safe.return_value.__exit__ = mock.Mock(return_value=False)
            result = adapter._on_shift_tap_timeout()

        self.assertEqual(result, ia.GLib.SOURCE_REMOVE)
        adapter._renderer.apply_observation_frame.assert_called_once_with(
            frame_contents,
            report_presented=True,
            replace_projection=False,
        )


if __name__ == "__main__":
    unittest.main()
