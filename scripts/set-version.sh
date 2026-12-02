#!/usr/bin/env bash
# 设置包版本单一来源，并同步 packaging/debian/changelog 首条（必要时新增条目）。
#
# 用法：
#   bash scripts/set-version.sh 1.2.0-1 ["变更说明"]
# 若版本已是首条则只校验；若版本更新则在 changelog 顶部插入新段落。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NEW_VER="${1:-}"
MESSAGE="${2:-Release ${NEW_VER}.}"

if [ -z "${NEW_VER}" ]; then
  echo "用法: bash scripts/set-version.sh X.Y.Z-N [changelog message]" >&2
  exit 2
fi
[[ "${NEW_VER}" =~ ^[0-9]+\.[0-9]+\.[0-9]+-[0-9]+$ ]] \
  || { echo "ERROR: 版本格式须为 X.Y.Z-N" >&2; exit 1; }

VERSION_FILE="${ROOT}/VERSION"
CHANGELOG="${ROOT}/packaging/debian/changelog"
MAINTAINER="$(sed -nE 's/^Maintainer:[[:space:]]*//p' "${ROOT}/packaging/debian/control" | head -1)"
[ -n "${MAINTAINER}" ] || MAINTAINER="AuriType Maintainers <dev@auritype.com>"

printf '%s\n' "${NEW_VER}" > "${VERSION_FILE}"

# IBus 组件 <version> 不带 Debian 修订号（1.2.0-1 → 1.2.0）。
upstream="${NEW_VER%-*}"
xml="${ROOT}/bridge/data/ibus/com.auritype.ibus.xml"
if [ -f "${xml}" ]; then
  sed -i -E "s#(<version>)[^<]*(</version>)#\\1${upstream}\\2#" "${xml}"
  echo "OK  IBus component version=${upstream}"
fi

cl_ver="$(sed -nE '1s/^[^()]+\(([^)]+)\).*/\1/p' "${CHANGELOG}" 2>/dev/null || true)"
if [ "${cl_ver}" = "${NEW_VER}" ]; then
  echo "OK  VERSION=${NEW_VER}（changelog 已是该版本）"
  exit 0
fi

# RFC 2822 日期（changelog 要求）
if date_str="$(date -R 2>/dev/null)"; then
  :
else
  date_str="$(date '+%a, %d %b %Y %H:%M:%S %z')"
fi

tmp="$(mktemp)"
{
  cat <<EOF
ibus-auritype (${NEW_VER}) unstable; urgency=medium

  * ${MESSAGE}

 -- ${MAINTAINER}  ${date_str}

EOF
  cat "${CHANGELOG}"
} > "${tmp}"
mv "${tmp}" "${CHANGELOG}"

echo "OK  VERSION=${NEW_VER}"
echo "OK  changelog 已插入新条目"
echo "    请审阅并补充 packaging/debian/changelog 中的变更要点。"
