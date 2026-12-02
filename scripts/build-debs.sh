#!/usr/bin/env bash
# Debian packaging entrypoint for ibus-auritype (+ ibus-auritype-setup).
#
# Core engine packages (libauri1, libauri-dev, libauri-common,
# auritype-personalizationd, auritype-cloud-helper) are built from
# https://github.com/auritype/libauri.
# Lexicon & 4M model packages are built from
# https://github.com/auritype/auritype-data.
#
# Usage:
#   bash scripts/build-debs.sh [options] [artifact_root]
#
# Options:
#   --bundle             Also assemble single-file offline/beta bundle auritype_*.deb
#                        (fetches pinned upstream .debs if not already in <artifact_root>/packages)
#   --fetch-fonts        Run scripts/fetch-fonts.sh before building if fonts are missing
#   --profile=dev|release
#                        release (default): keep cargo debuginfo for -dbgsym
#                        dev: inject nodbg + parallel=N
#   --sign               Sign .changes (DEB_SIGN_KEY=<fpr>); default -us -uc
#   --wipe-dist          Clear default <repo>/dist/packages before building
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEFAULT_ART_ROOT="${ROOT}/dist"

DO_WIPE_DIST=0
DO_SIGN=0
DO_BUNDLE=0
DO_FETCH_FONTS=0
PROFILE="release"

while [ $# -gt 0 ]; do
  case "$1" in
    --wipe-dist) DO_WIPE_DIST=1; shift ;;
    --sign) DO_SIGN=1; shift ;;
    --bundle|--full) DO_BUNDLE=1; shift ;;
    --fetch-fonts) DO_FETCH_FONTS=1; shift ;;
    --profile=*) PROFILE="${1#--profile=}"; shift ;;
    --profile)
      shift
      PROFILE="${1:-}"
      [ -n "${PROFILE}" ] || { echo "ERROR: --profile requires dev|release" >&2; exit 2; }
      shift
      ;;
    -h|--help)
      sed -n '2,23p' "$0"
      exit 0
      ;;
    -*)
      echo "ERROR: unknown flag: $1" >&2
      exit 2
      ;;
    *)
      break
      ;;
  esac
done

ART_ROOT="${1:-${DEFAULT_ART_ROOT}}"
PKG_DIR="${ART_ROOT}/packages"

case "${PROFILE}" in
  dev|release) ;;
  *) echo "ERROR: --profile must be dev|release, got: ${PROFILE}" >&2; exit 2 ;;
esac

apply_profile() {
  local opts="${DEB_BUILD_OPTIONS:-}"
  case "${PROFILE}" in
    dev)
      case " ${opts} " in
        *" nodbg "*) ;;
        *) opts="${opts:+${opts} }nodbg" ;;
      esac
      if ! [[ "${opts}" =~ parallel=[0-9]+ ]]; then
        opts="${opts:+${opts} }parallel=$(nproc 2>/dev/null || echo 2)"
      fi
      ;;
    release)
      if [[ " ${opts} " == *" nodbg "* ]]; then
        echo "WARNING: profile=release with DEB_BUILD_OPTIONS containing nodbg" >&2
      fi
      ;;
  esac
  export DEB_BUILD_OPTIONS="${opts}"
}
apply_profile

echo "== [pre] Version gate (VERSION <-> changelog <-> component XML) =="
bash "${ROOT}/scripts/check-version.sh"
echo "== [pre] profile=${PROFILE} bundle=${DO_BUNDLE} DEB_BUILD_OPTIONS=${DEB_BUILD_OPTIONS:-<empty>} =="

# Ensure candidate fonts are staged (downloaded from fonts-v1 or local mirror).
FONTS_MISSING=0
for font in AlibabaPuHuiTi-3-55-Regular.ttf AlibabaPuHuiTi-3-55-Regular-L3.ttf; do
  if [ ! -f "${ROOT}/panel/data/fonts/${font}" ]; then
    FONTS_MISSING=1
  fi
done
if [ "${FONTS_MISSING}" -eq 1 ]; then
  if [ "${DO_FETCH_FONTS}" -eq 1 ] || [ -n "${AURI_FONT_MIRROR:-}" ]; then
    echo "== [pre] Fetching Alibaba PuHuiTi fonts =="
    bash "${ROOT}/scripts/fetch-fonts.sh"
  else
    echo "ERROR: missing candidate fonts in panel/data/fonts/." >&2
    echo "       Run: bash scripts/fetch-fonts.sh (or set AURI_FONT_MIRROR=file:///path/to/fonts-v1)" >&2
    exit 1
  fi
fi

if [ "${DO_WIPE_DIST}" -eq 1 ]; then
  art_real="$(cd "${ART_ROOT}" 2>/dev/null && pwd -P || echo "${ART_ROOT}")"
  def_real="$(cd "${DEFAULT_ART_ROOT}" 2>/dev/null && pwd -P || echo "${DEFAULT_ART_ROOT}")"
  if [ "${art_real}" = "${def_real}" ] || [ "${ART_ROOT}" = "${DEFAULT_ART_ROOT}" ]; then
    echo "== [0/3] --wipe-dist: clearing ${PKG_DIR} =="
    rm -rf "${PKG_DIR}"
  else
    echo "NOTE: --wipe-dist ignored for out-of-tree artifact root ${ART_ROOT}" >&2
  fi
