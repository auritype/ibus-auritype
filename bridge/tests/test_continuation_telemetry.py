"""续写接受率埋点：只写元数据，不写正文。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from auri.adapters import continuation_telemetry
from auri.adapters.frame_renderer import IBusFrameRenderer
from panel_fakes import fake_presenter


def _read_events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class ContinuationTelemetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "outcomes.jsonl"
        self._env = patch.dict(
            os.environ,
            {
                "AURITYPE_CONTINUATION_TELEMETRY": "1",
                "AURITYPE_CONTINUATION_TELEMETRY_PATH": str(self.path),
            },
            clear=False,
        )
        self._env.start()
        self.engine = MagicMock()
        self.session = MagicMock()
        self.session.accept_sync_frame.return_value = True
        presenter, _panel = fake_presenter()
        self.renderer = IBusFrameRenderer(
            self.engine, self.session, presenter=presenter
        )

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_show_then_discard_records_metadata_without_text(self) -> None:
        self.renderer._show_host_hold("杭州")
        self.renderer._clear_host_hold(reason="terminal")
        events = _read_events(self.path)
        self.assertEqual([e["event"] for e in events], ["shown", "discarded"])
        self.assertEqual(events[0]["chars"], 2)
        self.assertEqual(events[1]["reason"], "terminal")
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("杭州", raw, "telemetry must never write continuation text")

    def test_commit_records_once(self) -> None:
        text = type("T", (), {})()
        commit = type("C", (), {"contents": type("C2", (), {"text": text})()})()
        frame = type(
            "F",
            (),
            {"commit": commit, "preedit": None},
        )()
        with patch("auri.adapters.frame_renderer.string_to_py", return_value="杭州"):
            self.renderer._show_host_hold("杭州")
            self.renderer._commit_text_from_frame(frame)
        events = _read_events(self.path)
        self.assertEqual([e["event"] for e in events], ["shown", "committed"])
        self.assertEqual(events[1]["reason"], "commit")

    def test_disabled_does_not_write(self) -> None:
        with patch.dict(
            os.environ, {"AURITYPE_CONTINUATION_TELEMETRY": "0"}, clear=False
        ):
            continuation_telemetry.record("shown", chars=2)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
