"""User overlay for ~/.config/auritype/config.toml.

The setup process writes this file only. Runtime ConfigContext merges it.
This module does not talk to libauri or hold InputMode / candidates.
"""

from __future__ import annotations

import datetime
import fcntl
import json
import logging
import math
import os
import re
import socket
import tempfile
import time
import tomllib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

APP_DIR_NAME = "auritype"
USER_CONFIG_FILE_NAME = "config.toml"
USERDICT_DIR_NAME = "userdict"
INBOX_DIR_NAME = "inbox"
INBOX_REQUEST_SUFFIX = ".tsv"
MIRROR_FILENAME = "userdict.txt"
# 与 auri-lexical userdict RFC §6 同源镜像（改一处须同步 Rust）。
DEFAULT_IMPORT_WEIGHT = 100
MAX_IMPORT_LINES = 50_000
MAX_USERDICT_ENTRIES = 20_000

# Match auri-protocol DEFAULT_PAGE_SIZE（三行面板 ROW2 固定 5；不可配置）。
DEFAULT_PAGE_SIZE = 5
PAGE_SIZE_MIN = 5
PAGE_SIZE_MAX = 5

# Match auri-protocol DEFAULT_FUZZY_PAIR_KEYS (order used in the Fuzzy tab).
DEFAULT_FUZZY_PAIRS: tuple[str, ...] = (
    "zh-z",
    "ch-c",
    "sh-s",
    "n-l",
    "r-l",
    "f-h",
    "an-ang",
    "en-eng",
    "in-ing",
    "ian-iang",
    "uan-uang",
)

FUZZY_PAIR_LABELS: dict[str, str] = {
    "zh-z": "zh = z",
    "ch-c": "ch = c",
    "sh-s": "sh = s",
    "n-l": "n = l",
    "r-l": "r = l",
    "f-h": "f = h",
    "an-ang": "an = ang",
    "en-eng": "en = eng",
    "in-ing": "in = ing",
    "ian-iang": "ian = iang",
    "uan-uang": "uan = uang",
}

SCHEME_FULL_PINYIN = 0
SCHEME_SHUANGPIN = 1

# Match libpinyin double-pinyin-schema combo: 0微软 1自然码 2ABC 3紫光 4加加 5小鹤.
SHUANGPIN_MSPY = 0
SHUANGPIN_ZRM = 1
SHUANGPIN_ABC = 2
SHUANGPIN_ZIGUANG = 3
SHUANGPIN_PYJJ = 4
SHUANGPIN_XIAOHE = 5

WUBI_Z_BEHAVIOR_VALUES: tuple[str, ...] = (
    "passthrough",
    "repeat",
    "wildcard",
    "commercial",
)

SHUANGPIN_SCHEME_LABELS: tuple[tuple[int, str], ...] = (
    (SHUANGPIN_MSPY, "微软双拼"),
    (SHUANGPIN_ZRM, "自然码"),
    (SHUANGPIN_ABC, "智能ABC"),
    (SHUANGPIN_ZIGUANG, "紫光"),
    (SHUANGPIN_PYJJ, "拼音加加"),
    (SHUANGPIN_XIAOHE, "小鹤双拼"),
)

LLM_PROVIDER_DEEPSEEK = "deepseek"
LLM_PROVIDER_ALIBABA = "alibaba"
LLM_PROVIDER_OPENAI = "openai"
LLM_PROVIDER_GROK = "grok"
LLM_PROVIDER_LOCAL = "local"
LLM_PROVIDER_CUSTOM = "custom"

# (id, label, api_url, model) — convenience fills only. Engine is OpenAI-compat.
# Empty url means "do not overwrite" when the user picks this row.
LLM_PROVIDER_PRESETS: tuple[tuple[str, str, str, str], ...] = (
    (
        LLM_PROVIDER_DEEPSEEK,
        "DeepSeek",
        "https://api.deepseek.com/v1/chat/completions",
        "deepseek-chat",
    ),
    (
        LLM_PROVIDER_ALIBABA,
        "通义千问",
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "qwen-plus",
    ),
    (
        LLM_PROVIDER_OPENAI,
        "OpenAI",
        "https://api.openai.com/v1/chat/completions",
        "gpt-4o-mini",
    ),
    (
        LLM_PROVIDER_GROK,
        "Grok",
        "https://api.x.ai/v1/chat/completions",
        "grok-4.6",
    ),
    (
        LLM_PROVIDER_LOCAL,
        "本地",
        "http://127.0.0.1:11434/v1/chat/completions",
        "llama3",
    ),
    (
        LLM_PROVIDER_CUSTOM,
        "其他",
        "",
        "",
    ),
)

# [candidate.font] — presentation only（REQ-3）；键名 camelCase，与协议 Style 对齐。
FONT_SECTION = "candidate.font"
FONT_SIZE_MIN = 8.0
FONT_SIZE_MAX = 72.0
FONT_WEIGHT_MIN = 100
FONT_WEIGHT_MAX = 900
FONT_LINE_HEIGHT_MIN = 1.0
FONT_LINE_HEIGHT_MAX = 3.0
FONT_LETTER_SPACING_MIN = -2.0
FONT_LETTER_SPACING_MAX = 10.0

DEFAULT_HOTKEY_PUNCT_WIDTH = "shift+space"
DEFAULT_HOTKEY_OUTPUT_SCRIPT = "ctrl+shift+f"
# 不用 Ctrl+.：VS Code 等编辑器的快速修复。Bridge 自己匹配，不进 Runtime。
DEFAULT_HOTKEY_SYMBOL_PAD = "ctrl+semicolon"
DEFAULT_PAGE_PREV_KEYS: tuple[str, ...] = ("-",)
DEFAULT_PAGE_NEXT_KEYS: tuple[str, ...] = ("=",)


@dataclass(frozen=True)
class ShortcutAction:
    """One row in the shortcut editor. Fixed rows are display-only."""

    id: str
    label: str
    default: str
    rebindable: bool
    fixed_label: str = ""


SHORTCUT_ACTIONS: tuple[ShortcutAction, ...] = (
    ShortcutAction("input_mode", "中/英", "", False, "Shift（单击）"),
    ShortcutAction("direct_to_native", "英文回中文", "", False, "Esc"),
    ShortcutAction("cancel", "取消当前拼音", "", False, "Ctrl+C（仅组合中）"),
    ShortcutAction("page", "翻页", "", False, "PageUp / PageDown"),
    ShortcutAction("select", "选当前页候选", "", False, "数字键 1–9 / 0"),
    ShortcutAction(
        "punct_width",
        "全/半角符号",
        DEFAULT_HOTKEY_PUNCT_WIDTH,
        True,
    ),
    ShortcutAction(
        "output_script",
        "简/繁",
        DEFAULT_HOTKEY_OUTPUT_SCRIPT,
        True,
    ),
    ShortcutAction(
        "symbol_pad",
        "符号与表情面板（无拼音时）",
        DEFAULT_HOTKEY_SYMBOL_PAD,
        True,
    ),
)

SHORTCUT_BY_ID: dict[str, ShortcutAction] = {item.id: item for item in SHORTCUT_ACTIONS}

# Not shown as rebindable rows; capture still must not steal them.
RESERVED_HOTKEY_SPECS: tuple[str, ...] = ("ctrl+c",)

_MODIFIER_KEY_NAMES = frozenset(
    {
        "control_l",
        "control_r",
        "shift_l",
        "shift_r",
        "alt_l",
        "alt_r",
        "super_l",
        "super_r",
        "meta_l",
        "meta_r",
        "hyper_l",
        "hyper_r",
        "iso_level3_shift",
        "caps_lock",
        "num_lock",
        "scroll_lock",
    }
)

_KEY_CANON: dict[str, str] = {
    " ": "space",
    "space": "space",
    ".": "period",
    "period": "period",
    ",": "comma",
    "comma": "comma",
    ";": "semicolon",
    "semicolon": "semicolon",
    "-": "minus",
    "minus": "minus",
    "hyphen": "minus",
    "=": "equal",
    "equal": "equal",
    "equals": "equal",
    "/": "slash",
    "slash": "slash",
}

_KEY_LABEL: dict[str, str] = {
    "space": "Space",
    "period": ".",
    "comma": ",",
    "semicolon": ";",
    "minus": "-",
    "equal": "=",
    "slash": "/",
}

_MOD_ORDER = ("ctrl", "alt", "shift", "super")
_MOD_LABEL = {
    "ctrl": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "super": "Super",
}


