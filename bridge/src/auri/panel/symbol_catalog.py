"""SymbolPad catalog + MRU (reads Runtime-authored symbol.bin; Bridge owns UI state).

Wire format matches ``auri-symbol-format`` / ``AURISYM1``. Recent file matches
``AURISMR1`` in ``auri_capabilities::symbol``.
"""

from __future__ import annotations

import logging
import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MAGIC = b"AURISYM1"
HEADER_LEN = 64
ENTRY_LEN = 24
MAX_PAGE = 64

RECENT_MAGIC = b"AURISMR1"
RECENT_VERSION = 1
RECENT_CAP = 16

CAT_EMOJI = 1
CAT_KAOMOJI = 2
CAT_MATH = 3
CAT_GREEK = 4
CAT_SUPERSUB = 5
CAT_OTHER = 6
CAT_SPECIAL = CAT_OTHER
CAT_ARROW = 7
CAT_BOX = 8
CAT_ORDINAL = 9
CAT_IPA = 10
CAT_BRAILLE = 11
CAT_FULLWIDTH = 12
CAT_HALFWIDTH = 13
CAT_UNIT = 14
CAT_PINYIN = 15
CAT_SCRIPT = 16

# 2×8 commercial IME sidebar order (paired semantically row by row).
CATEGORY_TABS: tuple[tuple[int, str], ...] = (
    (CAT_EMOJI, "表情"),
    (CAT_KAOMOJI, "颜文字"),
    (CAT_FULLWIDTH, "全角"),
    (CAT_HALFWIDTH, "半角"),
    (CAT_SPECIAL, "特殊"),
    (CAT_ORDINAL, "序号"),
    (CAT_MATH, "数学"),
    (CAT_UNIT, "单位"),
    (CAT_SUPERSUB, "角标"),
    (CAT_ARROW, "箭头"),
    (CAT_BOX, "制表"),
    (CAT_PINYIN, "拼音"),
    (CAT_GREEK, "希腊"),
    (CAT_SCRIPT, "外文"),
    (CAT_IPA, "音标"),
    (CAT_BRAILLE, "盲文"),
)

