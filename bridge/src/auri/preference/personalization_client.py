"""个性化与用户词典设置页客户端门面：统一封装单连接有界 RPC / Inbox / Portal 内存导入。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from auri.preference.user_config import (
    UserdictImportResult,
    clear_input_history,
    clear_segment_habit,
    export_userdict_file,
    forget_all_userdict_words,
    forget_userdict_word,
    import_userdict_file,
    import_userdict_text,
    mirror_path,
    queue_personalization_op,
    read_personalization_snapshot,
)

SCHEME_LABELS: dict[str, str] = {
    "full": "全拼",
    "abbr": "简拼",
    "sp": "双拼（未分键位）",
    "sp.mspy": "微软双拼",
    "sp.zrm": "自然码",
    "sp.abc": "智能ABC",
    "sp.ziguang": "紫光",
    "sp.pyjj": "拼音加加",
    "sp.xiaohe": "小鹤双拼",
    "wubi86": "五笔86",
    "wubi98": "五笔98",
}
LABEL_TO_SCHEME: dict[str, str] = {label: tag for tag, label in SCHEME_LABELS.items()}


def format_scheme_label(tag: str) -> str:
    return SCHEME_LABELS.get(tag, tag)


def parse_scheme_label(label: str) -> str:
    return LABEL_TO_SCHEME.get(label, label)


def format_epoch_ms(value: int | float | None) -> str:
    if not value:
        return "-"
    return time.strftime("%m-%d %H:%M", time.localtime(float(value) / 1000.0))


@dataclass(frozen=True)
class FormattedPersonalizationRow:
    scheme_tag: str
    scheme_label: str
    key: str
    surface: str
    count_text: str
    last_text: str
    status_text: str
    pinned: bool = False
    dismissed: bool = False


@dataclass(frozen=True)
class LearningSnapshot:
    service_status: str
    habits: tuple[FormattedPersonalizationRow, ...]
    history: tuple[FormattedPersonalizationRow, ...]


class PersonalizationPrefsClient:
    """供「词典」与「学习与偏好」页面共享的无 UI 客户端（可在后台线程安全调用）。"""

    def __init__(self, config_path: Path | None = None) -> None:
        self._config_path = config_path

    # ── 用户自定义词典 ──

    def read_userdict_words(
        self, *, code_space: str = "pinyin"
    ) -> list[tuple[str, str, int]]:
        path = mirror_path(self._config_path, code_space=code_space)
        if not path.is_file():
            return []
        rows: list[tuple[str, str, int]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            try:
                weight = int(parts[2]) if len(parts) > 2 else 0
            except ValueError:
                weight = 0
            rows.append((parts[0], parts[1], weight))
        return rows

    def add_userdict_word(
        self, pinyin: str, word: str, weight: int, *, code_space: str = "pinyin"
    ) -> UserdictImportResult:
        return self.import_userdict_text(
            f"{pinyin}\t{word}\t{weight}\n", mode="merge", code_space=code_space
        )

    def import_userdict_path(
        self, src: Path, *, mode: str = "merge", code_space: str = "pinyin"
    ) -> UserdictImportResult:
        return import_userdict_file(
            src, self._config_path, mode=mode, code_space=code_space
        )

    def import_userdict_text(
        self, text: str, *, mode: str = "merge", code_space: str = "pinyin"
    ) -> UserdictImportResult:
        return import_userdict_text(
            text, self._config_path, mode=mode, code_space=code_space
        )

    def export_userdict_path(self, dst: Path, *, code_space: str = "pinyin") -> bool:
        return export_userdict_file(dst, self._config_path, code_space=code_space)

    def read_userdict_mirror_bytes(self, *, code_space: str = "pinyin") -> bytes | None:
        src = mirror_path(self._config_path, code_space=code_space)
        if not src.is_file():
            return None
        return src.read_bytes()

    def forget_word(self, word: str, *, code_space: str = "pinyin") -> Path:
        return forget_userdict_word(word, self._config_path, code_space=code_space)

    def forget_all_words(self, words: list[str], *, code_space: str = "pinyin") -> Path:
        return forget_all_userdict_words(
            words, self._config_path, code_space=code_space
        )

    # ── 段习惯与输入历史（单连接快照；RPC 假死超时直接抛 OSError，绝不伪造空表）──

    def fetch_learning_snapshot(self) -> LearningSnapshot:
        status, raw_habits, raw_history = read_personalization_snapshot(
            self._config_path
        )

        habits = tuple(
            FormattedPersonalizationRow(
                scheme_tag=str(row["scheme"]),
                scheme_label=format_scheme_label(str(row["scheme"])),
                key=str(row["key"]),
                surface=str(row["surface"]),
                count_text=str(row["count"]),
                last_text=format_epoch_ms(row.get("last_at")),
                status_text=(
                    "已置顶"
                    if row.get("pinned")
                    else "已停止重排"
                    if row.get("state")
                    else "正常"
                ),
                pinned=bool(row.get("pinned")),
                dismissed=bool(row.get("state")),
            )
            for row in raw_habits
        )
        history = tuple(
            FormattedPersonalizationRow(
                scheme_tag=str(row["scheme"]),
                scheme_label=format_scheme_label(str(row["scheme"])),
                key=str(row["key"]),
                surface=str(row["surface"]),
                count_text=str(row["count"]),
                last_text=format_epoch_ms(row.get("last_at")),
                status_text="已停止召回" if row.get("state") else "正常",
                pinned=False,
                dismissed=bool(row.get("state")),
            )
            for row in raw_history
        )
        return LearningSnapshot(
            service_status=status,
            habits=habits,
            history=history,
        )

    def queue_op(
        self, kind: str, action: str, scheme_tag: str, key: str, surface: str
    ) -> Path:
        return queue_personalization_op(
            kind, action, scheme_tag, key, surface, self._config_path
        )

    def clear_habit(self) -> Path:
        return clear_segment_habit(self._config_path)

    def clear_history(self) -> Path:
        return clear_input_history(self._config_path)
