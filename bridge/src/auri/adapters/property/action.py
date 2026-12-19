"""action.py — Property UI intent actions (enum)."""

from __future__ import annotations

from enum import Enum, auto


class PropertyAction(Enum):
    """Intent actions returned by IBusPropertyUI.activate().

    The Property UI is a pure View Adapter: it translates IBus panel clicks
    into these intents.  Execution is the Controller's responsibility.
    """

    TOGGLE_INPUT_MODE = auto()
    TOGGLE_OUTPUT_SCRIPT = auto()
    TOGGLE_PUNCT_WIDTH = auto()
    OPEN_PREFERENCES = auto()
    OPEN_SYMBOL_PAD = auto()
