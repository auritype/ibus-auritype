#!/usr/bin/env bash
# Frontend test suite: panel Rust unit tests + bridge Python unit tests.
# Bridge stage mirrors CI (`make -C bridge ci` uses the venv) when the venv
# exists; otherwise falls back to the system python3 pytest (apt-provided),
# so a bare checkout can still run `make test` offline.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
start=$(date +%s)

py=python3
if [ -x "${ROOT}/bridge/.venv/bin/python" ]; then
  py="${ROOT}/bridge/.venv/bin/python"
fi

fail=0
need() {
  echo "ERROR: $*" >&2
  fail=1
}

echo "== [0/2] test prerequisites =="

shopt -s nullglob
panel_fonts=("${ROOT}/panel/data/fonts/"*.ttf)
shopt -u nullglob
if [ "${#panel_fonts[@]}" -eq 0 ]; then
  need "panel fonts missing; run: make fetch-fonts"
fi

if ! command -v fc-list >/dev/null 2>&1; then
  need "fc-list not found; install fontconfig (Debian/Ubuntu: libfontconfig1)"
elif ! fc-list : family | grep -qi 'Noto Sans CJK'; then
  need "panel layout tests need Noto Sans CJK (Debian/Ubuntu: fonts-noto-cjk; Fedora: google-noto-sans-cjk-fonts)"
fi

if ! "${py}" -c 'import gi; gi.require_version("Gtk", "4.0"); from gi.repository import Gtk' >/dev/null 2>&1; then
  need "bridge tests need GTK 4 GI typelibs (Debian/Ubuntu: gir1.2-gtk-4.0 gir1.2-adw-1; Fedora: gtk4 libadwaita)"
fi

if ! (
  cd "${ROOT}/bridge"
  PYTHONPATH="${ROOT}/bridge/src" "${py}" -c 'from auri.abi.types import load_cabi; load_cabi()'
); then
  need "bridge tests load libauri.so (no libauri source tree required). Install the pinned libauri1 package from the libauri GitHub Release, or build a sibling checkout (make -C ../libauri build), or set AURI_CABI_LIB to a libauri.so"
fi

if [ "${fail}" -ne 0 ]; then
  echo "See docs/build.md §1 for the dependency list and the pinned libauri1 install command." >&2
  exit 1
fi
echo "OK  fonts, GTK 4 GI, and libauri.so are available"

echo "== [1/2] cargo test (panel workspace) =="
cargo test --manifest-path "${ROOT}/panel/Cargo.toml"

echo "== [2/2] bridge pytest =="
if [ -x "${ROOT}/bridge/.venv/bin/python" ]; then
  make -C "${ROOT}/bridge" test
else
  echo "  (no bridge/.venv — system pytest fallback; run 'make -C bridge init' for the CI-identical venv)"
  (
    cd "${ROOT}/bridge"
    PYTHONPATH="${ROOT}/bridge/src" IBUS_ADDRESS=none XMODIFIERS=@im=none \
      python3 -m pytest tests
  )
fi

echo "ALL GREEN (total $(( $(date +%s) - start ))s)"
