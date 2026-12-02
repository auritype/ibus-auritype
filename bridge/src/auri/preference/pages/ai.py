"""偏好侧栏「云端」页：云端助手（OpenAI 兼容、经 auritype-cloud-helper 写密钥、Ghost 续写）
与端侧精排分开表述（ADR-0019）。helper 未安装时禁止启用云端，页面仍可浏览端侧说明。"""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from auri.preference import credential_store
from auri.preference.pages.base import (
    PrefPage,
    confirm_destructive_dialog,
    widget_has_focus,
)
from auri.preference.user_config import (
    LLM_PROVIDER_PRESETS,
    apply_llm_preset,
    user_config_path,
)
from gi.repository import Adw, GLib, Gtk


class AiPage(PrefPage):
    def __init__(self, coordinator, window) -> None:
        super().__init__(coordinator, window)
        self._migration_running = True
        self._credential_inflight = False
        self._migration_warning: str | None = None
        self._status_req_seq = 0
        self._last_known_configured = False
        self._helper_missing = False
        self._disposed = False

        # ── 顶部诊断横幅（KWallet / GNOME Keyring 锁定或旧配置迁移提示）──
        banner_group = self.make_group()
        self._banner = Adw.Banner(title="")
        self._banner.set_revealed(False)
        banner_group.add(self._banner)
        self.add(banner_group)

        # ── 服务与密钥 ──
        service_group = self.make_group(
            "云端助手（可选组件）",
            "云端助手（整句推荐 / 续写）由可选组件 auritype-cloud-helper 提供；未安装时输入法仅使用端侧精排，"
            "不会联网。API 密钥由该组件保存到桌面 Secret Service（GNOME Keyring 或 KDE KWallet），"
            "永不写入配置文件；本地推理服务可不配置密钥。",
        )

        self._cloud_switch = self.make_switch_row(
            "启用云端助手",
            active=self.prefs.llm_enabled,
            on_changed=self._on_cloud_toggled,
        )
        service_group.add(self._cloud_switch)

        known_ids = {ident for ident, _label, _url, _model in LLM_PROVIDER_PRESETS}
        provider_options = [
            (ident, label) for ident, label, _url, _model in LLM_PROVIDER_PRESETS
        ]
        active_provider = (
            self.prefs.llm_provider
            if self.prefs.llm_provider in known_ids
            else "custom"
        )
        self._provider_row, self._provider_ids = self.make_combo_row(
            "服务提供商",
            provider_options,
            active_id=active_provider,
            on_changed=self._on_provider_changed,
        )
        service_group.add(self._provider_row)

        self._url_row = self.make_entry_row(
            "API 地址（如 https://…/v1/chat/completions）",
            self.prefs.llm_api_url,
            on_changed=self._on_url_changed,
            on_activated=self._on_url_activated,
        )
        service_group.add(self._url_row)

        self._model_row = self.make_entry_row(
            "模型名称",
            self.prefs.llm_model,
            on_changed=self._on_model_changed,
            on_activated=self._on_model_activated,
        )
        service_group.add(self._model_row)

        self._key_row = Adw.PasswordEntryRow(title="输入新 API 密钥（留空不修改）")
        self._key_row.connect("entry-activated", lambda _r: self._on_store_credential())
        service_group.add(self._key_row)

        self._cred_row = Adw.ActionRow(
            title="系统密钥环凭据",
            subtitle="正在检查密钥环状态…",
        )
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_valign(Gtk.Align.CENTER)
        self._credential_save = Gtk.Button(label="保存密钥")
        self._credential_save.add_css_class("suggested-action")
        self._credential_save.connect("clicked", lambda _b: self._on_store_credential())
        self._credential_delete = Gtk.Button(label="删除密钥")
        self._credential_delete.add_css_class("destructive-action")
        self._credential_delete.connect(
            "clicked", lambda _b: self._on_delete_credential()
        )
        btn_box.append(self._credential_save)
        btn_box.append(self._credential_delete)
        self._cred_row.add_suffix(btn_box)
        service_group.add(self._cred_row)
        self.add(service_group)

        # ── Ghost 续写与混合精排 ──
        cont_group = self.make_group(
            "云端续写（Ghost）与端侧精排",
            "调整云端续写的触发时机、置信度门槛与隐私脱敏策略；端侧精排始终在本机运行，与云端助手互不替代。",
        )
        self._cont_switch = self.make_switch_row(
            "启用 Ghost 续写",
            active=self.prefs.continuation_enabled,
            on_changed=self._on_continuation_toggled,
        )
        cont_group.add(self._cont_switch)

        self._idle_row = self.make_spin_row(
            "续写触发停顿（毫秒）",
            float(self.prefs.continuation_idle_trigger_ms),
            0.0,
            2000.0,
            50.0,
            0,
            on_changed=self._on_idle_changed,
        )
        cont_group.add(self._idle_row)

        self._conf_row = self.make_spin_row(
            "最低置信度门槛",
            float(self.prefs.continuation_min_ghost_confidence),
            0.0,
            1.0,
            0.05,
            2,
            on_changed=self._on_conf_changed,
        )
        cont_group.add(self._conf_row)

        self._stream_switch = self.make_switch_row(
            "流式续写输出",
            active=self.prefs.continuation_stream,
            on_changed=self._on_stream_toggled,
        )
        cont_group.add(self._stream_switch)

        self._anon_switch = self.make_switch_row(
            "续写上下文脱敏",
            subtitle="发送前隐去敏感数字、邮箱与路径特征",
            active=self.prefs.continuation_anonymize_context,
            on_changed=self._on_anon_toggled,
        )
        cont_group.add(self._anon_switch)

        self._prefer_local_switch = self.make_switch_row(
            "优先端侧精排",
            subtitle="端侧精排完全在本机运行、不联网；云端助手不会替代或回退它",
            active=self.prefs.prefer_local,
            on_changed=self._on_prefer_local_toggled,
        )
        cont_group.add(self._prefer_local_switch)
        self.add(cont_group)

        self._cloud_dependent_widgets: tuple[Gtk.Widget, ...] = (
            self._provider_row,
            self._url_row,
            self._model_row,
            self._key_row,
            self._cred_row,
            self._cont_switch,
            self._idle_row,
            self._conf_row,
            self._stream_switch,
            self._anon_switch,
            # 端侧精排开关与云端无关，始终可调；不列入此组。
        )
        self._loading = False
        # 先探测 helper：未安装则锁死「启用云端」，避免用户打开开关却无进程可用。
        self._apply_helper_gate(not credential_store.helper_available())
        self._credential_save.set_sensitive(False)
        self._credential_delete.set_sensitive(False)
        # 启动期状态查询由主窗口迁移线程结束后统一触发一次，避免与 migrate_legacy_config 并发抢跑

    def _window_alive(self) -> bool:
        if getattr(self, "_disposed", False):
            return False
        win = self.window
        return win is not None and not getattr(win, "is_closing", False)

    def cleanup(self) -> None:
        self._disposed = True
        self._key_row.set_text("")

    def _active_provider_id(self) -> str:
        idx = int(self._provider_row.get_selected())
        if 0 <= idx < len(self._provider_ids):
            return self._provider_ids[idx]
        return self.prefs.llm_provider

    def _set_cloud_sensitive(self, enabled: bool) -> None:
        allow = bool(enabled) and not self._helper_missing
        for widget in self._cloud_dependent_widgets:
            widget.set_sensitive(allow)
        # 端侧精排始终可配（本机 CPU，不依赖 helper）。
        self._prefer_local_switch.set_sensitive(True)

    def _helper_missing_message(self) -> str:
        return credential_store.HELPER_MISSING_MESSAGE

    def _apply_helper_gate(self, missing: bool) -> None:
        """helper 缺席：禁用「启用云端」及云端控件；若配置里仍开着则强制关掉并落盘。"""
        self._helper_missing = bool(missing)
        if self._helper_missing:
            self._cloud_switch.set_sensitive(False)
            if self.prefs.llm_enabled:
                self._loading = True
                try:
                    self.prefs.llm_enabled = False
                    self._cloud_switch.set_active(False)
                finally:
                    self._loading = False
                self.commit_immediate("llm_enabled")
            self._set_cloud_sensitive(False)
            self._credential_save.set_sensitive(False)
            self._credential_delete.set_sensitive(False)
            self._set_status_text(self._helper_missing_message())
            self._update_banner(self._helper_missing_message())
        else:
            self._cloud_switch.set_sensitive(True)
            self._set_cloud_sensitive(bool(self.prefs.llm_enabled))

    def _set_status_text(self, text: str) -> None:
        self._cred_row.set_subtitle(text)

    def _update_banner(self, text: str | None) -> None:
        if text:
            self._banner.set_title(text)
            self._banner.set_revealed(True)
        else:
            self._banner.set_revealed(False)

    def sync_ui(self) -> None:
        self._loading = True
        try:
            # helper 仍缺席时不把开关画成已启用。
            enabled = bool(self.prefs.llm_enabled) and not self._helper_missing
            self._cloud_switch.set_active(enabled)
            self._cloud_switch.set_sensitive(not self._helper_missing)
            self._set_cloud_sensitive(enabled)
            target_prov = (
                self.prefs.llm_provider
                if self.prefs.llm_provider in self._provider_ids
                else "custom"
            )
            if target_prov in self._provider_ids:
                self._provider_row.set_selected(self._provider_ids.index(target_prov))
            if not widget_has_focus(self._url_row):
                self._url_row.set_text(self.prefs.llm_api_url)
            if not widget_has_focus(self._model_row):
                self._model_row.set_text(self.prefs.llm_model)
            self._cont_switch.set_active(bool(self.prefs.continuation_enabled))
            if not widget_has_focus(self._idle_row):
                self._idle_row.set_value(float(self.prefs.continuation_idle_trigger_ms))
            if not widget_has_focus(self._conf_row):
                self._conf_row.set_value(
                    float(self.prefs.continuation_min_ghost_confidence)
                )
            self._stream_switch.set_active(bool(self.prefs.continuation_stream))
            self._anon_switch.set_active(
                bool(self.prefs.continuation_anonymize_context)
            )
            self._prefer_local_switch.set_active(bool(self.prefs.prefer_local))
        finally:
            self._loading = False

    # ── 配置修改事件 ──

    def _on_cloud_toggled(self, active: bool) -> None:
        if self._loading:
            return
        if active and (
            self._helper_missing or not credential_store.helper_available()
        ):
            self._apply_helper_gate(True)
            self._loading = True
            try:
                self._cloud_switch.set_active(False)
            finally:
                self._loading = False
            return
        self.prefs.llm_enabled = active
        self._set_cloud_sensitive(active)
        self.commit_immediate("llm_enabled")

    def _on_provider_changed(self, provider_id: str) -> None:
        if self._loading:
            return
        self.prefs.llm_provider = provider_id
        dirty = ["llm_provider"]
        preset = apply_llm_preset(provider_id)
        if preset is not None:
            url, model = preset
            self.prefs.llm_api_url = url
            self.prefs.llm_model = model
            self._loading = True
            try:
                self._url_row.set_text(url)
                self._model_row.set_text(model)
            finally:
                self._loading = False
            dirty.extend(["llm_api_url", "llm_model"])
        self.commit_immediate(*dirty)
        self.refresh_credential_status()

    def _on_url_changed(self, text: str) -> None:
        if self._loading:
            return
        self.prefs.llm_api_url = text.strip()
        self.commit_debounced("llm_api_url")

    def _on_url_activated(self, text: str) -> None:
        if self._loading:
            return
        self.prefs.llm_api_url = text.strip()
        self.commit_immediate("llm_api_url")

    def _on_model_changed(self, text: str) -> None:
        if self._loading:
            return
        self.prefs.llm_model = text.strip()
        self.commit_debounced("llm_model")

    def _on_model_activated(self, text: str) -> None:
        if self._loading:
            return
        self.prefs.llm_model = text.strip()
        self.commit_immediate("llm_model")

    def _on_continuation_toggled(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.continuation_enabled = active
        self.commit_immediate("continuation_enabled")

    def _on_idle_changed(self, value: float) -> None:
        if self._loading:
            return
        self.prefs.continuation_idle_trigger_ms = int(round(value))
        self.commit_debounced("continuation_idle_trigger_ms")

    def _on_conf_changed(self, value: float) -> None:
        if self._loading:
            return
        self.prefs.continuation_min_ghost_confidence = float(value)
        self.commit_debounced("continuation_min_ghost_confidence")

    def _on_stream_toggled(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.continuation_stream = active
        self.commit_immediate("continuation_stream")

    def _on_anon_toggled(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.continuation_anonymize_context = active
        self.commit_immediate("continuation_anonymize_context")

    def _on_prefer_local_toggled(self, active: bool) -> None:
        if self._loading:
            return
        self.prefs.prefer_local = active
        self.commit_immediate("prefer_local")

    # ── 系统密钥环操作（无文件锁、单飞守护、状态序号防乱序，兼容 GNOME Keyring 与 KDE KWallet）──

    def _on_store_credential(self) -> None:
        # 先检查单飞与迁移锁，避免忙时按回车误清空用户刚粘贴的 API 密钥
        if self._migration_running or self._credential_inflight:
            self._set_status_text("正在访问系统密钥环，请稍候再试…")
            return
        raw_text = self._key_row.get_text()
        if not raw_text:
            self._set_status_text("请先输入新的 API 密钥再点击保存。")
            return
        secret = bytearray(raw_text.encode("utf-8"))
        self._key_row.set_text("")
        self._run_credential_action("store", secret)

    def _on_delete_credential(self) -> None:
        if self._migration_running or self._credential_inflight:
            return
        confirm_destructive_dialog(
            self.window,
            "删除 API 密钥？",
            "将从系统密钥环中永久移除当前服务提供商的 API 密钥。",
            "删除密钥",
            lambda: self._run_credential_action("delete"),
        )

    def _run_credential_action(
        self, action: str, secret: bytearray | None = None
    ) -> None:
        if self._migration_running or self._credential_inflight:
            if secret is not None:
                secret[:] = b"\0" * len(secret)
            self._set_status_text("正在访问系统密钥环，请稍候…")
            return
        provider = self._active_provider_id()
        self._credential_inflight = True
        self._credential_save.set_sensitive(False)
        self._credential_delete.set_sensitive(False)
        self._set_status_text("正在访问系统密钥环（若弹出解锁框请输入钱包密码）…")

        def worker() -> None:
            try:
                # 严禁在此处持有 config.toml.lock，避免 KWallet 交互解锁期间阻塞其它设置保存
                if action == "store" and secret is not None:
                    credential_store.store(provider, secret)
                    migration_warning: str | None = None
                    try:
                        credential_store.migrate_legacy_config(user_config_path())
                    except credential_store.CredentialStoreError as error:
                        migration_warning = str(error)
                else:
                    credential_store.delete(provider)
                    migration_warning = None
                GLib.idle_add(
                    self._credential_action_finished,
                    action,
                    None,
                    migration_warning,
                )
            except credential_store.CredentialStoreError as error:
                GLib.idle_add(
                    self._credential_action_finished,
                    action,
                    str(error),
                    None,
                    bool(error.helper_missing),
                )
            finally:
                if secret is not None:
                    secret[:] = b"\0" * len(secret)

        threading.Thread(target=worker, daemon=True).start()

    def _credential_action_finished(
        self,
        action: str,
        error: str | None,
        migration_warning: str | None,
        helper_missing: bool = False,
    ) -> bool:
        self._credential_inflight = False
        if not self._window_alive():
            return False
        self._helper_missing = helper_missing
        self._credential_save.set_sensitive(not self._helper_missing)
        if error:
            self._set_status_text(f"操作失败：{error}")
            self._credential_delete.set_sensitive(
                bool(self._last_known_configured and self._migration_warning is None)
            )
            self._update_banner(
                error
                if helper_missing
                else "密钥环不可用或已锁定：请确认 GNOME Keyring 或 KDE KWallet（启用 Secret Service）已解锁。"
            )
        else:
            if action == "store":
                self._key_row.set_text("")
                self._last_known_configured = True
            else:
                self._last_known_configured = False
            self._migration_warning = (
                "旧配置密钥尚未清理，仍保留在配置文件中。"
                if migration_warning
                else None
            )
            self._update_banner(
                f"{self._migration_warning} {migration_warning}"
                if migration_warning
                else None
            )
            self._credential_delete.set_sensitive(
                bool(self._last_known_configured and self._migration_warning is None)
            )
            self.toast("API 密钥已更新" if action == "store" else "API 密钥已删除")
            self.refresh_credential_status()
        return False

    def refresh_credential_status(self) -> None:
        self._status_req_seq += 1
        req_seq = self._status_req_seq
        provider = self._active_provider_id()

        def worker() -> None:
            locked_or_unavailable = False
            configured = False
            helper_missing = False
            try:
                state = credential_store.status(provider)
                message = {
                    credential_store.CredentialState.CONFIGURED: "密钥环：已配置",
                    credential_store.CredentialState.NOT_CONFIGURED: "密钥环：未配置",
                    credential_store.CredentialState.LOCKED: "密钥环：已锁定（请解锁 GNOME Keyring 或 KWallet）",
                }[state]
                configured = state == credential_store.CredentialState.CONFIGURED
                locked_or_unavailable = state == credential_store.CredentialState.LOCKED
            except credential_store.CredentialStoreError as error:
                message = str(error)
                locked_or_unavailable = True
                helper_missing = bool(error.helper_missing)
            GLib.idle_add(
                self._apply_credential_status,
                req_seq,
                provider,
                message,
                configured,
                locked_or_unavailable,
                helper_missing,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _apply_credential_status(
        self,
        req_seq: int,
        provider: str,
        message: str,
        configured: bool,
        locked_or_unavailable: bool,
        helper_missing: bool = False,
    ) -> bool:
        if not self._window_alive() or req_seq != self._status_req_seq:
            return False
        if provider == self._active_provider_id():
            self._last_known_configured = configured
            if helper_missing:
                self._apply_helper_gate(True)
                if message and message != self._helper_missing_message():
                    self._set_status_text(message)
                    self._update_banner(message)
                return False

            if self._helper_missing:
                self._apply_helper_gate(False)
            if not self._credential_inflight and not self._migration_running:
                self._credential_save.set_sensitive(True)
                self._credential_delete.set_sensitive(
                    bool(configured and self._migration_warning is None)
                )
            full_msg = (
                f"{message}；{self._migration_warning}"
                if self._migration_warning
                else message
            )
            self._set_status_text(full_msg)
            if self._migration_warning:
                self._update_banner(self._migration_warning)
            elif locked_or_unavailable and self.prefs.llm_enabled:
                self._update_banner(
                    "检测到系统密钥环不可用或已锁定：请检查 GNOME Keyring 或 KDE KWallet 的 Secret Service 支持。"
                )
            else:
                self._update_banner(None)
        return False

    def show_migration_error(self, message: str) -> None:
        self._migration_running = False
        if not self._window_alive():
            return
        self._migration_warning = "旧配置密钥尚未迁移，仍保留在配置文件中。"
        self._credential_save.set_sensitive(True)
        self._credential_delete.set_sensitive(False)
        detail = f"{self._migration_warning} {message}"
        self._set_status_text(detail)
        self._update_banner(detail)

    def migration_complete(self) -> None:
        self._migration_running = False
        if not self._window_alive():
            return
        self._migration_warning = None
        self._credential_save.set_sensitive(not getattr(self, "_helper_missing", False))
        self._credential_delete.set_sensitive(True)
        self.refresh_credential_status()
