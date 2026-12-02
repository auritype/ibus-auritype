#!/usr/bin/env bash
# Verify Debian packages in dist/packages (split frontend packages + optional
# upstream packages + optional single-file auritype bundle).
#
# Usage:
#   bash scripts/verify-debs.sh [packages_dir, default <repo>/dist/packages]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_DIR="${1:-${ROOT}/dist/packages}"

die() { echo "ERROR: $*" >&2; exit 1; }
ok()  { echo "  OK  $*"; }

deb_member() {
  local deb="$1" member="$2" raw
  raw="$(dpkg-deb --fsys-tarfile "${deb}" | tar -t | grep -F "${member}" | head -1)"
  [ -n "${raw}" ] || die "$(basename "${deb}") missing ${member}"
  dpkg-deb --fsys-tarfile "${deb}" | tar -xO "${raw}"
}

[ -d "${PKG_DIR}" ] || die "packages directory not found: ${PKG_DIR}"

echo "== version =="
bash "${ROOT}/scripts/check-version.sh" --packages "${PKG_DIR}"
ok "VERSION <-> changelog <-> frontend/bundle packages"

shopt -s nullglob
ibus_debs=("${PKG_DIR}"/ibus-auritype_*.deb)
setup_debs=("${PKG_DIR}"/ibus-auritype-setup_*.deb)
bundle_debs=("${PKG_DIR}"/auritype_*.deb)
all_split_debs=()
for f in "${PKG_DIR}"/*.deb; do
  case "$(basename "${f}")" in
    auritype_*.deb) ;;
    *) all_split_debs+=("${f}") ;;
  esac
done
shopt -u nullglob

echo "== verify-debs: ${PKG_DIR} =="

# --- 1. ibus-auritype core frontend package (required) ---
[ "${#ibus_debs[@]}" -eq 1 ] || die "expected 1 ibus-auritype_*.deb, found ${#ibus_debs[@]}"
IBUS_DEB="${ibus_debs[0]}"
ok "ibus core deb: $(basename "${IBUS_DEB}")"

ibus_list="$(dpkg-deb -c "${IBUS_DEB}")"
for path in \
  usr/libexec/ibus-auritype \
  usr/libexec/auritype-panel \
  usr/libexec/auritype-xim \
  usr/bin/auri-doctor \
  usr/share/auritype/ibus-VERSION \
  usr/share/auritype/fonts/AlibabaPuHuiTi-3-55-Regular.ttf \
  usr/share/auritype/fonts/AlibabaPuHuiTi-3-55-Regular-L3.ttf \
  usr/share/ibus/component/com.auritype.ibus.xml \
  usr/lib/systemd/user/auritype-xim.service \
  usr/share/gnome-shell/extensions/auritype-window-origin@auritype/extension.js
do
  echo "${ibus_list}" | grep -q "${path}" || die "ibus-auritype missing ${path}"
done
ok "ibus-auritype required payload present"

# Zero overlap with libauri-common / auritype-personalizationd / auritype-data
for forbidden in \
  usr/share/auritype/config/config.toml \
  usr/share/auritype/emoji/emoji.bin \
  usr/share/auritype/symbol/symbol.bin \
  usr/share/auritype/models/ \
  usr/share/auritype/lexicons/ \
  usr/libexec/auritype-personalizationd \
  usr/lib/systemd/user/auritype-personalization \
  usr/bin/auritype-setup \
  usr/bin/auritype-pinyin-setup
do
  echo "${ibus_list}" | grep -q "${forbidden}" \
    && die "ibus-auritype must NOT own ${forbidden} (belongs to libauri-common / personalizationd / setup / data)"
done
ok "ibus-auritype has zero file overlap with libauri-common, personalizationd, data, and setup"

# Pure Wayland gate: auritype-xim.service must guard on DISPLAY
xim_unit="$(deb_member "${IBUS_DEB}" "usr/lib/systemd/user/auritype-xim.service")"
printf '%s\n' "${xim_unit}" | grep -qx 'ConditionEnvironment=DISPLAY' \
  || die "auritype-xim.service missing ConditionEnvironment=DISPLAY (pure Wayland gate)"
ok "auritype-xim.service declares ConditionEnvironment=DISPLAY"

# Xinchuang / LTS / DFSG / Wayland dependency gates on core package
ibus_deps="$(dpkg-deb -f "${IBUS_DEB}" Depends)"
ibus_recs="$(dpkg-deb -f "${IBUS_DEB}" Recommends)"

for forbidden_dep in gir1.2-adw-1 gir1.2-gtk-4.0 libx11-6 libxcb1 auritype-model-4m auritype-cloud-helper; do
  echo "${ibus_deps}" | grep -q "${forbidden_dep}" \
    && die "ibus-auritype Depends must NOT hard-require ${forbidden_dep}: ${ibus_deps}"
done
for required_dep in libauri1 libauri-common auritype-personalizationd auritype-pinyin-data ibus python3; do
  echo "${ibus_deps}" | grep -q "${required_dep}" \
    || die "ibus-auritype Depends missing ${required_dep}: ${ibus_deps}"
done
for expected_rec in ibus-auritype-setup auritype-model-4m auritype-cloud-helper auritype-wubi-data libxcb1; do
  echo "${ibus_recs}" | grep -q "${expected_rec}" \
    || die "ibus-auritype Recommends missing ${expected_rec}: ${ibus_recs}"
done
ok "ibus-auritype Depends/Recommends pass Xinchuang, pure-Wayland, and DFSG main gates"

pkg_ver="$(tr -d '[:space:]' < "${ROOT}/VERSION")"
shipped_ver="$(deb_member "${IBUS_DEB}" "usr/share/auritype/ibus-VERSION" | tr -d '[:space:]')"
[ "${shipped_ver}" = "${pkg_ver}" ] \
  || die "ibus-auritype ibus-VERSION=${shipped_ver} != ${pkg_ver}"
ok "installed ibus-VERSION=${pkg_ver}"

# ELF GLIBC symbol ceiling report for auritype-panel
panel_tmp="$(mktemp -d "${TMPDIR:-/tmp}/auri-verify-panel-XXXXXX")"
dpkg-deb -x "${IBUS_DEB}" "${panel_tmp}"
panel_bin="${panel_tmp}/usr/libexec/auritype-panel"
max_glibc="$(readelf -V "${panel_bin}" 2>/dev/null \
  | grep -oE 'GLIBC_[0-9]+\.[0-9]+(\.[0-9]+)?' \
  | sort -Vu | tail -n1 || echo none)"
rm -rf "${panel_tmp}"
ok "auritype-panel max GLIBC symbol: ${max_glibc}"

# --- 2. ibus-auritype-setup optional GTK4 package ---
[ "${#setup_debs[@]}" -eq 1 ] || die "expected 1 ibus-auritype-setup_*.deb, found ${#setup_debs[@]}"
SETUP_DEB="${setup_debs[0]}"
setup_list="$(dpkg-deb -c "${SETUP_DEB}")"
for path in \
  usr/bin/auritype-setup \
  usr/bin/auritype-pinyin-setup \
  usr/share/applications/com.auritype.Setup.desktop \
  usr/share/applications/auritype-pinyin-setup.desktop
do
  echo "${setup_list}" | grep -q "${path}" || die "ibus-auritype-setup missing ${path}"
done
setup_deps="$(dpkg-deb -f "${SETUP_DEB}" Depends)"
echo "${setup_deps}" | grep -q 'gir1.2-adw-1' \
  || die "ibus-auritype-setup should declare gir1.2-adw-1: ${setup_deps}"
ok "ibus-auritype-setup deb verified: $(basename "${SETUP_DEB}")"

# --- 3. Cross-package zero file collision check across ALL split debs present ---
if [ "${#all_split_debs[@]}" -gt 1 ]; then
  python3 - "${all_split_debs[@]}" <<'PY'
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
        if path in seen and seen[path] != pkg:
            conflicts.append((path, seen[path], pkg))
        else:
            seen[path] = pkg

if conflicts:
    print("ERROR: file path overlap between split packages:", file=sys.stderr)
    for path, a, b in conflicts[:20]:
        print(f"  /{path}: {a} vs {b}", file=sys.stderr)
    sys.exit(1)
PY
  ok "zero file path collisions across ${#all_split_debs[@]} split .deb packages"
fi

# --- 4. Optional single-file bundle check ---
if [ "${#bundle_debs[@]}" -eq 1 ]; then
  echo "== bundle =="
  BUNDLE_DEB="${bundle_debs[0]}"
  ok "bundle deb: $(basename "${BUNDLE_DEB}")"

  bundle_deps="$(dpkg-deb -f "${BUNDLE_DEB}" Depends)"
  bundle_recs="$(dpkg-deb -f "${BUNDLE_DEB}" Recommends)"
  for forbidden_dep in libauri1 libauri-common auritype-personalizationd auritype-pinyin-data auritype-wubi-data auritype-model-4m ibus-auritype ibus-auritype-setup gir1.2-adw-1 gir1.2-gtk-4.0; do
    echo "${bundle_deps}" | grep -Eq "(^|, )${forbidden_dep}( |,|$)" \
      && die "bundle Depends must NOT contain ${forbidden_dep}: ${bundle_deps}"
  done
  echo "${bundle_recs}" | grep -q 'gir1.2-adw-1' \
    || die "bundle Recommends should include gir1.2-adw-1 for automatic GUI on modern desktops: ${bundle_recs}"
  ok "bundle Depends clean (system packages only; GTK4/Adw in Recommends for LTS/Xinchuang + Ubuntu 24.04+)"

  bundle_list="$(dpkg-deb -c "${BUNDLE_DEB}")"
  for path in \
    usr/libexec/ibus-auritype \
    usr/libexec/auritype-panel \
    usr/libexec/auritype-personalizationd \
    usr/bin/auritype-setup \
    usr/share/applications/com.auritype.Setup.desktop \
    usr/share/auritype/ibus-VERSION \
    usr/share/auritype/config/config.toml \
    usr/share/auritype/emoji/emoji.bin \
    usr/share/auritype/symbol/symbol.bin \
    usr/share/auritype/models/channel-cost-v1.txt \
    usr/share/auritype/lexicons/pinyin/manifest.json \
    usr/share/auritype/lexicons/wubi86/manifest.json \
    usr/share/auritype/lexicons/wubi98/manifest.json \
    usr/share/ibus/component/com.auritype.ibus.xml
  do
    echo "${bundle_list}" | grep -q "${path}" || die "bundle missing ${path}"
  done
  echo "${bundle_list}" | grep -Eq 'usr/lib/[^/]+/libauri\.so\.1$' \
    || die "bundle missing libauri.so.1"
  ok "bundle contains runtime, common assets, personalizationd, lexicons, and IBus frontend"

  triggers_name="$(dpkg-deb --ctrl-tarfile "${BUNDLE_DEB}" | tar -t | grep -E '(^|/)triggers$' | head -1 || true)"
  [ -n "${triggers_name}" ] || die "bundle missing triggers"
  dpkg-deb --ctrl-tarfile "${BUNDLE_DEB}" | tar -xO "${triggers_name}" | grep -qx 'activate-noawait ldconfig' \
    || die "bundle triggers missing activate-noawait ldconfig"
  ok "bundle trigger activate-noawait ldconfig present"
fi

# Clean repo root check
leftover="$(find "${ROOT}" -maxdepth 1 \( \
  -name '*.deb' -o -name '*.ddeb' -o -name '*.changes' -o -name '*.buildinfo' \
\) -print 2>/dev/null || true)"
[ -z "${leftover}" ] || die "leftover package files in repo root: ${leftover}"
ok "repo root clean"

echo
echo "VERIFY OK"
