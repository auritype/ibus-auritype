#!/usr/bin/env python3
"""INV-22 PlatformProtocolBinding: Wrapper-only, non-semantic, bounded."""

from __future__ import annotations

import unittest


from auri.abi.protocol_binding import (
    BINDING_LIMIT,
    PlatformProtocolBinding,
    ProtocolBindingTable,
)


class FakeClock:
    def __init__(self, t: int = 0) -> None:
        self.t = t

    def __call__(self) -> int:
        return self.t


class ProtocolBindingTests(unittest.TestCase):
    def test_binding_has_no_semantic_fields(self) -> None:
        names = set(PlatformProtocolBinding.__dataclass_fields__)
        for forbidden in (
            "preedit",
            "commit",
            "candidates",
            "composition",
            "commit_target",
            "ranking",
            "policy",
            "text",
        ):
            self.assertNotIn(forbidden, names)

    def test_limit_is_thirty_two(self) -> None:
        self.assertEqual(BINDING_LIMIT, 32)

    def test_frame_bind_and_presented_removes(self) -> None:
        t = ProtocolBindingTable(1, clock=FakeClock())
        self.assertTrue(t.bind("frame", 9, 1))
        item = t.lookup("frame", 9, 1)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.evidence_state, "submitted")
        self.assertEqual(item.platform_serial_or_cookie, 0)
        self.assertTrue(t.advance_evidence("frame", 9, "observed", terminal=True))
        self.assertIsNone(t.lookup("frame", 9, 1))

    def test_host_success_stays_submitted(self) -> None:
        t = ProtocolBindingTable(1, clock=FakeClock())
        self.assertTrue(t.bind("host", 7, 1, evidence="submitted"))
        item = t.lookup("host", 7, 1)
        assert item is not None
        self.assertEqual(item.evidence_state, "submitted")
        self.assertNotEqual(item.evidence_state, "observed")

    def test_full_table_refuses_without_evicting(self) -> None:
        t = ProtocolBindingTable(1, clock=FakeClock())
        for i in range(BINDING_LIMIT):
            self.assertTrue(t.bind("host", i + 1, 1))
        self.assertFalse(t.bind("host", BINDING_LIMIT + 1, 1))
        self.assertEqual(len(t), BINDING_LIMIT)
        self.assertIsNotNone(t.lookup("host", 1, 1))

    def test_refresh_same_key_does_not_count_as_new(self) -> None:
        t = ProtocolBindingTable(1, clock=FakeClock())
        for i in range(BINDING_LIMIT):
            t.bind("host", i + 1, 1)
        self.assertTrue(t.bind("host", 1, 1))
        self.assertEqual(len(t), BINDING_LIMIT)

    def test_focus_out_clears(self) -> None:
        t = ProtocolBindingTable(1, clock=FakeClock())
        t.bind("frame", 3, 1)
        t.bind("host", 8, 1)
        t.clear()
        self.assertEqual(len(t), 0)

    def test_generation_change_rejects_old_cookie(self) -> None:
        t = ProtocolBindingTable(1, clock=FakeClock())
        self.assertTrue(t.bind("host", 7, 1, cookie=11))
        self.assertEqual(t.invalidate_generation(2), 1)
        self.assertIsNone(t.lookup("host", 7, 1))
        self.assertFalse(t.update_cookie("host", 7, 1, 99))
        self.assertTrue(t.bind("host", 7, 2, cookie=22))
        self.assertIsNone(t.lookup("host", 7, 1))
        bound = t.lookup("host", 7, 2)
        assert bound is not None
        self.assertEqual(bound.platform_serial_or_cookie, 22)

    def test_ttl_expires(self) -> None:
        clock = FakeClock(0)
        t = ProtocolBindingTable(1, ttl_ms=200, clock=clock)
        self.assertTrue(t.bind("frame", 5, 1))
        clock.t = 199
        self.assertIsNotNone(t.lookup("frame", 5, 1))
        clock.t = 200
        self.assertIsNone(t.lookup("frame", 5, 1))


if __name__ == "__main__":
    unittest.main()
