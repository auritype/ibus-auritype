#!/usr/bin/env bash
# Stage upstream packages for bundle assembly.
#
# Two modes:
#   remote (default)  Download the pinned packages from packaging/upstream-pins.env
#                     (GitHub Releases, or AURI_LIBAURI_MIRROR / AURI_DATA_MIRROR
#                     including file:// directories, or the unified mirror root
#                     AURI_MIRROR). With AURI_MIRROR a flat directory/URL
#                     holding every package by basename works; the org layout
#                     <AURI_MIRROR>/<repo>/releases/download/<tag>/ is tried
#                     as a fallback. Downloaded packages are verified against
#                     the SHA256SUMS found at the location they came from
#                     when the mirror provides one. This is the
#                     CI/Release path: a single checkout is enough.
#   local             Copy already-built .deb/.rpm files from sibling checkouts
#                     (../libauri/dist, ../auritype-data/dist, or LIBAURI_SRC /
#                     AURITYPE_DATA_SRC). Nothing is downloaded. If dist/ has no
#                     packages yet, they are built with `make debs` / `make rpms`
#                     in that repo. This is the multi-repo development path.
#
# Usage:
#   bash scripts/fetch-upstream-pkgs.sh [--upstream=remote|local] [--format=deb|rpm]
#                                       [--arch=amd64] [--with-cloud] [--no-model] [out_dir]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=../packaging/upstream-pins.env
source "${ROOT}/packaging/upstream-pins.env"

FORMAT="deb"
ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
WITH_CLOUD=0
WITH_MODEL=1
UPSTREAM_MODE="${AURI_UPSTREAM_SOURCE:-remote}"
OUT_DIR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --format=*) FORMAT="${1#--format=}"; shift ;;
    --arch=*) ARCH="${1#--arch=}"; shift ;;
    --upstream=*) UPSTREAM_MODE="${1#--upstream=}"; shift ;;
    --with-cloud) WITH_CLOUD=1; shift ;;
    --no-model) WITH_MODEL=0; shift ;;
    -h|--help)
      sed -n '2,20p' "$0"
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

# Normalize uname-style arch names to dpkg names for .deb file names
# (dpkg --print-architecture already yields amd64/arm64; uname -m does not).
case "${ARCH}" in
  x86_64) ARCH=amd64 ;;
  aarch64) ARCH=arm64 ;;
esac

case "${UPSTREAM_MODE}" in
  remote|local) ;;
  *) echo "ERROR: --upstream must be remote|local, got: ${UPSTREAM_MODE}" >&2; exit 2 ;;
esac
case "${FORMAT}" in
  deb|rpm) ;;
  *) echo "ERROR: --format must be deb|rpm, got: ${FORMAT}" >&2; exit 2 ;;
esac

OUT_DIR="${OUT_DIR:-${ROOT}/dist/packages}"
mkdir -p "${OUT_DIR}"

