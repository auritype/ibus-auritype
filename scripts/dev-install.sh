#!/usr/bin/env bash
# Install ibus-auritype (panel + Python IBus bridge + GNOME extension + fonts)
# into system paths for local development.
#
# Prerequisites (install via apt/dnf or sibling repos):
#   - libauri1, libauri-common, auritype-personalizationd (from auritype/libauri)
#   - auritype-pinyin-data [+ auritype-wubi-data, auritype-model-4m] (from auritype/auritype-data)
#
# Usage (from repo root, do NOT prefix with sudo):
#   bash scripts/dev-install.sh
#   bash scripts/dev-install.sh --check
# shellcheck disable=SC2178 # fname/missing scalars; FONTS-array iteration false positive in install_fonts_or_skip
set -euo pipefail

# shellcheck disable=SC1007 # CDPATH= is an intentional env prefix for cd, not an assignment typo
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
FONT_DIR="$ROOT/panel/data/fonts"
FONTS=(
  AlibabaPuHuiTi-3-55-Regular.ttf
  AlibabaPuHuiTi-3-55-Regular-L3.ttf
)

die() { echo "ERROR: $*" >&2; exit 1; }

check_tree() {
  [[ -f "$ROOT/panel/Cargo.toml" ]] || die "missing panel/Cargo.toml"
  [[ -f "$ROOT/bridge/bin/ibus-auritype" ]] || die "missing bridge/bin/ibus-auritype"
  [[ -f "$ROOT/VERSION" ]] || die "missing VERSION"
}

check_upstream_runtime() {
  # A full frontend install is useless without its runtime upstreams; fail
  # here with the remediation instead of installing a broken engine. Escape
  # hatch for panel/bridge-only work: AURI_ALLOW_MISSING_UPSTREAM=1.
  if [[ "${AURI_ALLOW_MISSING_UPSTREAM:-0}" == "1" ]]; then
    echo "WARNING: AURI_ALLOW_MISSING_UPSTREAM=1 — skipping upstream runtime checks" >&2
    return 0
  fi
  local lib_src="${LIBAURI_SRC:-$ROOT/../libauri}"
  if ! ldconfig -p 2>/dev/null | grep -q 'libauri\.so\.1' \
    && [[ ! -f /usr/local/lib/libauri.so.1 ]]; then
    if [[ -f "${lib_src}/target/release/libauri.so" ]]; then
      die "libauri.so.1 is built in ${lib_src} but not installed system-wide. Run: sudo make -C ${lib_src} install"
    fi
    die "libauri.so.1 not found. Install libauri1 + libauri-common + auritype-personalizationd, or build the sibling checkout: make -C ../libauri build && sudo make -C ../libauri install"
  fi
  if [[ ! -f /usr/share/auritype/lexicons/pinyin/segments/base-1.alx ]]; then
    die "pinyin lexicon not installed under /usr/share/auritype/lexicons. Install auritype-pinyin-data, or: make -C ../auritype-data fetch && sudo make -C ../auritype-data install"
  fi
}