# sort_order // GROUP_STRIDE is the group inside a category (symbol-catalog.md).
# Empty icon ("") renders the concise Chinese group label in the sub-tab bar;
# Emoji uses compact pictograph icons so 9 groups fit cleanly across one row.
GROUP_STRIDE = 10000
EMOJI_GROUPS: dict[int, tuple[str, str]] = {
    1: ("😀", "笑脸"),
    2: ("👋", "人物"),
    3: ("🐶", "动物"),
    4: ("🍔", "食物"),
    5: ("🚗", "旅行"),
    6: ("⚽", "活动"),
    7: ("💡", "物品"),
    8: ("🔣", "符号"),
    9: ("🏁", "旗帜"),
}
KAOMOJI_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "开心"),
    2: ("", "喜爱"),
    3: ("", "卖萌"),
    4: ("", "惊讶"),
    5: ("", "难过"),
    6: ("", "经典"),
}
FULLWIDTH_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "点号"),
    2: ("", "括号"),
    3: ("", "符号"),
    4: ("", "竖排"),
    5: ("", "字数"),
}
HALFWIDTH_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "标点"),
    2: ("", "代码"),
    3: ("", "扩展"),
}
SPECIAL_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "常用"),
    2: ("", "星花"),
    3: ("", "音符"),
    4: ("", "棋牌"),
    5: ("", "星座"),
    6: ("", "八卦"),
}
ORDINAL_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "带圈"),
    2: ("", "黑圈"),
    3: ("", "括点"),
    4: ("", "罗马"),
    5: ("", "中文"),
    6: ("", "字母"),
}
MATH_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "算术"),
    2: ("", "关系"),
    3: ("", "集合"),
    4: ("", "分析"),
    5: ("", "几何"),
    6: ("", "数集"),
}
UNIT_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "货币"),
    2: ("", "计量"),
    3: ("", "科学"),
    4: ("", "日期"),
}
SUPERSUB_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "上标"),
    2: ("", "下标"),
    3: ("", "分数"),
}
ARROW_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "基础"),
    2: ("", "双线"),
    3: ("", "折弯"),
    4: ("", "钩叉"),
    5: ("", "粗体"),
}
BOX_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "细线"),
    2: ("", "粗双"),
    3: ("", "交点"),
    4: ("", "方块"),
    5: ("", "几何"),
}
PINYIN_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "拼音"),
    2: ("", "注音"),
    3: ("", "笔画"),
    4: ("", "偏旁"),
}
GREEK_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "小写"),
    2: ("", "大写"),
}
SCRIPT_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "平假"),
    2: ("", "片假"),
    3: ("", "俄文"),
    4: ("", "韩文"),
    5: ("", "拉丁"),
}
IPA_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "单元音"),
    2: ("", "双元音"),
    3: ("", "辅音"),
    4: ("", "超音段"),
}
BRAILLE_GROUPS: dict[int, tuple[str, str]] = {
    1: ("", "六点"),
    2: ("", "点7"),
    3: ("", "点8"),
    4: ("", "八点"),
}
CATEGORY_GROUPS: dict[int, dict[int, tuple[str, str]]] = {
    CAT_EMOJI: EMOJI_GROUPS,
    CAT_KAOMOJI: KAOMOJI_GROUPS,
    CAT_FULLWIDTH: FULLWIDTH_GROUPS,
    CAT_HALFWIDTH: HALFWIDTH_GROUPS,
    CAT_SPECIAL: SPECIAL_GROUPS,
    CAT_ORDINAL: ORDINAL_GROUPS,
    CAT_MATH: MATH_GROUPS,
    CAT_UNIT: UNIT_GROUPS,
    CAT_SUPERSUB: SUPERSUB_GROUPS,
    CAT_ARROW: ARROW_GROUPS,
    CAT_BOX: BOX_GROUPS,
    CAT_PINYIN: PINYIN_GROUPS,
    CAT_GREEK: GREEK_GROUPS,
    CAT_SCRIPT: SCRIPT_GROUPS,
    CAT_IPA: IPA_GROUPS,
    CAT_BRAILLE: BRAILLE_GROUPS,
}


@dataclass(frozen=True)
class SymbolItem:
    id: int
    category: int
    surface: str
    sort_order: int


class SymbolCatalog:
    def __init__(self, data: bytes) -> None:
        if len(data) < HEADER_LEN or data[:8] != MAGIC:
            raise ValueError("bad symbol.bin magic")
        version = struct.unpack_from("<H", data, 8)[0]
        if version != 1:
            raise ValueError(f"bad symbol.bin version {version}")
        self._count = struct.unpack_from("<I", data, 10)[0]
        self._data_off = struct.unpack_from("<I", data, 14)[0]
        expect = HEADER_LEN + self._count * ENTRY_LEN
        if self._data_off != expect or self._data_off > len(data):
            raise ValueError("corrupt symbol.bin tables")
        self._data = data
        self._by_id: dict[int, SymbolItem] = {}
        self._by_cat: dict[int, list[SymbolItem]] = {}
        for i in range(self._count):
            off = HEADER_LEN + i * ENTRY_LEN
            sid = struct.unpack_from("<Q", data, off)[0]
            cat = struct.unpack_from("<H", data, off + 8)[0]
            order = struct.unpack_from("<I", data, off + 10)[0]
            start = struct.unpack_from("<I", data, off + 14)[0]
            length = struct.unpack_from("<I", data, off + 18)[0]
            abs_start = self._data_off + start
            surface = data[abs_start : abs_start + length].decode("utf-8")
            item = SymbolItem(sid, cat, surface, order)
            self._by_id[sid] = item
            self._by_cat.setdefault(cat, []).append(item)

    @classmethod
    def load(cls, path: Path) -> SymbolCatalog:
        return cls(path.read_bytes())

    def browse(
        self, category: int, offset: int, limit: int
    ) -> tuple[int, list[SymbolItem]]:
        items = self._by_cat.get(category, [])
        limit = max(0, min(limit, MAX_PAGE))
        return len(items), items[offset : offset + limit]

    def group_spans(self, category: int) -> list[tuple[int, int, int]]:
        """Consecutive (group, start, end) runs in browse order. Ungrouped → one run of group 0."""
        items = self._by_cat.get(category, [])
        spans: list[tuple[int, int, int]] = []
        for index, item in enumerate(items):
            group = item.sort_order // GROUP_STRIDE
            if spans and spans[-1][0] == group:
                g, start, _ = spans[-1]
                spans[-1] = (g, start, index + 1)
            else:
                spans.append((group, index, index + 1))
        return spans

    def resolve(self, symbol_id: int) -> str | None:
        item = self._by_id.get(symbol_id)
        return item.surface if item else None

    def resolve_id(self, surface: str) -> int | None:
        for item in self._by_id.values():
            if item.surface == surface:
                return item.id
        return None


