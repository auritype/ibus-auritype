"""Engine definitions and registry for AuriType."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from auri.infra.identity import PINYIN_ENGINE_NAME, WUBI_ENGINE_NAME
from auri.adapters.engine.pinyin import AuriPinyinEngine
from auri.adapters.engine.wubi import AuriWubiEngine

if TYPE_CHECKING:
    pass


@dataclass(frozen=True, slots=True)
class EngineSpec:
    """描述一个具体输入引擎的元信息."""

    name: str
    engine_class: type


def list_engine_descs() -> list[EngineSpec]:
    """返回当前支持的所有引擎列表.

    未来增加五笔、仓颉等引擎时，只需在此列表追加，无需改动 Application 代码。
    """
    return [
        EngineSpec(
            name=PINYIN_ENGINE_NAME,
            engine_class=AuriPinyinEngine,
        ),
        EngineSpec(
            name=WUBI_ENGINE_NAME,
            engine_class=AuriWubiEngine,
        ),
    ]