check_tools() {
  command -v cargo >/dev/null 2>&1 || die "cargo not found (install via rustup; panel MSRV >= 1.93, see rust-toolchain.toml)"
  local missing=() mod apt
  while read -r mod apt; do
    pkg-config --exists "$mod" 2>/dev/null || missing+=("$apt")
  done <<'EOF'
cairo libcairo2-dev
pango libpango1.0-dev
pangocairo libpango1.0-dev
glib-2.0 libglib2.0-dev
gobject-2.0 libglib2.0-dev
gio-2.0 libglib2.0-dev
fontconfig libfontconfig1-dev
EOF
  if ((${#missing[@]})); then
    echo "ERROR: missing build packages: ${missing[*]}" >&2
    exit 1
  fi
}

install_fonts_or_skip() {
  local fname
  local missing=0
  for fname in "${FONTS[@]}"; do
    [[ -f "$FONT_DIR/$fname" ]] || missing=1
  done
  if ((missing)); then
    echo "SKIP: fonts missing in $FONT_DIR (run scripts/fetch-fonts.sh; panel falls back to system sans-serif)."
    return 0
  fi
  for font in "${FONTS[@]}"; do
    install -D -m 644 "$FONT_DIR/$font" "/usr/share/auritype/fonts/$font"
  done
  echo "Installed fonts -> /usr/share/auritype/fonts/"
}

system_install() {
  [[ "$(id -u)" -eq 0 ]] || die "--system requires root"
  check_tree
  make -C "$ROOT/panel" install-bin

  install -d /usr/share/auritype/python
  rm -rf /usr/share/auritype/python/auri
  cp -a "$ROOT/bridge/src/auri" /usr/share/auritype/python/auri
  find /usr/share/auritype/python/auri -type d -name '__pycache__' -prune -exec rm -rf {} + || true
  chown -R root:root /usr/share/auritype/python/auri
  chmod -R a+rX /usr/share/auritype/python/auri

  install -D -m 755 "$ROOT/bridge/bin/ibus-auritype" /usr/libexec/ibus-auritype
  install -D -m 755 "$ROOT/bridge/bin/auritype-xim" /usr/libexec/auritype-xim
  install -D -m 755 "$ROOT/bridge/bin/auri-doctor" /usr/bin/auri-doctor
  install -D -m 755 "$ROOT/bridge/bin/auritype-setup" /usr/bin/auritype-setup
  install -D -m 755 "$ROOT/bridge/bin/auritype-pinyin-setup" /usr/bin/auritype-pinyin-setup

  install -D -m 644 "$ROOT/bridge/data/desktop/auritype-pinyin-setup.desktop" \
    /usr/share/applications/auritype-pinyin-setup.desktop
  install -D -m 644 "$ROOT/bridge/data/desktop/com.auritype.Setup.desktop" \
    /usr/share/applications/com.auritype.Setup.desktop
  install -D -m 644 "$ROOT/VERSION" /usr/share/auritype/ibus-VERSION

  install_fonts_or_skip

  install -D -m 644 "$ROOT/bridge/data/ibus/com.auritype.ibus.xml" \
    /usr/share/ibus/component/com.auritype.ibus.xml
  install -D -m 644 "$ROOT/bridge/data/ibus/icons/auritype-pinyin.svg" \
    /usr/share/icons/hicolor/scalable/apps/auritype-pinyin.svg
  install -D -m 644 "$ROOT/bridge/data/ibus/icons/auritype-pinyin-48.png" \
    /usr/share/icons/hicolor/48x48/apps/auritype-pinyin.png
  install -D -m 644 "$ROOT/bridge/data/ibus/icons/auritype-wubi.svg" \
    /usr/share/icons/hicolor/scalable/apps/auritype-wubi.svg
  install -D -m 644 "$ROOT/bridge/data/ibus/icons/auritype-wubi-48.png" \
    /usr/share/icons/hicolor/48x48/apps/auritype-wubi.png
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q /usr/share/icons/hicolor || true
  fi

  install -D -m 644 "$ROOT/bridge/data/systemd/user/auritype-xim.service" \
    /usr/lib/systemd/user/auritype-xim.service
  install -D -m 644 "$ROOT/bridge/data/environment.d/50-auritype.conf" \
    /usr/lib/environment.d/50-auritype.conf

  local ext_src="$ROOT/bridge/gnome-shell/auritype-window-origin@auritype"
  local ext_dst="/usr/share/gnome-shell/extensions/auritype-window-origin@auritype"
  install -d "$ext_dst"
  local file
  for file in metadata.json extension.js caretRoot.js caretMachine.js shellIbus.js; do
    install -m 644 "$ext_src/$file" "$ext_dst/$file"
  done

  if command -v systemctl >/dev/null 2>&1; then
    systemctl --global enable auritype-xim.service >/dev/null 2>&1 || true
  fi

  echo "OK  dev-install complete. Run 'ibus restart && ibus engine auritype-pinyin' in a plain terminal."
}

case "${1:-}" in
  --system) system_install ;;
  --check)
    check_tree
    check_tools
    check_upstream_runtime
    echo "dev-install check ok"
    ;;
  "")
    [[ "$(id -u)" -ne 0 ]] || die "do not invoke with sudo; script elevates for install step"
    check_tree
    check_tools
    check_upstream_runtime
    make -C "$ROOT/panel" build
    exec sudo "$ROOT/scripts/dev-install.sh" --system
    ;;
  *) die "unknown arg: $1 (try --check)" ;;
esac
