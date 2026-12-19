"""syllables.py — Pinyin syllable dictionary & segmentation for Auxiliary Text.

Provides standard syllable segmentation to present explicit apostrophe delimiters
(分音节符) in the IBus Auxiliary Text window during composition (e.g.
"shanzhen" -> "shan'zhen", "woaibeijingdaxue" -> "wo'ai'bei'jing'da'xue",
or preserving user-entered delimiters like "wo'ai'beijing'daxue").
"""

from __future__ import annotations

import re

# Complete standard 419 Hanyu Pinyin syllables matching kernel::foundation::syllables::SYLLABLES.
SYLLABLES: frozenset[str] = frozenset(
    (
        "a",
        "ai",
        "an",
        "ang",
        "ao",
        "ba",
        "bai",
        "ban",
        "bang",
        "bao",
        "bei",
        "ben",
        "beng",
        "bi",
        "bian",
        "biao",
        "bie",
        "bin",
        "bing",
        "bo",
        "bu",
        "ca",
        "cai",
        "can",
        "cang",
        "cao",
        "ce",
        "cen",
        "ceng",
        "cha",
        "chai",
        "chan",
        "chang",
        "chao",
        "che",
        "chen",
        "cheng",
        "chi",
        "chong",
        "chou",
        "chu",
        "chua",
        "chuai",
        "chuan",
        "chuang",
        "chui",
        "chun",
        "chuo",
        "ci",
        "cong",
        "cou",
        "cu",
        "cuan",
        "cui",
        "cun",
        "cuo",
        "da",
        "dai",
        "dan",
        "dang",
        "dao",
        "de",
        "dei",
        "den",
        "deng",
        "di",
        "dia",
        "dian",
        "diao",
        "die",
        "ding",
        "diu",
        "dong",
        "dou",
        "du",
        "duan",
        "dui",
        "dun",
        "duo",
        "e",
        "ei",
        "en",
        "eng",
        "er",
        "fa",
        "fan",
        "fang",
        "fei",
        "fen",
        "feng",
        "fiao",
        "fo",
        "fou",
        "fu",
        "ga",
        "gai",
        "gan",
        "gang",
        "gao",
        "ge",
        "gei",
        "gen",
        "geng",
        "gong",
        "gou",
        "gu",
        "gua",
        "guai",
        "guan",
        "guang",
        "gui",
        "gun",
        "guo",
        "ha",
        "hai",
        "han",
        "hang",
        "hao",
        "he",
        "hei",
        "hen",
        "heng",
        "hong",
        "hou",
        "hu",
        "hua",
        "huai",
        "huan",
        "huang",
        "hui",
        "hun",
        "huo",
        "ji",
        "jia",
        "jian",
        "jiang",
        "jiao",
        "jie",
        "jin",
        "jing",
        "jiong",
        "jiu",
        "ju",
        "juan",
        "jue",
        "jun",
        "ka",
        "kai",
        "kan",
        "kang",
        "kao",
        "ke",
        "kei",
        "ken",
        "keng",
        "kong",
        "kou",
        "ku",
        "kua",
        "kuai",
        "kuan",
        "kuang",
        "kui",
        "kun",
        "kuo",
        "la",
        "lai",
        "lan",
        "lang",
        "lao",
        "le",
        "lei",
        "leng",
        "li",
        "lia",
        "lian",
        "liang",
        "liao",
        "lie",
        "lin",
        "ling",
        "liu",
        "lo",
        "long",
        "lou",
        "lu",
        "luan",
        "lue",
        "lun",
        "luo",
        "lv",
        "lve",
        "ma",
        "mai",
        "man",
        "mang",
        "mao",
        "me",
        "mei",
        "men",
        "meng",
        "mi",
        "mian",
        "miao",
        "mie",
        "min",
        "ming",
        "miu",
        "mo",
        "mou",
        "mu",
        "na",
        "nai",
        "nan",
        "nang",
        "nao",
        "ne",
        "nei",
        "nen",
        "neng",
        "ni",
        "nia",
        "nian",
        "niang",
        "niao",
        "nie",
        "nin",
        "ning",
        "niu",
        "nong",
        "nou",
        "nu",
        "nuan",
        "nue",
        "nun",
        "nuo",
        "nv",
        "nve",
        "o",
        "ou",
        "pa",
        "pai",
        "pan",
        "pang",
        "pao",
        "pei",
        "pen",
        "peng",
        "pi",
        "pian",
        "piao",
        "pie",
        "pin",
        "ping",
        "po",
        "pou",
        "pu",
        "qi",
        "qia",
        "qian",
        "qiang",
        "qiao",
        "qie",
        "qin",
        "qing",
        "qiong",
        "qiu",
        "qu",
        "quan",
        "que",
        "qun",
        "ran",
        "rang",
        "rao",
        "re",
        "ren",
        "reng",
        "ri",
        "rong",
        "rou",
        "ru",
        "ruan",
        "rui",
        "run",
        "ruo",
        "sa",
        "sai",
        "san",
        "sang",
        "sao",
        "se",
        "sen",
        "seng",
        "sha",
        "shai",
        "shan",
        "shang",
        "shao",
        "she",
        "shei",
        "shen",
        "sheng",
        "shi",
        "shou",
        "shu",
        "shua",
        "shuai",
        "shuan",
        "shuang",
        "shui",
        "shun",
        "shuo",
        "si",
        "song",
        "sou",
        "su",
        "suan",
        "sui",
        "sun",
        "suo",
        "ta",
        "tai",
        "tan",
        "tang",
        "tao",
        "te",
        "tei",
        "teng",
        "ti",
        "tian",
        "tiao",
        "tie",
        "ting",
        "tong",
        "tou",
        "tu",
        "tuan",
        "tui",
        "tun",
        "tuo",
        "wa",
        "wai",
        "wan",
        "wang",
        "wei",
        "wen",
        "weng",
        "wo",
        "wu",
        "xi",
        "xia",
        "xian",
        "xiang",
        "xiao",
        "xie",
        "xin",
        "xing",
        "xiong",
        "xiu",
        "xu",
        "xuan",
        "xue",
        "xun",
        "ya",
        "yan",
        "yang",
        "yao",
        "ye",
        "yi",
        "yin",
        "ying",
        "yo",
        "yong",
        "you",
        "yu",
        "yuan",
        "yue",
        "yun",
        "za",
        "zai",
        "zan",
        "zang",
        "zao",
        "ze",
        "zei",
        "zen",
        "zeng",
        "zha",
        "zhai",
        "zhan",
        "zhang",
        "zhao",
        "zhe",
        "zhei",
        "zhen",
        "zheng",
        "zhi",
        "zhong",
        "zhou",
        "zhu",
        "zhua",
        "zhuai",
        "zhuan",
        "zhuang",
        "zhui",
        "zhun",
        "zhuo",
        "zi",
        "zong",
        "zou",
        "zu",
        "zuan",
        "zui",
        "zun",
        "zuo",
    )
)


