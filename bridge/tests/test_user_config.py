#!/usr/bin/env python3
"""Unit tests for setup/user_config.py (no GTK)."""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path


import auri.preference.user_config as user_config_module
from auri.preference.user_config import (
    DEFAULT_HOTKEY_OUTPUT_SCRIPT,
    DEFAULT_HOTKEY_PUNCT_WIDTH,
    DEFAULT_PAGE_SIZE,
    FONT_SECTION,
    FONT_SIZE_MAX,
    LLM_PROVIDER_PRESETS,
    PAGE_SIZE_MAX,
    SEGMENT_HABIT_FILENAME,
    SCHEME_FULL_PINYIN,
    SCHEME_SHUANGPIN,
    SHORTCUT_ACTIONS,
    SHORTCUT_BY_ID,
    CandidateFont,
    Prefs,
    apply_llm_preset,
    clear_input_history,
    clear_segment_habit,
    INPUT_HISTORY_FILENAME,
    config_file_lock,
    export_userdict_file,
    forget_all_userdict_words,
    forget_userdict_word,
    format_font_color,
    format_hotkey_label,
    hotkeys_conflict,
    import_userdict_file,
    inbox_dir,
    parse_userdict_report,
    personalization_inbox_dir,
    personalization_service_status,
    queue_personalization_op,
    read_habit_entries,
    read_history_entries,
    load_prefs,
    loads_toml_tables,
    normalize_hotkey,
    overlay_watch_matches,
    parse_font_color,
    reset_candidate_font,
    restore_shortcut_defaults,
    save_prefs,
    save_prefs_patch,
    segment_habit_dir,
    set_shortcut_spec,
    shortcut_display,
    shortcut_occupied,
    spec_from_key_name,
    userdict_dir,
)