fi

if [ "${DO_SIGN}" -eq 1 ]; then
  DPKG_COMMON=()
  if [ -n "${DEB_SIGN_KEY:-}" ]; then
    DPKG_COMMON+=("-k${DEB_SIGN_KEY}")
  fi
else
  DPKG_COMMON=(-us -uc)
fi

# Official Debian/sbuild/OBS builders satisfy Build-Depends (including cargo/rustc)
# via apt and never need -d. On developer/CI hosts using rustup instead of apt's
# cargo/rustc packages, verify all non-Rust Build-Depends are present before
# allowing dpkg-buildpackage -d.
if command -v dpkg-checkbuilddeps >/dev/null 2>&1; then
  unmet="$(cd "${ROOT}/packaging" && dpkg-checkbuilddeps 2>&1 || true)"
  if [ -n "${unmet}" ]; then
    non_rust="$(printf '%s\n' "${unmet}" \
      | sed -E 's/.*Unmet build dependencies: *//' \
      | tr ' ' '\n' \
      | grep -Ev '^(cargo|rustc|\(.*|\)|>=|<=|=|[0-9].*)$' || true)"
    if [ -z "${non_rust}" ] && command -v cargo >/dev/null 2>&1 && command -v rustc >/dev/null 2>&1; then
      echo "NOTE: cargo/rustc provided by rustup ($(rustc --version)); non-Rust Build-Depends satisfied."
      DPKG_COMMON+=(-d)
    fi
  fi
fi

mkdir -p "${PKG_DIR}"

collect_packages() {
  local f
  shopt -s nullglob
  for f in \
    "${ROOT}"/*.deb "${ROOT}"/*.ddeb \
    "${ROOT}"/*.changes "${ROOT}"/*.buildinfo \
    "${ROOT}"/packaging/*.deb "${ROOT}"/packaging/*.ddeb \
    "${ROOT}"/packaging/*.changes "${ROOT}"/packaging/*.buildinfo
  do
    mv -f "$f" "${PKG_DIR}/"
  done
  shopt -u nullglob
}

assert_repo_root_clean() {
  local leftover
  leftover="$(find "${ROOT}" -maxdepth 1 \( \
    -name '*.deb' -o -name '*.ddeb' -o -name '*.changes' -o -name '*.buildinfo' \
  \) -print 2>/dev/null || true)"
  if [ -n "${leftover}" ]; then
    echo "ERROR: uncollected package artifacts left in repo root:" >&2
    printf '%s\n' "${leftover}" >&2
    exit 1
  fi
}

echo "== [1/3] dpkg-buildpackage -b (cwd=packaging/) =="
(
  cd "${ROOT}/packaging"
  dpkg-buildpackage -b "${DPKG_COMMON[@]}"
)

echo "== [2/3] Collecting .deb artifacts -> ${PKG_DIR}/ =="
collect_packages
assert_repo_root_clean

{
  echo "art_root=${ART_ROOT}"
  echo "date_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "host=$(uname -srmo 2>/dev/null || uname -srm)"
  echo "arch=$(dpkg --print-architecture 2>/dev/null || uname -m)"
  echo "rustc=$(rustc --version 2>/dev/null || echo missing)"
  echo "cargo=$(cargo --version 2>/dev/null || echo missing)"
  echo "profile=${PROFILE}"
  echo "bundle=${DO_BUNDLE}"
  echo "deb_build_options=${DEB_BUILD_OPTIONS:-}"
  echo "signed=${DO_SIGN}"
  echo "package_version=$(tr -d '[:space:]' < "${ROOT}/VERSION")"
} > "${PKG_DIR}/build-env.txt"

if [ "${DO_BUNDLE}" -eq 1 ]; then
  echo "== [3/3] Fetching pinned upstream packages & assembling auritype bundle =="
  bash "${ROOT}/scripts/fetch-upstream-pkgs.sh" --format=deb "${PKG_DIR}"
  bash "${ROOT}/scripts/pack-bundle.sh" "${PKG_DIR}"
else
  echo "== [3/3] Split build complete (use --bundle or make bundle-deb for offline single-file bundle) =="
fi

bash "${ROOT}/scripts/check-version.sh" --packages "${PKG_DIR}"

echo
echo "Artifacts in ${PKG_DIR}:"
shopt -s nullglob
pkg_files=("${PKG_DIR}/"*.deb "${PKG_DIR}/"*.ddeb)
shopt -u nullglob
if [ "${#pkg_files[@]}" -gt 0 ]; then
  ls -lh "${pkg_files[@]}" | awk '{print "   "$9" ("$5")"}'
else
  echo "ERROR: no .deb/.ddeb produced in ${PKG_DIR}" >&2
  exit 1
fi
