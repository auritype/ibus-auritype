#!/usr/bin/env python3
"""Engine registry + schema→ABI input_method mapping (P8)."""

from __future__ import annotations

import unittest

from auri.adapters.engine.pinyin import AuriPinyinEngine
from auri.adapters.engine.wubi import AuriWubiEngine
from auri.adapters.service.engine_descs import list_engine_descs
from auri.abi.types import AURI_INPUT_METHOD_PINYIN, AURI_INPUT_METHOD_WUBI
from auri.domain.session import input_method_for_schema
from auri.pinyin_setup_main import split_page_arg
from auri.infra.identity import PINYIN_ENGINE_NAME, WUBI_ENGINE_NAME


class EngineRegistryTests(unittest.TestCase):
    def test_two_engines_are_registered(self) -> None:
        descs = list_engine_descs()
        self.assertEqual(
            [d.name for d in descs], [PINYIN_ENGINE_NAME, WUBI_ENGINE_NAME]
        )
        self.assertIs(descs[0].engine_class, AuriPinyinEngine)
        self.assertIs(descs[1].engine_class, AuriWubiEngine)

    def test_engine_schemas(self) -> None:
        self.assertEqual(AuriPinyinEngine.get_input_schema(None), "pinyin")  # type: ignore[arg-type]  # 无实例调用：子类仅返回常量描述
        self.assertEqual(AuriWubiEngine.get_input_schema(None), "wubi")  # type: ignore[arg-type]
        self.assertEqual(AuriWubiEngine.__gtype_name__, "AuriWubiEngine")

    def test_page_argument_is_removed_before_gio(self) -> None:
        self.assertEqual(
            split_page_arg(["app", "--page", "wubi"]),
            ("wubi", ["app"]),
        )
        self.assertEqual(
            split_page_arg(["app", "--page=wubi", "--standalone"]),
            ("wubi", ["app", "--standalone"]),
        )
        self.assertEqual(split_page_arg(["app"]), (None, ["app"]))

    def test_schema_maps_to_abi_input_method(self) -> None:
        self.assertEqual(input_method_for_schema("pinyin"), AURI_INPUT_METHOD_PINYIN)
        self.assertEqual(input_method_for_schema("wubi"), AURI_INPUT_METHOD_WUBI)
        with self.assertRaises(ValueError):
            input_method_for_schema("unknown")


if __name__ == "__main__":
    unittest.main()
