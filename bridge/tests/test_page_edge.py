#!/usr/bin/env python3
"""翻页方向与内核 page_turn_delta 对齐。"""

from __future__ import annotations

import unittest

from auri.adapters.key_policy import focus_direction_for_key, page_turn_direction


class PageTurnDirectionTests(unittest.TestCase):
    def test_builtin_keys_ignore_the_user_lists(self) -> None:
        self.assertEqual(page_turn_direction(0xFF52, [], []), -1)  # Up
        self.assertEqual(page_turn_direction(0xFF54, [], []), 1)  # Down
        self.assertEqual(page_turn_direction(0xFF55, ["="], ["-"]), -1)  # Prior
        self.assertEqual(page_turn_direction(0xFF56, [], []), 1)  # Next
        self.assertEqual(page_turn_direction(0xFF9A, [], []), -1)
        self.assertEqual(page_turn_direction(0xFF9B, [], []), 1)

    def test_configured_keys_follow_the_lists(self) -> None:
        self.assertEqual(page_turn_direction(ord("-"), ["-"], ["="]), -1)
        self.assertEqual(page_turn_direction(ord("="), ["-"], ["="]), 1)
        self.assertEqual(page_turn_direction(0xFFAD, ["-"], ["="]), -1)
        self.assertEqual(page_turn_direction(0xFFBD, ["-"], ["="]), 1)
        self.assertEqual(page_turn_direction(ord("."), ["comma"], ["period"]), 1)
        self.assertEqual(page_turn_direction(ord(","), ["comma"], ["period"]), -1)
        self.assertEqual(page_turn_direction(ord("."), [], []), None)
        self.assertEqual(page_turn_direction(ord("a"), ["-"], ["="]), None)

    def test_prev_list_wins_when_a_key_is_in_both(self) -> None:
        self.assertEqual(page_turn_direction(ord("-"), ["-"], ["-"]), -1)

    def test_left_and_right_are_focus_keys_not_page_keys(self) -> None:
        self.assertEqual(focus_direction_for_key(0xFF51), -1)  # Left
        self.assertEqual(focus_direction_for_key(0xFF53), 1)  # Right
        self.assertEqual(focus_direction_for_key(0xFF96), -1)  # KP_Left
        self.assertEqual(focus_direction_for_key(0xFF98), 1)  # KP_Right
        self.assertIsNone(focus_direction_for_key(0xFF52))  # Up stays a page key
        self.assertIsNone(focus_direction_for_key(0xFF54))
        self.assertIsNone(page_turn_direction(0xFF51, [], []))
        self.assertIsNone(page_turn_direction(0xFF53, [], []))


if __name__ == "__main__":
    unittest.main()
