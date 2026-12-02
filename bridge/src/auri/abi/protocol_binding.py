"""protocol_binding.py — INV-22 PlatformProtocolBinding (Wrapper only).

Maps Runtime frame_id / host_serial to a platform cookie. IBus has no
Wayland serial or TSF cookie; cookie stays 0 until a native token exists.

MUST NOT store Composition, CommitTarget, Candidate, preedit, or policy.
Runtime Library / C-ABI HostCommand in-flight is a different table.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

BINDING_LIMIT = 32
BINDING_TTL_MS = 200

Kind = Literal["frame", "host"]
Evidence = Literal["submitted", "observed", "rejected", "unknown"]

_SEMANTIC_FORBIDDEN = frozenset(
    {
        "preedit",
        "commit",
        "candidates",
        "composition",
        "commit_target",
        "ranking",
        "policy",
        "text",
    }
)


def _mono_ms() -> int:
    return time.monotonic_ns() // 1_000_000


@dataclass(frozen=True, slots=True)
class PlatformProtocolBinding:
    sid: int
    runtime_id: int
    kind: Kind
    runtime_epoch: int
    platform_object_generation: int
    platform_serial_or_cookie: int
    evidence_state: Evidence
    expires_at_ms: int


# 生产安全：强制架构边界校验（防 -O 优化剥离）
_forbidden_hit = _SEMANTIC_FORBIDDEN.intersection(
    PlatformProtocolBinding.__dataclass_fields__
)
if _forbidden_hit:
    raise TypeError(
        f"INV-22 Violation: Semantic fields forbidden in ProtocolBinding: {_forbidden_hit}"
    )


class ProtocolBindingTable:
    """Bounded per-Session binding map. Full → refuse insert, never evict."""

    def __init__(
        self,
        sid: int,
        *,
        limit: int = BINDING_LIMIT,
        ttl_ms: int = BINDING_TTL_MS,
        clock: Callable[[], int] | None = None,
    ) -> None:
        self.sid = int(sid)
        self.limit = int(limit)
        self.ttl_ms = int(ttl_ms)
        self._clock = clock or _mono_ms
        self._items: dict[tuple[Kind, int, int], PlatformProtocolBinding] = {}

    def __len__(self) -> int:
        return len(self._items)

    def bind(
        self,
        kind: Kind,
        runtime_id: int,
        platform_object_generation: int,
        *,
        runtime_epoch: int | None = None,
        cookie: int | None = None,
        evidence: Evidence = "submitted",
    ) -> bool:
        """Create or refresh a binding. False at capacity for a new key."""
        if runtime_id <= 0:
            return False
        self.expire()
        key = (kind, int(runtime_id), int(platform_object_generation))
        now = self._clock()
        expires = now + self.ttl_ms

        if key in self._items:
            prev = self._items[key]
            self._items[key] = replace(
                prev,
                runtime_epoch=prev.runtime_epoch
                if runtime_epoch is None
                else int(runtime_epoch),
                platform_serial_or_cookie=prev.platform_serial_or_cookie
                if cookie is None
                else int(cookie),
                evidence_state=evidence,
                expires_at_ms=expires,
            )
            return True

        if len(self._items) >= self.limit:
            return False

        self._items[key] = PlatformProtocolBinding(
            sid=self.sid,
            runtime_id=int(runtime_id),
            kind=kind,
            runtime_epoch=0 if runtime_epoch is None else int(runtime_epoch),
            platform_object_generation=int(platform_object_generation),
            platform_serial_or_cookie=0 if cookie is None else int(cookie),
            evidence_state=evidence,
            expires_at_ms=expires,
        )
        return True

    def update_cookie(
        self,
        kind: Kind,
        runtime_id: int,
        platform_object_generation: int,
        cookie: int,
    ) -> bool:
        """Wayland `done`: same generation only. Never rebind an old serial."""
        self.expire()
        key = (kind, int(runtime_id), int(platform_object_generation))
        prev = self._items.get(key)
        if prev is None:
            return False

        # 契约防护：若已绑定有效 token 且不同，拒绝二次重绑
        cookie_val = int(cookie)
        if (
            prev.platform_serial_or_cookie != 0
            and prev.platform_serial_or_cookie != cookie_val
        ):
            return False

        self._items[key] = replace(
            prev,
            platform_serial_or_cookie=cookie_val,
            expires_at_ms=self._clock() + self.ttl_ms,
        )
        return True

    def advance_evidence(
        self,
        kind: Kind,
        runtime_id: int,
        state: Evidence,
        *,
        platform_object_generation: int | None = None,
        terminal: bool = False,
    ) -> bool:
        """Advance evidence state. Removes binding if terminal or observed/rejected."""
        self.expire()
        found_key: tuple[Kind, int, int] | None = None

        if platform_object_generation is not None:
            key = (kind, int(runtime_id), int(platform_object_generation))
            if key in self._items:
                found_key = key
        else:
            # 未指定 generation 时，优先匹配最新插入的 generation
            for key, item in reversed(self._items.items()):
                if item.kind == kind and item.runtime_id == runtime_id:
                    found_key = key
                    break

        if found_key is None:
            return False

        if terminal or state in ("observed", "rejected"):
            del self._items[found_key]
            return True

        prev = self._items[found_key]
        self._items[found_key] = replace(prev, evidence_state=state)
        return True

    def lookup(
        self,
        kind: Kind,
        runtime_id: int,
        platform_object_generation: int,
    ) -> PlatformProtocolBinding | None:
        self.expire()
        return self._items.get((kind, int(runtime_id), int(platform_object_generation)))

    def invalidate_generation(self, older_than: int) -> int:
        """Object replacement: older generation bindings cannot be rebound."""
        drop = [
            k
            for k, v in self._items.items()
            if v.platform_object_generation < older_than
        ]
        for k in drop:
            del self._items[k]
        return len(drop)

    def expire(self, now_ms: int | None = None) -> int:
        now = self._clock() if now_ms is None else now_ms
        drop = [k for k, v in self._items.items() if v.expires_at_ms <= now]
        for k in drop:
            del self._items[k]
        return len(drop)

    def clear(self) -> None:
        self._items.clear()
