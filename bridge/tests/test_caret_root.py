"""CaretRoot 代次与「有总线名时不走 AT-SPI」."""

from __future__ import annotations

import unittest

from auri.adapters import caret_root
from auri.panel import protocol as p
from auri.panel.presenter import (
    WINDOW_FALLBACK_H,
    WINDOW_FALLBACK_X,
    WINDOW_FALLBACK_Y,
    CandidateItem,
)

from panel_fakes import fake_presenter

ITEMS = [CandidateItem("江苏省", "1")]
_WINDOW_POINT = (WINDOW_FALLBACK_X, WINDOW_FALLBACK_Y, 0, WINDOW_FALLBACK_H)


class CaretRootCacheTests(unittest.TestCase):
    def tearDown(self) -> None:
        caret_root.set_owned_for_tests(None)
        caret_root.clear_all()

    def test_older_clear_keeps_newer_rect(self) -> None:
        caret_root.publish(2, 30, 40, 2, 18)
        caret_root.clear_generation(1)
        self.assertEqual(caret_root.cached_rect(), (30, 40, 2, 18))
        caret_root.clear_generation(2)
        self.assertIsNone(caret_root.cached_rect())

    def test_older_publish_does_not_replace(self) -> None:
        caret_root.publish(2, 30, 40, 2, 18)
        caret_root.publish(1, 1, 1, 2, 18)
        self.assertEqual(caret_root.cached_generation(), 2)
        self.assertEqual(caret_root.cached_rect(), (30, 40, 2, 18))

    def test_publish_bridge_consume_contract(self) -> None:
        """publish() → listener → _root_caret 读缓存。只验证 Bridge 消费，不标恢复已验证。"""
        caret_root.set_owned_for_tests(True)
        presenter, _client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        caret_root.publish(7, 211, 48, 10, 26)
        presenter._on_caret_root()
        root = presenter._root_caret(probe_atspi=False)
        self.assertIsNotNone(root)
        assert root is not None
        self.assertEqual((root.x, root.y, root.w, root.h), (211, 48, 10, 26))

    def test_dispose_detaches_caret_root_listener(self) -> None:
        """引擎销毁后不得再回调已 dispose 的 Presenter。"""
        hits: list[int] = []
        caret_root.set_owned_for_tests(True)
        presenter, _client = fake_presenter(w0_wait_ms=0)
        real = presenter._on_caret_root

        def tracking() -> None:
            hits.append(1)
            real()

        presenter._on_caret_root = tracking  # type: ignore[method-assign]
        caret_root.attach(presenter._on_caret_root)
        caret_root.publish(1, 10, 20, 2, 18)
        self.assertEqual(hits, [1])
        presenter.dispose()
        caret_root.publish(2, 30, 40, 2, 18)
        self.assertEqual(hits, [1])

    def test_dispose_does_not_clear_newer_presenter_listener(self) -> None:
        caret_root.set_owned_for_tests(True)
        old, _ = fake_presenter(w0_wait_ms=0)
        new, _ = fake_presenter(w0_wait_ms=0)
        hits: list[str] = []
        new_real = new._on_caret_root

        def tracking() -> None:
            hits.append("new")
            new_real()

        new._on_caret_root = tracking  # type: ignore[method-assign]
        caret_root.attach(new._on_caret_root)
        old.dispose()
        caret_root.publish(1, 1, 1, 2, 18)
        self.assertEqual(hits, ["new"])


