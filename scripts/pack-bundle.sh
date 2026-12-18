#!/usr/bin/env bash
# Assemble the single-file offline / public-beta convenience bundle:
#
#   libauri1 + libauri-common + auritype-personalizationd
#   + auritype-pinyin-data + auritype-wubi-data [+ auritype-model-4m]
#   + ibus-auritype [+ ibus-auritype-setup]
#   -> auritype_<ibus_version>_<arch>.deb
#
# NOTE:
#   - Standard Linux distribution path is a signed APT repository with split
#     packages so ibus-auritype and fcitx5-auritype can coexist cleanly.
#   - ibus-auritype-setup's 4 launcher/desktop files are merged into this
#     single-file bundle, while its GTK4/libadwaita (>= 1.4) dependencies are
#     placed in Recommends (not Depends): modern desktops (Ubuntu 24.04+,
#     Debian 13+) get the settings GUI automatically, while Debian 12,
#     Ubuntu 22.04, Kylin V10, and UOS V20 still install cleanly with 1 file.
#   - Upstream packages may carry independent versions (e.g. libauri 2.1.0-1,
#     auritype-data 2026.12.02-1, ibus-auritype 2.0.1-1); each bundled package's
#     exact version is preserved in Provides.
#
# Usage:
#   bash scripts/pack-bundle.sh [packages_dir, default <repo>/dist/packages]
set -euo pipefail
umask 022

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_DIR="${1:-${ROOT}/dist/packages}"

die() { echo "ERROR: $*" >&2; exit 1; }

[ -d "${PKG_DIR}" ] || die "packages directory not found: ${PKG_DIR}"
command -v dpkg-deb >/dev/null 2>&1 || die "dpkg-deb is required"
dpkg-deb --help 2>/dev/null | grep -q -- '--root-owner-group' \
  || die "dpkg-deb does not support --root-owner-group"

one_deb() {
  local pattern="$1"
  local label="$2"
  local files=()
  shopt -s nullglob
  # shellcheck disable=SC2206 # ${pattern} is an intentional unquoted glob
  files=("${PKG_DIR}"/${pattern})
  shopt -u nullglob
  [ "${#files[@]}" -eq 1 ] || die "expected exactly 1 ${label} (${pattern}), found ${#files[@]}"
  printf '%s\n' "${files[0]}"
}

opt_deb() {
  local pattern="$1"
  local label="$2"
  local files=()
  shopt -s nullglob
  # shellcheck disable=SC2206 # ${pattern} is an intentional unquoted glob
  files=("${PKG_DIR}"/${pattern})
  shopt -u nullglob
  [ "${#files[@]}" -le 1 ] || die "expected at most 1 ${label} (${pattern}), found ${#files[@]}"
  if [ "${#files[@]}" -eq 1 ]; then
    printf '%s\n' "${files[0]}"
  fi
}

LIB_DEB="$(one_deb 'libauri1_*.deb' 'libauri1')"
COMMON_DEB="$(one_deb 'libauri-common_*.deb' 'libauri-common')"
PERS_DEB="$(one_deb 'auritype-personalizationd_*.deb' 'auritype-personalizationd')"
DATA_DEB="$(one_deb 'auritype-pinyin-data_*.deb' 'auritype-pinyin-data')"
WUBI_DEB="$(one_deb 'auritype-wubi-data_*.deb' 'auritype-wubi-data')"
IBUS_DEB="$(one_deb 'ibus-auritype_*.deb' 'ibus-auritype')"
SETUP_DEB="$(opt_deb 'ibus-auritype-setup_*.deb' 'ibus-auritype-setup')"
MODEL_DEB="$(opt_deb 'auritype-model-4m_*.deb' 'auritype-model-4m')"

ver_of() { dpkg-deb -f "$1" Version; }
arch_of() { dpkg-deb -f "$1" Architecture; }

IBUS_VER="$(ver_of "${IBUS_DEB}")"
LIB_ARCH="$(arch_of "${LIB_DEB}")"
PERS_ARCH="$(arch_of "${PERS_DEB}")"
IBUS_ARCH="$(arch_of "${IBUS_DEB}")"
COMMON_ARCH="$(arch_of "${COMMON_DEB}")"
DATA_ARCH="$(arch_of "${DATA_DEB}")"
WUBI_ARCH="$(arch_of "${WUBI_DEB}")"

