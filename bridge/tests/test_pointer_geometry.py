"""Wayland 指针反推 gtk-im 相对原点。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from auri.adapters import pointer_geometry as pg


class PointerOriginTests(unittest.TestCase):
    def test_infer_from_pointer(self) -> None:
        with patch.object(pg, "compositor_pointer_logical", return_value=(500, 300)):
            self.assertEqual(pg.infer_surface_origin_from_pointer(120, 36), (380, 264))

    def test_null_pointer_is_not_an_origin(self) -> None:
        with patch.object(pg, "compositor_pointer_logical", return_value=None):
            self.assertIsNone(pg.infer_surface_origin_from_pointer(652, 325))

    def test_parse_xdotool_location(self) -> None:
        self.assertEqual(
            pg._parse_mouselocation("X=919\nY=1040\nSCREEN=0\n"), (919, 1040)
        )
        self.assertIsNone(pg._parse_mouselocation("X=0\nY=0\nSCREEN=0\n"))


if __name__ == "__main__":
    unittest.main()