class CaretRootPresenterTests(unittest.TestCase):
    def tearDown(self) -> None:
        caret_root.set_owned_for_tests(None)
        caret_root.set_stage_caret_for_tests(None)
        caret_root.set_restore_last_caret_for_tests(None)
        caret_root.clear_all()

    def test_restore_last_caret_locks_on_w0(self) -> None:
        """无新鲜相对光标时，W0 经 RestoreLastCaret 锁定 lastCarets。"""
        caret_root.set_owned_for_tests(True)
        calls: list[int] = []

        def restore() -> tuple[int, int, int, int, int]:
            calls.append(1)
            return (3, 640, 420, 10, 26)

        caret_root.set_restore_last_caret_for_tests(restore)
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        presenter.present(candidates=ITEMS)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.coord_space, p.COORD_LOGICAL)
        self.assertEqual(anchor.rect, p.Rect(640, 420, 10, 26))
        self.assertFalse(presenter.w0_active)
        self.assertEqual(calls, [1])

    def test_symbol_pad_without_caret_restores_last_caret(self) -> None:
        """IBus 重启后 Shell 不补发光标：符号面板与 W0 一样先向扩展要上次光标。"""
        caret_root.set_owned_for_tests(True)
        caret_root.set_restore_last_caret_for_tests(lambda: (4, 1278, 1019, 0, 16))
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client(
            "gnome-shell", "/org/freedesktop/IBus/InputContext_4"
        )
        presenter.anchor_symbol_pad()
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.rect, p.Rect(1278, 1019, 0, 16))

    def test_symbol_pad_restore_miss_falls_back_to_window(self) -> None:
        caret_root.set_owned_for_tests(True)
        caret_root.set_restore_last_caret_for_tests(lambda: None)
        caret_root.set_stage_caret_for_tests(
            lambda x, y, w, h, may_be_global: (x, y, w, h)
        )
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client(
            "gnome-shell", "/org/freedesktop/IBus/InputContext_4"
        )
        presenter.anchor_symbol_pad()
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_WINDOW)
        self.assertEqual(anchor.rect, p.Rect(*_WINDOW_POINT))

    def test_symbol_pad_with_fresh_caret_does_not_restore(self) -> None:
        caret_root.set_owned_for_tests(True)
        caret_root.set_stage_caret_for_tests(
            lambda x, y, w, h, may_be_global: (x, y, w, h)
        )
        calls: list[int] = []

        def restore() -> None:
            calls.append(1)

        caret_root.set_restore_last_caret_for_tests(restore)
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client(
            "gnome-shell", "/org/freedesktop/IBus/InputContext_4"
        )
        presenter.set_caret(429, 978, 0, 18)
        presenter.anchor_symbol_pad()
        self.assertEqual(calls, [])
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(429, 978, 0, 18))

    def test_restore_last_caret_skipped_when_stage_caret_already_locks(self) -> None:
        """已有相对光标且 StageCaret 成功时，不打 RestoreLastCaret。"""
        caret_root.set_owned_for_tests(True)
        caret_root.set_stage_caret_for_tests(
            lambda x, y, w, h, may_be_global: (1920 + x, 232 + y, w, h)
        )
        calls: list[int] = []

        def restore():
            calls.append(1)
            return (9, 1, 1, 1, 1)

        caret_root.set_restore_last_caret_for_tests(restore)
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(15, 40, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertEqual(calls, [])
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.rect, p.Rect(1935, 272, 2, 18))

    def test_restore_last_caret_miss_keeps_w0_waiting(self) -> None:
        """RestoreLastCaret 无记忆时不伪造成功；仍进 W0 等待。"""
        caret_root.set_owned_for_tests(True)
        caret_root.set_restore_last_caret_for_tests(lambda: None)
        scheduled: list[int] = []

        def schedule(ms: int, _cb) -> int:
            scheduled.append(ms)
            return len(scheduled)

        presenter, client = fake_presenter(
            w0_wait_ms=300,
            schedule_timeout=schedule,
            cancel_timeout=lambda _i: None,
        )
        presenter.set_focus_client("gtk3-im:gnome-terminal-server")
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        self.assertEqual(client.of(p.SetAnchor), [])
        self.assertIn(300, scheduled)

    def test_stage_caret_locks_relative_on_the_focused_window(self) -> None:
        def convert(x, y, w, h, may_be_global):
            self.assertFalse(may_be_global)
            return (1920 + x, 232 + y, w, h)

        caret_root.set_stage_caret_for_tests(convert)
        caret_root.set_owned_for_tests(True)
        presenter, client = fake_presenter(
            w0_wait_ms=0,
            resolve_surface_origin=lambda _c: (0, 0),
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(15, 40, 2, 18)
        presenter.present(candidates=ITEMS)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.coord_space, p.COORD_LOGICAL)
        self.assertEqual(anchor.rect, p.Rect(1935, 272, 2, 18))
        self.assertFalse(presenter.w0_active)

    def test_stage_caret_moves_gnome_shell_absolute_onto_the_window(self) -> None:
        def convert(x, y, w, h, may_be_global):
            self.assertTrue(may_be_global)
            self.assertEqual((x, y), (338, 938))
            return (1920 + x, 232 + y, w, h)

        caret_root.set_stage_caret_for_tests(convert)
        caret_root.set_owned_for_tests(True)
        presenter, client = fake_presenter(w0_wait_ms=0)
        presenter.set_focus_client("gnome-shell")
        presenter.set_caret(338, 938, 0, 18)
        presenter.present(candidates=ITEMS)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.coord_space, p.COORD_LOGICAL)
        self.assertEqual(anchor.rect, p.Rect(2258, 1170, 0, 18))

    def test_owned_cache_locks_logical_without_adding_origin(self) -> None:
        caret_root.set_owned_for_tests(True)
        hits: list[str] = []

        def resolve(c: str) -> tuple[int, int]:
            hits.append(c)
            return (1, 1)

        presenter, client = fake_presenter(
            w0_wait_ms=0,
            resolve_surface_origin=resolve,
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        caret_root.publish(1, 640, 420, 2, 18)
        presenter.set_caret_relative(6, 563, 0, 22)
        presenter.present(candidates=ITEMS)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.coord_space, p.COORD_LOGICAL)
        self.assertEqual(anchor.rect, p.Rect(640, 420, 2, 18))
        self.assertEqual(hits, [])
        caret_root.publish(1, 900, 900, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(640, 420, 2, 18))

    def test_owned_empty_cache_waits_and_does_not_read_atspi(self) -> None:
        caret_root.set_owned_for_tests(True)
        hits: list[str] = []
        scheduled: list[int] = []

        def schedule(ms: int, _cb) -> int:
            scheduled.append(ms)
            return 1

        def resolve(c: str) -> tuple[int, int]:
            hits.append(c)
            return (9, 9)

        presenter, client = fake_presenter(
            w0_wait_ms=0,
            schedule_timeout=schedule,
            cancel_timeout=lambda _i: None,
            resolve_surface_origin=resolve,
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(6, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        self.assertTrue(presenter.w0_active)
        self.assertEqual(client.of(p.SetAnchor), [])
        self.assertEqual(hits, [])
        # 先排 StageCaret 重试（16ms），再排 W0 deadline；两者都在。
        self.assertIn(16, scheduled)
        self.assertTrue(any(ms >= caret_root.CARET_ROOT_WAIT_MS for ms in scheduled))

    def test_timeout_hud_upgrades_once_for_the_same_generation(self) -> None:
        caret_root.set_owned_for_tests(True)
        timers: dict = {}

        def schedule(ms: int, cb) -> int:
            timers["ms"] = ms
            timers["cb"] = cb
            return 3

        presenter, client = fake_presenter(
            w0_wait_ms=0,
            schedule_timeout=schedule,
            cancel_timeout=lambda _i: None,
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(6, 20, 2, 18)
        presenter.present(candidates=ITEMS)
        timers["cb"]()
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        caret_root.publish(4, 100, 200, 2, 22)
        upgraded = client.of(p.SetAnchor)[-1]
        self.assertEqual(upgraded.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(upgraded.coord_space, p.COORD_LOGICAL)
        self.assertEqual(upgraded.rect, p.Rect(100, 200, 2, 22))
        caret_root.publish(4, 8, 8, 2, 22)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(100, 200, 2, 22))

    def test_without_owner_relative_still_uses_origin(self) -> None:
        presenter, client = fake_presenter(
            w0_wait_ms=0,
            resolve_surface_origin=lambda _c: (10, 20),
        )
        presenter.set_focus_client("gtk4-im:gnome-text-editor")
        presenter.set_caret_relative(3, 4, 2, 18)
        presenter.present(candidates=ITEMS)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.coord_space, p.COORD_X11_ROOT)
        # as_preedit_anchor：h=18>8 → y 上移 10
        self.assertEqual(anchor.rect, p.Rect(13, 14, 2, 18))

    def _expire_owned_w0(self):
        timers: dict = {}

        def schedule(_ms: int, cb) -> int:
            timers["cb"] = cb
            return 1

        presenter, client = fake_presenter(
            w0_wait_ms=0,
            schedule_timeout=schedule,
            cancel_timeout=lambda _i: None,
        )
        presenter.set_focus_client("gtk3-im:firefox_firefox")
        presenter.present(candidates=ITEMS)
        timers["cb"]()
        return presenter, client

    def _present_until_hud(self):
        presenter, client = self._expire_owned_w0()
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        return presenter, client

    def test_late_relative_stage_upgrades_hud_once(self) -> None:
        def convert(x, y, w, h, may_be_global):
            self.assertFalse(may_be_global)
            if (x, y, w, h) == _WINDOW_POINT:
                return None
            self.assertEqual((x, y, w, h), (12, 30, 2, 18))
            return (880, 240, w, h)

        caret_root.set_owned_for_tests(True)
        caret_root.set_stage_caret_for_tests(convert)
        presenter, client = self._present_until_hud()
        with self.assertLogs("auri.panel.presenter", level="INFO") as upgraded:
            presenter.set_caret_relative(12, 30, 2, 18)
        text = "\n".join(upgraded.output)
        self.assertIn("HUD_UPGRADE epoch=", text)
        self.assertNotIn("CARET_AFTER_HUD", text)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.coord_space, p.COORD_LOGICAL)
        self.assertEqual(anchor.rect, p.Rect(880, 240, 2, 18))
        n = len(client.of(p.SetAnchor))
        presenter.set_caret_relative(40, 30, 2, 18)
        self.assertEqual(len(client.of(p.SetAnchor)), n)
        self.assertEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(880, 240, 2, 18))

    def test_stage_miss_does_not_consume_upgrade_or_use_stale_cache(self) -> None:
        calls = {"n": 0}

        def convert(x, y, w, h, may_be_global):
            del w, h, may_be_global
            if (x, y) == _WINDOW_POINT[:2]:
                return None
            calls["n"] += 1
            if calls["n"] < 3:
                return None
            return (18, 19, 2, 18)

        caret_root.set_owned_for_tests(True)
        caret_root.set_stage_caret_for_tests(convert)
        caret_root.publish(3, 1, 2, 2, 18)
        presenter, client = self._present_until_hud()
        with self.assertLogs("auri.panel.presenter", level="INFO") as waiting:
            presenter.set_caret_relative(4, 5, 2, 18)
        presenter.set_caret_relative(6, 7, 2, 18)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        self.assertEqual("\n".join(waiting.output).count("HUD_UPGRADE_WAIT"), 1)
        self.assertNotEqual(client.of(p.SetAnchor)[-1].rect, p.Rect(1, 2, 2, 18))
        presenter.set_caret_relative(8, 9, 2, 18)
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.rect, p.Rect(18, 19, 2, 18))

    def test_unowned_late_relative_and_absolute_do_not_upgrade_hud(self) -> None:
        presenter, client = fake_presenter(
            w0_wait_ms=0,
            resolve_surface_origin=lambda _c: (50, 60),
        )
        presenter.set_focus_client("gtk3-im:firefox_firefox")
        presenter.present(candidates=ITEMS)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        n = len(client.of(p.SetAnchor))
        with self.assertLogs("auri.panel.presenter", level="INFO") as held:
            presenter.set_caret_relative(12, 34, 2, 18)
            presenter.set_caret(100, 200, 2, 18)
            presenter.apply_surface_origin("gtk3-im:firefox_firefox", (50, 60))
        self.assertEqual(len(client.of(p.SetAnchor)), n)
        self.assertEqual(client.of(p.SetAnchor)[-1].quality, p.QUALITY_NONE)
        text = "\n".join(held.output)
        self.assertEqual(text.count("CARET_AFTER_HUD"), 1)
        self.assertIn("kind=relative", text)

    def test_zero_rect_is_rejected_once_and_does_not_upgrade(self) -> None:
        def stage(x, y, w, h, may_be_global):
            del may_be_global
            if (x, y, w, h) == _WINDOW_POINT:
                return None
            return (x, y, w, h)

        caret_root.set_owned_for_tests(True)
        caret_root.set_stage_caret_for_tests(stage)
        presenter, client = self._present_until_hud()
        n = len(client.of(p.SetAnchor))
        with self.assertLogs("auri.panel.presenter", level="INFO") as rejected:
            presenter.set_caret_relative(0, 0, 0, 0)
            presenter.set_caret_relative(0, 0, 0, 0)
        self.assertEqual(len(client.of(p.SetAnchor)), n)
        self.assertEqual("\n".join(rejected.output).count("CARET_REJECTED"), 1)
        self.assertEqual(presenter.caret_kind, 0)

    def test_owned_timeout_places_inside_the_focus_window_then_upgrades_once(
        self,
    ) -> None:
        def convert(x, y, w, h, may_be_global):
            self.assertFalse(may_be_global)
            if (x, y, w, h) == _WINDOW_POINT:
                return (1968, 304, w, h)
            self.assertEqual((x, y, w, h), (12, 30, 2, 18))
            return (2745, 350, w, h)

        caret_root.set_owned_for_tests(True)
        caret_root.set_stage_caret_for_tests(convert)
        presenter, client = self._expire_owned_w0()
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_WINDOW)
        self.assertEqual(anchor.coord_space, p.COORD_LOGICAL)
        self.assertEqual(anchor.rect, p.Rect(1968, 304, 0, 18))
        self.assertFalse(presenter._session_locked)
        presenter.set_caret_relative(12, 30, 2, 18)
        upgraded = client.of(p.SetAnchor)[-1]
        self.assertEqual(upgraded.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(upgraded.rect, p.Rect(2745, 350, 2, 18))
        self.assertTrue(presenter._session_locked)
        n = len(client.of(p.SetAnchor))
        presenter.set_caret_relative(40, 30, 2, 18)
        self.assertEqual(len(client.of(p.SetAnchor)), n)


class _ShellSettings:
    def __init__(self, enabled: list[str], disabled: list[str]) -> None:
        self.enabled = list(enabled)
        self.disabled = list(disabled)

    def get_strv(self, key: str) -> list[str]:
        if key == "enabled-extensions":
            return list(self.enabled)
        if key == "disabled-extensions":
            return list(self.disabled)
        raise KeyError(key)

    def set_strv(self, key: str, value: list[str]) -> bool:
        if key == "enabled-extensions":
            self.enabled = list(value)
        elif key == "disabled-extensions":
            self.disabled = list(value)
        else:
            raise KeyError(key)
        return True


class GnomeCaretEnableTests(unittest.TestCase):
    """重启后扩展文件已在，但 Shell 不会自己启用系统扩展。

    ibus 先于 Shell 启动时，一次失败的 EnableExtension 不能结束后续尝试。
    """

    def test_lists_add_uuid_and_drop_disabled(self) -> None:
        enabled, disabled, changed = caret_root.extension_lists_for_enable(
            ["ubuntu-dock@ubuntu.com"],
            ["auritype-window-origin@auritype", "other@example"],
            caret_root.EXTENSION_UUID,
        )
        self.assertTrue(changed)
        self.assertEqual(
            enabled,
            ["ubuntu-dock@ubuntu.com", "auritype-window-origin@auritype"],
        )
        self.assertEqual(disabled, ["other@example"])

    def test_lists_stay_put_when_already_enabled(self) -> None:
        enabled, disabled, changed = caret_root.extension_lists_for_enable(
            [caret_root.EXTENSION_UUID],
            [],
            caret_root.EXTENSION_UUID,
        )
        self.assertFalse(changed)
        self.assertEqual(enabled, [caret_root.EXTENSION_UUID])
        self.assertEqual(disabled, [])

    def test_apply_writes_both_keys(self) -> None:
        settings = _ShellSettings(
            ["ubuntu-dock@ubuntu.com"], [caret_root.EXTENSION_UUID]
        )
        self.assertTrue(
            caret_root.apply_enabled_extension(settings, caret_root.EXTENSION_UUID)
        )
        self.assertEqual(
            settings.enabled,
            ["ubuntu-dock@ubuntu.com", caret_root.EXTENSION_UUID],
        )
        self.assertEqual(settings.disabled, [])
        self.assertFalse(
            caret_root.apply_enabled_extension(settings, caret_root.EXTENSION_UUID)
        )

    def test_gnome_desktop_persists_before_shell_is_up(self) -> None:
        action = caret_root.plan_gnome_caret_enable(
            shell_owned=False,
            environ={"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},
            installed=True,
            settled=False,
        )
        self.assertEqual(action, "persist")

    def test_shell_bus_enables_even_without_desktop_env(self) -> None:
        action = caret_root.plan_gnome_caret_enable(
            shell_owned=True,
            environ={},
            installed=True,
            settled=False,
        )
        self.assertEqual(action, "enable")

    def test_ubuntu_session_desktop_persists_before_shell_is_up(self) -> None:
        action = caret_root.plan_gnome_caret_enable(
            shell_owned=False,
            environ={"XDG_SESSION_DESKTOP": "ubuntu"},
            installed=True,
            settled=False,
        )
        self.assertEqual(action, "persist")

    def test_unknown_desktop_waits_until_shell_appears(self) -> None:
        action = caret_root.plan_gnome_caret_enable(
            shell_owned=False,
            environ={},
            installed=True,
            settled=False,
        )
        self.assertEqual(action, "wait")

    def test_other_desktop_is_skipped_until_shell_is_up(self) -> None:
        self.assertEqual(
            caret_root.plan_gnome_caret_enable(
                shell_owned=False,
                environ={"XDG_CURRENT_DESKTOP": "KDE"},
                installed=True,
                settled=False,
            ),
            "skip",
        )
        self.assertEqual(
            caret_root.plan_gnome_caret_enable(
                shell_owned=True,
                environ={"XDG_SESSION_DESKTOP": "KDE"},
                installed=True,
                settled=False,
            ),
            "enable",
        )

    def test_settled_or_missing_extension_does_not_retry(self) -> None:
        self.assertEqual(
            caret_root.plan_gnome_caret_enable(
                shell_owned=True,
                environ={"XDG_CURRENT_DESKTOP": "GNOME"},
                installed=True,
                settled=True,
            ),
            "skip",
        )
        self.assertEqual(
            caret_root.plan_gnome_caret_enable(
                shell_owned=True,
                environ={"XDG_CURRENT_DESKTOP": "GNOME"},
                installed=False,
                settled=False,
            ),
            "skip",
        )
