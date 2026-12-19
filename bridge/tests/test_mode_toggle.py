#!/usr/bin/env python3
"""Status-bar InputMode panel click now dispatches ToggleInputMode via PropertyAction."""

from __future__ import annotations

import unittest
from pathlib import Path

PROPERTY_UI = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "auri"
    / "adapters"
    / "property"
    / "ui.py"
)
ACTION = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "auri"
    / "adapters"
    / "property"
    / "action.py"
)
CONTROLLER = Path(__file__).resolve().parents[1] / "src" / "auri" / "controller.py"
SESSION = Path(__file__).resolve().parents[1] / "src" / "auri" / "domain" / "session.py"
FFI = Path(__file__).resolve().parents[1] / "src" / "auri" / "abi" / "types.py"


class ModeTogglePathTests(unittest.TestCase):
    def test_panel_indicator_dispatches_toggle_input_mode_in_direct_caps(self) -> None:
        prop_ui = PROPERTY_UI.read_text(encoding="utf-8")
        # PropertyUI (View Adapter) dispatches TOGGLE_INPUT_MODE for DIRECT/CAPS
        self.assertIn("TOGGLE_INPUT_MODE", prop_ui)
        self.assertIn("TOGGLE_OUTPUT_SCRIPT", prop_ui)
        # Controller executes toggle_input_mode_raw (thin wrapper)
        controller = CONTROLLER.read_text(encoding="utf-8")
        self.assertIn("toggle_input_mode_raw", controller)

    def test_abi_toggle_binding_remains_for_shift_path_consumers(self) -> None:
        session = SESSION.read_text(encoding="utf-8")
        self.assertIn("auri_toggle_input_mode", session)
        ffi = FFI.read_text(encoding="utf-8")
        self.assertIn("auri_toggle_input_mode", ffi)


if __name__ == "__main__":
    unittest.main()
