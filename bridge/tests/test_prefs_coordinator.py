"""PrefsCoordinator、启动器单实例 ID 解析与 GTK4/Adw 壳层组装测试。"""

from __future__ import annotations

import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

from auri.pinyin_setup_main import (
    APP_ID,
    DEV_APP_ID,
    resolve_application_id,
    split_launcher_argv,
)
from auri.preference.coordinator import PrefsCoordinator
from auri.preference.personalization_client import PersonalizationPrefsClient
from auri.preference.user_config import load_prefs, save_prefs_patch


class FakeTimerLoop:
    def __init__(self) -> None:
        self._next_id = 1
        self._timers: dict[int, Callable[[], bool]] = {}

    def schedule(self, _delay_ms: int, cb: Callable[[], bool]) -> int:
        tid = self._next_id
        self._next_id += 1
        self._timers[tid] = cb
        return tid

    def remove(self, tid: int) -> None:
        self._timers.pop(tid, None)

    def fire_all(self) -> None:
        for tid, cb in list(self._timers.items()):
            self._timers.pop(tid, None)
            cb()

    @property
    def active_count(self) -> int:
        return len(self._timers)


class PrefsCoordinatorTests(unittest.TestCase):
    def test_launcher_app_id_and_standalone_flag(self) -> None:
        self.assertEqual(resolve_application_id({}), APP_ID)
        self.assertEqual(
            resolve_application_id({"AURITYPE_SETUP_DEV": "1"}), DEV_APP_ID
        )
        self.assertEqual(
            resolve_application_id(
                {
                    "AURITYPE_SETUP_DEV": "1",
                    "AURITYPE_SETUP_APP_ID": "com.example.Custom",
                }
            ),
            "com.example.Custom",
        )
        standalone, rest = split_launcher_argv(
            ["auritype-pinyin-setup", "--standalone", "--gapplication-service"]
        )
        self.assertTrue(standalone)
        self.assertEqual(rest, ["auritype-pinyin-setup", "--gapplication-service"])

    def test_debounced_edits_coalesce_and_flush_on_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            loop = FakeTimerLoop()
            coord = PrefsCoordinator(
                path,
                schedule_timeout=loop.schedule,
                remove_timeout=loop.remove,
                watch_disk=False,
            )
            # 模拟连续敲击 API URL 与模型名：不应每键写盘
            coord.prefs.llm_api_url = "https://a.example"
            coord.commit_debounced(["llm_api_url"])
            coord.prefs.llm_api_url = "https://b.example/v1"
            coord.commit_debounced(["llm_api_url"])
            coord.prefs.llm_model = "deepseek-chat"
            coord.commit_debounced(["llm_model"])

            self.assertFalse(path.exists(), "防抖到期前不应提前写盘")
            self.assertEqual(loop.active_count, 1)

            # 用户未等防抖到期直接 Alt+F4 关窗：shutdown 必须同步 flush
            coord.shutdown()
            self.assertEqual(loop.active_count, 0)
            saved = load_prefs(path)
            self.assertEqual(saved.llm_api_url, "https://b.example/v1")
            self.assertEqual(saved.llm_model, "deepseek-chat")

    def test_self_write_is_suppressed_while_external_write_preserves_pending_dirty(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            loop = FakeTimerLoop()
            coord = PrefsCoordinator(
                path,
                schedule_timeout=loop.schedule,
                remove_timeout=loop.remove,
                watch_disk=False,
            )
            events: list[int] = []
            coord.subscribe(lambda p: events.append(p.output_script))

            coord.prefs.correction_enabled = True
            coord.commit_immediate(["correction_enabled"])
            # 自身写盘触发监视回调时必须被 stat 指纹直接抑制，防止自激吃字
            self.assertFalse(coord.handle_external_change_now())
            self.assertEqual(events, [])

            # 用户正在半途输入 URL（处于防抖挂起），此时外部会话切换了简繁 output_script=1
            coord.prefs.llm_api_url = "https://typing-in-progress.local"
            coord.commit_debounced(["llm_api_url"])

            external = load_prefs(path)
            external.output_script = 1
            save_prefs_patch(external, {"output_script"}, path)

            self.assertTrue(coord.handle_external_change_now())
            self.assertEqual(events, [1])
            self.assertEqual(coord.prefs.output_script, 1)
            self.assertEqual(
                coord.prefs.llm_api_url,
                "https://typing-in-progress.local",
                "挂起中的未落盘输入不得被外部刷新抹除",
            )

            loop.fire_all()
            final_disk = load_prefs(path)
            self.assertEqual(final_disk.output_script, 1)
            self.assertTrue(final_disk.correction_enabled)
            self.assertEqual(final_disk.llm_api_url, "https://typing-in-progress.local")

    def test_personalization_client_portal_text_import_and_mirror_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = root / "config.toml"
            ud_dir = root / "userdict"
            cfg.write_text(f'[userdict]\npath = "{ud_dir}"\n', encoding="utf-8")

            client = PersonalizationPrefsClient(cfg)
            self.assertIsNone(client.read_userdict_mirror_bytes())
            res = client.import_userdict_text("nihao\t你好\t120\n", mode="merge")
            self.assertEqual(res.report.accepted, 1)

            mirror = ud_dir / "pinyin" / "userdict.txt"
            mirror.parent.mkdir(parents=True, exist_ok=True)
            mirror.write_text("nihao\t你好\t120\n", encoding="utf-8")
            self.assertEqual(client.read_userdict_words(), [("nihao", "你好", 120)])
            self.assertIsNotNone(client.read_userdict_mirror_bytes())

    def test_open_preferences_reaps_short_lived_child_without_zombie(self) -> None:
        import time
        import warnings
        from unittest import mock

        from auri.controller import EngineController

        controller = EngineController.__new__(EngineController)
        spawned_procs = []
        orig_popen = __import__("subprocess").Popen

        def spy_popen(*args, **kwargs):
            proc = orig_popen(*args, **kwargs)
            spawned_procs.append(proc)
            return proc

        with (
            warnings.catch_warnings(record=True) as caught,
            mock.patch.object(controller, "_setup_command", return_value=["/bin/true"]),
            mock.patch("subprocess.Popen", side_effect=spy_popen),
        ):
            warnings.simplefilter("always", ResourceWarning)
            controller._open_preferences()
            self.assertEqual(len(spawned_procs), 1)
            proc = spawned_procs[0]
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and proc.returncode is None:
                time.sleep(0.01)
            self.assertEqual(
                proc.returncode,
                0,
                "短命设置启动器子进程必须被后台 wait() 回收，不得残留僵尸进程",
            )
            del proc
            spawned_procs.clear()
            __import__("gc").collect()
            res_warnings = [
                w for w in caught if issubclass(w.category, ResourceWarning)
            ]
            self.assertEqual(res_warnings, [])


class Gtk4ShellSmokeTests(unittest.TestCase):
    def test_preferences_window_builds_all_seven_pages_when_display_available(
        self,
    ) -> None:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gdk, Gtk

        if not Gtk.is_initialized() or Gdk.Display.get_default() is None:
            self.skipTest("当前环境无可用图形显示（headless），跳过窗口实例化冒烟")
        Adw.init()
        from auri.preference.window import PreferencesWindow

        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config.toml"
            win = PreferencesWindow(
                config_path=cfg,
                watch_disk=False,
                run_credential_migration=False,
            )
            try:
                expected_ids = (
                    "general",
                    "pinyin",
                    "ai",
                    "userdict",
                    "learning",
                    "appearance",
                    "shortcuts",
                )
                for pid in expected_ids:
                    self.assertTrue(win.select_page(pid), pid)
                    self.assertEqual(win.visible_page_id(), pid)
            finally:
                win.cleanup()
                win.destroy()


if __name__ == "__main__":
    unittest.main()
