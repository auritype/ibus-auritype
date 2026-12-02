from types import SimpleNamespace
from typing import Any, cast

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference.pages.ai import AiPage


class FakeButton:
    def __init__(self) -> None:
        self.sensitive: bool | None = None

    def set_sensitive(self, value: bool) -> None:
        self.sensitive = value


class FakeRow:
    def __init__(self) -> None:
        self.subtitle: str | None = None

    def set_subtitle(self, value: str) -> None:
        self.subtitle = value


class FakeBanner:
    def __init__(self) -> None:
        self.title = ""
        self.revealed = False

    def set_title(self, text: str) -> None:
        self.title = text

    def set_revealed(self, revealed: bool) -> None:
        self.revealed = revealed


class FakeSwitch:
    def __init__(self) -> None:
        self.active = False
        self.sensitive: bool | None = None

    def set_active(self, value: bool) -> None:
        self.active = value

    def set_sensitive(self, value: bool) -> None:
        self.sensitive = value


def _make_stub_page() -> Any:
    banner = FakeBanner()
    cred_row = FakeRow()
    key_holder = {"text": ""}

    class FakeKeyRow:
        def get_text(self) -> str:
            return key_holder["text"]

        def set_text(self, val: str) -> None:
            key_holder["text"] = val

    stub = SimpleNamespace(
        window=SimpleNamespace(is_closing=False),
        prefs=SimpleNamespace(llm_enabled=True, llm_provider="deepseek"),
        _credential_save=FakeButton(),
        _credential_delete=FakeButton(),
        _cred_row=cred_row,
        _key_row=FakeKeyRow(),
        _banner=banner,
        _cloud_switch=FakeSwitch(),
        _cloud_dependent_widgets=(),
        _prefer_local_switch=FakeSwitch(),
        _migration_running=True,
        _credential_inflight=False,
        _migration_warning=None,
        _status_req_seq=0,
        _last_known_configured=False,
        _helper_missing=False,
        _loading=False,
        _disposed=False,
        refresh_credential_status=lambda: None,
        commit_immediate=lambda *fields: None,
    )
    stub_page = cast(AiPage, stub)
    stub._window_alive = lambda: AiPage._window_alive(stub_page)
    stub._active_provider_id = lambda: "deepseek"
    stub._set_status_text = lambda text: AiPage._set_status_text(stub_page, text)
    stub._update_banner = lambda text: AiPage._update_banner(stub_page, text)
    stub._set_cloud_sensitive = lambda enabled: AiPage._set_cloud_sensitive(
        stub_page, enabled
    )
    stub._helper_missing_message = lambda: AiPage._helper_missing_message(stub_page)
    stub._apply_helper_gate = lambda missing: AiPage._apply_helper_gate(
        stub_page, missing
    )
    return stub


def test_migration_error_reenables_save_but_keeps_delete_disabled() -> None:
    page = _make_stub_page()

    AiPage.show_migration_error(page, "Secret Service is unavailable.")

    assert page._migration_running is False
    assert page._credential_save.sensitive is True
    assert page._credential_delete.sensitive is False
    assert page._cred_row.subtitle is not None
    assert "旧配置密钥尚未迁移" in page._cred_row.subtitle
    assert page._banner.revealed is True


def test_migration_success_reenables_save_and_delete() -> None:
    page = _make_stub_page()

    AiPage.migration_complete(page)

    assert page._migration_running is False
    assert page._credential_save.sensitive is True
    assert page._credential_delete.sensitive is True


def test_closed_window_ignores_late_migration_callbacks() -> None:
    page = _make_stub_page()
    page.window.is_closing = True

    AiPage.show_migration_error(page, "late error")
    assert page._credential_save.sensitive is None


def test_store_preserves_key_input_when_busy_and_drops_stale_status_seq() -> None:
    page = _make_stub_page()
    page._key_row.set_text("sk-user-pasted-key")
    # _migration_running 期间误按回车不得把用户刚粘贴的密钥抹空
    AiPage._on_store_credential(page)
    assert page._key_row.get_text() == "sk-user-pasted-key"

    page._migration_running = False
    page._status_req_seq = 5
    # 旧序号 (req_seq=4) 的慢返回必须被丢弃，不得覆盖当前提示
    AiPage._apply_credential_status(page, 4, "deepseek", "密钥环：未配置", False, False)
    assert page._cred_row.subtitle == "正在访问系统密钥环，请稍候再试…"

    AiPage._apply_credential_status(page, 5, "deepseek", "密钥环：已配置", True, False)
    assert page._cred_row.subtitle == "密钥环：已配置"
    assert page._credential_delete.sensitive is True


def test_apply_credential_status_helper_missing_disables_save_and_shows_banner() -> (
    None
):
    page = _make_stub_page()
    page._migration_running = False
    page._status_req_seq = 1
    msg = "未安装可选组件 auritype-cloud-helper"

    AiPage._apply_credential_status(page, 1, "deepseek", msg, False, True, True)

    assert page._helper_missing is True
    assert page._cloud_switch.sensitive is False
    assert page._cloud_switch.active is False
    assert page.prefs.llm_enabled is False
    assert page._credential_save.sensitive is False
    assert page._credential_delete.sensitive is False
    assert page._banner.revealed is True
    assert "auritype-cloud-helper" in page._banner.title


def test_helper_gate_blocks_enable_without_helper(monkeypatch) -> None:
    from auri.preference import credential_store

    monkeypatch.setattr(credential_store, "helper_available", lambda: False)
    page = _make_stub_page()
    page._migration_running = False
    page.prefs.llm_enabled = False
    page._helper_missing = False

    AiPage._on_cloud_toggled(page, True)

    assert page.prefs.llm_enabled is False
    assert page._cloud_switch.active is False
    assert page._helper_missing is True
    assert page._banner.revealed is True


def test_credential_store_status_without_helper_raises_helper_missing(
    monkeypatch,
) -> None:
    from auri.preference import credential_store

    monkeypatch.setattr(credential_store, "find_helper", lambda: None)
    try:
        credential_store.status("deepseek")
    except credential_store.CredentialStoreError as exc:
        assert exc.helper_missing
        assert exc.status == credential_store.AURI_ERR_UNAVAILABLE
    else:
        raise AssertionError("expected CredentialStoreError when helper is absent")
