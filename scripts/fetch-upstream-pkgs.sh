#!/usr/bin/env bash
# Fetch pinned upstream libauri & auritype-data packages for bundle assembly
# or local integration testing.
#
# Supports configurable mirrors and air-gapped local file:// directories:
#   AURI_LIBAURI_MIRROR  Base URL for libauri release assets
#                        (default: https://github.com/auritype/libauri/releases/download/<tag>)
#   AURI_DATA_MIRROR     Base URL for auritype-data release assets
#                        (default: https://github.com/auritype/auritype-data/releases/download)
#
# Usage:
#   bash scripts/fetch-upstream-pkgs.sh [--format=deb|rpm] [--arch=amd64] [--with-cloud] [--no-model] [out_dir]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=../packaging/upstream-pins.env
source "${ROOT}/packaging/upstream-pins.env"

FORMAT="deb"
ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
WITH_CLOUD=0
WITH_MODEL=1
OUT_DIR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --format=*) FORMAT="${1#--format=}"; shift ;;
    --arch=*) ARCH="${1#--arch=}"; shift ;;
    --with-cloud) WITH_CLOUD=1; shift ;;
    --no-model) WITH_MODEL=0; shift ;;
    -h|--help)
      sed -n '2,15p' "$0"
      exit 0
      ;;
    -*)
      echo "ERROR: unknown flag: $1" >&2
      exit 2
      ;;
    *)
      OUT_DIR="$1"
      shift
      ;;
  esac
done

OUT_DIR="${OUT_DIR:-${ROOT}/dist/packages}"
mkdir -p "${OUT_DIR}"

LIBAURI_BASE="${AURI_LIBAURI_MIRROR:-https://github.com/auritype/libauri/releases/download/${LIBAURI_TAG}}"
DATA_BASE="${AURI_DATA_MIRROR:-https://github.com/auritype/auritype-data/releases/download}"

fetch_one() {
  local base="$1"
  local file="$2"
  local dst="${OUT_DIR}/${file}"
  if [ -f "${dst}" ]; then
    echo "  KEEP ${file}"
    return 0
  fi
  local url="${base%/}/${file}"
  if [[ "${url}" == file://* ]]; then
    local src="${url#file://}"
    [ -f "${src}" ] || { echo "ERROR: missing local mirror file: ${src}" >&2; exit 1; }
    cp -f "${src}" "${dst}"
    echo "  COPY ${file}"
  else
    echo "  GET  ${url}"
    curl --fail --location --silent --show-error --output "${dst}" "${url}"
  fi
}

case "${FORMAT}" in
  deb)
    LIB_VER="${LIBAURI_DEB_VERSION}"
    DATA_VER="${AURITYPE_DATA_DEB_VERSION}"
    echo "== Fetching libauri ${LIB_VER} (${ARCH}) from ${LIBAURI_BASE} =="
    fetch_one "${LIBAURI_BASE}" "libauri1_${LIB_VER}_${ARCH}.deb"
    fetch_one "${LIBAURI_BASE}" "libauri-common_${LIB_VER}_all.deb"
    fetch_one "${LIBAURI_BASE}" "auritype-personalizationd_${LIB_VER}_${ARCH}.deb"
    if [ "${WITH_CLOUD}" -eq 1 ]; then
      fetch_one "${LIBAURI_BASE}" "auritype-cloud-helper_${LIB_VER}_${ARCH}.deb"
    fi

    echo "== Fetching auritype-data ${DATA_VER} from ${DATA_BASE} =="
    fetch_one "${DATA_BASE}/${AURITYPE_DATA_LEXICONS_TAG}" "auritype-pinyin-data_${DATA_VER}_all.deb"
    fetch_one "${DATA_BASE}/${AURITYPE_DATA_LEXICONS_TAG}" "auritype-wubi-data_${DATA_VER}_all.deb"
    if [ "${WITH_MODEL}" -eq 1 ]; then
      fetch_one "${DATA_BASE}/${AURITYPE_DATA_MODEL_TAG}" "auritype-model-4m_${DATA_VER}_all.deb"
    fi
    ;;
  rpm)
    echo "NOTE: For RPM bundles, stage upstream libauri1, libauri-common, auritype-personalizationd," >&2
    echo "      auritype-pinyin-data, auritype-wubi-data, and optional auritype-model-4m RPMs in ${OUT_DIR}." >&2
    ;;
  *)
    echo "ERROR: unsupported --format=${FORMAT} (expected deb|rpm)" >&2
    exit 2
    ;;
esac

echo "OK  Upstream packages staged in ${OUT_DIR}"
