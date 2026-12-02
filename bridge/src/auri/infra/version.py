"""安装包版本。开发树读仓库根 VERSION，装机后读 /usr/share/auritype/VERSION。"""

from __future__ import annotations

import re
from pathlib import Path

_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+-\d+$")
_INSTALLED_CANDIDATES = (
    Path("/usr/share/auritype/ibus-VERSION"),
    Path("/usr/share/auritype/VERSION"),
)


def package_version() -> str:
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "VERSION"
        changelog = parent / "packaging" / "debian" / "changelog"
        if cand.is_file() and changelog.is_file():
            text = cand.read_text(encoding="utf-8").strip()
            if _VERSION_RE.fullmatch(text):
                return text
            break
    for installed in _INSTALLED_CANDIDATES:
        if installed.is_file():
            text = installed.read_text(encoding="utf-8").strip()
            if _VERSION_RE.fullmatch(text):
                return text
    return "unknown"