class SymbolRecent:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.items: list[str] = self._load()

    def _load(self) -> list[str]:
        try:
            data = self.path.read_bytes()
        except OSError:
            return []
        if len(data) < 12 or data[:8] != RECENT_MAGIC:
            return []
        version, count = struct.unpack_from("<HH", data, 8)
        if version != RECENT_VERSION or count > RECENT_CAP:
            return []
        pos = 12
        out: list[str] = []
        for _ in range(count):
            if pos + 2 > len(data):
                return []
            (n,) = struct.unpack_from("<H", data, pos)
            pos += 2
            if n == 0 or pos + n > len(data):
                return []
            out.append(data[pos : pos + n].decode("utf-8"))
            pos += n
        return out

    def list(self) -> list[str]:
        return list(self.items)

    def record(self, surface: str) -> None:
        if not surface or "\0" in surface or "\n" in surface:
            return
        self.items = [s for s in self.items if s != surface]
        self.items.insert(0, surface)
        del self.items[RECENT_CAP:]
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        buf = bytearray(RECENT_MAGIC)
        buf += struct.pack("<HH", RECENT_VERSION, len(self.items))
        for s in self.items:
            b = s.encode("utf-8")
            buf += struct.pack("<H", len(b))
            buf += b
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".symbol-recent.")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(buf)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def discover_symbol_bin() -> Path | None:
    env = os.environ.get("AURI_SYMBOL_PATH")
    if env == "":
        return None
    if env:
        p = Path(env)
        return p if p.is_file() else None
    libauri_src = os.environ.get("LIBAURI_SRC", "").strip()
    if libauri_src:
        cand = Path(libauri_src) / "data/symbol/symbol.bin"
        if cand.is_file():
            return cand
    system = Path("/usr/share/auritype/symbol/symbol.bin")
    if system.is_file():
        return system
    here = Path(__file__).resolve()
    for ancestor in [here] + list(here.parents)[:8]:
        for rel in (
            Path("../libauri/data/symbol/symbol.bin"),
            Path("deps/libauri/data/symbol/symbol.bin"),
            Path("data/symbol/symbol.bin"),
        ):
            cand = (ancestor / rel).resolve()
            if cand.is_file():
                return cand
    return None


def default_recent_path() -> Path:
    root = os.environ.get("XDG_DATA_HOME")
    if root:
        base = Path(root)
    else:
        base = Path.home() / ".local" / "share"
    return base / "auritype" / "symbol-recent.bin"


_catalog: SymbolCatalog | None = None
_recent: SymbolRecent | None = None


def get_catalog() -> SymbolCatalog | None:
    global _catalog
    if _catalog is not None:
        return _catalog
    path = discover_symbol_bin()
    if path is None:
        logger.warning("symbol.bin not found; SymbolPad disabled")
        return None
    try:
        _catalog = SymbolCatalog.load(path)
        logger.info("loaded symbol catalog from %s (%d entries)", path, _catalog._count)
    except Exception as e:
        logger.warning("symbol catalog load failed: %s", e)
        return None
    return _catalog


def get_recent() -> SymbolRecent:
    global _recent
    if _recent is None:
        _recent = SymbolRecent(default_recent_path())
    return _recent
