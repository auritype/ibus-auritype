"""续写接受率埋点：只写元数据，不写正文。

默认写入 ``$XDG_STATE_HOME/auritype/continuation-outcomes.jsonl``（缺省
``~/.local/state/auritype/...``）。每行一个事件：

- ``shown``：Ready 首次显示；
- ``committed``：用户用空格/回车确认；
- ``discarded``：被字母/Esc/焦点切换等丢弃；
- ``no_ready``：pump 终态没有 Ready（空/失败/取消/超时）。

字段只有时间、字符数、可见时长和原因，不含 preedit、候选或上下文。
设置 ``AURITYPE_CONTINUATION_TELEMETRY=0`` 可关闭；测试可用
``AURITYPE_CONTINUATION_TELEMETRY_PATH`` 重定向到临时文件。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

_ENV_ENABLED = "AURITYPE_CONTINUATION_TELEMETRY"
_ENV_PATH = "AURITYPE_CONTINUATION_TELEMETRY_PATH"


def _enabled() -> bool:
    raw = os.environ.get(_ENV_ENABLED)
    if raw is None:
        return True
    return raw.strip().lower() not in {"0", "false", "off", "no"}


def outcome_path() -> Path:
    override = os.environ.get(_ENV_PATH)
    if override:
        return Path(override)
    base = os.environ.get("XDG_STATE_HOME")
    if base:
        root = Path(base)
    else:
        root = Path.home() / ".local" / "state"
    return root / "auritype" / "continuation-outcomes.jsonl"


def record(
    event: str,
    *,
    chars: int = 0,
    duration_ms: int = 0,
    reason: str = "",
) -> None:
    """追加一条无正文的续写结果事件；任何 IO 失败都不得影响输入。"""
    if not _enabled():
        return
    try:
        path = outcome_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(
            {
                "ts_ms": int(time.time() * 1000),
                "event": event,
                "chars": max(0, int(chars)),
                "duration_ms": max(0, int(duration_ms)),
                "reason": reason,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:  # noqa: BLE001 - telemetry must never break input
        return
