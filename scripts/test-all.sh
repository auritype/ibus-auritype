#!/usr/bin/env bash
# Frontend test suite: panel Rust unit tests + bridge Python unit tests.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
start=$(date +%s)

echo "== [1/2] cargo test (panel workspace) =="
cargo test --manifest-path "${ROOT}/panel/Cargo.toml"

echo "== [2/2] bridge pytest =="
(
  cd "${ROOT}/bridge"
  PYTHONPATH="${ROOT}/bridge/src" IBUS_ADDRESS=none XMODIFIERS=@im=none \
    python3 -m pytest tests
)

echo "ALL GREEN (total $(( $(date +%s) - start ))s)"