die() { echo "ERROR: $*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# remote: pinned Release assets (or mirror / file://)
# ---------------------------------------------------------------------------
SUMS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/auri-upstream-sums-XXXXXX")"
trap 'rm -rf "${SUMS_DIR}"' EXIT

# Download (once per base) the release SHA256SUMS; warn-and-skip when a
# mirror does not provide one, fail hard on a checksum mismatch.
fetch_sums() {
  local base="$1"
  local key sums url
  key="$(printf '%s' "${base}" | sha256sum | cut -c1-16)"
  sums="${SUMS_DIR}/${key}.SHA256SUMS"
  if [ -f "${sums}" ]; then return 0; fi
  if [ -f "${SUMS_DIR}/${key}.missing" ]; then return 1; fi
  url="${base%/}/SHA256SUMS"
  if [[ "${url}" == file://* ]]; then
    local src="${url#file://}"
    if [ -f "${src}" ]; then cp -f "${src}" "${sums}"; else
      echo "  WARN no SHA256SUMS at ${url} (integrity check skipped)" >&2
      : > "${SUMS_DIR}/${key}.missing"; return 1
    fi
  elif [ -d "${base}" ] && [ -f "${base}/SHA256SUMS" ]; then
    cp -f "${base}/SHA256SUMS" "${sums}"
  else
    if ! curl --fail --location --silent --show-error --output "${sums}" "${url}" 2>/dev/null; then
      echo "  WARN no SHA256SUMS at ${url} (integrity check skipped)" >&2
      : > "${SUMS_DIR}/${key}.missing"; return 1
    fi
  fi
  return 0
}

verify_one() {
  local base="$1" file="$2" dst="$3"
  fetch_sums "${base}" || return 0
  local key sums line
  key="$(printf '%s' "${base}" | sha256sum | cut -c1-16)"
  sums="${SUMS_DIR}/${key}.SHA256SUMS"
  line="$(grep -F "  ${file}" "${sums}" | head -n1 || true)"
  if [ -z "${line}" ]; then
    line="$(grep -F " *${file}" "${sums}" | head -n1 || true)"
  fi
  if [ -z "${line}" ]; then
    echo "  WARN ${file} not listed in ${base}/SHA256SUMS (check skipped)" >&2
    return 0
  fi
  (cd "${OUT_DIR}" && printf '%s\n' "${line}" | sha256sum -c --quiet -) \
    || die "SHA-256 mismatch for ${file} (from ${base}/SHA256SUMS)"
  echo "  OK   ${file} (SHA-256 verified)"
}

# fetch_one <file> <base...>: stage <file> from the first base that carries
# it, then verify it against that base's SHA256SUMS (when present). Sets
# FETCHED_FROM to the base that succeeded.
FETCHED_FROM=""
fetch_one() {
  local file="$1"
  shift
  local dst="${OUT_DIR}/${file}"
  local base url src tmp
  FETCHED_FROM="${1:-}"
  if [ -f "${dst}" ]; then
    echo "  KEEP ${file}"
  else
    tmp="${dst}.part.$$"
    for base in "$@"; do
      url="${base%/}/${file}"
      if [[ "${url}" == file://* ]]; then
        src="${url#file://}"
        if [ -f "${src}" ]; then
          cp -f "${src}" "${dst}"
          echo "  COPY ${file} (from ${base})"
          FETCHED_FROM="${base}"
          break
        fi
      elif [[ "${base}" != *://* ]]; then
        # Plain local path mirror: file-presence check only, never curl.
        if [ -f "${url}" ]; then
          cp -f "${url}" "${dst}"
          echo "  COPY ${file} (from ${base})"
          FETCHED_FROM="${base}"
          break
        fi
      else
        echo "  GET  ${url}"
        if curl --fail --location --silent --output "${tmp}" "${url}"; then
          mv -f "${tmp}" "${dst}"
          FETCHED_FROM="${base}"
          break
        fi
        rm -f "${tmp}"
        echo "  WARN ${file} not at ${base}; trying next location" >&2
      fi
    done
    [ -f "${dst}" ] || die "could not fetch ${file} from any of: $*"
  fi
  verify_one "${FETCHED_FROM}" "${file}" "${dst}"
}

# Candidate base directories for one repo's pinned packages, in the order
# tried. A flat mirror directory (packages by basename) always comes first
# when AURI_MIRROR is set; specific mirrors keep their historical meaning
# first (libauri: the tag directory itself; data: the releases/download
# root) with the flat interpretation as fallback.
lib_bases() {
  if [ -n "${AURI_LIBAURI_MIRROR:-}" ]; then
    printf '%s\n' "${AURI_LIBAURI_MIRROR}" "${AURI_LIBAURI_MIRROR%/}/${LIBAURI_TAG}"
  elif [ -n "${AURI_MIRROR:-}" ]; then
    printf '%s\n' "${AURI_MIRROR}" \
      "${AURI_MIRROR%/}/libauri/releases/download/${LIBAURI_TAG}" \
      "${AURI_MIRROR%/}/${LIBAURI_TAG}"
  else
    printf '%s\n' "https://github.com/auritype/libauri/releases/download/${LIBAURI_TAG}"
  fi
}

data_bases() {
  # $1 = release tag of the wanted packages
  local tag="$1"
  if [ -n "${AURI_DATA_MIRROR:-}" ]; then
    printf '%s\n' "${AURI_DATA_MIRROR%/}/${tag}" "${AURI_DATA_MIRROR}"
  elif [ -n "${AURI_MIRROR:-}" ]; then
    printf '%s\n' "${AURI_MIRROR}" \
      "${AURI_MIRROR%/}/auritype-data/releases/download/${tag}" \
      "${AURI_MIRROR%/}/${tag}"
  else
    printf '%s\n' "https://github.com/auritype/auritype-data/releases/download/${tag}"
  fi
}

rpm_arch() {
  case "$1" in
    amd64) echo x86_64 ;;
    arm64) echo aarch64 ;;
    *) echo "$1" ;;
  esac
}

stage_remote_deb() {
  local -a lib_bases_arr data_lex_bases_arr data_model_bases_arr
  mapfile -t lib_bases_arr < <(lib_bases)
  mapfile -t data_lex_bases_arr < <(data_bases "${AURITYPE_DATA_LEXICONS_TAG}")
  mapfile -t data_model_bases_arr < <(data_bases "${AURITYPE_DATA_MODEL_TAG}")

  echo "== Fetching libauri ${LIBAURI_DEB_VERSION} (${ARCH}) =="
  fetch_one "libauri1_${LIBAURI_DEB_VERSION}_${ARCH}.deb" "${lib_bases_arr[@]}"
  fetch_one "libauri-common_${LIBAURI_DEB_VERSION}_all.deb" "${lib_bases_arr[@]}"
  fetch_one "auritype-personalizationd_${LIBAURI_DEB_VERSION}_${ARCH}.deb" "${lib_bases_arr[@]}"
  if [ "${WITH_CLOUD}" -eq 1 ]; then
    fetch_one "auritype-cloud-helper_${LIBAURI_DEB_VERSION}_${ARCH}.deb" "${lib_bases_arr[@]}"
  fi

  echo "== Fetching auritype-data ${AURITYPE_DATA_DEB_VERSION} =="
  fetch_one "auritype-pinyin-data_${AURITYPE_DATA_DEB_VERSION}_all.deb" "${data_lex_bases_arr[@]}"
  fetch_one "auritype-wubi-data_${AURITYPE_DATA_DEB_VERSION}_all.deb" "${data_lex_bases_arr[@]}"
  if [ "${WITH_MODEL}" -eq 1 ]; then
    fetch_one "auritype-model-4m_${AURITYPE_DATA_DEB_VERSION}_all.deb" "${data_model_bases_arr[@]}"
  fi
}

stage_remote_rpm() {
  local rarch
  rarch="$(rpm_arch "${ARCH}")"
  local lv="${LIBAURI_DEB_VERSION}" dv="${AURITYPE_DATA_DEB_VERSION}"
  local -a lib_bases_arr data_lex_bases_arr data_model_bases_arr
  mapfile -t lib_bases_arr < <(lib_bases)
  mapfile -t data_lex_bases_arr < <(data_bases "${AURITYPE_DATA_LEXICONS_TAG}")
  mapfile -t data_model_bases_arr < <(data_bases "${AURITYPE_DATA_MODEL_TAG}")

  local rdist="${LIBAURI_RPM_DIST:-}"
  echo "== Fetching libauri ${lv} (${rarch}) =="
  fetch_one "libauri1-${lv}${rdist}.${rarch}.rpm" "${lib_bases_arr[@]}"
  fetch_one "libauri-common-${lv}${rdist}.noarch.rpm" "${lib_bases_arr[@]}"
  fetch_one "auritype-personalizationd-${lv}${rdist}.${rarch}.rpm" "${lib_bases_arr[@]}"
  if [ "${WITH_CLOUD}" -eq 1 ]; then
    fetch_one "auritype-cloud-helper-${lv}${rdist}.${rarch}.rpm" "${lib_bases_arr[@]}"
  fi

  echo "== Fetching auritype-data ${dv} =="
  fetch_one "auritype-pinyin-data-${dv}.noarch.rpm" "${data_lex_bases_arr[@]}"
  fetch_one "auritype-wubi-data-${dv}.noarch.rpm" "${data_lex_bases_arr[@]}"
  if [ "${WITH_MODEL}" -eq 1 ]; then
    fetch_one "auritype-model-4m-${dv}.noarch.rpm" "${data_model_bases_arr[@]}"
  fi
}

# ---------------------------------------------------------------------------
# local: copy already-built packages from sibling checkouts
# ---------------------------------------------------------------------------
if [ -n "${LIBAURI_SRC:-}" ]; then
  LIBAURI_ROOT="${LIBAURI_SRC}"
elif [ -d "${ROOT}/../libauri" ]; then
  LIBAURI_ROOT="$(cd "${ROOT}/../libauri" && pwd)"
else
  LIBAURI_ROOT=""
fi

if [ -n "${AURITYPE_DATA_SRC:-}" ]; then
  DATA_ROOT="${AURITYPE_DATA_SRC}"
elif [ -d "${ROOT}/../auritype-data" ]; then
  DATA_ROOT="$(cd "${ROOT}/../auritype-data" && pwd)"
else
  DATA_ROOT=""
fi

# Generic sibling staging for one upstream repo. Sets globals consumed by
# has_match/copy_match (defined here, called from stage_local_* below):
#   STAGE_SEARCH (array), STAGE_REPO_ROOT, STAGE_REPO_LABEL
stage_local() {
  local format="$1"
  STAGE_REPO_ROOT="$2"
  STAGE_REPO_LABEL="$3"

  STAGE_SEARCH=()
  if [ "${format}" = "deb" ]; then
    STAGE_SEARCH=("${STAGE_REPO_ROOT}/dist/packages" "${STAGE_REPO_ROOT}/dist")
  else
    STAGE_SEARCH=("${STAGE_REPO_ROOT}/dist/rpms" "${STAGE_REPO_ROOT}/dist/packages" "${STAGE_REPO_ROOT}/dist")
  fi

  has_match() {
    local pattern="$1"
    local dir f base
    for dir in "${STAGE_SEARCH[@]}"; do
      [ -d "${dir}" ] || continue
      shopt -s nullglob
      for f in "${dir}"/${pattern}; do
        base="$(basename "${f}")"
        case "${base}" in
          *-debuginfo-*|*-debugsource-*|*.src.rpm) continue ;;
        esac
        shopt -u nullglob
        return 0
      done
      shopt -u nullglob
    done
    return 1
  }

  copy_match() {
    local pattern="$1" label="$2" required="$3"
    local -a found=()
    local dir f base
    for dir in "${STAGE_SEARCH[@]}"; do
      [ -d "${dir}" ] || continue
      shopt -s nullglob
      for f in "${dir}"/${pattern}; do
        base="$(basename "${f}")"
        case "${base}" in
          *-debuginfo-*|*-debugsource-*|*.src.rpm) continue ;;
        esac
        found+=("${f}")
      done
      shopt -u nullglob
      [ "${#found[@]}" -gt 0 ] && break
    done
    if [ "${#found[@]}" -eq 0 ]; then
      if [ "${required}" -eq 1 ]; then
        die "missing ${label} (${pattern}) under ${STAGE_REPO_ROOT}/dist. Build the package in the ${STAGE_REPO_LABEL} repo first (make debs/rpms), or use --upstream=remote."
      fi
      echo "  SKIP ${label}"
      return 0
    fi
    if [ "${#found[@]}" -ne 1 ]; then
      die "expected 1 ${label} (${pattern}) under ${STAGE_REPO_ROOT}/dist, found ${#found[@]}"
    fi
    base="$(basename "${found[0]}")"
    if [ -f "${OUT_DIR}/${base}" ]; then
      echo "  KEEP ${base}"
    else
      cp -f "${found[0]}" "${OUT_DIR}/${base}"
      echo "  COPY ${base}"
    fi
  }
}

stage_local_libauri() {
  local format="$1"
  if [ ! -d "${LIBAURI_ROOT}" ]; then
    if [ -n "${LIBAURI_SRC:-}" ]; then
      die "LIBAURI_SRC is not a directory: ${LIBAURI_SRC}"
    fi
    die "libauri checkout not found (expected ${ROOT}/../libauri, or set LIBAURI_SRC); use --upstream=remote for a single-checkout build"
  fi
  stage_local "${format}" "${LIBAURI_ROOT}" libauri

  if [ "${format}" = "deb" ]; then
    if ! has_match "libauri1_*_${ARCH}.deb" \
      || ! has_match "libauri-common_*_all.deb" \
      || ! has_match "auritype-personalizationd_*_${ARCH}.deb"; then
      echo "== Building libauri .deb in ${LIBAURI_ROOT} =="
      env -u CARGO_TARGET_DIR make -C "${LIBAURI_ROOT}" debs
    fi
  elif ! has_match "libauri1-*.rpm" \
    || ! has_match "libauri-common-*.noarch.rpm" \
    || ! has_match "auritype-personalizationd-*.rpm"; then
    if make -C "${LIBAURI_ROOT}" -n rpms >/dev/null 2>&1; then
      echo "== Building libauri .rpm in ${LIBAURI_ROOT} =="
      env -u CARGO_TARGET_DIR make -C "${LIBAURI_ROOT}" rpms
    fi
  fi

  echo "== Staging libauri packages from ${LIBAURI_ROOT} =="
  if [ "${format}" = "deb" ]; then
    copy_match "libauri1_*_${ARCH}.deb" "libauri1" 1
    copy_match "libauri-common_*_all.deb" "libauri-common" 1
    copy_match "auritype-personalizationd_*_${ARCH}.deb" "auritype-personalizationd" 1
    if [ "${WITH_CLOUD}" -eq 1 ]; then
      copy_match "auritype-cloud-helper_*_${ARCH}.deb" "auritype-cloud-helper" 1
    fi
  else
    copy_match "libauri1-*.rpm" "libauri1" 1
    copy_match "libauri-common-*.noarch.rpm" "libauri-common" 1
    copy_match "auritype-personalizationd-*.rpm" "auritype-personalizationd" 1
    if [ "${WITH_CLOUD}" -eq 1 ]; then
      copy_match "auritype-cloud-helper-*.rpm" "auritype-cloud-helper" 1
    fi
  fi
}

stage_local_data() {
  local format="$1"
  if [ ! -d "${DATA_ROOT}" ]; then
    if [ -n "${AURITYPE_DATA_SRC:-}" ]; then
      die "AURITYPE_DATA_SRC is not a directory: ${AURITYPE_DATA_SRC}"
    fi
    die "auritype-data checkout not found (expected ${ROOT}/../auritype-data, or set AURITYPE_DATA_SRC); use --upstream=remote for a single-checkout build"
  fi
  stage_local "${format}" "${DATA_ROOT}" auritype-data

  if [ "${format}" = "deb" ]; then
    if ! has_match "auritype-pinyin-data_*_all.deb" \
      || ! has_match "auritype-wubi-data_*_all.deb" \
      || { [ "${WITH_MODEL}" -eq 1 ] && ! has_match "auritype-model-4m_*_all.deb"; }; then
      echo "== Building auritype-data .deb in ${DATA_ROOT} =="
      make -C "${DATA_ROOT}" debs
    fi
  elif ! has_match "auritype-pinyin-data-*.noarch.rpm" \
    || ! has_match "auritype-wubi-data-*.noarch.rpm" \
    || { [ "${WITH_MODEL}" -eq 1 ] && ! has_match "auritype-model-4m-*.noarch.rpm"; }; then
    if make -C "${DATA_ROOT}" -n rpms >/dev/null 2>&1; then
      echo "== Building auritype-data .rpm in ${DATA_ROOT} =="
      make -C "${DATA_ROOT}" rpms
    fi
  fi

  echo "== Staging auritype-data packages from ${DATA_ROOT} =="
  if [ "${format}" = "deb" ]; then
    copy_match "auritype-pinyin-data_*_all.deb" "auritype-pinyin-data" 1
    copy_match "auritype-wubi-data_*_all.deb" "auritype-wubi-data" 1
    if [ "${WITH_MODEL}" -eq 1 ]; then
      copy_match "auritype-model-4m_*_all.deb" "auritype-model-4m" 1
    fi
  else
    copy_match "auritype-pinyin-data-*.noarch.rpm" "auritype-pinyin-data" 1
    copy_match "auritype-wubi-data-*.noarch.rpm" "auritype-wubi-data" 1
    if [ "${WITH_MODEL}" -eq 1 ]; then
      copy_match "auritype-model-4m-*.noarch.rpm" "auritype-model-4m" 1
    fi
  fi
}

# ---------------------------------------------------------------------------
case "${FORMAT}" in
  deb)
    if [ "${UPSTREAM_MODE}" = "local" ]; then
      stage_local_libauri deb
      stage_local_data deb
    else
      stage_remote_deb
    fi
    ;;
  rpm)
    if [ "${UPSTREAM_MODE}" = "local" ]; then
      stage_local_libauri rpm
      stage_local_data rpm
    else
      stage_remote_rpm
    fi
    ;;
esac

echo "OK  Upstream packages staged in ${OUT_DIR} (upstream=${UPSTREAM_MODE})"