[ "${LIB_ARCH}" = "${IBUS_ARCH}" ] || die "arch mismatch: libauri1=${LIB_ARCH} vs ibus-auritype=${IBUS_ARCH}"
[ "${LIB_ARCH}" = "${PERS_ARCH}" ] || die "arch mismatch: libauri1=${LIB_ARCH} vs auritype-personalizationd=${PERS_ARCH}"
[ "${COMMON_ARCH}" = "all" ] || die "libauri-common must be Architecture: all, got ${COMMON_ARCH}"
[ "${DATA_ARCH}" = "all" ] || die "auritype-pinyin-data must be Architecture: all, got ${DATA_ARCH}"
[ "${WUBI_ARCH}" = "all" ] || die "auritype-wubi-data must be Architecture: all, got ${WUBI_ARCH}"
[ "${LIB_ARCH}" != "all" ] || die "libauri1 must not be Architecture: all"

BUNDLED_DEBS=(
  "${LIB_DEB}"
  "${COMMON_DEB}"
  "${PERS_DEB}"
  "${DATA_DEB}"
  "${WUBI_DEB}"
  "${IBUS_DEB}"
)
if [ -n "${SETUP_DEB}" ]; then
  BUNDLED_DEBS+=("${SETUP_DEB}")
fi
if [ -n "${MODEL_DEB}" ]; then
  BUNDLED_DEBS+=("${MODEL_DEB}")
fi

# Gate: zero overlapping file paths across all split packages!
python3 - "${BUNDLED_DEBS[@]}" <<'PY'
import subprocess
import sys

seen: dict[str, str] = {}
conflicts: list[tuple[str, str, str]] = []
for deb in sys.argv[1:]:
    pkg = subprocess.check_output(["dpkg-deb", "-f", deb, "Package"], text=True).strip()
    out = subprocess.check_output(["dpkg-deb", "-c", deb], text=True)
    for line in out.splitlines():
        if not line or line.startswith("d"):
            continue
        parts = line.split(None, 5)
        if len(parts) < 6:
            continue
        path = parts[5].split(" -> ", 1)[0].lstrip("./")
        if not path:
            continue
        if path in seen and seen[path] != pkg:
            conflicts.append((path, seen[path], pkg))
        else:
            seen[path] = pkg

if conflicts:
    print("ERROR: file path overlap detected between split packages:", file=sys.stderr)
    for path, a, b in conflicts[:20]:
        print(f"  /{path}: {a} vs {b}", file=sys.stderr)
    sys.exit(1)
PY

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/auri-bundle-XXXXXX")"
cleanup() { rm -rf "${STAGE}"; }
trap cleanup EXIT

ROOTFS="${STAGE}/root"
CTRL="${STAGE}/ctrl"
mkdir -p "${ROOTFS}" "${CTRL}"

BUNDLED_NAMES=()
for deb in "${BUNDLED_DEBS[@]}"; do
  name="$(dpkg-deb -f "${deb}" Package)"
  BUNDLED_NAMES+=("${name}")
  dpkg-deb -x "${deb}" "${ROOTFS}"
  mkdir -p "${CTRL}/${name}"
  dpkg-deb -e "${deb}" "${CTRL}/${name}"
done

if [ -f "${ROOTFS}/usr/share/doc/ibus-auritype/copyright" ]; then
  mkdir -p "${ROOTFS}/usr/share/doc/auritype"
  cp -a "${ROOTFS}/usr/share/doc/ibus-auritype/copyright" \
    "${ROOTFS}/usr/share/doc/auritype/copyright"
  if [ -f "${ROOTFS}/usr/share/doc/ibus-auritype/changelog.Debian.gz" ]; then
    cp -a "${ROOTFS}/usr/share/doc/ibus-auritype/changelog.Debian.gz" \
      "${ROOTFS}/usr/share/doc/auritype/changelog.Debian.gz"
  fi
fi

merge_script() {
  local dest="$1"
  shift
  local src have=0 delim
  for src in "$@"; do
    [ -f "${src}" ] && have=1
  done
  [ "${have}" -eq 1 ] || return 0
  {
    echo '#!/bin/sh'
    echo 'set -e'
    for src in "$@"; do
      [ -f "${src}" ] || continue
      delim="AURI_MAINT_EOF"
      while grep -qx "${delim}" "${src}"; do
        delim="${delim}_X"
      done
      echo "# --- $(basename "$(dirname "${src}")")/$(basename "${src}") ---"
      echo "sh -e -s -- \"\$@\" <<'${delim}'"
      cat "${src}"
      echo
      echo "${delim}"
    done
  } > "${dest}"
  chmod 755 "${dest}"
}