_TONE_TO_BASE = str.maketrans(
    {
        "ā": "a",
        "á": "a",
        "ǎ": "a",
        "à": "a",
        "ē": "e",
        "é": "e",
        "ě": "e",
        "è": "e",
        "ī": "i",
        "í": "i",
        "ǐ": "i",
        "ì": "i",
        "ō": "o",
        "ó": "o",
        "ǒ": "o",
        "ò": "o",
        "ū": "u",
        "ú": "u",
        "ǔ": "u",
        "ù": "u",
        "ǖ": "v",
        "ǘ": "v",
        "ǚ": "v",
        "ǜ": "v",
        "ü": "v",
        "ń": "n",
        "ň": "n",
        "ǹ": "n",
    }
)


def _toneless_letters(s: str) -> str:
    """带调读音 → 无调小写字母（去掉隔音符）。"""
    return s.translate(_TONE_TO_BASE).replace("'", "").lower()


def _all_complete_segmentations(text: str) -> list[list[str]]:
    """枚举覆盖全文的全部合法音节切分（长短均试）。"""
    n = len(text)
    if n == 0:
        return []
    lower = text.lower()
    out: list[list[str]] = []

    def dfs(pos: int, path: list[str]) -> None:
        if pos == n:
            out.append(list(path))
            return
        for end in range(pos + 1, min(n, pos + 6) + 1):
            if lower[pos:end] in SYLLABLES:
                path.append(text[pos:end])
                dfs(end, path)
                path.pop()

    dfs(0, [])
    return out


def _geyin_apostrophe_mask(segs: list[str]) -> list[bool]:
    """各音节前是否需要隔音符（非首位且以 a/o/e 开头）——对齐 reading §6.2。"""
    return [i > 0 and segs[i][:1].lower() in "aoe" for i in range(len(segs))]


def _reading_apostrophe_mask(reading: str, letter_len: int) -> list[bool] | None:
    """读音串中隔音符相对字母流的位置：index i 表示第 i 个字母前是否有 '。"""
    mask = [False] * letter_len
    letters = 0
    i = 0
    while i < len(reading):
        ch = reading[i]
        if ch == "'":
            if letters < letter_len:
                mask[letters] = True
            i += 1
            continue
        base = ch.translate(_TONE_TO_BASE).lower()
        if base == "ü":
            base = "v"
        if base.isalpha():
            letters += 1
        i += 1
    if letters != letter_len:
        return None
    return mask


def _extract_reading_body(reading: str) -> str | None:
    trimmed = reading.strip()
    if not trimmed:
        return None
    if trimmed.endswith(")") and "(" in trimmed:
        open_idx = trimmed.rfind("(")
        prefix = trimmed[:open_idx]
        inside = trimmed[open_idx + 1 : -1].strip()
        syl_tokens = inside.split()
        if inside and (len(prefix) == 0 or len(prefix) == len(syl_tokens)):
            return inside
        return None
    if "(" in trimmed or ")" in trimmed:
        return None
    return trimmed


