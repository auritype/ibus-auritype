"""gtk-im + X11 激活窗原点（Firefox 等无 AT-SPI 树）。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from auri.adapters import x11_surface_origin as x11
from auri.panel import protocol as p
from auri.panel.presenter import CandidateItem, CandidatePresenter
from panel_fakes import FakePanelClient


class GtkImClientTests(unittest.TestCase):
    def test_gtk_im_prefix(self) -> None:
        self.assertTrue(x11.is_gtk_im_client("gtk3-im:firefox_firefox"))
        self.assertFalse(x11.is_gtk_im_client("gnome-shell"))

    def test_wants_x11_surface_origin(self) -> None:
        self.assertTrue(x11.wants_x11_surface_origin("gtk4-im:app"))
        self.assertTrue(x11.wants_x11_surface_origin("xim"))
        self.assertTrue(x11.wants_x11_surface_origin("QIBusInputContext"))
        self.assertFalse(x11.wants_x11_surface_origin("gnome-shell"))

    def test_wm_tokens_for_firefox(self) -> None:
        toks = x11._hint_wm_tokens("gtk3-im:firefox_firefox")
        self.assertIn("firefox", toks)

    def test_wm_matches_firefox_class(self) -> None:
        self.assertTrue(
            x11._wm_matches("gtk3-im:firefox_firefox", "Navigator", "Firefox")
        )
        self.assertFalse(
            x11._wm_matches("gtk3-im:firefox_firefox", "cursor", "Cursor")
        )


class PresenterX11OriginTests(unittest.TestCase):
    def test_relative_plus_x11_origin(self) -> None:
        client = FakePanelClient()
        presenter = CandidatePresenter(
            client,  # type: ignore[arg-type]
            lambda _i: None,
            lambda _d: None,
            resolve_surface_origin=lambda _c: (800, 400),
            w0_wait_ms=0,
        )
        presenter.set_focus_client("gtk3-im:firefox_firefox")
        presenter.set_caret_relative(120, 36, 0, 22)
        with patch.object(presenter, "_start_relative_poll"):
            presenter.present(candidates=[CandidateItem("你")])
        anchor = client.of(p.SetAnchor)[-1]
        self.assertEqual(anchor.quality, p.QUALITY_COMPOSITION)
        self.assertEqual(anchor.rect, p.Rect(920, 426, 0, 22))
        self.assertEqual(anchor.coord_space, p.COORD_X11_ROOT)


if __name__ == "__main__":
    unittest.main()
