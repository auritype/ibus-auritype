"""auri-doctor：缺 XIM 桥时给出修复命令，默认不改 vmoptions。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from auri.doctor import (
    WL_TOOLKIT_LINE,
    XimReport,
    enable_jbr_wayland,
    render,
    repair_gnome_caret,
    repair_xim,
    unit_text,
)
from auri.xim_bridge import SYNC_ENV


def _report(**kwargs) -> XimReport:
    base: dict[str, Any] = dict(
        session_type="wayland",
        desktop="ubuntu:GNOME",
        engine="auritype-pinyin",
        display=":0",
        xmodifiers="@im=ibus",
        bridge_pid=None,
        bridge_sync=False,
        owner=0,
        daemon_up=True,
        jetbrains=(),
        caret_ext_path=Path(
            "/usr/share/gnome-shell/extensions/auritype-window-origin@auritype"
        ),
        caret_bus_owned=True,
    )
    base.update(kwargs)
    return XimReport(**base)


def _recording_enable(enabled: list[str]):
    def _enable(uuid: str) -> bool:
        enabled.append(uuid)
        return True

    return _enable


class RenderTests(unittest.TestCase):
    def test_missing_bridge_offers_repair(self) -> None:
        text = render(_report())
        self.assertIn("Selection '@server=ibus' has NO owner!", text)
        self.assertIn("ibus-x11' is NOT running", text)
        self.assertIn("auri-doctor --repair-xim", text)
        self.assertIn("Java/AWT", text)
        self.assertIn("Runtime", text)

    def test_runtime_full_flag(self) -> None:
        short = render(_report(), runtime_full=False)
        full = render(_report(), runtime_full=True)
        self.assertIn("Runtime", short)
        self.assertNotIn("lib candidates:", short)
        self.assertIn("libauri:", full)
        self.assertIn("lexicon:", full)

    def test_healthy_bridge_has_no_quick_fix(self) -> None:
        text = render(_report(bridge_pid=9, bridge_sync=True, owner=42))
        self.assertIn(f"{SYNC_ENV}: 1 (set on ibus-x11 pid 9)", text)
        self.assertIn("[✓] XWayland Subsystem:", text)
        self.assertNotIn("--repair-xim", text)
        self.assertIn("owner=42", text)

    def test_gnome_caret_reports_missing_bus_owner(self) -> None:
        text = render(_report(caret_bus_owned=False))
        self.assertIn("[!] GNOME Caret Extension", text)
        self.assertIn("com.auritype.CaretRoot", text)
        self.assertIn("not owned", text)
        self.assertIn("--repair-gnome-caret", text)
        self.assertIn("log out", text)

    def test_gnome_caret_renders_shell_health(self) -> None:
        text = render(
            _report(caret_health=(True, True, True, "auritype-pinyin", 3, ""))
        )
        self.assertIn("[✓] GNOME Caret Extension", text)
        self.assertIn(
            "Shell IBus: manager=yes panel=attached popup=suppressed engine=auritype-pinyin gen=3",
            text,
        )

    def test_gnome_caret_flags_detached_panel_in_health(self) -> None:
        text = render(
            _report(caret_health=(True, False, False, "auritype-pinyin", 0, "boom"))
        )
        self.assertIn("[!] GNOME Caret Extension", text)
        self.assertIn("panel=detached", text)
        self.assertIn("Last Error: boom", text)


class RepairTests(unittest.TestCase):
    def test_repair_enables_unit_and_does_not_touch_vmoptions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls: list[list[str]] = []

            def systemctl(args: list[str]) -> int:
                calls.append(args)
                return 0

            code = repair_xim(
                systemctl=systemctl, unit_dir=root, system_unit=root / "missing.service"
            )
            self.assertEqual(code, 0)
            self.assertEqual(
                calls, [["daemon-reload"], ["enable", "--now", "auritype-xim.service"]]
            )
            text = (root / "auritype-xim.service").read_text(encoding="utf-8")
            self.assertIn(f"Environment={SYNC_ENV}=1", text)
            self.assertNotIn("--kill-daemon", text)
            self.assertNotIn(WL_TOOLKIT_LINE, text)

    def test_packaged_unit_text_matches_spawn_contract(self) -> None:
        text = unit_text("/usr/libexec/auritype-xim")
        self.assertIn("ExecStart=/usr/libexec/auritype-xim", text)
        self.assertNotIn("kill-daemon", text)

    def test_repair_gnome_caret_copies_to_user_when_system_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_system = root / "no-system" / "auritype-window-origin@auritype"
            enabled: list[str] = []
            code = repair_gnome_caret(
                user_ext_root=root / "user-exts",
                system_ext_dir=missing_system,
                enable_fn=_recording_enable(enabled),
            )
            self.assertEqual(code, 0)
            self.assertEqual(enabled, ["auritype-window-origin@auritype"])
            dest = root / "user-exts" / "auritype-window-origin@auritype"
            for name in (
                "metadata.json",
                "extension.js",
                "caretRoot.js",
                "caretMachine.js",
                "shellIbus.js",
            ):
                self.assertTrue((dest / name).is_file(), name)

    def test_repair_gnome_caret_clears_shadow_when_system_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            system = root / "system" / "auritype-window-origin@auritype"
            system.mkdir(parents=True)
            (system / "extension.js").write_text("// system\n", encoding="utf-8")
            (system / "metadata.json").write_text("{}\n", encoding="utf-8")
            user_root = root / "user-exts"
            shadow = user_root / "auritype-window-origin@auritype"
            shadow.mkdir(parents=True)
            (shadow / "extension.js").write_text("// old\n", encoding="utf-8")
            (shadow / "metadata.json").write_text("{}\n", encoding="utf-8")
            enabled: list[str] = []
            code = repair_gnome_caret(
                user_ext_root=user_root,
                system_ext_dir=system,
                enable_fn=_recording_enable(enabled),
            )
            self.assertEqual(code, 0)
            self.assertEqual(enabled, ["auritype-window-origin@auritype"])
            self.assertFalse(shadow.exists())
            self.assertEqual(
                (system / "extension.js").read_text(encoding="utf-8"),
                "// system\n",
            )


class JbrTests(unittest.TestCase):
    def test_enable_flag_appends_toolkit_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            idea = Path(tmp) / "IntelliJIdea2025.3"
            idea.mkdir()
            vm = idea / "idea64.vmoptions"
            vm.write_text("# custom\n", encoding="utf-8")
            self.assertEqual(enable_jbr_wayland(Path(tmp)), 0)
            self.assertEqual(enable_jbr_wayland(Path(tmp)), 0)
            self.assertEqual(vm.read_text(encoding="utf-8").count(WL_TOOLKIT_LINE), 1)