@dataclass
class CandidateFont:
    """候选面板字体（REQ-3）；不进 CoreConfig / C-ABI。"""

    family: str = ""
    size: float = 16.0
    weight: int = 400
    italic: bool = False
    line_height: float = 1.2
    letter_spacing: float = 0.0
    # 协议色 `0xRRGGBBAA`；None = 跟随系统深浅色。
    color: int | None = None
    fallback: list[str] = field(default_factory=list)
    scale_with_system: bool = True


@dataclass
class Prefs:
    output_script: int = 0
    punct_width: int = 1
    page_size: int = DEFAULT_PAGE_SIZE
    font: CandidateFont = field(default_factory=CandidateFont)
    user_learning_enabled: bool = True
    page_prev_keys: list[str] = field(
        default_factory=lambda: list(DEFAULT_PAGE_PREV_KEYS)
    )
    page_next_keys: list[str] = field(
        default_factory=lambda: list(DEFAULT_PAGE_NEXT_KEYS)
    )
    init_chinese: bool = True
    input_scheme: int = SCHEME_FULL_PINYIN
    wubi_variant: int = 86
    wubi_auto_commit_unique: bool = True
    wubi_top_commit_on_overflow: bool = True
    wubi_select_keys_enabled: bool = True
    wubi_z_behavior: str = "commercial"
    shuangpin_scheme: int = SHUANGPIN_MSPY
    shuangpin_show_raw: bool = False
    fuzzy_enabled: bool = True
    fuzzy_pairs: list[str] = field(default_factory=lambda: list(DEFAULT_FUZZY_PAIRS))
    correction_enabled: bool = False
    llm_enabled: bool = False
    llm_provider: str = LLM_PROVIDER_DEEPSEEK
    llm_api_url: str = LLM_PROVIDER_PRESETS[0][2]
    llm_model: str = LLM_PROVIDER_PRESETS[0][3]
    continuation_enabled: bool = False
    continuation_idle_trigger_ms: int = 300
    continuation_min_ghost_confidence: float = 0.6
    continuation_stream: bool = True
    continuation_anonymize_context: bool = True
    prefer_local: bool = True
    hotkey_punct_width: str = DEFAULT_HOTKEY_PUNCT_WIDTH
    hotkey_output_script: str = DEFAULT_HOTKEY_OUTPUT_SCRIPT
    hotkey_symbol_pad: str = DEFAULT_HOTKEY_SYMBOL_PAD


def user_config_path() -> Path:
    override = os.environ.get("AURI_CONFIG_PATH")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / APP_DIR_NAME / USER_CONFIG_FILE_NAME
    return Path.home() / ".config" / APP_DIR_NAME / USER_CONFIG_FILE_NAME