merge_text() {
  local dest="$1"
  shift
  local src existing=()
  for src in "$@"; do
    [ -f "${src}" ] && existing+=("${src}")
  done
  [ "${#existing[@]}" -gt 0 ] || return 0
  cat "${existing[@]}" > "${dest}"
  chmod 644 "${dest}"
}

merge_unique_lines() {
  local dest="$1"
  shift
  local src existing=()
  for src in "$@"; do
    [ -f "${src}" ] && existing+=("${src}")
  done
  [ "${#existing[@]}" -gt 0 ] || return 0
  awk 'NF && !seen[$0]++' "${existing[@]}" > "${dest}"
  chmod 644 "${dest}"
}

mkdir -p "${ROOTFS}/DEBIAN"

POSTINST_SRCS=()
PREINST_SRCS=()
PRERM_SRCS=()
POSTRM_SRCS=()
TRIGGERS_SRCS=()
SHLIBS_SRCS=()
SYMBOLS_SRCS=()
CONFFILES_SRCS=()

for name in "${BUNDLED_NAMES[@]}"; do
  POSTINST_SRCS+=("${CTRL}/${name}/postinst")
  PREINST_SRCS+=("${CTRL}/${name}/preinst")
  TRIGGERS_SRCS+=("${CTRL}/${name}/triggers")
  SHLIBS_SRCS+=("${CTRL}/${name}/shlibs")
  SYMBOLS_SRCS+=("${CTRL}/${name}/symbols")
  CONFFILES_SRCS+=("${CTRL}/${name}/conffiles")
