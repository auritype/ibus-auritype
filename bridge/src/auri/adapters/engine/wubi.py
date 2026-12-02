"""Wubi-specific IBus Engine specialization."""

from __future__ import annotations

from auri.adapters.engine.base import AuriBaseEngine


class AuriWubiEngine(AuriBaseEngine):
    """AuriType Wubi input method engine for IBus."""

    __gtype_name__ = "AuriWubiEngine"

    def get_input_schema(self) -> str:
        return "wubi"
