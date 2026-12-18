#!/usr/bin/env bash
# Frontend test suite: panel Rust unit tests + bridge Python unit tests.
# Bridge stage mirrors CI (`make -C bridge ci` uses the venv) when the venv
# exists; otherwise falls back to the system python3 pytest (apt-provided),
# so a bare checkout can still run `make test` offline.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
start=$(date +%s)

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