done
# Reverse order for removal scripts so frontend stops before runtime libs.
for (( idx=${#BUNDLED_NAMES[@]}-1 ; idx>=0 ; idx-- )); do
  name="${BUNDLED_NAMES[$idx]}"
  PRERM_SRCS+=("${CTRL}/${name}/prerm")
  POSTRM_SRCS+=("${CTRL}/${name}/postrm")
done

merge_script "${ROOTFS}/DEBIAN/postinst" "${POSTINST_SRCS[@]}"
merge_script "${ROOTFS}/DEBIAN/preinst" "${PREINST_SRCS[@]}"
merge_script "${ROOTFS}/DEBIAN/prerm" "${PRERM_SRCS[@]}"
merge_script "${ROOTFS}/DEBIAN/postrm" "${POSTRM_SRCS[@]}"
merge_unique_lines "${ROOTFS}/DEBIAN/triggers" "${TRIGGERS_SRCS[@]}"
merge_text "${ROOTFS}/DEBIAN/shlibs" "${SHLIBS_SRCS[@]}"
merge_text "${ROOTFS}/DEBIAN/symbols" "${SYMBOLS_SRCS[@]}"
merge_text "${ROOTFS}/DEBIAN/conffiles" "${CONFFILES_SRCS[@]}"

CTRL_PATHS=()
for name in "${BUNDLED_NAMES[@]}"; do
  CTRL_PATHS+=("${CTRL}/${name}/control")
done

python3 - "${ROOTFS}" "${IBUS_VER}" "${LIB_ARCH}" "${CTRL_PATHS[@]}" <<'PY'
import os
import sys

root, bundle_ver, arch = sys.argv[1:4]
ctrl_paths = sys.argv[4:]


def field(path, name):
    text = open(path, encoding="utf-8").read().replace("\r\n", "\n")
    lines = text.split("\n")
    value = []
    capturing = False
    prefix = name + ":"
    for line in lines:
        if not capturing:
            if line.startswith(prefix):
                capturing = True
                value.append(line.split(":", 1)[1].strip())
            continue
        if line.startswith((" ", "\t")):
            value.append(line.strip())
            continue
        break
    return " ".join(part for part in value if part).strip()


def dep_name(item):
    head = item.split("|", 1)[0].strip()
    return head.split("(", 1)[0].strip()


def split_deps(raw):
    return [part.strip() for part in raw.split(",") if part.strip()]


bundled_versions = {}
for p in ctrl_paths:
    pkg = field(p, "Package")
    ver = field(p, "Version")
    bundled_versions[pkg] = ver
bundled_set = set(bundled_versions.keys())


def keep(item):
    names = [dep_name(alt) for alt in item.split("|")]
    return not any(name in bundled_set for name in names)


seen_deps = set()
deps = []
seen_recs = set()
recommends = []

for p in ctrl_paths:
    pkg = field(p, "Package")
    # Demote ibus-auritype-setup's GTK4/libadwaita (>= 1.4) Depends into
    # Recommends on the single-file bundle so Debian 12 / Ubuntu 22.04 /
    # Kylin / UOS install cleanly while Ubuntu 24.04+ / Debian 13+ pull the
    # GUI deps automatically via Recommends.
    if pkg == "ibus-auritype-setup":
        for item in split_deps(field(p, "Depends")):
            if not keep(item) or item in seen_deps or item in seen_recs:
                continue
            seen_recs.add(item)
            recommends.append(item)
    else:
        for item in split_deps(field(p, "Depends")):
            if not keep(item) or item in seen_deps:
                continue
            seen_deps.add(item)
            deps.append(item)
    for item in split_deps(field(p, "Recommends")):
        if not keep(item) or item in seen_deps or item in seen_recs:
            continue
        seen_recs.add(item)
        recommends.append(item)

total = 0
for dirpath, _dirnames, filenames in os.walk(root):
    if dirpath == os.path.join(root, "DEBIAN") or dirpath.startswith(os.path.join(root, "DEBIAN") + os.sep):
        continue
    for name in filenames:
        path = os.path.join(dirpath, name)
        if os.path.islink(path):
            continue
        total += os.path.getsize(path)
installed = (total + 1023) // 1024

provides = ", ".join(f"{name} (= {ver})" for name, ver in bundled_versions.items())
conflicts = ", ".join(bundled_versions.keys())
section = "non-free/utils" if "auritype-model-4m" in bundled_set else "utils"
description = """Chinese input methods for IBus (offline / public-beta single-file bundle)
 AuriType bundles the BSD-3-Clause libauri runtime, shared catalogs and
 config, personalization daemon, Pinyin and Wubi lexicons, optional 4M neural
 reranker, and the IBus frontend into one offline-installable package.
 .
 For multi-frontend setups (side-by-side IBus + Fcitx5) or DFSG-strict
 repositories, prefer the split packages from the APT repository instead.
 The GTK4 settings launcher is included while its gir1.2-adw-1 (>= 1.4)
 runtime remains in Recommends so this single file installs cleanly on both
 Ubuntu 24.04+/Debian 13+ (with GUI) and Debian 12/Ubuntu 22.04/Kylin/UOS."""

lines = [
    "Package: auritype",
    f"Version: {bundle_ver}",
    f"Architecture: {arch}",
    "Maintainer: AuriType Maintainers <dev@auritype.com>",
    f"Section: {section}",
    "Priority: optional",
    f"Installed-Size: {installed}",
]
if deps:
    lines.append("Depends: " + ", ".join(deps))
if recommends:
    lines.append("Recommends: " + ", ".join(recommends))
lines.extend(
    [
        f"Provides: {provides}",
        f"Conflicts: {conflicts}",
        f"Replaces: {conflicts}",
        "Description: " + description,
    ]
)

out = os.path.join(root, "DEBIAN", "control")
with open(out, "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines) + "\n")
os.chmod(out, 0o644)
PY

(
  cd "${ROOTFS}"
  find . -type f ! -path './DEBIAN/*' -printf '%P\n' | sort | while IFS= read -r rel; do
    md5sum "${rel}"
  done
) > "${ROOTFS}/DEBIAN/md5sums"
chmod 644 "${ROOTFS}/DEBIAN/md5sums"

shopt -s nullglob
stale=("${PKG_DIR}"/auritype_*.deb)
shopt -u nullglob
if [ "${#stale[@]}" -gt 0 ]; then
  rm -f "${stale[@]}"
fi

OUT="${PKG_DIR}/auritype_${IBUS_VER}_${LIB_ARCH}.deb"
dpkg-deb --root-owner-group -Zxz --build "${ROOTFS}" "${OUT}" >/dev/null

echo "OK  $(basename "${OUT}")"
echo "    bundled: ${BUNDLED_NAMES[*]}"
echo "    install: sudo apt install ${OUT}"
