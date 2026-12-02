#!/usr/bin/env bash
# Native / containerized RPM packaging entrypoint for ibus-auritype (+ ibus-auritype-setup).
#
# Core engine RPMs (libauri1, libauri-devel, libauri-common,
# auritype-personalizationd, auritype-cloud-helper) are built from auritype/libauri.
# Lexicon & 4M model RPMs are built from auritype/auritype-data.
#
# Usage:
#   bash scripts/build-rpms.sh [options] [artifact_root]
#
# Options:
#   --bundle             Assemble auritype-*.rpm from staged upstream + frontend RPMs
#   --profile=dev|release
#   --base-image=IMAGE   Container base image (default fedora:41; e.g. rockylinux:9, openeuler/openeuler:22.03-lts-sp4)
#   --native             Force host rpmbuild
#   --docker             Force Docker rpmbuild
#   --wipe-dist          Clear default dist/rpms
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEFAULT_ART_ROOT="${ROOT}/dist"

DO_BUNDLE=0
PROFILE="release"
DO_WIPE_DIST=0
RUNNER="auto"
BASE_IMAGE="${RPM_BASE_IMAGE:-fedora:41}"

while [ $# -gt 0 ]; do
  case "$1" in
    --bundle|--full) DO_BUNDLE=1; shift ;;
    --wipe-dist) DO_WIPE_DIST=1; shift ;;
    --native) RUNNER="native"; shift ;;
    --docker) RUNNER="docker"; shift ;;
    --profile=*) PROFILE="${1#--profile=}"; shift ;;
    --base-image=*) BASE_IMAGE="${1#--base-image=}"; shift ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    -*) echo "ERROR: unknown flag: $1" >&2; exit 2 ;;
    *) break ;;
  esac
done

ART_ROOT="${1:-${DEFAULT_ART_ROOT}}"
RPM_DIR="${ART_ROOT}/rpms"

if [ "${RUNNER}" = "auto" ]; then
  if command -v rpmbuild >/dev/null 2>&1; then
    RUNNER="native"
  elif command -v docker >/dev/null 2>&1; then
    RUNNER="docker"
  else
    echo "ERROR: neither rpmbuild nor docker found." >&2
    exit 1
  fi
fi

echo "== [pre] Version & fonts gate =="
bash "${ROOT}/scripts/check-version.sh"
for font in AlibabaPuHuiTi-3-55-Regular.ttf AlibabaPuHuiTi-3-55-Regular-L3.ttf; do
  [ -f "${ROOT}/panel/data/fonts/${font}" ] || {
    echo "ERROR: missing panel/data/fonts/${font} (run scripts/fetch-fonts.sh)" >&2
    exit 1
  }
done

FULL_VER="$(tr -d '[:space:]' < "${ROOT}/VERSION")"
PKG_VERSION="${FULL_VER%-*}"
PKG_RELEASE="${FULL_VER##*-}"

if [ "${DO_WIPE_DIST}" -eq 1 ]; then
  rm -rf "${RPM_DIR}"
fi
mkdir -p "${RPM_DIR}"

RPMBUILD_FLAGS=()
if [ "${PROFILE}" = "dev" ]; then
  RPMBUILD_FLAGS+=(--with nodbg)
fi

if [ "${RUNNER}" = "native" ]; then
  TOPDIR="${ROOT}/packaging/rpm/.rpmbuild"
  mkdir -p "${TOPDIR}"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}
  rpmbuild -bb \
    --define "_topdir ${TOPDIR}" \
    --define "_pkg_version ${PKG_VERSION}" \
    --define "_pkg_release ${PKG_RELEASE}" \
    --define "_src_tree ${ROOT}" \
    "${RPMBUILD_FLAGS[@]}" \
    "${ROOT}/packaging/rpm/ibus-auritype.spec"
  find "${TOPDIR}/RPMS" -type f -name '*.rpm' -exec cp -f {} "${RPM_DIR}/" \;
else
  safe_tag="$(printf '%s' "${BASE_IMAGE}" | tr ':/' '__')"
  IMAGE_TAG="auritype-ibus-rpm-builder:${safe_tag}"
  docker build \
    --file "${ROOT}/packaging/rpm/Dockerfile" \
    --build-arg "BASE_IMAGE=${BASE_IMAGE}" \
    -t "${IMAGE_TAG}" \
    "${ROOT}/packaging/rpm"

  CACHE_ROOT="${ROOT}/packaging/rpm/.docker-cache"
  mkdir -p "${CACHE_ROOT}/panel-target" "${CACHE_ROOT}/cargo-home"

  docker run --rm \
    -v "${ROOT}:/src:ro" \
    -v "${RPM_DIR}:/out" \
    -v "${CACHE_ROOT}:/cache" \
    -e "PKG_VERSION=${PKG_VERSION}" \
    -e "PKG_RELEASE=${PKG_RELEASE}" \
    -e "HOST_UID=$(id -u)" \
    -e "HOST_GID=$(id -g)" \
    "${IMAGE_TAG}" \
    bash -euo pipefail -c '
      TOPDIR=/tmp/rpmbuild
      mkdir -p "${TOPDIR}"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}
      export PANEL_TARGET_DIR=/cache/panel-target
      export CARGO_HOME=/cache/cargo-home
      rpmbuild -bb \
        --define "_topdir ${TOPDIR}" \
        --define "_pkg_version ${PKG_VERSION}" \
        --define "_pkg_release ${PKG_RELEASE}" \
        --define "_src_tree /src" \
        "$@" \
        /src/packaging/rpm/ibus-auritype.spec
      find "${TOPDIR}/RPMS" -type f -name "*.rpm" -exec install -m 644 {} /out/ \;
      chown -R "${HOST_UID}:${HOST_GID}" /out /cache 2>/dev/null || true
    ' -- "${RPMBUILD_FLAGS[@]}"
fi

if [ "${DO_BUNDLE}" -eq 1 ]; then
  bash "${ROOT}/scripts/pack-rpm-bundle.sh" "${RPM_DIR}"
fi

echo "OK  RPMs in ${RPM_DIR}"
