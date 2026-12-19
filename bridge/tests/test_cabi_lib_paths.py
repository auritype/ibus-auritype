#!/usr/bin/env python3
"""runtime_bootstrap：产物解析、CARGO_TARGET_DIR 忽略、生产日志卫生。"""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from auri.runtime_bootstrap import (
    RuntimeMode,
    format_runtime_report,
    get_runtime,
    is_lexicon_root,
    lexicon_choice,
    missing_lexicon_spaces,
    log_runtime_bootstrap,
    persisted_artifact_env_dropins,
    reset_runtime_snapshot,
    resolve_runtime,
)


INSTALLED_ANCHOR = "/usr/share/auritype/python/auri/runtime_bootstrap.py"
DEV_ANCHOR = str(
    Path(__file__).resolve().parents[1] / "src" / "auri" / "runtime_bootstrap.py"
)


class RuntimeBootstrapTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_runtime_snapshot()

    def tearDown(self) -> None:
        reset_runtime_snapshot()

    def test_installed_ignores_cargo_target_dir(self) -> None:
        env = {
            "CARGO_TARGET_DIR": "/tmp/stale-cargo-target",
            "HOME": "/tmp",
        }
        snap = resolve_runtime(
            environ=env,
            anchor_file=INSTALLED_ANCHOR,
            apply_lexicon_env=False,
        )
        self.assertEqual(snap.mode, RuntimeMode.INSTALLED)
        self.assertTrue(
            any("CARGO_TARGET_DIR=" in i for i in snap.ignored),
            snap.ignored,
        )
        self.assertIn("toolchain_CARGO_TARGET_DIR_ignored", snap.anomalies)
        for c in snap.libauri_candidates:
            self.assertNotIn("/tmp/stale-cargo-target", c.path or "")

    def test_dev_honors_cargo_target_dir(self) -> None:
        cargo = "/tmp/dev-cargo-target"
        env = {"CARGO_TARGET_DIR": cargo, "HOME": "/tmp"}
        snap = resolve_runtime(
            environ=env,
            anchor_file=DEV_ANCHOR,
            apply_lexicon_env=False,
        )
        self.assertEqual(snap.mode, RuntimeMode.DEV)
        self.assertTrue(
            any((c.path or "").startswith(cargo) for c in snap.libauri_candidates),
            snap.libauri_candidates[:6],
        )

    def test_auri_cabi_lib_reason(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".so") as tmp:
            env = {"AURI_CABI_LIB": tmp.name, "HOME": "/tmp"}
            snap = resolve_runtime(
                environ=env,
                anchor_file=INSTALLED_ANCHOR,
                apply_lexicon_env=False,
            )
            self.assertEqual(snap.libauri.path, tmp.name)
            self.assertEqual(snap.libauri.reason, "AURI_CABI_LIB")
            self.assertIn("installed_AURI_CABI_LIB_override", snap.anomalies)

    def test_installed_panel_ignores_cargo_target_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "release" / "auritype-panel"
            fake.parent.mkdir(parents=True)
            fake.write_text("#!/bin/sh\n")
            fake.chmod(0o755)
            env = {
                "CARGO_TARGET_DIR": td,
                "HOME": "/tmp",
            }
            snap = resolve_runtime(
                environ=env,
                anchor_file=INSTALLED_ANCHOR,
                apply_lexicon_env=False,
            )
            self.assertTrue(
                any("panel" in i for i in snap.ignored),
                snap.ignored,
            )
            # 不得选中 cargo 假二进制（除非恰好等于系统路径）
            if snap.panel.path:
                self.assertFalse(
                    snap.panel.path.startswith(td),
                    snap.panel,
                )

    def test_installed_quiet_log_without_anomalies(self) -> None:
        env = {"HOME": "/tmp"}
        snap = resolve_runtime(
            environ=env,
            anchor_file=INSTALLED_ANCHOR,
            apply_lexicon_env=False,
        )
        # 无工具链污染时不应有 CARGO anomaly
        self.assertNotIn("toolchain_CARGO_TARGET_DIR_ignored", snap.anomalies)
        log = logging.getLogger("auri.test.runtime.quiet")
        log.handlers.clear()
        log.setLevel(logging.DEBUG)
        log.propagate = False
        records: list[logging.LogRecord] = []

        class H(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        log.addHandler(H())
        with mock.patch.dict(os.environ, {"AURI_DEBUG": ""}, clear=False):
            os.environ.pop("AURI_DEBUG", None)
            log_runtime_bootstrap(snap, log=log)
        info_msgs = [r.getMessage() for r in records if r.levelno == logging.INFO]
        warn_msgs = [r.getMessage() for r in records if r.levelno == logging.WARNING]
        self.assertEqual(info_msgs, [])
        self.assertEqual(warn_msgs, [])

    def test_installed_warns_once_on_cargo_pollution(self) -> None:
        env = {"CARGO_TARGET_DIR": "/tmp/stale", "HOME": "/tmp"}
        snap = resolve_runtime(
            environ=env,
            anchor_file=INSTALLED_ANCHOR,
            apply_lexicon_env=False,
        )
        log = logging.getLogger("auri.test.runtime.warn")
        log.handlers.clear()
        log.setLevel(logging.DEBUG)
        log.propagate = False
        records: list[logging.LogRecord] = []

        class H(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        log.addHandler(H())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AURI_DEBUG", None)
            log_runtime_bootstrap(snap, log=log)
        warns = [r for r in records if r.levelno == logging.WARNING]
        self.assertEqual(len(warns), 1)
        msg = warns[0].getMessage()
        self.assertIn("auri-doctor --runtime", msg)
        self.assertNotIn("/usr/lib/", msg)  # 不刷路径小说
        self.assertNotIn("Tried:", msg)

    def test_format_runtime_full_and_short(self) -> None:
        snap = resolve_runtime(
            environ={"HOME": "/tmp", "CARGO_TARGET_DIR": "/tmp/x"},
            anchor_file=INSTALLED_ANCHOR,
            apply_lexicon_env=False,
        )
        short = format_runtime_report(snap, full=False)
        full = format_runtime_report(snap, full=True)
        self.assertIn("Runtime", short)
        self.assertLess(len(short), 240)
        self.assertIn("libauri:", full)
        self.assertIn("ignored:", full)

    def test_get_runtime_caches(self) -> None:
        a = get_runtime(anchor_file=DEV_ANCHOR, apply_lexicon_env=False)
        b = get_runtime(apply_lexicon_env=False)
        self.assertIs(a, b)

    def test_lexicon_choice_detects_aurilex_manifest(self) -> None:
        """V8 release is pinyin/manifest.json, not the retired v7 pinyin/static tree."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertFalse(is_lexicon_root(root))
            (root / "pinyin" / "static").mkdir(parents=True)
            self.assertFalse(is_lexicon_root(root))
            (root / "pinyin" / "manifest.json").write_text("{}\n")
            # Manifest alone (fresh auritype-data clone shape) is not a root.
            self.assertFalse(is_lexicon_root(root))
            (root / "pinyin" / "segments").mkdir()
            (root / "pinyin" / "segments" / "base-1.alx").write_text("")
            self.assertTrue(is_lexicon_root(root))

            with mock.patch(
                "auri.runtime_bootstrap.SYSTEM_LEXICON_ROOT",
                str(root),
            ):
                choice, _ = lexicon_choice(
                    environ={}, auri_dir="/usr/share/auritype/python/auri"
                )
            self.assertEqual(choice.path, str(root))
            self.assertEqual(choice.reason, "system_lexicons")

    def test_lexicon_root_accepts_wubi_only_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "wubi86" / "segments").mkdir(parents=True)
            (root / "wubi86" / "manifest.json").write_text("{}\n")
            (root / "wubi86" / "segments" / "base-1.alx").write_text("")
            self.assertTrue(is_lexicon_root(root))
            (root / "wubi98" / "segments").mkdir(parents=True)
            (root / "wubi98" / "manifest.json").write_text("{}\n")
            (root / "wubi98" / "segments" / "base-1.alx").write_text("")
            self.assertEqual(missing_lexicon_spaces(root), ("pinyin",))

    def test_lexicon_choice_finds_sibling_auritype_data(self) -> None:
        """Dev workspace: lexicons fetched into the sibling auritype-data
        checkout are found without any install or env override."""
        with (
            tempfile.TemporaryDirectory() as td,
            mock.patch.dict(os.environ, {}, clear=True),
        ):
            ws = Path(td)
            (ws / "libauri").mkdir()
            (ws / "libauri" / "Cargo.toml").write_text("[package]\n")
            data_root = ws / "auritype-data"
            seg = data_root / "lexicons" / "pinyin" / "segments"
            seg.mkdir(parents=True)
            (data_root / "data-manifest.json").write_text("{}\n")
            (data_root / "lexicons" / "pinyin" / "manifest.json").write_text("{}\n")
            (seg / "base-1.alx").write_text("")
            auri_dir = ws / "ibus-auritype" / "bridge" / "src" / "auri"
            choice, _ = lexicon_choice(environ={}, auri_dir=str(auri_dir))
            self.assertEqual(choice.reason, "sibling_auritype_data_lexicons")
            self.assertEqual(choice.path, str(data_root / "lexicons"))

    def test_persisted_artifact_env_dropins_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            drop = (
                home
                / ".config"
                / "systemd"
                / "user"
                / "org.freedesktop.IBus.session.GNOME.service.d"
            )
            drop.mkdir(parents=True)
            (drop / "auritype-dev-cabi.conf").write_text(
                "[Service]\nEnvironment=AURI_CABI_LIB=/tmp/stale/libauri.so\n"
            )
            hits = persisted_artifact_env_dropins(home)
            self.assertEqual(len(hits), 1)
            self.assertIn("AURI_CABI_LIB", hits[0])

            with mock.patch(
                "auri.runtime_bootstrap.persisted_artifact_env_dropins",
                return_value=hits,
            ):
                snap = resolve_runtime(
                    environ={"HOME": str(home)},
                    anchor_file=INSTALLED_ANCHOR,
                    apply_lexicon_env=False,
                )
            self.assertIn("persisted_artifact_env_dropin", snap.anomalies)

    def test_installed_candidates_include_rpm_lib64_paths(self) -> None:
        snap = resolve_runtime(
            environ={"HOME": "/tmp"},
            anchor_file=INSTALLED_ANCHOR,
            apply_lexicon_env=False,
        )
        paths = [c.path for c in snap.libauri_candidates]
        self.assertIn("/usr/lib64/libauri.so.1", paths)
        self.assertIn("/usr/lib64/libauri.so", paths)
        self.assertIn("/usr/lib/libauri.so.1", paths)


if __name__ == "__main__":
    unittest.main()
