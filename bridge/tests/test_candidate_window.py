#!/usr/bin/env python3
"""H `set_candidate_window` 只维护打开镜像，不得驱动 IBus 自带候选窗。"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

import gi

gi.require_version("IBus", "1.0")
from auri.abi.types import AURI_SUCCESS
from auri.adapters.host_adapter import IBusHostAdapter


class CandidateWindowHostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = MagicMock()
        self.renderer = MagicMock()
        self.renderer._popup_open = False
        self.host = IBusHostAdapter(self.engine, self.renderer)

    def test_show_sets_open_mirror_only(self) -> None:
        self.assertEqual(
            self.host.set_candidate_window(True, 10, 20, 2, 18), AURI_SUCCESS
        )
        self.assertTrue(self.host.is_candidate_popup_open())
        self.assertEqual(self.engine.mock_calls, [])

    def test_no_new_projection_is_not_hide(self) -> None:
        self.renderer._popup_open = True
        self.host.set_candidate_window(False, 0, 0, 0, 0)
        self.assertTrue(self.host.is_candidate_popup_open())
        self.assertEqual(self.engine.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
