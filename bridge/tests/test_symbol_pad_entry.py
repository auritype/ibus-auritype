"""SymbolPad 入口：只在没有组合时打开，不替用户决定候选、不碰组合。"""

from __future__ import annotations

from unittest.mock import MagicMock, Mock

import pytest
from gi.repository import IBus

from auri.abi.types import AURI_MOD_ALT, AURI_MOD_CONTROL, AURI_MOD_SHIFT
from auri.adapters.input_adapter import IBusInputAdapter
from auri.adapters.key_policy import hotkey_matches
from test_commit_ordering import _Frame, _renderer

SEMICOLON = 0x003B
CTRL = int(IBus.ModifierType.CONTROL_MASK)
RELEASE = int(IBus.ModifierType.RELEASE_MASK)


def test_hotkey_matches_exact_modifiers() -> None:
    assert hotkey_matches("ctrl+semicolon", SEMICOLON, AURI_MOD_CONTROL)
    assert not hotkey_matches(
        "ctrl+semicolon", SEMICOLON, AURI_MOD_CONTROL | AURI_MOD_ALT
    )
    assert not hotkey_matches("ctrl+semicolon", SEMICOLON, 0)
    assert hotkey_matches("ctrl+shift+e", ord("E"), AURI_MOD_CONTROL | AURI_MOD_SHIFT)
    assert hotkey_matches("ctrl+period", 0xFFAE, AURI_MOD_CONTROL)
    assert not hotkey_matches("", SEMICOLON, AURI_MOD_CONTROL)
    assert not hotkey_matches("hyper+semicolon", SEMICOLON, AURI_MOD_CONTROL)


def test_pad_does_not_open_while_composing() -> None:
    renderer, engine = _renderer()
    renderer.open_symbol_pad = Mock(return_value=True)  # type: ignore[method-assign]

    renderer.apply_input_frame(_Frame(preedit="nihao"))
    assert renderer.composing
    assert not renderer.request_symbol_pad()
    renderer.open_symbol_pad.assert_not_called()

    renderer.apply_input_frame(_Frame(commit="你好"))
    assert not renderer.composing
    assert engine.commits == ["你好"]
    assert renderer.request_symbol_pad()
    renderer.open_symbol_pad.assert_called_once_with()


def test_clause_residual_still_counts_as_composing() -> None:
    renderer, _engine = _renderer()
    renderer.apply_input_frame(_Frame(preedit="nihaoshijie"))
    renderer.apply_input_frame(_Frame(commit="你好", preedit="shijie"))
    assert renderer.composing


def test_pad_does_not_open_in_password_fields() -> None:
    renderer, _engine = _renderer()
    renderer.open_symbol_pad = Mock(return_value=True)  # type: ignore[method-assign]
    renderer.set_secret_input(True)
    assert not renderer.request_symbol_pad()
    renderer.set_secret_input(False)
    assert renderer.request_symbol_pad()


def _adapter(renderer) -> tuple[IBusInputAdapter, MagicMock]:
    session = MagicMock()
    session.process_key_raw.side_effect = RuntimeError("not under test")
    adapter = IBusInputAdapter(session, renderer, MagicMock(), MagicMock())
    return adapter, session