def split_aligned_to_reading(text: str, reading: str) -> list[str] | None:
    """按整词读音的隔音模式在歧义切分中选边界。

    例：`hunan` + reading `húnán`（无隔音）→ `hu|nan`，而非贪心 `hun|an`
    （后者次音节 `an` 必须以隔音写出 `hún'án`，与读音不符）。
    """
    if not text or not reading or "'" in text:
        return None
    raw = text.lower()
    body = _extract_reading_body(reading)
    if body is None:
        return None
    if " " in body:
        syls = [_toneless_letters(tok) for tok in body.split()]
        syls = [s for s in syls if s]
        if not syls or "".join(syls) != raw:
            return None
        if any(s not in SYLLABLES for s in syls):
            return None
        return syls
    if _toneless_letters(body) != raw:
        return None
    segs_list = _all_complete_segmentations(text)
    if not segs_list:
        return None
    read_mask = _reading_apostrophe_mask(body, len(raw))
    if read_mask is None:
        return None

    scored: list[tuple[int, list[str]]] = []
    for segs in segs_list:
        geyin = _geyin_apostrophe_mask(segs)
        # 把音节前隔音投影到字母流下标
        letter_mask = [False] * len(raw)
        off = 0
        ok = True
        for i, syl in enumerate(segs):
            if geyin[i]:
                if off >= len(raw):
                    ok = False
                    break
                letter_mask[off] = True
            off += len(syl)
        if not ok or off != len(raw):
            continue
        if letter_mask == read_mask:
            # 同分时偏好更短的首音节（hu|nan 优于极少见的其它同隔音切分）
            scored.append((len(segs[0]), segs))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0])
    return scored[0][1]


def split_raw_syllables(text: str, preferred_reading: str | None = None) -> list[str]:
    """Segments un-delimited latin pinyin into standard syllables.

    If `preferred_reading` is the slot-0 / highlighted whole-word reading, prefer
    the segmentation whose 隔音 pattern matches that reading (fixes hunan→湖南
    showing hun'an instead of hu'nan). Otherwise longest-match DFS with backtracking.
    If no complete segmentation covers the whole string (e.g. typing incomplete syllable
    prefix like 'shanzh'), parses the longest valid prefix and appends the residual tail.
    """
    n = len(text)
    if n == 0:
        return []

    if preferred_reading:
        aligned = split_aligned_to_reading(text, preferred_reading)
        if aligned is not None:
            return aligned

    lower_text = text.lower()

    # 1. Try to find a complete segmentation covering the whole string (0 to n)
    dead_ends = [False] * (n + 1)
    path: list[str] = []

    def dfs_full(pos: int) -> bool:
        if pos == n:
            return True
        if dead_ends[pos]:
            return False
        for end in range(min(n, pos + 6), pos, -1):
            if lower_text[pos:end] in SYLLABLES:
                path.append(text[pos:end])
                if dfs_full(end):
                    return True
                path.pop()
        dead_ends[pos] = True
        return False

    if dfs_full(0):
        return path

    # 2. If no complete segmentation exists, find a segmentation that reaches the farthest pos,
    # and attach the remaining tail as the last part.
    best_reach = 0
    best_path: list[str] = []
    visited = [False] * (n + 1)

    def dfs_partial(pos: int, current_path: list[str]) -> None:
        nonlocal best_reach, best_path
        if pos > best_reach:
            best_reach = pos
            best_path = list(current_path)
        visited[pos] = True
        for end in range(min(n, pos + 6), pos, -1):
            if not visited[end] and lower_text[pos:end] in SYLLABLES:
                current_path.append(text[pos:end])
                dfs_partial(end, current_path)
                current_path.pop()

    dfs_partial(0, [])
    if best_reach > 0:
        if best_reach < n:
            best_path.append(text[best_reach:])
        return best_path

    return [text]


def format_auxiliary_text(preedit: str, preferred_reading: str | None = None) -> str:
    """Formats auxiliary text with explicit syllable delimiters (').

    If `preedit` already contains apostrophes (user-typed or pre-segmented,
    e.g. "wo'ai'beijing'daxue" or "shan'zhen"), it is preserved.
    Otherwise, syllables are segmented (optionally aligned to `preferred_reading`)
    and joined with "'".
    Mixed tokens (e.g. "山zhen") are delimited at the character/syllable boundary.
    """
    if not preedit:
        return ""
    if "'" in preedit:
        return preedit

    # Tokenize latin strings vs non-latin (e.g. Chinese characters)
    chunks = re.findall(r"[a-zA-Z]+|[^a-zA-Z]+", preedit)
    formatted: list[str] = []
    for chunk in chunks:
        if re.match(r"^[a-zA-Z]+$", chunk):
            # 整段拉丁 preedit 才用整词读音对齐；混排时仅对纯拉丁块贪心切分
            reading = preferred_reading if len(chunks) == 1 else None
            syls = split_raw_syllables(chunk, preferred_reading=reading)
            formatted.append("'".join(syls))
        else:
            formatted.append(chunk)
    return "'".join(formatted)
