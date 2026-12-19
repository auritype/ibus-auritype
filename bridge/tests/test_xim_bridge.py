"""XIM 补偿：缺 DISPLAY 退出，有 Owner 不抢，拉起时不带 --kill-daemon。"""

from __future__ import annotations

import inspect
import unittest
from pathlib import Path

from auri.adapters.frame_renderer import IBusFrameRenderer
from auri.adapters.input_adapter import IBusInputAdapter
from auri.panel.client import PanelClient
from auri.panel.presenter import CandidateItem, CandidatePresenter
from auri.xim_bridge import (
    SYNC_ENV,
    child_argv,
    child_env,
    decide,
    publish_im_modules,
    server_selection_atom,
)
from panel_fakes import FakePanelClient


class DecideTests(unittest.TestCase):
    def test_im_name_selects_server_atom(self) -> None:
        self.assertEqual(server_selection_atom("@im=ibus"), "@server=ibus")
        self.assertEqual(server_selection_atom(None), "@server=ibus")
        self.assertEqual(server_selection_atom("@im=fcitx"), "@server=fcitx")

    def test_no_display_exits(self) -> None:
        self.assertEqual(decide("", 0, True, "/usr/libexec/ibus-x11"), "exit")
        self.assertEqual(decide(None, 0, True, "/usr/libexec/ibus-x11"), "exit")

    def test_existing_owner_waits(self) -> None:
        self.assertEqual(decide(":0", 0x42, True, "/usr/libexec/ibus-x11"), "wait")

    def test_probe_failure_waits(self) -> None:
        self.assertEqual(decide(":0", None, True, "/usr/libexec/ibus-x11"), "wait")

    def test_spawn_only_when_unowned_and_daemon_up(self) -> None:
        self.assertEqual(decide(":0", 0, False, "/usr/libexec/ibus-x11"), "wait")
        self.assertEqual(decide(":0", 0, True, None), "wait")
        self.assertEqual(decide(":0", 0, True, "/usr/libexec/ibus-x11"), "spawn")


class SpawnContractTests(unittest.TestCase):
    def test_argv_does_not_kill_daemon(self) -> None:
        argv = child_argv("/usr/libexec/ibus-x11")
        self.assertEqual(argv, ["/usr/libexec/ibus-x11"])
        self.assertNotIn("--kill-daemon", argv)
        self.assertNotIn("-k", argv)

    def test_sync_mode_is_only_on_the_child(self) -> None:
        env = child_env({"DISPLAY": ":0", "PATH": "/usr/bin"})
        self.assertEqual(env[SYNC_ENV], "1")
        self.assertEqual(env["DISPLAY"], ":0")


class PublishTests(unittest.TestCase):
    def test_import_environment_omits_sync_mode(self) -> None:
        seen: dict[str, str] = {}

        def runner(argv, env, check, stdout, stderr):
            self.assertEqual(
                argv,
                [
                    "systemctl",
                    "--user",
                    "import-environment",
                    "XMODIFIERS",
                    "GTK_IM_MODULE",
                    "QT_IM_MODULE",
                    SYNC_ENV,
                ],
            )
            self.assertEqual(env[SYNC_ENV], "1")
            self.assertEqual(env["XMODIFIERS"], "@im=ibus")
            seen["ok"] = "1"
            return None

        import auri.xim_bridge as bridge

        original = bridge.subprocess.run
        bridge.subprocess.run = runner  # type: ignore[assignment]
        try:
            publish_im_modules({"PATH": "/usr/bin", SYNC_ENV: "1"})
        finally:
            bridge.subprocess.run = original
        self.assertEqual(seen.get("ok"), "1")

    def test_session_file_exports_sync_mode(self) -> None:
        path = (
            Path(__file__).resolve().parents[1]
            / "data"
            / "environment.d"
            / "50-auritype.conf"
        )
        text = path.read_text(encoding="utf-8")
        self.assertIn("XMODIFIERS=@im=ibus", text)
        self.assertIn(f"{SYNC_ENV}=1", text)


class KeyPathTests(unittest.TestCase):
    def test_key_return_does_not_block_on_ipc(self) -> None:
        bodies = [
            inspect.getsource(IBusInputAdapter.process_key),
            inspect.getsource(IBusFrameRenderer.apply_input_frame),
            inspect.getsource(PanelClient._send),
            inspect.getsource(PanelClient._write),
        ]
        forbidden = (
            "call_sync",
            "subprocess",
            "Popen",
            "check_output",
            "xdotool",
            "getExtents",
        )
        for body in bodies:
            for token in forbidden:
                self.assertNotIn(token, body)
        present = inspect.getsource(CandidatePresenter.present)
        self.assertIn("probe_atspi=False", present)
        self.assertNotIn("is_gtk_im_client", present)

    def test_xim_present_does_not_probe(self) -> None:
        calls: list[str] = []

        def origin(client: str):
            calls.append(client)
            return (10, 20)

        presenter = CandidatePresenter(
            FakePanelClient(),  # type: ignore[arg-type]
            lambda _i: None,
            lambda _d: None,
            resolve_surface_origin=origin,
            w0_wait_ms=0,
        )
        presenter.set_focus_client("xim")
        presenter.set_caret_relative(4, 8, 0, 18)
        presenter.present(candidates=[CandidateItem("你")])
        self.assertEqual(calls, [])
