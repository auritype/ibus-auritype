"""字体家族下拉选项：默认项与中文家族名单。"""

from __future__ import annotations

import unittest

from auri.preference.font_catalog import (
    BUNDLED_FAMILY,
    DEFAULT_FAMILY_ID,
    DEFAULT_FAMILY_LABEL,
    family_from_widget,
    list_cjk_families,
    normalize_family_names,
)


class FamilyFromWidgetTest(unittest.TestCase):
    def test_default_id_stores_empty_family(self):
        self.assertEqual(
            family_from_widget(DEFAULT_FAMILY_ID, DEFAULT_FAMILY_LABEL), ""
        )

    def test_selected_family_stores_its_id(self):
        self.assertEqual(
            family_from_widget("Noto Sans CJK SC", "ignored"), "Noto Sans CJK SC"
        )

    def test_typed_name_is_kept(self):
        self.assertEqual(family_from_widget(None, "  文泉驿微米黑  "), "文泉驿微米黑")

    def test_blank_or_default_label_stores_empty_family(self):
        self.assertEqual(family_from_widget(None, "   "), "")
        self.assertEqual(family_from_widget(None, DEFAULT_FAMILY_LABEL), "")


class NormalizeFamilyNamesTest(unittest.TestCase):
    def test_dedup_and_drop_bundled_family(self):
        names = normalize_family_names(
            [" Noto Sans CJK SC ", "noto sans cjk sc", BUNDLED_FAMILY, "", "黑体"]
        )
        self.assertEqual(names, ["Noto Sans CJK SC", "黑体"])


class ListCjkFamiliesTest(unittest.TestCase):
    def test_unique_and_excludes_bundled_family(self):
        names = list_cjk_families()
        self.assertEqual(len(names), len({name.casefold() for name in names}))
        self.assertNotIn(BUNDLED_FAMILY, names)
        self.assertNotIn(BUNDLED_FAMILY.casefold(), {name.casefold() for name in names})