def _safe_load_toml_tables(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return loads_toml_tables(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


USERDICT_CODE_SPACES = ("pinyin", "wubi86", "wubi98")


def _userdict_code_space(code_space: str | None) -> str:
    if code_space in USERDICT_CODE_SPACES:
        return code_space
    return "pinyin"


def userdict_root(config_path: Path | None = None) -> Path:
    """User-dictionary root. Matches ConfigContext ProfilePaths + [userdict].path."""
    target = config_path or user_config_path()
    table = _safe_load_toml_tables(target)
    configured = (table.get("userdict") or {}).get("path")
    if isinstance(configured, str) and configured.strip():
        return Path(configured.strip())
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / APP_DIR_NAME / USERDICT_DIR_NAME
    return Path.home() / ".local" / "share" / APP_DIR_NAME / USERDICT_DIR_NAME


def userdict_dir(config_path: Path | None = None, *, code_space: str = "pinyin") -> Path:
    """One code-space partition under the user-dictionary root."""
    return userdict_root(config_path) / _userdict_code_space(code_space)


def inbox_dir(config_path: Path | None = None, *, code_space: str = "pinyin") -> Path:
    """请求队列目录：每个导入/遗忘请求一个 `<id>.tsv`。"""
    return userdict_dir(config_path, code_space=code_space) / INBOX_DIR_NAME


def mirror_path(config_path: Path | None = None, *, code_space: str = "pinyin") -> Path:
    return userdict_dir(config_path, code_space=code_space) / MIRROR_FILENAME


SEGMENT_HABIT_DIR_NAME = "segment_habit"
SEGMENT_HABIT_FILENAME = "habit.bin"
SEGMENT_HABIT_LEGACY_JSON = "habit.json"
INPUT_HISTORY_DIR_NAME = "input_history"
INPUT_HISTORY_FILENAME = "history.bin"
PERSONALIZATION_INBOX_DIR_NAME = "inbox"
PERSONALIZATIOND_BINARY = Path("/usr/libexec/auritype-personalizationd")


def segment_habit_dir(config_path: Path | None = None) -> Path:
    """Segment-habit directory. Matches ProfilePaths + [segment_habit].path."""
    target = config_path or user_config_path()
    table = _safe_load_toml_tables(target)
    configured = (table.get("segment_habit") or {}).get("path")
    if isinstance(configured, str) and configured.strip():
        return Path(configured.strip())
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / APP_DIR_NAME / SEGMENT_HABIT_DIR_NAME
    return Path.home() / ".local" / "share" / APP_DIR_NAME / SEGMENT_HABIT_DIR_NAME


def restrict_private_data_dir(directory: Path) -> None:
    """用户私有数据目录只属于当前用户（0700）。失败不致命。"""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
    except OSError:
        pass


# Clear RPC 结果三分：ack=权威已清；offline=无 daemon；uncertain=连上了但未确认 ack。
PersonalizationClearOutcome = Literal["ack", "offline", "uncertain"]
_PERSONALIZATION_RPC_TIMEOUT_S = 2.0
_MAX_RPC_LINE_BYTES = 4 * 1024 * 1024
_MAX_CORRUPT_BACKUPS = 5


def _discard_personalization_inbox(directory: Path) -> None:
    inbox = directory / PERSONALIZATION_INBOX_DIR_NAME
    if not inbox.is_dir():
        return
    try:
        for child in inbox.iterdir():
            if child.is_file():
                child.unlink()
    except OSError:
        pass


def _unlink_personalization_files(directory: Path, filenames: tuple[str, ...]) -> None:
    """仅 HardOffline：prefs 可删盘。daemon 在线时禁止（防与 flush 抢盘）。"""
    for name in filenames:
        path = directory / name
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def _clear_personalization_store(
    kind: str,
    directory: Path,
    filenames: tuple[str, ...],
    config_path: Path | None = None,
) -> Path:
    """清空 history/habit 的 prefs 编排入口。

    职责边界::

        daemon 内存+.bin   权威；仅 Clear RPC → clear_and_persist
        prefs List         读 daemon List；ack 后立即为空
        引擎 RO 快照       读 .bin；config mtime 变化后于读路径 reload_from_disk
        inbox              offline/uncertain 的延迟 clear；ack 后不得再入队

    结果三分（进程安全）::

        ack        → 只 touch config（不 unlink、不 inbox）
        offline    → unlink + inbox clear + touch（真无 daemon）
        uncertain  → 只 inbox clear + touch（曾接触 daemon；禁止 unlink，
                     避免 ack 丢失后二次清掉新 Record / 与 flush 抢盘）
    """
    if kind not in ("history", "habit"):
        raise ValueError("kind must be 'history' or 'habit'")
    if not filenames:
        raise ValueError("filenames must be non-empty")
    primary = directory / filenames[0]
    outcome = _rpc_clear_personalization(kind, config_path)
    if outcome == "ack":
        _touch_user_config(config_path)
        return primary
    if outcome == "offline":
        _unlink_personalization_files(directory, filenames)
        _discard_personalization_inbox(directory)
        restrict_private_data_dir(directory)
        _queue_personalization_clear(kind, config_path)
        return primary
    # uncertain：不碰 .bin，只投递 inbox clear 并唤醒引擎/daemon drain。
    _queue_personalization_clear(kind, config_path)
    return primary


def clear_segment_habit(config_path: Path | None = None) -> Path:
    """清空段习惯（见 ``_clear_personalization_store``）。"""
    return _clear_personalization_store(
        "habit",
        segment_habit_dir(config_path),
        (
            SEGMENT_HABIT_FILENAME,
            f"{SEGMENT_HABIT_FILENAME}.tmp",
            "habit.bin.tmp",
            SEGMENT_HABIT_LEGACY_JSON,
            f"{SEGMENT_HABIT_LEGACY_JSON}.tmp",
        ),
        config_path,
    )


def input_history_dir(config_path: Path | None = None) -> Path:
    """Input-history directory. Matches ProfilePaths + [input_history].path."""
    target = config_path or user_config_path()
    table = _safe_load_toml_tables(target)
    configured = (table.get("input_history") or {}).get("path")
    if isinstance(configured, str) and configured.strip():
        return Path(configured.strip())
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / APP_DIR_NAME / INPUT_HISTORY_DIR_NAME
    return Path.home() / ".local" / "share" / APP_DIR_NAME / INPUT_HISTORY_DIR_NAME


def clear_input_history(config_path: Path | None = None) -> Path:
    """清空输入历史（见 ``_clear_personalization_store``）。"""
    return _clear_personalization_store(
        "history",
        input_history_dir(config_path),
        (
            INPUT_HISTORY_FILENAME,
            f"{INPUT_HISTORY_FILENAME}.tmp",
            "history.bin.tmp",
            "history.tsv",
        ),
        config_path,
    )


def personalization_socket_path() -> Path:
    """与引擎/launcher 同源：优先 ``AURITYPE_PERSONALIZATION_SOCKET``。"""
    override = (os.environ.get("AURITYPE_PERSONALIZATION_SOCKET") or "").strip()
    if override:
        return Path(override)
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        runtime = f"/run/user/{os.getuid()}"
    return Path(runtime) / "auritype" / "personalization.sock"


def personalization_service_status() -> str:
    """Return active | missing | local.

    active  = socket 可连接；
    missing = 已安装 daemon 但 socket 不可用（引擎会只读降级）；
    local   = 未安装 daemon，使用旧进程内 writer。
    """
    sock = personalization_socket_path()
    if sock.exists():
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(0.15)
                client.connect(str(sock))
            return "active"
        except OSError:
            pass
    if PERSONALIZATIOND_BINARY.is_file():
        return "missing"
    return "local"


def _read_rpc_json(stream: Any) -> dict[str, Any]:
    raw = stream.readline(_MAX_RPC_LINE_BYTES + 1)
    if not raw:
        raise ConnectionError("personalizationd closed socket before newline")
    if len(raw) > _MAX_RPC_LINE_BYTES:
        raise ValueError("personalizationd RPC line exceeded 4 MiB limit")
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("personalizationd RPC message must be a JSON object")
    return parsed


@contextmanager
def _personalization_rpc_session(
    config_path: Path | None = None,
) -> Iterator[Any]:
    """Connect + hello；成功 yield binary stream。关闭 stream 即关 socket。"""
    sock = personalization_socket_path()
    if not sock.exists():
        raise FileNotFoundError(str(sock))
    history_dir = str(input_history_dir(config_path))
    habit_dir = str(segment_habit_dir(config_path))
    client_id = f"settings-{os.getpid()}"
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stream = None
    try:
        client.settimeout(_PERSONALIZATION_RPC_TIMEOUT_S)
        client.connect(str(sock))
        stream = client.makefile("rwb", buffering=0)
        hello = {
            "op": "hello",
            "protocol_version": 1,
            "client_id": client_id,
            "history_dir": history_dir,
            "habit_dir": habit_dir,
        }
        stream.write((json.dumps(hello, ensure_ascii=False) + "\n").encode("utf-8"))
        response = _read_rpc_json(stream)
        if response.get("result") != "hello":
            raise ConnectionError(f"personalization hello failed: {response!r}")
        yield stream
    finally:
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
        else:
            try:
                client.close()
            except OSError:
                pass


def _rpc_clear_personalization(
    kind: str, config_path: Path | None = None
) -> PersonalizationClearOutcome:
    """对 personalizationd 发 Clear。返回 ack / offline / uncertain。"""
    if kind not in ("history", "habit"):
        raise ValueError("kind must be 'history' or 'habit'")
    sock = personalization_socket_path()
    if not sock.exists():
        return "offline"
    try:
        with _personalization_rpc_session(config_path) as stream:
            stream.write(
                (
                    json.dumps({"op": "clear", "target": kind}, ensure_ascii=False)
                    + "\n"
                ).encode("utf-8")
            )
            response = _read_rpc_json(stream)
            if response.get("result") == "ack":
                return "ack"
            logger.info(
                "personalization clear non-ack kind=%s response=%r",
                kind,
                response,
            )
            return "uncertain"
    except FileNotFoundError:
        return "offline"
    except (OSError, ValueError, json.JSONDecodeError, ConnectionError) as exc:
        # 已见到 socket / 或会话中途失败：可能 Clear 已执行但 ack 丢失。
        logger.info("personalization clear uncertain kind=%s err=%s", kind, exc)
        return "uncertain"


def _personalization_list_on_stream(stream: Any, kind: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        request = {
            "op": "list",
            "target": kind,
            "offset": offset,
            "limit": 1000,
        }
        stream.write((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
        response = _read_rpc_json(stream)
        if response.get("result") != "entries":
            raise ConnectionError(f"unexpected list response for {kind}: {response!r}")
        page = response.get("rows") or []
        rows.extend(page)
        total = int(response.get("total") or 0)
        offset += len(page)
        if not page or offset >= total or offset >= 20_000:
            return rows


def _personalization_list(
    kind: str, config_path: Path | None = None
) -> list[dict[str, Any]]:
    """Read one store via the daemon; no persistent mirror file is involved."""
    if kind not in ("history", "habit"):
        raise ValueError("kind must be 'history' or 'habit'")
    try:
        with _personalization_rpc_session(config_path) as stream:
            return _personalization_list_on_stream(stream, kind)
    except (
        OSError,
        ValueError,
        json.JSONDecodeError,
        ConnectionError,
        FileNotFoundError,
    ):
        return []


def read_personalization_snapshot(
    config_path: Path | None = None,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """单次 RPC 连接完成握手与段习惯/历史双表读取；socket 在线但超时/假死时显式抛错。"""
    sock = personalization_socket_path()
    if not sock.exists():
        status = "missing" if PERSONALIZATIOND_BINARY.is_file() else "local"
        return status, [], []
    try:
        with _personalization_rpc_session(config_path) as stream:
            habits = _personalization_list_on_stream(stream, "habit")
            history = _personalization_list_on_stream(stream, "history")
            return "active", habits, history
    except FileNotFoundError:
        status = "missing" if PERSONALIZATIOND_BINARY.is_file() else "local"
        return status, [], []
    except (OSError, ValueError, json.JSONDecodeError, ConnectionError) as exc:
        raise OSError(f"个性化守护进程响应超时或异常：{exc}") from exc


def _escape_tsv(raw: str) -> str:
    return (
        raw.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def read_history_entries(config_path: Path | None = None) -> list[dict[str, Any]]:
    """Read history rows from the daemon on demand; no persistent mirror."""
    return _personalization_list("history", config_path)


def read_habit_entries(config_path: Path | None = None) -> list[dict[str, Any]]:
    """Read habit rows from the daemon on demand; no persistent mirror."""
    return _personalization_list("habit", config_path)


def personalization_inbox_dir(kind: str, config_path: Path | None = None) -> Path:
    if kind == "history":
        directory = input_history_dir(config_path)
    elif kind == "habit":
        directory = segment_habit_dir(config_path)
    else:
        raise ValueError("kind must be 'history' or 'habit'")
    return directory / PERSONALIZATION_INBOX_DIR_NAME


def queue_personalization_op(
    kind: str,
    action: str,
    scheme: str,
    key: str,
    surface: str,
    config_path: Path | None = None,
) -> Path:
    """Queue dismiss/forget for one history/habit entry; engine drains on config reload."""
    if action not in ("dismiss", "forget", "pin", "unpin"):
        raise ValueError("action must be 'dismiss', 'forget', 'pin', or 'unpin'")
    if action in ("pin", "unpin") and kind != "habit":
        raise ValueError("pin/unpin only apply to habit")
    if scheme not in (
        "full",
        "abbr",
        "sp",
        "sp.mspy",
        "sp.zrm",
        "sp.abc",
        "sp.ziguang",
        "sp.pyjj",
        "sp.xiaohe",
        "wubi86",
        "wubi98",
    ):
        raise ValueError("unknown scheme")
    if not key or not surface:
        raise ValueError("key/surface must be non-empty")
    return _queue_personalization_line(
        kind,
        f"{action}\t{scheme}\t{_escape_tsv(key)}\t{_escape_tsv(surface)}\n",
        config_path,
    )


def _queue_personalization_clear(kind: str, config_path: Path | None = None) -> Path:
    """inbox ``clear`` + 触碰 config（offline / uncertain 兜底）。

    ack 路径不调用。消费方：本地 writer DrainInbox，或 daemon 启动/DrainInbox。
    """
    if kind not in ("history", "habit"):
        raise ValueError("kind must be 'history' or 'habit'")
    return _queue_personalization_line(kind, "clear\n", config_path)


def resolve_config_target(path: Path) -> Path:
    """跟随最多 16 跳软链解析真实文件目标路径（支持 Stow/Chezmoi/Nix dotfiles 软链不破坏原链）。"""
    current = Path(path)
    for _ in range(16):
        if not current.is_symlink():
            return current
        raw_target = Path(os.readlink(current))
        if raw_target.is_absolute():
            current = raw_target
        else:
            current = current.parent / raw_target
    raise OSError(f"Too many levels of symbolic links: {path}")


def file_stat_signature(path: Path) -> tuple[int, int, int, int] | None:
    """返回文件 ``(st_dev, st_ino, st_mtime_ns, st_size)`` 指纹；不存在或不可读返回 ``None``。"""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def _queue_personalization_line(
    kind: str, line: str, config_path: Path | None = None
) -> Path:
    inbox = personalization_inbox_dir(kind, config_path)
    inbox.mkdir(parents=True, exist_ok=True)
    restrict_private_data_dir(inbox.parent)
    restrict_private_data_dir(inbox)
    name = f"{time.time_ns():020d}-{os.getpid()}-{os.urandom(4).hex()}{INBOX_REQUEST_SUFFIX}"
    dest = inbox / name
    atomic_write_text(dest, line)
    restrict_private_data_dir(inbox)
    _touch_user_config(config_path)
    return dest


def _touch_user_config(config_path: Path | None = None) -> None:
    """Bump config mtime_ns（带锁且严格单调递增），唤醒引擎 IBusConfigMonitor 与 mtime 检查。"""
    raw_cfg = config_path or user_config_path()
    cfg = resolve_config_target(raw_cfg)
    cfg.parent.mkdir(parents=True, exist_ok=True)
    with config_file_lock(cfg):
        if cfg.is_file():
            try:
                cur_ns = cfg.stat().st_mtime_ns
            except OSError:
                cur_ns = 0
            next_ns = max(time.time_ns(), cur_ns + 1)
            os.utime(cfg, ns=(next_ns, next_ns))
        else:
            atomic_write_text(cfg, "")


def overlay_watch_matches(paths: list[str | None], filename: str) -> bool:
    """True when a directory-watch event names the overlay file (not a temp)."""
    for raw in paths:
        if raw and Path(raw).name == filename:
            return True
    return False


def atomic_write_text(path: Path, text: str) -> tuple[int, int, int, int]:
    """Atomic overwrite via 0600 temp + rename; preserves symlinks and returns exact fstat signature."""
    dest = resolve_config_target(Path(path))
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest.name}.",
        suffix=".tmp",
        dir=str(dest.parent),
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
            st = os.fstat(handle.fileno())
            sig = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
        os.replace(tmp, dest)
        try:
            dir_fd = os.open(dest.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
        return sig
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


@contextmanager
def config_file_lock(path: Path):
    target = resolve_config_target(Path(path))
    lock_path = target.with_name(f"{target.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


@dataclass(frozen=True)
class UserdictParseReport:
    """RFC §6.5 预解析计数（设置进程；引擎 drain 语义对齐）。"""

    accepted: int = 0
    skipped: int = 0
    unread_cap: int = 0
    forget_ops: int = 0
    replace: bool = False


@dataclass(frozen=True)
class UserdictImportResult:
    """导入提交结果：文件级成功后带计数；淘汰数引擎侧二期。"""

    inbox: Path
    report: UserdictParseReport

    def summary_zh(self) -> str:
        r = self.report
        if r.replace:
            parts = [
                f"替换导入：已提交 {r.accepted} 条，引擎应用后会先清空现有用户词条"
            ]
        else:
            parts = [f"已提交 {r.accepted} 条到引擎收件箱"]
        if r.forget_ops and not r.replace:
            parts.append(f"永久遗忘指令 {r.forget_ops} 条")
        elif r.forget_ops and r.replace:
            parts.append(f"文件含 {r.forget_ops} 条 #@forget（替换模式下忽略）")
        if r.skipped:
            parts.append(f"跳过非法行 {r.skipped}")
        if r.unread_cap:
            parts.append(f"因单次上限 {MAX_IMPORT_LINES} 未读 {r.unread_cap} 行")
        if r.replace:
            parts.append(
                f"引擎应用后词条总数不超过 {MAX_USERDICT_ENTRIES}；"
                "替换导入按文件内容重建，不累加旧权重；"
                "若已满可能淘汰低权重条，请稍后点「刷新」核对"
            )
        else:
            parts.append(
                f"引擎应用后词条总数不超过 {MAX_USERDICT_ENTRIES}；"
                "同一词条重复导入会累加权重；"
                "若已满可能淘汰低权重条，请稍后点「刷新」核对"
            )
        return "；".join(parts) + "。"


def parse_userdict_report(text: str) -> UserdictParseReport:
    """镜像 runtime `parse_userdict_report`（RFC §6.2–6.4）。"""
    if text.startswith("\ufeff"):
        text = text[1:]
    accepted = skipped = unread_cap = forget_ops = 0
    replace = False
    capped = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line == "#@replace":
            replace = True
            continue
        if line.startswith("#@forget\t"):
            word = line.split("\t", 1)[1].strip() if "\t" in line else ""
            if word and "\t" not in word and "\n" not in word and "\r" not in word:
                forget_ops += 1
            else:
                skipped += 1
            continue
        if line.startswith("#"):
            continue
        if capped or accepted >= MAX_IMPORT_LINES:
            capped = True
            unread_cap += 1
            continue
        if _parse_userdict_line(line) is None:
            skipped += 1
        else:
            accepted += 1
    return UserdictParseReport(
        accepted=accepted,
        skipped=skipped,
        unread_cap=unread_cap,
        forget_ops=forget_ops,
        replace=replace,
    )


def _parse_userdict_line(line: str) -> tuple[str, str, int] | None:
    if "\t" in line:
        parts = line.split("\t")
        pinyin_raw = (parts[0] if parts else "").strip()
        text_raw = (parts[1] if len(parts) > 1 else "").strip()
        weight_raw = parts[2].strip() if len(parts) > 2 else None
    else:
        bits = line.split(None, 1)
        pinyin_raw = bits[0].strip() if bits else ""
        text_raw = bits[1].strip() if len(bits) > 1 else ""
        weight_raw = None
    if not pinyin_raw or not text_raw:
        return None
    if "\0" in text_raw or "\ufffd" in text_raw:
        return None
    pinyin = pinyin_raw.lower()
    if not all(c.isascii() and (c.islower() or c == "'") for c in pinyin):
        return None
    if len(pinyin.encode("utf-8")) > 65535 or len(text_raw.encode("utf-8")) > 65535:
        return None
    if weight_raw is None:
        weight = DEFAULT_IMPORT_WEIGHT
    else:
        try:
            weight = int(weight_raw, 10)
        except ValueError:
            return None
        if weight < 0 or weight > 0xFFFFFFFF:
            return None
    return pinyin, text_raw, weight


def import_userdict_text(
    text: str,
    config_path: Path | None = None,
    mode: str = "merge",
    *,
    code_space: str = "pinyin",
) -> UserdictImportResult:
    """直接预解析内存 UTF-8 词表文本并写入请求队列（无需 /tmp 临时文件中转）。"""
    if mode not in {"merge", "replace"}:
        raise ValueError(f"unknown import mode: {mode}")
    report = parse_userdict_report(text)
    if report.replace and mode != "replace":
        raise ValueError("文件含 #@replace；请使用「替换导入…」")
    if report.accepted == 0 and report.forget_ops == 0:
        raise ValueError(
            f"没有可导入的词条（跳过非法行 {report.skipped}"
            + (f"，行帽未读 {report.unread_cap}" if report.unread_cap else "")
            + "）"
        )
    if mode == "replace" and report.accepted == 0:
        raise ValueError("替换导入没有有效词条；替换不会清空词典")
    payload = text
    if mode == "replace" and not report.replace:
        payload = "#@replace\n" + text
        report = UserdictParseReport(
            accepted=report.accepted,
            skipped=report.skipped,
            unread_cap=report.unread_cap,
            forget_ops=report.forget_ops,
            replace=True,
        )
    inbox = queue_userdict_payload(payload, config_path, code_space=code_space)
    return UserdictImportResult(inbox=inbox, report=report)


def import_userdict_file(
    src: Path,
    config_path: Path | None = None,
    mode: str = "merge",
    *,
    code_space: str = "pinyin",
) -> UserdictImportResult:
    """预解析后写入请求队列并触碰配置。返回 §6.5 计数（非引擎最终淘汰数）。

    `mode="merge"`：增量合并，同键权重累加。
    `mode="replace"`：替换导入，引擎先清空现有用户词条，再写入文件内容。
    文件级失败抛 `OSError` / `UnicodeError`；无可提交内容抛 `ValueError`。
    """
    if mode not in {"merge", "replace"}:
        raise ValueError(f"unknown import mode: {mode}")
    try:
        text = src.read_text(encoding="utf-8")
    except UnicodeError as exc:
        raise OSError(f"不是可恢复的 UTF-8 文本：{exc}") from exc
    return import_userdict_text(text, config_path, mode=mode, code_space=code_space)


def forget_userdict_word(
    word: str, config_path: Path | None = None, *, code_space: str = "pinyin"
) -> Path:
    """Queue an immediate permanent deletion from the active user dictionary."""
    if not word or "\t" in word or "\n" in word or "\r" in word:
        raise ValueError("word must be a single non-empty line")
    return queue_userdict_payload(
        f"#@forget\t{word}\n", config_path, code_space=code_space
    )


def forget_all_userdict_words(
    words, config_path: Path | None = None, *, code_space: str = "pinyin"
) -> Path:
    """Queue permanent deletion for every given word in a single inbox payload.

    清空用户自定义词典词条：一次原子写入，避免逐词 N 次
    touch 配置触发 N 次引擎重载。
    """
    lines = []
    for word in words:
        if not word or "\t" in word or "\n" in word or "\r" in word:
            continue
        lines.append(f"#@forget\t{word}\n")
    if not lines:
        raise ValueError("no words to forget")
    return queue_userdict_payload("".join(lines), config_path, code_space=code_space)


def queue_userdict_payload(
    payload: str, config_path: Path | None = None, *, code_space: str = "pinyin"
) -> Path:
    """Queue a user dictionary operation and trigger the engine's config watcher.

    每个请求写入 `inbox/<时间>-<pid>-<随机>.tsv`，引擎按文件名排序消费。
    单文件覆盖问题由目录队列消除；请求提交后由引擎删除。
    """
    directory = inbox_dir(config_path, code_space=code_space)
    restrict_private_data_dir(directory.parent)
    restrict_private_data_dir(directory)
    name = f"{time.time_ns():020d}-{os.getpid()}-{os.urandom(4).hex()}{INBOX_REQUEST_SUFFIX}"
    dest = directory / name
    atomic_write_text(dest, payload)
    # 请求文件由 mkstemp 建成 0600；目录确保为 0700。
    restrict_private_data_dir(dest.parent)
    _touch_user_config(config_path)
    return dest


def export_userdict_file(
    dst: Path, config_path: Path | None = None, *, code_space: str = "pinyin"
) -> bool:
    """Copy the engine-written text mirror. False if no words have been flushed yet."""
    src = mirror_path(config_path, code_space=code_space)
    if not src.is_file():
        return False
    dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return True


def backup_corrupt_config(path: Path, reason: str) -> Path | None:
    """把损坏的配置以 0600 权限备份为 ``config.toml.corrupt.<stamp>``（最多保留最近 5 份）。"""
    if not path.is_file():
        return None
    stamp = f"{time.strftime('%Y%m%d%H%M%S')}-{os.getpid()}-{time.time_ns() % 1_000_000_000:09d}"
    dest = path.with_name(f"{path.name}.corrupt.{stamp}")
    try:
        raw = path.read_bytes()
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{dest.name}.",
            suffix=".tmp",
            dir=str(dest.parent),
        )
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        backups = sorted(
            dest.parent.glob(f"{path.name}.corrupt.*"),
            key=lambda p: p.stat().st_mtime_ns if p.exists() else 0,
        )
        for stale in backups[:-_MAX_CORRUPT_BACKUPS]:
            stale.unlink(missing_ok=True)
        logger.warning("backed up corrupt config to %s (%s)", dest, reason)
        return dest
    except OSError:
        logger.exception("failed to back up corrupt config %s", path)
        return None


def load_prefs(path: Path | None = None) -> Prefs:
    target = path or user_config_path()
    prefs = Prefs()
    if not target.is_file():
        return prefs
    try:
        text = target.read_text(encoding="utf-8")
        table = loads_toml_tables(text)
    except Exception as exc:  # noqa: BLE001 — 损坏配置不得拖垮设置/引擎
        backup_corrupt_config(target, str(exc))
        return prefs
    ui = table.get("ui") or {}
    pinyin = table.get("pinyin") or {}
    wubi = table.get("wubi") or {}
    llm = table.get("llm") or {}
    userdict_section = table.get("userdict") or {}
    prefs.user_learning_enabled = _as_bool(
        userdict_section.get("learning_enabled"), prefs.user_learning_enabled
    )
    prefs.output_script = _as_int(ui.get("output_script"), prefs.output_script)
    prefs.punct_width = _as_int(ui.get("punct_width"), prefs.punct_width)
    # 三行面板：ROW2 固定 5；忽略遗留 page_size。
    prefs.page_size = DEFAULT_PAGE_SIZE
    _ = ui.get("page_size")

    if "page_prev_keys" in ui:
        prefs.page_prev_keys = _as_str_list(ui.get("page_prev_keys"))
    if "page_next_keys" in ui:
        prefs.page_next_keys = _as_str_list(ui.get("page_next_keys"))
    if "init_chinese" in ui:
        prefs.init_chinese = _as_bool(ui.get("init_chinese"), prefs.init_chinese)
    scheme = _as_int(pinyin.get("scheme"), prefs.input_scheme)
    prefs.input_scheme = (
        SCHEME_SHUANGPIN if scheme == SCHEME_SHUANGPIN else SCHEME_FULL_PINYIN
    )
    if "shuangpin_scheme" in pinyin:
        prefs.shuangpin_scheme = _clamp_shuangpin_scheme(
            _as_int(pinyin.get("shuangpin_scheme"), prefs.shuangpin_scheme)
        )
    if "variant" in wubi:
        variant = _as_int(wubi.get("variant"), prefs.wubi_variant)
        prefs.wubi_variant = 98 if variant == 98 else 86
    if "auto_commit_unique" in wubi:
        prefs.wubi_auto_commit_unique = _as_bool(
            wubi.get("auto_commit_unique"), prefs.wubi_auto_commit_unique
        )
    if "top_commit_on_overflow" in wubi:
        prefs.wubi_top_commit_on_overflow = _as_bool(
            wubi.get("top_commit_on_overflow"), prefs.wubi_top_commit_on_overflow
        )
    if "select_keys_enabled" in wubi:
        prefs.wubi_select_keys_enabled = _as_bool(
            wubi.get("select_keys_enabled"), prefs.wubi_select_keys_enabled
        )
    if "z_behavior" in wubi:
        prefs.wubi_z_behavior = _clamp_z_behavior(
            wubi.get("z_behavior"), prefs.wubi_z_behavior
        )
    if "show_raw" in pinyin:
        prefs.shuangpin_show_raw = _as_bool(
            pinyin.get("show_raw"), prefs.shuangpin_show_raw
        )
    if "fuzzy_enabled" in pinyin:
        prefs.fuzzy_enabled = _as_bool(pinyin.get("fuzzy_enabled"), prefs.fuzzy_enabled)
    if "fuzzy_pairs" in pinyin:
        prefs.fuzzy_pairs = _as_str_list(pinyin.get("fuzzy_pairs"))
    if "correction_enabled" in pinyin:
        prefs.correction_enabled = _as_bool(
            pinyin.get("correction_enabled"), prefs.correction_enabled
        )
    if "enabled" in llm:
        prefs.llm_enabled = _as_bool(llm.get("enabled"), prefs.llm_enabled)
    if "provider" in llm:
        prefs.llm_provider = _normalize_llm_provider(str(llm.get("provider") or ""))
        preset = apply_llm_preset(prefs.llm_provider)
        if preset is not None:
            url, model = preset
            if "api_url" not in llm:
                prefs.llm_api_url = url
            if "model" not in llm:
                prefs.llm_model = model
    if "api_url" in llm:
        prefs.llm_api_url = str(llm.get("api_url") or "").strip()
    if "model" in llm:
        prefs.llm_model = str(llm.get("model") or "").strip()
    cont = table.get("continuation") or {}
    if "enabled" in cont:
        prefs.continuation_enabled = _as_bool(
            cont.get("enabled"), prefs.continuation_enabled
        )
    if "idle_trigger_ms" in cont:
        prefs.continuation_idle_trigger_ms = max(
            0,
            min(
                2000,
                _as_int(
                    cont.get("idle_trigger_ms"), prefs.continuation_idle_trigger_ms
                ),
            ),
        )
    if "min_ghost_confidence" in cont:
        prefs.continuation_min_ghost_confidence = _clamp_unit_float(
            _as_float(
                cont.get("min_ghost_confidence"),
                prefs.continuation_min_ghost_confidence,
            )
        )
    if "stream" in cont:
        prefs.continuation_stream = _as_bool(
            cont.get("stream"), prefs.continuation_stream
        )
    if "anonymize_context" in cont:
        prefs.continuation_anonymize_context = _as_bool(
            cont.get("anonymize_context"), prefs.continuation_anonymize_context
        )
    fallback = table.get("fallback") or {}
    if "prefer_local" in fallback:
        prefs.prefer_local = _as_bool(fallback.get("prefer_local"), prefs.prefer_local)
    hotkeys = table.get("hotkeys") or {}
    if "punct_width" in hotkeys:
        prefs.hotkey_punct_width = _as_hotkey_str(hotkeys.get("punct_width"))
    if "output_script" in hotkeys:
        prefs.hotkey_output_script = _as_hotkey_str(hotkeys.get("output_script"))
    if "symbol_pad" in hotkeys:
        prefs.hotkey_symbol_pad = _as_hotkey_str(hotkeys.get("symbol_pad"))
    font_section = table.get(FONT_SECTION) or {}
    if isinstance(font_section, dict) and font_section:
        prefs.font = _load_candidate_font(font_section)
    return prefs


ALL_PREFS_FIELDS: frozenset[str] = frozenset(
    {
        "output_script",
        "punct_width",
        "page_prev_keys",
        "page_next_keys",
        "init_chinese",
        "user_learning_enabled",
        "input_scheme",
        "wubi_variant",
        "wubi_auto_commit_unique",
        "wubi_top_commit_on_overflow",
        "wubi_select_keys_enabled",
        "wubi_z_behavior",
        "shuangpin_scheme",
        "shuangpin_show_raw",
        "fuzzy_enabled",
        "fuzzy_pairs",
        "correction_enabled",
        "llm_enabled",
        "llm_provider",
        "llm_api_url",
        "llm_model",
        "continuation_enabled",
        "continuation_idle_trigger_ms",
        "continuation_min_ghost_confidence",
        "continuation_stream",
        "continuation_anonymize_context",
        "prefer_local",
        "hotkey_punct_width",
        "hotkey_output_script",
        "hotkey_symbol_pad",
        "font",
    }
)


def save_prefs(prefs: Prefs, path: Path | None = None) -> Path:
    raw_target = path or user_config_path()
    target = resolve_config_target(raw_target)
    with config_file_lock(target):
        _save_prefs_patch_unlocked(prefs, target, ALL_PREFS_FIELDS, clean_retired=True)
    return raw_target


def save_prefs_patch_with_stat(
    prefs: Prefs, dirty_fields: Iterable[str], path: Path | None = None
) -> tuple[Path, tuple[int, int, int, int] | None]:
    """在持有 config_file_lock 期间完成增量写回并返回本次写出的精确 fstat 指纹（消除锁后采样竞态）。"""
    raw_target = path or user_config_path()
    target = resolve_config_target(raw_target)
    dirty = frozenset(dirty_fields)
    unknown = dirty - ALL_PREFS_FIELDS
    if unknown:
        raise ValueError(f"unknown Prefs fields: {sorted(unknown)}")
    if not dirty:
        return raw_target, file_stat_signature(raw_target)
    with config_file_lock(target):
        sig = _save_prefs_patch_unlocked(prefs, target, dirty, clean_retired=False)
    return raw_target, sig


def save_prefs_patch(
    prefs: Prefs, dirty_fields: Iterable[str], path: Path | None = None
) -> Path:
    """增量写回指定的脏字段集合，保留外部写者（如 Rust 会话切换）刚更新的其它字段。"""
    saved_path, _sig = save_prefs_patch_with_stat(prefs, dirty_fields, path)
    return saved_path


def _save_prefs_patch_unlocked(
    prefs: Prefs,
    target: Path,
    dirty: frozenset[str],
    *,
    clean_retired: bool,
) -> tuple[int, int, int, int]:
    existing: dict[str, Any] = {}
    if target.is_file():
        try:
            existing = loads_toml_tables(target.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            backup_corrupt_config(target, str(exc))
            existing = {}

    ui_fields = {
        "output_script",
        "punct_width",
        "page_prev_keys",
        "page_next_keys",
        "init_chinese",
    }
    if clean_retired or (dirty & ui_fields):
        ui = dict(existing.get("ui") or {})
        if "output_script" in dirty:
            ui["output_script"] = 1 if prefs.output_script else 0
        if "punct_width" in dirty:
            ui["punct_width"] = 1 if prefs.punct_width else 0
        if clean_retired:
            ui["page_size"] = DEFAULT_PAGE_SIZE
            prefs.page_size = DEFAULT_PAGE_SIZE
        ui.pop("candidate_orientation", None)
        ui.pop("inline_preedit", None)
        ui.pop("show_reading", None)  # 旧紧凑读音 hint 门控；已拆除
        if "page_prev_keys" in dirty:
            ui["page_prev_keys"] = list(prefs.page_prev_keys)
        if "page_next_keys" in dirty:
            ui["page_next_keys"] = list(prefs.page_next_keys)
        if "init_chinese" in dirty:
            ui["init_chinese"] = bool(prefs.init_chinese)
        existing["ui"] = ui

    pinyin_fields = {
        "input_scheme",
        "shuangpin_scheme",
        "shuangpin_show_raw",
        "fuzzy_enabled",
        "fuzzy_pairs",
        "correction_enabled",
    }
    wubi_fields = {
        "wubi_variant",
        "wubi_auto_commit_unique",
        "wubi_top_commit_on_overflow",
        "wubi_select_keys_enabled",
        "wubi_z_behavior",
    }
    if dirty & wubi_fields:
        wubi = dict(existing.get("wubi") or {})
        if "wubi_variant" in dirty:
            wubi["variant"] = 98 if prefs.wubi_variant == 98 else 86
        if "wubi_auto_commit_unique" in dirty:
            wubi["auto_commit_unique"] = bool(prefs.wubi_auto_commit_unique)
        if "wubi_top_commit_on_overflow" in dirty:
            wubi["top_commit_on_overflow"] = bool(prefs.wubi_top_commit_on_overflow)
        if "wubi_select_keys_enabled" in dirty:
            wubi["select_keys_enabled"] = bool(prefs.wubi_select_keys_enabled)
        if "wubi_z_behavior" in dirty:
            wubi["z_behavior"] = _clamp_z_behavior(
                prefs.wubi_z_behavior, "commercial"
            )
        existing["wubi"] = wubi

    if dirty & pinyin_fields:
        pinyin = dict(existing.get("pinyin") or {})
        if "input_scheme" in dirty:
            pinyin["scheme"] = (
                SCHEME_SHUANGPIN
                if prefs.input_scheme == SCHEME_SHUANGPIN
                else SCHEME_FULL_PINYIN
            )
        if "shuangpin_scheme" in dirty:
            pinyin["shuangpin_scheme"] = _clamp_shuangpin_scheme(prefs.shuangpin_scheme)
        if "shuangpin_show_raw" in dirty:
            pinyin["show_raw"] = bool(prefs.shuangpin_show_raw)
        if "fuzzy_enabled" in dirty:
            pinyin["fuzzy_enabled"] = bool(prefs.fuzzy_enabled)
        if "fuzzy_pairs" in dirty:
            pinyin["fuzzy_pairs"] = list(prefs.fuzzy_pairs)
        if "correction_enabled" in dirty:
            pinyin["correction_enabled"] = bool(prefs.correction_enabled)
        existing["pinyin"] = pinyin

    llm_fields = {"llm_enabled", "llm_provider", "llm_api_url", "llm_model"}
    if dirty & llm_fields:
        llm = dict(existing.get("llm") or {})
        if "llm_enabled" in dirty:
            llm["enabled"] = bool(prefs.llm_enabled)
        provider_val = (
            _normalize_llm_provider(prefs.llm_provider)
            if "llm_provider" in dirty
            else _normalize_llm_provider(str(llm.get("provider") or prefs.llm_provider))
        )
        if "llm_provider" in dirty:
            llm["provider"] = provider_val
        preset = apply_llm_preset(provider_val)
        if "llm_api_url" in dirty:
            url = str(prefs.llm_api_url).strip()
            if not url and preset is not None:
                url = preset[0]
            llm["api_url"] = url
        if "llm_model" in dirty:
            model = str(prefs.llm_model).strip()
            if not model and preset is not None:
                model = preset[1]
            llm["model"] = model
        existing["llm"] = llm

    cont_fields = {
        "continuation_enabled",
        "continuation_idle_trigger_ms",
        "continuation_min_ghost_confidence",
        "continuation_stream",
        "continuation_anonymize_context",
    }
    if dirty & cont_fields:
        continuation = dict(existing.get("continuation") or {})
        if "continuation_enabled" in dirty:
            continuation["enabled"] = bool(prefs.continuation_enabled)
        if "continuation_idle_trigger_ms" in dirty:
            continuation["idle_trigger_ms"] = max(
                0, min(2000, int(prefs.continuation_idle_trigger_ms))
            )
        if "continuation_min_ghost_confidence" in dirty:
            continuation["min_ghost_confidence"] = _clamp_unit_float(
                float(prefs.continuation_min_ghost_confidence)
            )
        if "continuation_stream" in dirty:
            continuation["stream"] = bool(prefs.continuation_stream)
        if "continuation_anonymize_context" in dirty:
            continuation["anonymize_context"] = bool(
                prefs.continuation_anonymize_context
            )
        existing["continuation"] = continuation

    if "prefer_local" in dirty:
        fallback = dict(existing.get("fallback") or {})
        fallback["prefer_local"] = bool(prefs.prefer_local)
        existing["fallback"] = fallback

    hotkey_fields = {
        "hotkey_punct_width",
        "hotkey_output_script",
        "hotkey_symbol_pad",
    }
    if dirty & hotkey_fields:
        hotkeys = dict(existing.get("hotkeys") or {})
        if "hotkey_punct_width" in dirty:
            hotkeys["punct_width"] = _persist_hotkey(prefs.hotkey_punct_width)
        if "hotkey_output_script" in dirty:
            hotkeys["output_script"] = _persist_hotkey(prefs.hotkey_output_script)
        if "hotkey_symbol_pad" in dirty:
            hotkeys["symbol_pad"] = _persist_hotkey(prefs.hotkey_symbol_pad)
        existing["hotkeys"] = hotkeys

    if clean_retired and "dict" in existing:
        dict_section = dict(existing.get("dict") or {})
        # 词库为单一 AURILEX 发布，已无分档包；清掉旧版写入的 `packs` 键。
        dict_section.pop("packs", None)
        if dict_section:
            existing["dict"] = dict_section
        else:
            existing.pop("dict", None)

    if "user_learning_enabled" in dirty:
        userdict = dict(existing.get("userdict") or {})
        userdict["learning_enabled"] = bool(prefs.user_learning_enabled)
        existing["userdict"] = userdict

    if "font" in dirty:
        existing[FONT_SECTION] = _dump_candidate_font(prefs.font)

    return atomic_write_text(target, dumps_toml_tables(existing))


def _load_candidate_font(section: dict[str, Any]) -> CandidateFont:
    d = CandidateFont()
    family = str(section.get("family") or "").strip()
    fallback = [
        str(x).strip() for x in _as_str_list(section.get("fallback")) if str(x).strip()
    ]
    size = _clamp_float(
        _as_float(section.get("size"), d.size), FONT_SIZE_MIN, FONT_SIZE_MAX, d.size
    )
    weight = _clamp_int(
        _as_int(section.get("weight"), d.weight),
        FONT_WEIGHT_MIN,
        FONT_WEIGHT_MAX,
        d.weight,
    )
    italic = (
        _as_bool(section.get("italic"), d.italic) if "italic" in section else d.italic
    )
    line_height = _clamp_float(
        _as_float(section.get("lineHeight"), d.line_height),
        FONT_LINE_HEIGHT_MIN,
        FONT_LINE_HEIGHT_MAX,
        d.line_height,
    )
    letter_spacing = _clamp_float(
        _as_float(section.get("letterSpacing"), d.letter_spacing),
        FONT_LETTER_SPACING_MIN,
        FONT_LETTER_SPACING_MAX,
        d.letter_spacing,
    )
    color = d.color
    if "color" in section:
        color = parse_font_color(section.get("color"))
    scale = (
        _as_bool(section.get("scaleWithSystem"), d.scale_with_system)
        if "scaleWithSystem" in section
        else d.scale_with_system
    )
    return CandidateFont(
        family=family,
        size=size,
        weight=weight,
        italic=italic,
        line_height=line_height,
        letter_spacing=letter_spacing,
        color=color,
        fallback=fallback,
        scale_with_system=scale,
    )


def _dump_candidate_font(font: CandidateFont) -> dict[str, Any]:
    out: dict[str, Any] = {
        "family": font.family,
        "size": float(font.size),
        "weight": int(font.weight),
        "italic": bool(font.italic),
        "lineHeight": float(font.line_height),
        "letterSpacing": float(font.letter_spacing),
        "fallback": list(font.fallback),
        "scaleWithSystem": bool(font.scale_with_system),
    }
    if font.color is not None:
        out["color"] = format_font_color(font.color)
    return out


def parse_font_color(value: Any) -> int | None:
    """``#RGB`` / ``#RRGGBB`` / ``#RRGGBBAA`` / 整数 → ``0xRRGGBBAA``；非法 → None。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value & 0xFFFFFFFF
    text = str(value).strip()
    if not text:
        return None
    if text.startswith("#"):
        hex_part = text[1:]
        if len(hex_part) == 3 and all(c in "0123456789abcdefABCDEF" for c in hex_part):
            r, g, b = (int(c * 2, 16) for c in hex_part)
            return (r << 24) | (g << 16) | (b << 8) | 0xFF
        if len(hex_part) == 6 and all(c in "0123456789abcdefABCDEF" for c in hex_part):
            return (int(hex_part, 16) << 8) | 0xFF
        if len(hex_part) == 8 and all(c in "0123456789abcdefABCDEF" for c in hex_part):
            return int(hex_part, 16)
        logger.warning("invalid candidate.font.color %r; using theme default", value)
        return None
    try:
        return int(text, 0) & 0xFFFFFFFF
    except ValueError:
        logger.warning("invalid candidate.font.color %r; using theme default", value)
        return None


def format_font_color(color: int) -> str:
    return f"#{color & 0xFFFFFFFF:08X}"


def reset_candidate_font(prefs: Prefs) -> Prefs:
    """恢复默认字体（设置页「恢复默认」）。"""
    prefs.font = CandidateFont()
    return prefs


def _clamp_float(value: float, lo: float, hi: float, default: float) -> float:
    if not (value == value) or value in (float("inf"), float("-inf")):  # NaN/inf
        logger.warning("non-finite font value %r; using %s", value, default)
        return default
    clamped = max(lo, min(hi, float(value)))
    if clamped != float(value):
        logger.info("clamped font value %s → %s", value, clamped)
    return clamped


def _clamp_int(value: int, lo: int, hi: int, default: int) -> int:
    try:
        raw = int(value)
    except (TypeError, ValueError):
        return default
    clamped = max(lo, min(hi, raw))
    if clamped != raw:
        logger.info("clamped font int %s → %s", raw, clamped)
    return clamped


def _clamp_page_size(value: int) -> int:
    return max(PAGE_SIZE_MIN, min(PAGE_SIZE_MAX, int(value)))


def _clamp_z_behavior(value: Any, default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in WUBI_Z_BEHAVIOR_VALUES else default


def _clamp_shuangpin_scheme(value: int) -> int:
    raw = int(value)
    return raw if 0 <= raw <= SHUANGPIN_XIAOHE else SHUANGPIN_MSPY


def _normalize_llm_provider(value: str) -> str:
    text = value.strip().lower()
    return text if text else LLM_PROVIDER_CUSTOM


def apply_llm_preset(provider: str) -> tuple[str, str] | None:
    """Return (api_url, model) preset; None if user should keep current values."""
    pid = _normalize_llm_provider(provider)
    for ident, _label, url, model in LLM_PROVIDER_PRESETS:
        if ident == pid:
            if not url:
                return None
            return url, model
    return None


def _as_hotkey_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _persist_hotkey(raw: str) -> str:
    canon = normalize_hotkey(raw)
    if canon is None:
        return str(raw).strip()
    return canon


def is_modifier_key_name(key_name: str) -> bool:
    return key_name.strip().lower() in _MODIFIER_KEY_NAMES


def normalize_hotkey(raw: str) -> str | None:
    """Canonical `shift+space` / `ctrl+period` form. Empty = disabled. None = invalid."""
    lowered = str(raw).strip().lower()
    if not lowered:
        return ""
    parts = [part.strip() for part in lowered.split("+") if part.strip()]
    if not parts:
        return ""
    key = parts[-1]
    mods = parts[:-1]
    ctrl = alt = shift = super_key = False
    for part in mods:
        if part in ("ctrl", "control"):
            ctrl = True
        elif part == "alt":
            alt = True
        elif part == "shift":
            shift = True
        elif part in ("super", "meta", "win"):
            super_key = True
        else:
            return None
    token = _canonical_key_token(key)
    if token is None:
        return None
    shift_space_ok = (
        shift and not ctrl and not alt and not super_key and token == "space"  # noqa: S105
    )
    if not ctrl and not alt and not super_key and not shift_space_ok:
        return None
    ordered: list[str] = []
    if ctrl:
        ordered.append("ctrl")
    if alt:
        ordered.append("alt")
    if shift:
        ordered.append("shift")
    if super_key:
        ordered.append("super")
    ordered.append(token)
    return "+".join(ordered)


def _canonical_key_token(key: str) -> str | None:
    if key in _KEY_CANON:
        return _KEY_CANON[key]
    if len(key) == 1 and key.isascii() and key.isalnum():
        return key.lower()
    return None


def format_hotkey_label(spec: str) -> str:
    canon = normalize_hotkey(spec)
    if canon is None:
        text = str(spec).strip()
        return text if text else "未绑定"
    if canon == "":
        return "未绑定"
    parts = canon.split("+")
    key = parts[-1]
    labels = [_MOD_LABEL.get(part, part.title()) for part in parts[:-1]]
    if key in _KEY_LABEL:
        labels.append(_KEY_LABEL[key])
    elif len(key) == 1 and key.isalpha():
        labels.append(key.upper())
    else:
        labels.append(key)
    return "+".join(labels)


def hotkeys_conflict(left: str, right: str) -> bool:
    a = normalize_hotkey(left)
    b = normalize_hotkey(right)
    if not a or not b:
        return False
    return a == b


def shortcut_spec(prefs: Prefs, action_id: str) -> str:
    if action_id == "punct_width":
        return prefs.hotkey_punct_width
    if action_id == "output_script":
        return prefs.hotkey_output_script
    if action_id == "symbol_pad":
        return prefs.hotkey_symbol_pad
    return ""


def set_shortcut_spec(prefs: Prefs, action_id: str, spec: str) -> None:
    if action_id == "punct_width":
        prefs.hotkey_punct_width = spec
    elif action_id == "output_script":
        prefs.hotkey_output_script = spec
    elif action_id == "symbol_pad":
        prefs.hotkey_symbol_pad = spec


def shortcut_display(prefs: Prefs, action: ShortcutAction) -> str:
    if not action.rebindable:
        return action.fixed_label or action.default
    return format_hotkey_label(shortcut_spec(prefs, action.id))


def shortcut_occupied(prefs: Prefs, spec: str, skip_id: str) -> bool:
    if not spec:
        return False
    for reserved in RESERVED_HOTKEY_SPECS:
        if hotkeys_conflict(spec, reserved):
            return True
    for action in SHORTCUT_ACTIONS:
        if not action.rebindable or action.id == skip_id:
            continue
        if hotkeys_conflict(spec, shortcut_spec(prefs, action.id)):
            return True
    return False


def restore_shortcut_defaults(prefs: Prefs) -> None:
    """Reset rebindable hotkeys and extra page-turn pairs to shipped defaults."""
    for action in SHORTCUT_ACTIONS:
        if action.rebindable:
            set_shortcut_spec(prefs, action.id, action.default)
    prefs.page_prev_keys = list(DEFAULT_PAGE_PREV_KEYS)
    prefs.page_next_keys = list(DEFAULT_PAGE_NEXT_KEYS)


def spec_from_key_name(
    key_name: str,
    *,
    ctrl: bool,
    alt: bool,
    shift: bool,
    super_key: bool,
) -> str | None:
    """Build a canonical spec from a key-press. None = ignore or invalid."""
    name = key_name.strip().lower()
    name = name.removeprefix("gdk_key_")
    if is_modifier_key_name(name):
        return None
    pieces: list[str] = []
    if ctrl:
        pieces.append("ctrl")
    if alt:
        pieces.append("alt")
    if shift:
        pieces.append("shift")
    if super_key:
        pieces.append("super")
    pieces.append(name)
    return normalize_hotkey("+".join(pieces))


def _as_int(value: Any, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except ValueError:
        return default


def _as_float(value: Any, default: float) -> float:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        return default


def _clamp_unit_float(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
    return default


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_TOML_ESCAPE_MAP: dict[int, str] = {
    0x08: "\\b",
    0x09: "\\t",
    0x0A: "\\n",
    0x0C: "\\f",
    0x0D: "\\r",
    0x22: '\\"',
    0x5C: "\\\\",
}


def _escape_toml_basic_string(raw: str) -> str:
    out: list[str] = ['"']
    for ch in raw:
        code = ord(ch)
        mapped = _TOML_ESCAPE_MAP.get(code)
        if mapped is not None:
            out.append(mapped)
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _format_toml_key(key: str) -> str:
    if key and _BARE_KEY_RE.match(key):
        return key
    return _escape_toml_basic_string(key)


def _format_section_name(parts: tuple[str, ...]) -> str:
    return ".".join(_format_toml_key(p) for p in parts)


def _split_section_key(name: str) -> tuple[str, ...]:
    if "." in name and all(_BARE_KEY_RE.match(seg) for seg in name.split(".")):
        return tuple(name.split("."))
    return (name,)


def _flatten_toml_tables(source: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    scalars: dict[str, Any] = {}
    subtables: dict[str, dict[str, Any]] = {}
    for key, value in source.items():
        if isinstance(value, dict):
            subtables[key] = value
        else:
            scalars[key] = value
    if not prefix:
        out.update(scalars)
    elif scalars or not subtables:
        out[prefix] = scalars
    for key, sub in subtables.items():
        formatted_seg = _format_toml_key(key)
        dotted = f"{prefix}.{formatted_seg}" if prefix else formatted_seg
        out.update(_flatten_toml_tables(sub, dotted))
    return out


def _collect_sections_for_dump(
    source: dict[str, Any], path_prefix: tuple[str, ...] = ()
) -> tuple[dict[str, Any], list[tuple[tuple[str, ...], dict[str, Any]]]]:
    root_scalars: dict[str, Any] = {}
    sections: list[tuple[tuple[str, ...], dict[str, Any]]] = []
    local_scalars: dict[str, Any] = {}
    subtables: list[tuple[tuple[str, ...], dict[str, Any]]] = []

    for key, value in source.items():
        if isinstance(value, dict):
            key_parts = _split_section_key(str(key)) if not path_prefix else (str(key),)
            subtables.append((path_prefix + key_parts, value))
        else:
            if not path_prefix:
                root_scalars[str(key)] = value
            else:
                local_scalars[str(key)] = value

    if path_prefix and (local_scalars or not subtables):
        sections.append((path_prefix, local_scalars))

    for sub_path, sub_dict in subtables:
        _, child_sections = _collect_sections_for_dump(sub_dict, sub_path)
        sections.extend(child_sections)

    return root_scalars, sections


def loads_toml_tables(text: str) -> dict[str, Any]:
    """Parse standard TOML 1.0 (including multiline arrays) into flat dotted-section tables."""
    if not text.strip():
        return {}
    parsed = tomllib.loads(text)
    return _flatten_toml_tables(parsed)


def dumps_toml_tables(table: dict[str, Any]) -> str:
    root_scalars, sections = _collect_sections_for_dump(table)
    chunks: list[str] = []
    if root_scalars:
        body = _dump_pairs(root_scalars)
        if body:
            chunks.append(body)
    for sec_path, pairs in sections:
        header = _format_section_name(sec_path)
        body = _dump_pairs(pairs)
        chunks.append(f"[{header}]\n{body}" if body else f"[{header}]\n")
    return "\n".join(chunks).rstrip() + "\n"


def _dump_pairs(pairs: dict[str, Any]) -> str:
    lines: list[str] = []
    for key, value in pairs.items():
        if value is None:
            continue
        formatted = _format_value(value)
        if formatted is None:
            continue
        lines.append(f"{_format_toml_key(str(key))} = {formatted}")
    return "\n".join(lines) + ("\n" if lines else "")


def _format_value(value: Any) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        text = f"{value:.6g}"
        return text if "." in text or "e" in text.lower() else f"{text}.0"
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        items: list[str] = []
        for item in value:
            if isinstance(item, dict):
                inline_parts = []
                for ik, iv in item.items():
                    fv = _format_value(iv)
                    if fv is not None:
                        inline_parts.append(f"{_format_toml_key(str(ik))} = {fv}")
                items.append("{ " + ", ".join(inline_parts) + " }")
            else:
                fv = _format_value(item)
                if fv is not None:
                    items.append(fv)
        return f"[{', '.join(items)}]"
    if isinstance(value, dict):
        inline_parts = []
        for ik, iv in value.items():
            fv = _format_value(iv)
            if fv is not None:
                inline_parts.append(f"{_format_toml_key(str(ik))} = {fv}")
        return "{ " + ", ".join(inline_parts) + " }"
    return _escape_toml_basic_string(str(value))
