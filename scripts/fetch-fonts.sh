#!/usr/bin/env bash
# Fetch Alibaba PuHuiTi 3.0 candidate panel fonts from fonts-v1 Release
# (or a custom mirror / local directory via AURI_FONT_MIRROR).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FONT_DIR="${ROOT}/panel/data/fonts"
SUMS="${FONT_DIR}/SHA256SUMS"
TAG="${AURI_FONT_TAG:-fonts-v1}"
MIRROR="${AURI_FONT_MIRROR:-https://github.com/auritype/ibus-auritype/releases/download}"

[ -f "${SUMS}" ] || { echo "ERROR: missing ${SUMS}" >&2; exit 1; }
mkdir -p "${FONT_DIR}"

fetch_one() {
  local name="$1" dst="$2"
  if [[ "${MIRROR}" == file://* ]]; then
    local local_dir="${MIRROR#file://}"
    local src="${local_dir%/}/${TAG}/${name}"
    [ -f "${src}" ] || src="${local_dir%/}/${name}"
    [ -f "${src}" ] || { echo "ERROR: missing local font ${src}" >&2; exit 1; }
    cp -f "${src}" "${dst}"
  elif [ -d "${MIRROR}" ]; then
    local src="${MIRROR%/}/${TAG}/${name}"
    [ -f "${src}" ] || src="${MIRROR%/}/${name}"
    [ -f "${src}" ] || { echo "ERROR: missing local font ${src}" >&2; exit 1; }
    cp -f "${src}" "${dst}"
  else
    curl -fsSL --retry 3 --retry-delay 2 "${MIRROR%/}/${TAG}/${name}" -o "${dst}"
  fi
}

while read -r sha name; do
  [ -n "${sha}" ] && [ -n "${name}" ] || continue
  target="${FONT_DIR}/${name}"
  if [ -f "${target}" ] && echo "${sha}  ${target}" | sha256sum -c --quiet - 2>/dev/null; then
    echo "  OK  ${name} (cached)"
    continue
  fi
  tmp="$(mktemp "${target}.XXXXXX")"
  echo "  GET ${name}"
  fetch_one "${name}" "${tmp}"
  echo "${sha}  ${tmp}" | sha256sum -c --quiet - || {
    rm -f "${tmp}"
    echo "ERROR: SHA-256 mismatch for ${name}" >&2
    exit 1
  }
  mv -f "${tmp}" "${target}"
  echo "  OK  ${name} (verified)"
done < "${SUMS}"