@pytest.fixture(autouse=True)
def _default_prefs(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("AURI_CONFIG_PATH", str(tmp_path / "config.toml"))


def test_hotkey_opens_when_idle_and_swallows_release() -> None:
    renderer = MagicMock(composing=False, symbol_pad_visible=False)
    renderer.toggle_symbol_pad.return_value = True
    adapter, session = _adapter(renderer)

    assert adapter.process_key(SEMICOLON, 0, CTRL)
    renderer.toggle_symbol_pad.assert_called_once_with()
    assert adapter.process_key(SEMICOLON, 0, CTRL | RELEASE)
    session.process_key_raw.assert_not_called()


def test_hotkey_goes_to_runtime_while_composing() -> None:
    renderer = MagicMock(composing=True, symbol_pad_visible=False)
    adapter, session = _adapter(renderer)

    assert not adapter.process_key(SEMICOLON, 0, CTRL)
    renderer.toggle_symbol_pad.assert_not_called()
    session.process_key_raw.assert_called_once()


def test_toggle_ignores_close_while_panel_ack_pending(monkeypatch) -> None:
    """冷启动首帧未 Ack：连按不得把刚打开的面板关掉。"""
    from auri.adapters import frame_renderer as fr

    renderer, _engine = _renderer()
    client = MagicMock()
    client.symbol_show_pending.return_value = True
    monkeypatch.setattr(fr, "get_client", lambda: client)
    renderer._symbol_pad.state.visible = True

    assert renderer.toggle_symbol_pad()
    assert renderer.symbol_pad_visible
    client.hide_symbol_pad.assert_not_called()


def test_toggle_closes_after_panel_ack(monkeypatch) -> None:
    from auri.adapters import frame_renderer as fr

    renderer, _engine = _renderer()
    client = MagicMock()
    client.symbol_show_pending.return_value = False
    monkeypatch.setattr(fr, "get_client", lambda: client)
    renderer._symbol_pad.state.visible = True
    renderer._symbol_pad.state.session_id = 7

    assert renderer.toggle_symbol_pad()
    assert not renderer.symbol_pad_visible
    client.hide_symbol_pad.assert_called_once()


def test_open_rolls_back_when_panel_fails_to_start(monkeypatch) -> None:
    """start() 失败时不得留下 visible=True，否则下次快捷键会空关一次。"""
    from auri.adapters import frame_renderer as fr
    from auri.panel import symbol_catalog

    renderer, _engine = _renderer()
    monkeypatch.setattr(
        symbol_catalog,
        "get_catalog",
        lambda: MagicMock(
            browse=MagicMock(return_value=[]), count=MagicMock(return_value=0)
        ),
    )
    monkeypatch.setattr(
        symbol_catalog, "get_recent", lambda: MagicMock(list=MagicMock(return_value=[]))
    )
    client = MagicMock()
    client.start.return_value = False
    client.next_frame_id.return_value = 42
    monkeypatch.setattr(fr, "get_client", lambda: client)

    assert not renderer.open_symbol_pad()
    assert not renderer.symbol_pad_visible
    client.show_symbol_pad.assert_not_called()


def test_open_uses_process_wide_frame_ids(monkeypatch) -> None:
    """新终端新引擎若从 1 重计，面板会把首帧当陈旧丢掉；必须用进程级计数。"""
    from auri.adapters import frame_renderer as fr
    from auri.panel import symbol_catalog

    renderer, _engine = _renderer()
    monkeypatch.setattr(
        symbol_catalog,
        "get_catalog",
        lambda: MagicMock(
            browse=MagicMock(return_value=(0, [])),
            count=MagicMock(return_value=0),
            group_spans=MagicMock(return_value=[]),
        ),
    )
    monkeypatch.setattr(
        symbol_catalog, "get_recent", lambda: MagicMock(list=MagicMock(return_value=[]))
    )
    client = MagicMock()
    client.start.return_value = True
    client.next_frame_id.side_effect = [100, 101]
    monkeypatch.setattr(fr, "get_client", lambda: client)

    assert renderer.open_symbol_pad()
    show = client.show_symbol_pad.call_args.args[0]
    assert show.frame_id == 100
    renderer.close_symbol_pad(restore_candidates=False)
    # 第二个「引擎」会话：本地 next_frame 会是 2，但必须继续用进程级 id。
    other, _ = _renderer()
    monkeypatch.setattr(fr, "get_client", lambda: client)
    # share catalog mocks already set
    assert other.open_symbol_pad()
    show2 = client.show_symbol_pad.call_args.args[0]
    assert show2.frame_id == 101


def test_arrows_move_focus_enter_commits_chars_still_close(monkeypatch) -> None:
    """D′：方向键/确认由 Pad 消费；普通字符仍先关再处理。"""
    renderer = MagicMock(composing=False, symbol_pad_visible=True)
    adapter, session = _adapter(renderer)
    left = int(IBus.KEY_Left)
    enter = int(IBus.KEY_Return)
    letter_a = ord("a")

    assert adapter.process_key(left, 0, 0)
    renderer.move_symbol_pad_focus.assert_called_once_with(-1, 0)
    assert adapter.process_key(enter, 0, 0)
    renderer.commit_symbol_pad_focus.assert_called_once_with()
    renderer.close_symbol_pad.assert_not_called()

    assert not adapter.process_key(letter_a, 0, 0)
    renderer.close_symbol_pad.assert_called_once_with(restore_candidates=True)
    session.process_key_raw.assert_called()


def test_symbol_show_pending_tracks_unacked_frame() -> None:
    from auri.panel.client import SYMBOL_ACK_GUARD_S, PanelClient
    from auri.panel import protocol as p

    clock = {"t": 0.0}
    client = PanelClient(executable="/bin/true", clock=lambda: clock["t"])
    show = p.ShowSymbolPad(
        session_id=1,
        frame_id=3,
        active_category=0,
        categories=(),
        recent=(),
        page_items=(),
        page=0,
        page_count=1,
    )
    client._vis = show
    assert not client.symbol_show_pending()
    client._unacked.append((3, 0.0))
    assert client.symbol_show_pending()
    clock["t"] = SYMBOL_ACK_GUARD_S + 0.01
    assert not client.symbol_show_pending(), "Ack 超时后不得继续吞快捷键"
    client._unacked.clear()
    assert not client.symbol_show_pending()
