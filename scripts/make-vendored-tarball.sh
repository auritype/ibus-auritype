#!/usr/bin/env bash
# Produce an air-gapped, offline-buildable vendored source tarball for
# ibus-auritype (panel/ Rust crates vendored in vendor/ + .cargo/config.toml).
#
# Usage:
#   bash scripts/make-vendored-tarball.sh [out_dir, default <repo>/dist/source]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${1:-${ROOT}/dist/source}"
FULL_VER="$(tr -d '[:space:]' < "${ROOT}/VERSION")"
UPSTREAM_VER="${FULL_VER%-*}"
PREFIX="ibus-auritype-${UPSTREAM_VER}"

mkdir -p "${OUT_DIR}"
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/ibus-auritype-vendor-XXXXXX")"
cleanup() { rm -rf "${STAGE}"; }
trap cleanup EXIT

TREE="${STAGE}/${PREFIX}"
mkdir -p "${TREE}"

# Copy source tree excluding build/git/dist artifacts and non-essential caches.
tar -C "${ROOT}" \
  --exclude='.git' \
  --exclude='./dist' \
  --exclude='./data' \
  --exclude='./panel/target' \
  --exclude='./panel/data/fonts/*.ttf' \
  --exclude='./bridge/.venv' \
  --exclude='./bridge/.pytest_cache' \
  --exclude='./bridge/.mypy_cache' \
  --exclude='./bridge/.ruff_cache' \
  --exclude='__pycache__' \
  --exclude='./packaging/debian/.debhelper' \
  --exclude='./packaging/debian/.panel-target' \
  --exclude='./packaging/debian/.cargo*' \
  --exclude='./packaging/debian/files' \
  --exclude='./packaging/debian/ibus-auritype' \
  --exclude='./packaging/debian/ibus-auritype-setup' \
  --exclude='./packaging/debian/tmp' \
  --exclude='./packaging/debian/*.substvars' \
  --exclude='./packaging/debian/*.log' \
  --exclude='./packaging/rpm/.docker-cache' \
  --exclude='./packaging/rpm/.rpmbuild' \
  -cf - . | tar -C "${TREE}" -xf -

echo "== cargo vendor (panel/Cargo.toml) =="
mkdir -p "${TREE}/.cargo" "${TREE}/panel/.cargo"
(
  cd "${TREE}"
  cargo vendor --manifest-path panel/Cargo.toml --locked vendor > .cargo/config.toml
  sed 's|directory = "vendor"|directory = "../vendor"|' .cargo/config.toml > panel/.cargo/config.toml
)

TARBALL="${OUT_DIR}/${PREFIX}-vendored.tar.xz"
tar -C "${STAGE}" --sort=name --owner=0 --group=0 --numeric-owner -cJf "${TARBALL}.tmp" "${PREFIX}"
mv -f "${TARBALL}.tmp" "${TARBALL}"
(cd "${OUT_DIR}" && sha256sum "$(basename "${TARBALL}")" > "$(basename "${TARBALL}").sha256")
echo "OK  ${TARBALL} ($(du -h "${TARBALL}" | awk '{print $1}'))"