class UserConfigTests(unittest.TestCase):
    def test_defaults_when_file_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefs = load_prefs(Path(tmp) / "missing.toml")
        self.assertEqual(prefs.page_size, DEFAULT_PAGE_SIZE)
        self.assertEqual(prefs.input_scheme, SCHEME_FULL_PINYIN)
        self.assertEqual(prefs.shuangpin_scheme, 0)
        self.assertFalse(prefs.shuangpin_show_raw)
        self.assertEqual(prefs.punct_width, 1)
        self.assertEqual(prefs.output_script, 0)
        self.assertTrue(prefs.init_chinese)
        self.assertTrue(prefs.user_learning_enabled)
        self.assertTrue(prefs.fuzzy_enabled)
        self.assertFalse(prefs.correction_enabled)
        self.assertFalse(prefs.llm_enabled)
        self.assertEqual(prefs.llm_provider, "deepseek")
        self.assertFalse(hasattr(prefs, "llm_api_key"))
        self.assertEqual(prefs.hotkey_punct_width, "shift+space")
        self.assertEqual(prefs.hotkey_output_script, "ctrl+shift+f")

    def test_roundtrip_preserves_unknown_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                # 显式非默认值（7 已是引擎默认，用它验不出读写链路）。
                "[core]\nbeam_width = 128\n\n[ui]\npage_size = 9\n"
                '\n[llm]\napi_key = "legacy-test-key"\n',
                encoding="utf-8",
            )
            prefs = load_prefs(path)
            self.assertFalse(hasattr(prefs, "llm_api_key"))
            self.assertNotIn("legacy-test-key", repr(prefs))
            self.assertEqual(prefs.page_size, DEFAULT_PAGE_SIZE)
            prefs.input_scheme = SCHEME_SHUANGPIN
            prefs.shuangpin_scheme = 5
            prefs.shuangpin_show_raw = True
            prefs.output_script = 1
            prefs.fuzzy_pairs = ["zh-z"]
            prefs.llm_enabled = True
            prefs.llm_provider = "openai"
            preset = apply_llm_preset("openai")
            assert preset is not None
            prefs.llm_api_url, prefs.llm_model = preset
            prefs.continuation_enabled = True
            prefs.continuation_idle_trigger_ms = 450
            prefs.continuation_min_ghost_confidence = 0.75
            prefs.continuation_stream = False
            prefs.continuation_anonymize_context = False
            prefs.prefer_local = False
            prefs.user_learning_enabled = False
            prefs.init_chinese = False
            prefs.hotkey_punct_width = "ctrl+comma"
            prefs.hotkey_output_script = ""
            save_prefs(prefs, path)
            text = path.read_text(encoding="utf-8")
            leftovers = [
                p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")
            ]
            self.assertEqual(leftovers, [])
            table = loads_toml_tables(text)
            self.assertEqual(table["core"]["beam_width"], 128)
            self.assertEqual(table["ui"]["page_size"], DEFAULT_PAGE_SIZE)
            self.assertEqual(table["ui"]["output_script"], 1)
            self.assertNotIn("candidate_orientation", table["ui"])
            self.assertFalse(table["ui"]["init_chinese"])
            self.assertFalse(table["userdict"]["learning_enabled"])
            self.assertEqual(table["pinyin"]["scheme"], SCHEME_SHUANGPIN)
            self.assertEqual(table["pinyin"]["shuangpin_scheme"], 5)
            self.assertTrue(table["pinyin"]["show_raw"])
            self.assertEqual(table["pinyin"]["fuzzy_pairs"], ["zh-z"])
            self.assertFalse(load_prefs(path).user_learning_enabled)
            self.assertTrue(table["llm"]["enabled"])
            self.assertEqual(table["llm"]["provider"], "openai")
            self.assertEqual(table["llm"]["api_key"], "legacy-test-key")
            self.assertEqual(table["llm"]["model"], "gpt-4o-mini")
            self.assertEqual(
                table["llm"]["api_url"],
                "https://api.openai.com/v1/chat/completions",
            )
            self.assertTrue(table["continuation"]["enabled"])
            self.assertEqual(table["continuation"]["idle_trigger_ms"], 450)
            self.assertAlmostEqual(table["continuation"]["min_ghost_confidence"], 0.75)
            self.assertFalse(table["continuation"]["stream"])
            self.assertFalse(table["continuation"]["anonymize_context"])
            self.assertFalse(table["fallback"]["prefer_local"])
            self.assertEqual(table["hotkeys"]["punct_width"], "ctrl+comma")
            self.assertEqual(table["hotkeys"]["output_script"], "")

            again = load_prefs(path)
            self.assertEqual(again.input_scheme, SCHEME_SHUANGPIN)
            self.assertEqual(again.shuangpin_scheme, 5)
            self.assertTrue(again.shuangpin_show_raw)
            self.assertEqual(again.output_script, 1)
            self.assertEqual(again.fuzzy_pairs, ["zh-z"])
            self.assertTrue(again.llm_enabled)
            self.assertEqual(again.llm_provider, "openai")
            self.assertFalse(hasattr(again, "llm_api_key"))
            self.assertEqual(again.llm_model, "gpt-4o-mini")
            self.assertTrue(again.continuation_enabled)
            self.assertEqual(again.continuation_idle_trigger_ms, 450)
            self.assertAlmostEqual(again.continuation_min_ghost_confidence, 0.75)
            self.assertFalse(again.continuation_stream)
            self.assertFalse(again.continuation_anonymize_context)
            self.assertFalse(again.prefer_local)
            self.assertFalse(again.init_chinese)
            self.assertEqual(again.hotkey_punct_width, "ctrl+comma")
            self.assertEqual(again.hotkey_output_script, "")

    def test_show_reading_is_dropped_on_save(self) -> None:
        """旧紧凑读音 hint 门控已拆除；存盘时弹出残留键。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[ui]\npage_size = 7\nshow_reading = true\n",
                encoding="utf-8",
            )
            prefs = load_prefs(path)
            self.assertFalse(hasattr(prefs, "show_reading"))
            save_prefs(prefs, path)
            ui = loads_toml_tables(path.read_text(encoding="utf-8")).get("ui") or {}
            self.assertNotIn("show_reading", ui)

    def test_save_drops_retired_inline_preedit(self) -> None:
        """拼音只在面板 header。旧的 inline_preedit 不再读、写回时删掉。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[ui]\npage_size = 7\ninline_preedit = false\n",
                encoding="utf-8",
            )
            prefs = load_prefs(path)
            self.assertFalse(hasattr(prefs, "inline_preedit"))
            self.assertEqual(prefs.page_size, DEFAULT_PAGE_SIZE)
            save_prefs(prefs, path)
            ui = loads_toml_tables(path.read_text(encoding="utf-8"))["ui"]
            self.assertNotIn("inline_preedit", ui)
            self.assertEqual(ui["page_size"], DEFAULT_PAGE_SIZE)

    def test_candidate_font_roundtrip_camel_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[core]\nbeam_width = 64\n\n"
                f"[{FONT_SECTION}]\n"
                'family = "Noto Sans CJK SC"\n'
                "size = 20\n"
                "weight = 700\n"
                "italic = true\n"
                "lineHeight = 1.5\n"
                "letterSpacing = 0.5\n"
                'color = "#FF0000FF"\n'
                'fallback = ["WenQuanYi Micro Hei"]\n'
                "scaleWithSystem = false\n",
                encoding="utf-8",
            )
            prefs = load_prefs(path)
            self.assertEqual(prefs.font.family, "Noto Sans CJK SC")
            self.assertEqual(prefs.font.size, 20.0)
            self.assertEqual(prefs.font.weight, 700)
            self.assertTrue(prefs.font.italic)
            self.assertEqual(prefs.font.line_height, 1.5)
            self.assertEqual(prefs.font.letter_spacing, 0.5)
            self.assertEqual(prefs.font.color, 0xFF0000FF)
            self.assertEqual(prefs.font.fallback, ["WenQuanYi Micro Hei"])
            self.assertFalse(prefs.font.scale_with_system)
            save_prefs(prefs, path)
            table = loads_toml_tables(path.read_text(encoding="utf-8"))
            self.assertEqual(
                table["core"]["beam_width"], 64, "CoreConfig 段不得被字体写入破坏"
            )
            font = table[FONT_SECTION]
            self.assertEqual(font["family"], "Noto Sans CJK SC")
            self.assertEqual(font["lineHeight"], 1.5)
            self.assertEqual(font["letterSpacing"], 0.5)
            self.assertFalse(font["scaleWithSystem"])
            self.assertEqual(font["color"], "#FF0000FF")

    def test_candidate_font_clamps_and_parses_color(self) -> None:
        self.assertEqual(parse_font_color("#RGB"), None)
        self.assertEqual(parse_font_color("#abc"), 0xAABBCCFF)
        self.assertEqual(parse_font_color("#112233"), 0x112233FF)
        self.assertEqual(parse_font_color("#11223344"), 0x11223344)
        self.assertEqual(format_font_color(0xAABBCCFF), "#AABBCCFF")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                f"[{FONT_SECTION}]\nsize = 200\nweight = 50\nlineHeight = 0.1\nletterSpacing = 99\n",
                encoding="utf-8",
            )
            font = load_prefs(path).font
            self.assertEqual(font.size, FONT_SIZE_MAX)
            self.assertEqual(font.weight, 100)
            self.assertEqual(font.line_height, 1.0)
            self.assertEqual(font.letter_spacing, 10.0)

    def test_corrupt_config_is_backed_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_bytes(b"\xff\xfe not utf-8 \x80")
            prefs = load_prefs(path)
            self.assertEqual(prefs.font, CandidateFont())
            backups = list(Path(tmp).glob("config.toml.corrupt.*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes()[:2], b"\xff\xfe")

    def test_reset_candidate_font(self) -> None:
        prefs = Prefs(font=CandidateFont(family="Foo", size=32, weight=700))
        reset_candidate_font(prefs)
        self.assertEqual(prefs.font, CandidateFont())

    def test_page_keys_roundtrip_includes_brackets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            prefs = Prefs()
            prefs.page_prev_keys = ["-", "["]
            prefs.page_next_keys = ["=", "]"]
            save_prefs(prefs, path)
            table = loads_toml_tables(path.read_text(encoding="utf-8"))
            self.assertEqual(table["ui"]["page_prev_keys"], ["-", "["])
            self.assertEqual(table["ui"]["page_next_keys"], ["=", "]"])
            again = load_prefs(path)
            self.assertEqual(again.page_prev_keys, ["-", "["])
            self.assertEqual(again.page_next_keys, ["=", "]"])

    def test_page_size_clamped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            prefs = Prefs(page_size=99)
            save_prefs(prefs, path)
            # 三行面板 ROW2 固定 DEFAULT_PAGE_SIZE；存盘忽略遗留可配置值。
            self.assertEqual(load_prefs(path).page_size, DEFAULT_PAGE_SIZE)

    def test_llm_preset_and_unknown_provider(self) -> None:
        self.assertNotIn(
            "gemini",
            {provider for provider, *_preset in LLM_PROVIDER_PRESETS},
            "Gemini is not offered in the public beta provider list",
        )
        preset = apply_llm_preset("openai")
        assert preset is not None
        url, model = preset
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(model, "gpt-4o-mini")
        grok_preset = apply_llm_preset("grok")
        assert grok_preset is not None
        grok_url, grok_model = grok_preset
        self.assertEqual(grok_url, "https://api.x.ai/v1/chat/completions")
        self.assertEqual(grok_model, "grok-4.6")
        local_preset = apply_llm_preset("local")
        assert local_preset is not None
        local_url, local_model = local_preset
        self.assertIn("127.0.0.1", local_url)
        self.assertEqual(local_model, "llama3")
        self.assertIsNone(apply_llm_preset("custom"))
        self.assertIsNone(apply_llm_preset("not-a-vendor"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('[llm]\nprovider = "openai"\n', encoding="utf-8")
            prefs = load_prefs(path)
            self.assertEqual(prefs.llm_provider, "openai")
            self.assertEqual(prefs.llm_api_url, url)
            self.assertEqual(prefs.llm_model, model)
            path.write_text(
                '[llm]\nprovider = "vllm"\napi_url = "http://127.0.0.1:8000/v1/chat/completions"\n'
                'model = "qwen2.5"\n',
                encoding="utf-8",
            )
            again = load_prefs(path)
            self.assertEqual(again.llm_provider, "vllm")
            self.assertEqual(
                again.llm_api_url, "http://127.0.0.1:8000/v1/chat/completions"
            )
            self.assertEqual(again.llm_model, "qwen2.5")
            path.write_text('[llm]\nprovider = "grok"\n', encoding="utf-8")
            grok = load_prefs(path)
            self.assertEqual(grok.llm_provider, "grok")
            self.assertEqual(grok.llm_api_url, grok_url)
            self.assertEqual(grok.llm_model, grok_model)

    def test_candidate_orientation_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[ui]\ncandidate_orientation = 1\npage_size = 9\n", encoding="utf-8"
            )
            prefs = load_prefs(path)
            self.assertEqual(prefs.page_size, DEFAULT_PAGE_SIZE)
            save_prefs(prefs, path)
            ui = loads_toml_tables(path.read_text(encoding="utf-8"))["ui"]
            self.assertNotIn("candidate_orientation", ui)
            self.assertEqual(ui["page_size"], DEFAULT_PAGE_SIZE)

    def test_shuangpin_scheme_clamped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text("[pinyin]\nshuangpin_scheme = 9\n", encoding="utf-8")
            self.assertEqual(load_prefs(path).shuangpin_scheme, 0)
            prefs = Prefs(shuangpin_scheme=5)
            save_prefs(prefs, path)
            self.assertEqual(load_prefs(path).shuangpin_scheme, 5)

    def test_hotkey_normalize_and_labels(self) -> None:
        self.assertEqual(normalize_hotkey("Shift+Space"), "shift+space")
        self.assertEqual(normalize_hotkey("Ctrl+Period"), "ctrl+period")
        self.assertEqual(normalize_hotkey("ctrl+."), "ctrl+period")
        self.assertEqual(normalize_hotkey("CTRL+SHIFT+F"), "ctrl+shift+f")
        self.assertEqual(normalize_hotkey(""), "")
        self.assertIsNone(normalize_hotkey("shift+f"))
        self.assertIsNone(normalize_hotkey("space"))
        self.assertIsNone(normalize_hotkey("f"))
        self.assertEqual(format_hotkey_label("shift+space"), "Shift+Space")
        self.assertEqual(format_hotkey_label("ctrl+period"), "Ctrl+.")
        self.assertEqual(format_hotkey_label("ctrl+shift+f"), "Ctrl+Shift+F")
        self.assertEqual(format_hotkey_label(""), "未绑定")
        self.assertTrue(hotkeys_conflict("shift+space", "Shift+Space"))
        self.assertTrue(hotkeys_conflict("ctrl+period", "Ctrl+."))
        self.assertFalse(hotkeys_conflict("shift+space", "ctrl+shift+f"))
        self.assertFalse(hotkeys_conflict("", "shift+space"))
        self.assertEqual(
            spec_from_key_name(
                "space", ctrl=False, alt=False, shift=True, super_key=False
            ),
            "shift+space",
        )
        self.assertEqual(
            spec_from_key_name(
                "period", ctrl=True, alt=False, shift=False, super_key=False
            ),
            "ctrl+period",
        )
        self.assertIsNone(
            spec_from_key_name("f", ctrl=False, alt=False, shift=True, super_key=False)
        )
        self.assertIsNone(
            spec_from_key_name(
                "Control_L", ctrl=True, alt=False, shift=False, super_key=False
            )
        )

    def test_shortcut_catalog_and_conflicts(self) -> None:
        rebindable = [item.id for item in SHORTCUT_ACTIONS if item.rebindable]
        self.assertEqual(rebindable, ["punct_width", "output_script", "symbol_pad"])
        self.assertFalse(SHORTCUT_BY_ID["input_mode"].rebindable)
        self.assertFalse(SHORTCUT_BY_ID["cancel"].rebindable)
        prefs = Prefs()
        self.assertEqual(
            shortcut_display(prefs, SHORTCUT_BY_ID["input_mode"]),
            "Shift（单击）",
        )
        self.assertEqual(
            shortcut_display(prefs, SHORTCUT_BY_ID["punct_width"]),
            "Shift+Space",
        )
        self.assertEqual(
            SHORTCUT_BY_ID["punct_width"].default,
            DEFAULT_HOTKEY_PUNCT_WIDTH,
        )
        self.assertEqual(
            SHORTCUT_BY_ID["output_script"].default,
            DEFAULT_HOTKEY_OUTPUT_SCRIPT,
        )
        self.assertTrue(shortcut_occupied(prefs, "shift+space", "output_script"))
        self.assertFalse(shortcut_occupied(prefs, "ctrl+shift+f", "output_script"))
        self.assertFalse(shortcut_occupied(prefs, "", "punct_width"))
        self.assertTrue(shortcut_occupied(prefs, "ctrl+c", "punct_width"))
        set_shortcut_spec(prefs, "punct_width", "")
        self.assertFalse(shortcut_occupied(prefs, "shift+space", "output_script"))
        set_shortcut_spec(prefs, "output_script", "shift+space")
        self.assertTrue(shortcut_occupied(prefs, "shift+space", "punct_width"))
        set_shortcut_spec(prefs, "punct_width", DEFAULT_HOTKEY_PUNCT_WIDTH)
        self.assertEqual(prefs.hotkey_punct_width, "shift+space")
        self.assertTrue(shortcut_occupied(prefs, "Shift+Space", "output_script"))

    def test_restore_shortcut_defaults(self) -> None:
        prefs = Prefs(
            hotkey_punct_width="",
            hotkey_output_script="ctrl+shift+j",
            page_prev_keys=["-", ",", "["],
            page_next_keys=["=", ".", "]"],
        )
        restore_shortcut_defaults(prefs)
        self.assertEqual(prefs.hotkey_punct_width, DEFAULT_HOTKEY_PUNCT_WIDTH)
        self.assertEqual(prefs.hotkey_output_script, DEFAULT_HOTKEY_OUTPUT_SCRIPT)
        self.assertEqual(prefs.page_prev_keys, ["-"])
        self.assertEqual(prefs.page_next_keys, ["="])

    def test_overlay_watch_matches_final_name_only(self) -> None:
        self.assertTrue(
            overlay_watch_matches(["/tmp/auritype/config.toml"], "config.toml")  # noqa: S108
        )
        self.assertTrue(
            overlay_watch_matches(
                ["/tmp/.config.toml.1.tmp", "/tmp/auritype/config.toml"],  # noqa: S108
                "config.toml",
            )
        )
        self.assertFalse(
            overlay_watch_matches(["/tmp/.config.toml.1.tmp"], "config.toml")  # noqa: S108
        )
        self.assertFalse(overlay_watch_matches([None, ""], "config.toml"))
        self.assertTrue(overlay_watch_matches(["/data/inbox.tsv"], "inbox.tsv"))

    def test_userdict_inbox_and_export_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.toml"
            data = root / "data"
            src = root / "words.txt"
            src.write_text("nihao\t你好\t40\n", encoding="utf-8")
            os.environ["AURI_CONFIG_PATH"] = str(cfg)
            os.environ["XDG_DATA_HOME"] = str(data)
            try:
                result = import_userdict_file(src, cfg)
                self.assertEqual(result.inbox.parent, inbox_dir(cfg))
                self.assertTrue(result.inbox.is_file())
                self.assertEqual(result.report.accepted, 1)
                self.assertEqual(result.report.skipped, 0)
                self.assertIn("你好", result.inbox.read_text(encoding="utf-8"))
                self.assertIn("已提交 1 条", result.summary_zh())
                self.assertTrue(
                    str(userdict_dir(cfg)).endswith("auritype/userdict/pinyin")
                    or str(userdict_dir(cfg)).endswith("auritype\\userdict\\pinyin")
                )
                out = root / "out.txt"
                self.assertFalse(export_userdict_file(out, cfg))
                mirror = userdict_dir(cfg) / "userdict.txt"
                mirror.write_text("wo\t我\t10\n", encoding="utf-8")
                self.assertTrue(export_userdict_file(out, cfg))
                self.assertIn("我", out.read_text(encoding="utf-8"))
            finally:
                os.environ.pop("AURI_CONFIG_PATH", None)
                os.environ.pop("XDG_DATA_HOME", None)

    def test_userdict_dir_is_owner_only(self) -> None:
        """设置进程投放收件箱后，词库目录必须是 0700（同机其他用户读不到）。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.toml"
            config.write_text(
                f'[userdict]\npath = "{root / "userdict"}"\n', encoding="utf-8"
            )
            queue = forget_userdict_word("昆山市", config)
            self.assertEqual(queue.parent, inbox_dir(config))
            self.assertTrue(queue.name.endswith(".tsv"))
            self.assertEqual(queue.stat().st_mode & 0o777, 0o600)
            self.assertEqual(queue.parent.stat().st_mode & 0o777, 0o700)

    def test_clear_input_history_removes_file_and_touches_config(self) -> None:
        """真 offline（无 socket）：unlink + inbox。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "runtime"
            runtime.mkdir()
            hist_dir = root / "input_history"
            config = root / "config.toml"
            config.write_text(
                f'[ui]\npage_size = 7\n[input_history]\npath = "{hist_dir}"\n',
                encoding="utf-8",
            )
            hist_dir.mkdir(parents=True, exist_ok=True)
            hist = hist_dir / INPUT_HISTORY_FILENAME
            hist.write_bytes(b"AURIHIS1")
            before = config.stat().st_mtime
            with patch.dict(
                os.environ,
                {
                    "XDG_RUNTIME_DIR": str(runtime),
                    "AURITYPE_PERSONALIZATION_SOCKET": "",
                },
                clear=False,
            ):
                cleared = clear_input_history(config)
            self.assertEqual(cleared, hist)
            self.assertFalse(hist.exists())
            self.assertGreaterEqual(config.stat().st_mtime, before)
            requests = list((hist_dir / "inbox").glob("*.tsv"))
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].read_text(encoding="utf-8"), "clear\n")

    def test_clear_segment_habit_removes_file_and_touches_config(self) -> None:
        """真 offline（无 socket）：unlink + inbox。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "runtime"
            runtime.mkdir()
            habit_dir = root / "segment_habit"
            config = root / "config.toml"
            config.write_text(
                f'[ui]\npage_size = 7\n[segment_habit]\npath = "{habit_dir}"\n',
                encoding="utf-8",
            )
            habit_dir.mkdir(parents=True, exist_ok=True)
            habit = habit_dir / SEGMENT_HABIT_FILENAME
            habit.write_bytes(
                b"AURISEG1"
            )  # truncated stub; clear only deletes the file
            before = config.stat().st_mtime
            with patch.dict(
                os.environ,
                {
                    "XDG_RUNTIME_DIR": str(runtime),
                    "AURITYPE_PERSONALIZATION_SOCKET": "",
                },
                clear=False,
            ):
                cleared = clear_segment_habit(config)
            self.assertEqual(cleared, habit)
            self.assertEqual(segment_habit_dir(config), habit_dir)
            self.assertFalse(habit.exists())
            self.assertGreaterEqual(config.stat().st_mtime, before)
            requests = list((habit_dir / "inbox").glob("*.tsv"))
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].read_text(encoding="utf-8"), "clear\n")

    def test_personalization_service_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "run"
            runtime.mkdir()
            binary = root / "auritype-personalizationd"
            binary.write_text("", encoding="utf-8")
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}, clear=False):
                with patch.object(
                    user_config_module, "PERSONALIZATIOND_BINARY", binary
                ):
                    self.assertEqual(personalization_service_status(), "missing")

                    sock_dir = runtime / "auritype"
                    sock_dir.mkdir()
                    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    server.bind(str(sock_dir / "personalization.sock"))
                    server.listen(1)
                    try:
                        self.assertEqual(personalization_service_status(), "active")
                    finally:
                        server.close()
                        (sock_dir / "personalization.sock").unlink(missing_ok=True)

                    binary.unlink()
                    self.assertEqual(personalization_service_status(), "local")

    def test_personalization_entries_are_read_via_daemon_rpc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "runtime"
            runtime.mkdir()
            sock_dir = runtime / "auritype"
            sock_dir.mkdir()
            sock_path = sock_dir / "personalization.sock"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(2)

            def serve() -> None:
                for _ in range(2):
                    conn, _ = server.accept()
                    with conn:
                        stream = conn.makefile("rwb", buffering=0)
                        stream.readline()
                        stream.write(
                            json.dumps(
                                {
                                    "result": "hello",
                                    "protocol_version": 1,
                                    "uid": os.getuid(),
                                    "generation": 1,
                                    "history_len": 1,
                                    "habit_len": 1,
                                }
                            ).encode("utf-8")
                            + b"\n"
                        )
                        request = json.loads(stream.readline())
                        target = request.get("target")
                        row = {
                            "scheme": "full",
                            "key": "nihao",
                            "surface": "泥壕" if target == "history" else "你号",
                            "count": 2,
                            "last_at": 1000,
                            "state": False,
                            "pinned": target == "habit",
                        }
                        stream.write(
                            json.dumps(
                                {
                                    "result": "entries",
                                    "generation": 1,
                                    "total": 1,
                                    "rows": [row],
                                }
                            ).encode("utf-8")
                            + b"\n"
                        )

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            config = root / "config.toml"
            config.write_text("", encoding="utf-8")
            try:
                with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
                    history = read_history_entries(config)
                    habit = read_habit_entries(config)
            finally:
                server.close()
                thread.join(timeout=2)
            self.assertEqual(history[0]["surface"], "泥壕")
            self.assertEqual(history[0]["count"], 2)
            self.assertEqual(habit[0]["surface"], "你号")
            self.assertTrue(habit[0]["pinned"])

    def test_clear_rpc_ack_skips_unlink_and_inbox(self) -> None:
        """ack：只 touch config；不 unlink、不入队 clear。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "runtime"
            hist_dir = root / "input_history"
            habit_dir = root / "segment_habit"
            hist_dir.mkdir()
            habit_dir.mkdir()
            hist = hist_dir / INPUT_HISTORY_FILENAME
            habit = habit_dir / SEGMENT_HABIT_FILENAME
            hist.write_bytes(b"AURIHIS1")
            habit.write_bytes(b"AURISEG1")
            runtime.mkdir()
            sock_dir = runtime / "auritype"
            sock_dir.mkdir()
            sock_path = sock_dir / "personalization.sock"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(2)
            seen: list[dict] = []

            def serve() -> None:
                for _ in range(2):
                    conn, _ = server.accept()
                    with conn:
                        stream = conn.makefile("rwb", buffering=0)
                        stream.readline()  # hello
                        stream.write(
                            json.dumps(
                                {
                                    "result": "hello",
                                    "protocol_version": 1,
                                    "uid": os.getuid(),
                                    "generation": 1,
                                    "history_len": 1,
                                    "habit_len": 1,
                                }
                            ).encode("utf-8")
                            + b"\n"
                        )
                        request = json.loads(stream.readline())
                        seen.append(request)
                        stream.write(
                            json.dumps(
                                {
                                    "result": "ack",
                                    "changed": True,
                                    "duplicate": False,
                                    "generation": 2,
                                }
                            ).encode("utf-8")
                            + b"\n"
                        )

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            config = root / "config.toml"
            config.write_text(
                f'[input_history]\npath = "{hist_dir}"\n'
                f'[segment_habit]\npath = "{habit_dir}"\n',
                encoding="utf-8",
            )
            before = config.stat().st_mtime
            try:
                with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
                    clear_input_history(config)
                    clear_segment_habit(config)
            finally:
                server.close()
                thread.join(timeout=2)
            self.assertEqual(
                seen,
                [
                    {"op": "clear", "target": "history"},
                    {"op": "clear", "target": "habit"},
                ],
            )
            self.assertTrue(hist.exists())
            self.assertTrue(habit.exists())
            self.assertEqual(list((hist_dir / "inbox").glob("*.tsv")), [])
            self.assertEqual(list((habit_dir / "inbox").glob("*.tsv")), [])
            self.assertGreaterEqual(config.stat().st_mtime, before)

    def test_clear_uncertain_queues_inbox_without_unlink(self) -> None:
        """连上 daemon 但 clear 非 ack：只 inbox，禁止 unlink（防二次清/抢盘）。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "runtime"
            hist_dir = root / "input_history"
            hist_dir.mkdir()
            hist = hist_dir / INPUT_HISTORY_FILENAME
            hist.write_bytes(b"AURIHIS1")
            runtime.mkdir()
            sock_dir = runtime / "auritype"
            sock_dir.mkdir()
            sock_path = sock_dir / "personalization.sock"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(1)

            def serve() -> None:
                conn, _ = server.accept()
                with conn:
                    stream = conn.makefile("rwb", buffering=0)
                    stream.readline()
                    stream.write(
                        json.dumps(
                            {
                                "result": "hello",
                                "protocol_version": 1,
                                "uid": os.getuid(),
                                "generation": 1,
                                "history_len": 1,
                                "habit_len": 0,
                            }
                        ).encode("utf-8")
                        + b"\n"
                    )
                    stream.readline()  # clear
                    stream.write(
                        json.dumps(
                            {"result": "error", "message": "clear failed: busy"}
                        ).encode("utf-8")
                        + b"\n"
                    )

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            config = root / "config.toml"
            config.write_text(
                f'[input_history]\npath = "{hist_dir}"\n',
                encoding="utf-8",
            )
            try:
                with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
                    clear_input_history(config)
            finally:
                server.close()
                thread.join(timeout=2)
            self.assertTrue(hist.exists())
            requests = list((hist_dir / "inbox").glob("*.tsv"))
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].read_text(encoding="utf-8"), "clear\n")

    def test_personalization_socket_honors_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom.sock"
            with patch.dict(
                os.environ,
                {"AURITYPE_PERSONALIZATION_SOCKET": str(custom)},
                clear=False,
            ):
                self.assertEqual(
                    user_config_module.personalization_socket_path(), custom
                )

    def test_personalization_inbox_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history_dir = root / "input_history"
            habit_dir = root / "segment_habit"
            history_dir.mkdir()
            habit_dir.mkdir()
            config = root / "config.toml"
            config.write_text(
                f'[input_history]\npath = "{history_dir}"\n'
                f'[segment_habit]\npath = "{habit_dir}"\n',
                encoding="utf-8",
            )
            self.assertEqual(read_history_entries(config), [])
            self.assertEqual(read_habit_entries(config), [])

            queued = queue_personalization_op(
                "history", "forget", "full", "nihao", "泥壕", config
            )
            self.assertEqual(
                queued.parent, personalization_inbox_dir("history", config)
            )
            self.assertTrue(queued.name.endswith(".tsv"))
            self.assertEqual(
                queued.read_text(encoding="utf-8"),
                "forget\tfull\tnihao\t泥壕\n",
            )
            self.assertEqual(queued.stat().st_mode & 0o777, 0o600)
            self.assertEqual(queued.parent.stat().st_mode & 0o777, 0o700)

            pinned = queue_personalization_op(
                "habit", "pin", "abbr", "nihao", "你号", config
            )
            self.assertEqual(
                pinned.read_text(encoding="utf-8"),
                "pin\tabbr\tnihao\t你号\n",
            )
            queued86 = queue_personalization_op(
                "history", "forget", "wubi86", "aaaa", "工", config
            )
            self.assertEqual(
                queued86.read_text(encoding="utf-8"),
                "forget\twubi86\taaaa\t工\n",
            )
            with self.assertRaises(ValueError):
                queue_personalization_op(
                    "history", "forget", "wubi", "aaaa", "工", config
                )
            with self.assertRaises(ValueError):
                queue_personalization_op(
                    "history", "pin", "full", "nihao", "泥壕", config
                )

    def test_clear_all_queues_single_payload_with_every_word(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.toml"
            config.write_text(
                f'[userdict]\npath = "{root / "userdict"}"\n', encoding="utf-8"
            )
            queue = forget_all_userdict_words(["祥门陡", "昆山市", "bad\tword"], config)
            self.assertEqual(queue.parent, inbox_dir(config))
            self.assertEqual(
                queue.read_text(encoding="utf-8"),
                "#@forget\t祥门陡\n#@forget\t昆山市\n",
                "一次原子写入全部遗忘指令，且跳过非法词条",
            )
            with self.assertRaises(ValueError):
                forget_all_userdict_words([], config)

    def test_forget_word_queues_operation_and_reloads_engine_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.toml"
            config.write_text(
                f'[userdict]\npath = "{root / "userdict"}"\n', encoding="utf-8"
            )
            queue = forget_userdict_word("祥门陡", config)
            self.assertEqual(queue.parent, inbox_dir(config))
            self.assertEqual(queue.read_text(encoding="utf-8"), "#@forget\t祥门陡\n")
            self.assertTrue(config.is_file())
            with self.assertRaises(ValueError):
                forget_userdict_word("bad\tword", config)

    def test_parse_userdict_report_skips_and_caps(self) -> None:
        report = parse_userdict_report(
            "# c\nnihao\t你好\t80\n1bad\tx\nwo 我\nnihao\t你好\txx\nxi'an\t西安\n"
        )
        self.assertEqual(report.accepted, 3)
        self.assertEqual(report.skipped, 2)
        self.assertEqual(report.unread_cap, 0)
        self.assertEqual(report.forget_ops, 0)

    def test_parse_replace_header(self) -> None:
        report = parse_userdict_report("#@replace\nnihao\t你好\t80\n")
        self.assertTrue(report.replace)
        self.assertEqual(report.accepted, 1)

    def test_replace_import_marks_report_and_prepends_header(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.toml"
            data = root / "data"
            src = root / "words.txt"
            src.write_text("nihao\t你好\t40\n", encoding="utf-8")
            os.environ["AURI_CONFIG_PATH"] = str(cfg)
            os.environ["XDG_DATA_HOME"] = str(data)
            try:
                result = import_userdict_file(src, cfg, mode="replace")
                self.assertTrue(result.report.replace)
                self.assertIn("替换导入", result.summary_zh())
                self.assertEqual(result.inbox.parent, inbox_dir(cfg))
                text = result.inbox.read_text(encoding="utf-8")
                self.assertTrue(text.startswith("#@replace\n"))
            finally:
                os.environ.pop("AURI_CONFIG_PATH", None)
                os.environ.pop("XDG_DATA_HOME", None)

    def test_merge_import_rejects_replace_header_without_using_replace_mode(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.toml"
            data = root / "data"
            src = root / "words.txt"
            src.write_text("#@replace\nnihao\t你好\t40\n", encoding="utf-8")
            os.environ["AURI_CONFIG_PATH"] = str(cfg)
            os.environ["XDG_DATA_HOME"] = str(data)
            try:
                with self.assertRaises(ValueError) as ctx:
                    import_userdict_file(src, cfg)
                self.assertIn("#@replace", str(ctx.exception))
                self.assertFalse(inbox_dir(cfg).exists())
            finally:
                os.environ.pop("AURI_CONFIG_PATH", None)
                os.environ.pop("XDG_DATA_HOME", None)

    def test_each_queue_write_gets_a_unique_request_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.toml"
            config.write_text(
                f'[userdict]\npath = "{root / "userdict"}"\n', encoding="utf-8"
            )
            first = forget_userdict_word("祥门陡", config)
            second = forget_userdict_word("昆山市", config)
            self.assertNotEqual(first, second)
            self.assertEqual(first.parent, second.parent)
            self.assertEqual(len(list(inbox_dir(config).glob("*.tsv"))), 2)

    def test_import_rejects_empty_after_skip_without_touching_inbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.toml"
            data = root / "data"
            src = root / "bad.txt"
            src.write_text("1bad\t跳过\n###\n", encoding="utf-8")
            os.environ["AURI_CONFIG_PATH"] = str(cfg)
            os.environ["XDG_DATA_HOME"] = str(data)
            try:
                with self.assertRaises(ValueError) as ctx:
                    import_userdict_file(src, cfg)
                self.assertIn("没有可导入", str(ctx.exception))
                self.assertFalse(inbox_dir(cfg).exists())
            finally:
                os.environ.pop("AURI_CONFIG_PATH", None)
                os.environ.pop("XDG_DATA_HOME", None)

    def test_import_utf8_failure_is_file_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.toml"
            data = root / "data"
            src = root / "bin.txt"
            src.write_bytes(b"\xff\xfe\x00not-utf8")
            os.environ["AURI_CONFIG_PATH"] = str(cfg)
            os.environ["XDG_DATA_HOME"] = str(data)
            try:
                with self.assertRaises(OSError) as ctx:
                    import_userdict_file(src, cfg)
                self.assertIn("UTF-8", str(ctx.exception))
                self.assertFalse(inbox_dir(cfg).exists())
            finally:
                os.environ.pop("AURI_CONFIG_PATH", None)
                os.environ.pop("XDG_DATA_HOME", None)


class DefaultSingleSourceTests(unittest.TestCase):
    """Python 镜像常量与 auri-protocol 默认值对齐（不读 Rust 源树）。

    引擎侧：`runtime/crates/protocol/src/config.rs` 的
    `DEFAULT_PAGE_SIZE` / `PAGE_SIZE_MAX` 目前均为 5。改协议常量时同步改这里。
    """

    def test_page_size_default_matches_engine(self) -> None:
        self.assertEqual(DEFAULT_PAGE_SIZE, 5)

    def test_page_size_bounds_match_engine(self) -> None:
        self.assertEqual(PAGE_SIZE_MAX, 5)

    def test_config_file_lock_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            with config_file_lock(path):
                lock_path = path.with_name(f"{path.name}.lock")
                self.assertEqual(lock_path.stat().st_mode & 0o777, 0o600)


class DictSectionTest(unittest.TestCase):
    def test_save_drops_legacy_packs_key_and_keeps_lexicon_root(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            path.write_text(
                '[dict]\nlexicon_root = "/tmp/lex"\npacks = ["shici"]\n',
                encoding="utf-8",
            )
            prefs = load_prefs(path)
            save_prefs(prefs, path)
            table = loads_toml_tables(path.read_text(encoding="utf-8"))
            self.assertNotIn("packs", table["dict"])
            self.assertEqual(table["dict"]["lexicon_root"], "/tmp/lex")


class TomlAndConcurrencySafetyTests(unittest.TestCase):
    def test_multiline_toml_arrays_survive_load_and_patch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            path.write_text(
                "[pinyin]\n"
                "fuzzy_pairs = [\n"
                '    "zh-z",\n'
                '    "n-l",\n'
                "]\n\n"
                "[ui]\n"
                "page_prev_keys = [\n"
                '    "-",\n'
                '    "[",\n'
                "]\n\n"
                f"[{FONT_SECTION}]\n"
                "fallback = [\n"
                '    "Noto Sans CJK SC",\n'
                '    "Source Han Sans SC",\n'
                "]\n",
                encoding="utf-8",
            )
            prefs = load_prefs(path)
            self.assertEqual(prefs.fuzzy_pairs, ["zh-z", "n-l"])
            self.assertEqual(prefs.page_prev_keys, ["-", "["])
            self.assertEqual(
                prefs.font.fallback, ["Noto Sans CJK SC", "Source Han Sans SC"]
            )

            prefs.correction_enabled = True
            save_prefs_patch(prefs, {"correction_enabled"}, path)
            again = load_prefs(path)
            self.assertTrue(again.correction_enabled)
            self.assertEqual(again.fuzzy_pairs, ["zh-z", "n-l"])
            self.assertEqual(again.page_prev_keys, ["-", "["])
            self.assertEqual(
                again.font.fallback, ["Noto Sans CJK SC", "Source Han Sans SC"]
            )

    def test_save_prefs_patch_preserves_concurrent_session_toggles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            path.write_text(
                "[ui]\noutput_script = 0\npunct_width = 1\ninit_chinese = true\n",
                encoding="utf-8",
            )
            stale_ui_prefs = load_prefs(path)
            # 模拟引擎会话在设置窗口打开期间通过快捷键切换了简繁与全半角
            path.write_text(
                "[ui]\noutput_script = 1\npunct_width = 0\ninit_chinese = false\n",
                encoding="utf-8",
            )
            stale_ui_prefs.correction_enabled = True
            save_prefs_patch(stale_ui_prefs, {"correction_enabled"}, path)

            merged = load_prefs(path)
            self.assertTrue(merged.correction_enabled)
            self.assertEqual(merged.output_script, 1)
            self.assertEqual(merged.punct_width, 0)
            self.assertFalse(merged.init_chinese)

    def test_cached_prefs_reads_disk_once_until_file_changes(self) -> None:
        from unittest import mock

        from auri.abi.types import AURI_MOD_CONTROL
        from auri.adapters import config_monitor
        from auri.adapters.key_policy import (
            is_candidate_page_keyval,
            symbol_pad_hotkey_matches,
        )

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            path.write_text(
                '[hotkeys]\nsymbol_pad = "ctrl+period"\n'
                '[ui]\npage_prev_keys = [","]\npage_next_keys = ["."]\n',
                encoding="utf-8",
            )
            config_monitor.invalidate_prefs_cache()
            with (
                mock.patch.dict(os.environ, {"AURI_CONFIG_PATH": str(path)}),
                mock.patch.object(
                    user_config_module,
                    "load_prefs",
                    wraps=user_config_module.load_prefs,
                ) as spy,
            ):
                self.assertTrue(symbol_pad_hotkey_matches(0x002E, AURI_MOD_CONTROL))
                self.assertTrue(is_candidate_page_keyval(0x002C))
                self.assertTrue(is_candidate_page_keyval(0x002E))
                self.assertEqual(spy.call_count, 1)

                # 更新磁盘配置后（atomic_write_text 改变 inode/size/mtime），下次读取自动刷新缓存
                prefs = user_config_module.Prefs(
                    hotkey_symbol_pad="ctrl+slash",
                    page_prev_keys=["-"],
                    page_next_keys=["="],
                )
                save_prefs(prefs, path)
                self.assertFalse(symbol_pad_hotkey_matches(0x002E, AURI_MOD_CONTROL))
                self.assertTrue(symbol_pad_hotkey_matches(0x002F, AURI_MOD_CONTROL))
                self.assertFalse(is_candidate_page_keyval(0x002C))
                self.assertEqual(spy.call_count, 2)

    def test_toml_dump_escapes_control_chars_special_floats_and_quoted_keys(
        self,
    ) -> None:
        import math

        from auri.preference.user_config import dumps_toml_tables

        tricky = {
            "llm": {
                "api_url": 'https://example.com/v1\nline2\t\r\x00\x1f\x7f"quote\\slash',
                "nan_val": float("nan"),
                "inf_val": float("inf"),
                "neg_inf": float("-inf"),
                "space key": "ok",
                "inline_items": [{"k.1": "v1", "num": 2}],
            }
        }
        dumped = dumps_toml_tables(tricky)
        reloaded = loads_toml_tables(dumped)
        llm = reloaded["llm"]
        self.assertEqual(
            llm["api_url"],
            'https://example.com/v1\nline2\t\r\x00\x1f\x7f"quote\\slash',
        )
        self.assertTrue(math.isnan(llm["nan_val"]))
        self.assertTrue(math.isinf(llm["inf_val"]) and llm["inf_val"] > 0)
        self.assertTrue(math.isinf(llm["neg_inf"]) and llm["neg_inf"] < 0)
        self.assertEqual(llm["space key"], "ok")
        self.assertEqual(llm["inline_items"], [{"k.1": "v1", "num": 2}])

    def test_corrupt_backup_enforces_0600_and_caps_history(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "config.toml"
            for idx in range(8):
                path.write_bytes(b"\xff\xfe secret=" + str(idx).encode("ascii"))
                _ = load_prefs(path)
            backups = list(root.glob("config.toml.corrupt.*"))
            self.assertEqual(len(backups), 5)
            for bkp in backups:
                self.assertEqual(bkp.stat().st_mode & 0o777, 0o600)

    def test_symlink_config_is_preserved_by_save_patch_and_touch(self) -> None:
        from auri.preference.user_config import _touch_user_config

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dotfiles = root / "dotfiles"
            dotfiles.mkdir()
            real_cfg = dotfiles / "auritype.toml"
            real_cfg.write_text("[ui]\noutput_script = 1\n", encoding="utf-8")
            link_cfg = root / "config.toml"
            link_cfg.symlink_to("dotfiles/auritype.toml")

            prefs = load_prefs(link_cfg)
            prefs.correction_enabled = True
            save_prefs_patch(prefs, {"correction_enabled"}, link_cfg)

            self.assertTrue(link_cfg.is_symlink(), "软链不得被原子替换破坏")
            self.assertEqual(real_cfg.stat().st_mode & 0o777, 0o600)
            self.assertTrue((dotfiles / "auritype.toml.lock").is_file())

            before_ns = real_cfg.stat().st_mtime_ns
            _touch_user_config(link_cfg)
            after_ns = real_cfg.stat().st_mtime_ns
            self.assertGreater(after_ns, before_ns)
            self.assertTrue(link_cfg.is_symlink())

    def test_gio_overlay_event_accepts_attribute_changed_from_utime(self) -> None:
        from gi.repository import Gio

        from auri.adapters.config_monitor import _gio_overlay_event

        gfile = Gio.File.new_for_path("/tmp/config.toml")
        self.assertTrue(
            _gio_overlay_event(
                Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,
                gfile,
                None,
                "config.toml",
            )
        )
        temp_gfile = Gio.File.new_for_path("/tmp/.config.toml.123.tmp")
        self.assertFalse(
            _gio_overlay_event(
                Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,
                temp_gfile,
                None,
                "config.toml",
            )
        )

    def test_personalization_snapshot_single_connection_and_surfaces_errors(
        self,
    ) -> None:
        import json
        import socket
        import threading
        from unittest import mock

        from auri.preference.user_config import read_personalization_snapshot

        with tempfile.TemporaryDirectory() as td:
            rt_dir = Path(td)
            sock_dir = rt_dir / "auritype"
            sock_dir.mkdir(parents=True)
            sock_path = sock_dir / "personalization.sock"
            cfg = rt_dir / "config.toml"

            accept_count = 0

            def serve_once(mode: str, ready: threading.Event) -> None:
                nonlocal accept_count
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
                    srv.bind(str(sock_path))
                    srv.listen(4)
                    ready.set()
                    conn, _ = srv.accept()
                    accept_count += 1
                    with conn:
                        if mode == "normal":
                            f = conn.makefile("rwb", buffering=0)
                            _ = json.loads(f.readline().decode("utf-8"))
                            f.write(b'{"result":"hello"}\n')
                            req1 = json.loads(f.readline().decode("utf-8"))
                            assert req1["target"] == "habit"
                            f.write(
                                b'{"result":"entries","total":1,"rows":[{"scheme":"full","key":"nihao","surface":"\xe4\xbd\xa0\xe5\xa5\xbd","count":2,"last_at":1000,"state":0,"pinned":true}]}\n'
                            )
                            req2 = json.loads(f.readline().decode("utf-8"))
                            assert req2["target"] == "history"
                            f.write(b'{"result":"entries","total":0,"rows":[]}\n')
                            f.close()
                        elif mode == "eof":
                            # 模拟守护进程异常断开：必须抛 OSError，绝不能伪装成空表
                            _ = conn.recv(256)

            ready = threading.Event()
            t1 = threading.Thread(
                target=serve_once, args=("normal", ready), daemon=True
            )
            t1.start()
            ready.wait(timeout=2)
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(rt_dir)}):
                status, habits, history = read_personalization_snapshot(cfg)
            t1.join(timeout=2)
            sock_path.unlink(missing_ok=True)
            self.assertEqual(accept_count, 1, "单次快照应只建立 1 条 socket 连接")
            self.assertEqual(status, "active")
            self.assertEqual(len(habits), 1)
            self.assertEqual(history, [])

            ready2 = threading.Event()
            t2 = threading.Thread(target=serve_once, args=("eof", ready2), daemon=True)
            t2.start()
            ready2.wait(timeout=2)
            with (
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(rt_dir)}),
                self.assertRaises(OSError),
            ):
                read_personalization_snapshot(cfg)
            t2.join(timeout=2)
            sock_path.unlink(missing_ok=True)


class WubiConfigTests(unittest.TestCase):
    def test_wubi_section_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            prefs = Prefs(
                wubi_variant=98,
                wubi_auto_commit_unique=False,
                wubi_top_commit_on_overflow=False,
                wubi_select_keys_enabled=False,
                wubi_z_behavior="wildcard",
            )
            save_prefs(prefs, path)
            loaded = load_prefs(path)
            self.assertEqual(loaded.wubi_variant, 98)
            self.assertFalse(loaded.wubi_auto_commit_unique)
            self.assertFalse(loaded.wubi_top_commit_on_overflow)
            self.assertFalse(loaded.wubi_select_keys_enabled)
            self.assertEqual(loaded.wubi_z_behavior, "wildcard")
            # input_scheme remains pinyin-only (0/1), never the Wubi variant.
            self.assertIn(loaded.input_scheme, (SCHEME_FULL_PINYIN, SCHEME_SHUANGPIN))


if __name__ == "__main__":
    unittest.main()
