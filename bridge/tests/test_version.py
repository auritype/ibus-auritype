"""关于页与安装包共用仓库根 VERSION，避免公测界面停在旧号。"""

from __future__ import annotations

import unittest
from pathlib import Path

from auri.infra.version import package_version


def _repo_version() -> str:
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "VERSION"
        if cand.is_file() and (parent / "packaging" / "debian" / "changelog").is_file():
            return cand.read_text(encoding="utf-8").strip()
    raise AssertionError("仓库根 VERSION 不存在")


class PackageVersionTests(unittest.TestCase):
    def test_checkout_reads_repo_version(self) -> None:
        self.assertEqual(package_version(), _repo_version())

    def test_about_page_does_not_hardcode_a_version(self) -> None:
        about = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "auri"
            / "preference"
            / "pages"
            / "about.py"
        )
        text = about.read_text(encoding="utf-8")
        self.assertIn("package_version()", text)
        self.assertNotRegex(text, r"版本\s+\d")
