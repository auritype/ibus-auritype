"""REQ-4 share policy: unreadable stays shared; separate switches are per-app."""

import unittest

from auri.adapters.mode_policy import (
    SCOPE_PER_APP,
    SCOPE_SHARED,
    app_id_from_client,
    identity_for_focus,
    scope_from_readings,
)


class ScopeReadings(unittest.TestCase):
    def test_unreadable_stays_shared(self) -> None:
        self.assertEqual(scope_from_readings(None, None), SCOPE_SHARED)

    def test_defaults_are_shared(self) -> None:
        self.assertEqual(scope_from_readings(True, False), SCOPE_SHARED)
        self.assertEqual(scope_from_readings(True, None), SCOPE_SHARED)
        self.assertEqual(scope_from_readings(None, False), SCOPE_SHARED)

    def test_separate_switches_are_per_app(self) -> None:
        self.assertEqual(scope_from_readings(False, None), SCOPE_PER_APP)
        self.assertEqual(scope_from_readings(None, True), SCOPE_PER_APP)
        self.assertEqual(scope_from_readings(True, True), SCOPE_PER_APP)


class ClientIdentity(unittest.TestCase):
    def test_gnome_shell_is_not_an_app(self) -> None:
        self.assertIsNone(app_id_from_client("gnome-shell"))
        self.assertIsNone(app_id_from_client(""))

    def test_gtk_client_keeps_the_app_id(self) -> None:
        self.assertEqual(
            app_id_from_client("gtk3-im:com.visualstudio.code"),
            "com.visualstudio.code",
        )

    def test_shell_focus_does_not_clear_a_real_app(self) -> None:
        self.assertEqual(
            identity_for_focus("gtk3-im:gnome-terminal-server", "cursor"),
            "gnome-terminal-server",
        )
        self.assertIsNone(identity_for_focus("gnome-shell", None))
        self.assertIsNone(identity_for_focus("fake", ""))
        self.assertIsNone(identity_for_focus("", None))

    def test_shell_focus_uses_the_focused_window(self) -> None:
        self.assertEqual(identity_for_focus("gnome-shell", "cursor"), "cursor")
        self.assertIsNone(identity_for_focus("gnome-shell", "gnome-shell"))

    def test_placeholder_does_not_steal_a_just_seen_app(self) -> None:
        self.assertIsNone(
            identity_for_focus("fake", "cursor", anchored=True)
        )
        self.assertIsNone(
            identity_for_focus("gnome-shell", "cursor", anchored=True)
        )
        self.assertEqual(
            identity_for_focus("gnome-shell", "cursor", anchored=False),
            "cursor",
        )


if __name__ == "__main__":
    unittest.main()
