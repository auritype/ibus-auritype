"""Pinyin-specific IBus Engine specialization."""

from __future__ import annotations

from auri.adapters.engine.base import AuriBaseEngine


class AuriPinyinEngine(AuriBaseEngine):
    """AuriType Pinyin input method engine for IBus."""

    # 向 GObject 系统注册唯一的类名，IBus.Factory 依靠这个识别
    __gtype_name__ = "AuriPinyinEngine"

    def get_input_schema(self) -> str:
        """返回输入方案，传递给底层 libauri.so 核心会话"""
        return "pinyin"
