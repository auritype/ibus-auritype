#!/usr/bin/env bash
# Fetch Alibaba PuHuiTi 3.0 candidate panel fonts from fonts-v1 Release
# (or a custom mirror / local directory via AURI_FONT_MIRROR, or the unified
# mirror root AURI_MIRROR). When a mirror is configured each font is tried,
# in order: <mirror>/<filename> (flat — one directory holding every repo's
# assets by basename, see auritype-data's scripts/export-mirror.sh), then
# <mirror>/<tag>/<filename>, then (AURI_MIRROR only)
# <mirror>/ibus-auritype/releases/download/<tag>/<filename>.
# Verified fonts are kept in the shared content-addressed cache
# (${AURI_CACHE_DIR:-~/.cache/auritype}/sha256/<sha256>; AURI_CACHE_DIR=off disables).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FONT_DIR="${ROOT}/panel/data/fonts"
SUMS="${FONT_DIR}/SHA256SUMS"
TAG="${AURI_FONT_TAG:-fonts-v1}"
MIRROR_MODE="default"
MIRROR="${AURI_FONT_MIRROR:-}"
if [ -n "${MIRROR}" ]; then
  MIRROR_MODE="specific"
elif [ -n "${AURI_MIRROR:-}" ]; then
  MIRROR="${AURI_MIRROR}"
  MIRROR_MODE="unified"
fi
MIRROR="${MIRROR:-https://github.com/auritype/ibus-auritype/releases/download}"

if [ "${AURI_CACHE_DIR:-}" = "off" ] || [ "${AURI_CACHE_DIR:-}" = "none" ]; then
  CACHE_SHA_DIR=""
elif [ -n "${AURI_CACHE_DIR:-}" ]; then
  CACHE_SHA_DIR="${AURI_CACHE_DIR}/sha256"
else
  CACHE_SHA_DIR="${XDG_CACHE_HOME:-${HOME}/.cache}/auritype/sha256"
fi

cache_store() {
  [ -n "${CACHE_SHA_DIR}" ] || return 0
  mkdir -p "${CACHE_SHA_DIR}"
  if [ -f "${CACHE_SHA_DIR}/$2" ]; then return 0; fi
  cp "$1" "${CACHE_SHA_DIR}/$2.tmp.$$"
  mv -f "${CACHE_SHA_DIR}/$2.tmp.$$" "${CACHE_SHA_DIR}/$2"
}

[ -f "${SUMS}" ] || { echo "ERROR: missing ${SUMS}" >&2; exit 1; }
mkdir -p "${FONT_DIR}"

# Candidate mirror-relative paths for one font, in the order tried.
candidate_rels() {
  local name="$1"
  if [ "${MIRROR_MODE}" != "default" ]; then
    printf '%s\n' "${name}"
  fi
  printf '%s\n' "${TAG}/${name}"
  if [ "${MIRROR_MODE}" = "unified" ]; then
    printf '%s\n' "ibus-auritype/releases/download/${TAG}/${name}"
  fi
}

fetch_one() {
  local name="$1" dst="$2"
  local rel src tmp
  if [[ "${MIRROR}" == file://* ]]; then
    local local_dir="${MIRROR#file://}"
    while IFS= read -r rel; do
      src="${local_dir%/}/${rel}"
      if [ -f "${src}" ]; then cp -f "${src}" "${dst}"; return 0; fi
    done < <(candidate_rels "${name}")
    echo "ERROR: missing local font ${name} under ${local_dir} (tried: $(candidate_rels "${name}" | tr '\n' ' '))" >&2
    exit 1
  elif [ -d "${MIRROR}" ]; then
    while IFS= read -r rel; do
      src="${MIRROR%/}/${rel}"
      if [ -f "${src}" ]; then cp -f "${src}" "${dst}"; return 0; fi
    done < <(candidate_rels "${name}")
    echo "ERROR: missing local font ${name} under ${MIRROR} (tried: $(candidate_rels "${name}" | tr '\n' ' '))" >&2
    exit 1
  else
    tmp="${dst}.part.$$"
    while IFS= read -r rel; do
      if curl -fsSL --retry 3 --retry-delay 2 "${MIRROR%/}/${rel}" -o "${tmp}" 2>/dev/null; then
        mv -f "${tmp}" "${dst}"
        return 0
      fi
      rm -f "${tmp}"
    done < <(candidate_rels "${name}")
    echo "ERROR: could not download font ${name} from ${MIRROR} (tried: $(candidate_rels "${name}" | tr '\n' ' '))" >&2
    exit 1
  fi
}

while read -r sha name; do
  [ -n "${sha}" ] && [ -n "${name}" ] || continue
  target="${FONT_DIR}/${name}"
  if [ -f "${target}" ] && echo "${sha}  ${target}" | sha256sum -c --quiet - 2>/dev/null; then
    echo "  OK  ${name} (cached)"
    cache_store "${target}" "${sha}"
    continue
  fi
  if [ -n "${CACHE_SHA_DIR}" ] && [ -f "${CACHE_SHA_DIR}/${sha}" ] \
    && echo "${sha}  ${CACHE_SHA_DIR}/${sha}" | sha256sum -c --quiet - 2>/dev/null; then
    cp "${CACHE_SHA_DIR}/${sha}" "${target}"
    echo "  OK  ${name} (cache hit)"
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
  cache_store "${target}" "${sha}"
  echo "  OK  ${name} (verified)"
done < "${SUMS}"
