from __future__ import annotations

from unittest.mock import Mock

from auri.controller import EngineController
from auri.panel.protocol import ACTION_OPEN_EMOJI, ACTION_OPEN_PREFERENCES


def test_panel_actions_request_symbol_pad_and_preferences() -> None:
    controller = EngineController.__new__(EngineController)
    renderer = Mock()
    renderer.request_symbol_pad = Mock(return_value=True)
    controller._renderer = renderer
    controller._open_preferences = Mock()  # type: ignore[method-assign]

    controller._execute_panel_action(ACTION_OPEN_EMOJI)
    controller._execute_panel_action(ACTION_OPEN_PREFERENCES)

    # 旧面板的组合行按钮也走带组合检查的入口，不直接打开。
    renderer.request_symbol_pad.assert_called_once_with()
    renderer.open_symbol_pad.assert_not_called()
    controller._open_preferences.assert_called_once_with()
