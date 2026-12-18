#!/usr/bin/env bash
# 校验包版本单一来源：仓库根 VERSION ↔ packaging/debian/changelog 首条。
#
# 用法：
#   bash scripts/check-version.sh
#   bash scripts/check-version.sh --packages [packages目录]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_DIR=""
while [ $# -gt 0 ]; do
  case "$1" in
    --packages)
      shift
      if [ $# -gt 0 ] && [[ "$1" != -* ]]; then
        PKG_DIR="$1"
        shift
      else
        PKG_DIR="${ROOT}/dist/packages"
      fi
      ;;
    *)
      echo "用法: bash scripts/check-version.sh [--packages [dir]]" >&2
      exit 2
      ;;
  esac
done

VERSION_FILE="${ROOT}/VERSION"
CHANGELOG="${ROOT}/packaging/debian/changelog"

[ -f "${VERSION_FILE}" ] || { echo "ERROR: 缺少 ${VERSION_FILE}" >&2; exit 1; }
[ -f "${CHANGELOG}" ] || { echo "ERROR: 缺少 ${CHANGELOG}" >&2; exit 1; }

expected="$(tr -d '[:space:]' < "${VERSION_FILE}")"
[[ "${expected}" =~ ^[0-9]+\.[0-9]+\.[0-9]+-[0-9]+$ ]] \
  || { echo "ERROR: 版本格式须为 X.Y.Z-N，当前：${expected}" >&2; exit 1; }

# changelog 首行：ibus-auritype (1.1.0-1) unstable; ...
cl_ver="$(sed -nE '1s/^[^()]+\(([^)]+)\).*/\1/p' "${CHANGELOG}")"
[ -n "${cl_ver}" ] || { echo "ERROR: 无法解析 changelog 首条版本" >&2; exit 1; }

if [ "${cl_ver}" != "${expected}" ]; then
  echo "ERROR: 版本不一致" >&2
  echo "  VERSION:   ${expected}" >&2
  echo "  changelog: ${cl_ver}" >&2
  echo "  修复: bash scripts/set-version.sh ${expected}" >&2
  exit 1
fi
echo "OK  VERSION=${expected} matches changelog"

upstream="${expected%-*}"
xml="${ROOT}/bridge/data/ibus/com.auritype.ibus.xml"
xml_ver="$(sed -nE 's/.*<version>([^<]+)<\/version>.*/\1/p' "${xml}" | head -1)"
if [ "${xml_ver}" != "${upstream}" ]; then
  echo "ERROR: IBus 组件版本与 VERSION 不一致" >&2
  echo "  VERSION upstream: ${upstream}" >&2
  echo "  ${xml}: ${xml_ver:-<missing>}" >&2
  echo "  修复: bash scripts/set-version.sh ${expected}" >&2
  exit 1
fi
echo "OK  IBus component version=${upstream}"

desktop="${ROOT}/bridge/data/desktop/auritype-pinyin-setup.desktop"
app_desktop="${ROOT}/bridge/data/desktop/com.auritype.Setup.desktop"
grep -q '^Icon=auritype-pinyin$' "${desktop}" \
  || { echo "ERROR: ${desktop} 的 Icon 应为 auritype-pinyin" >&2; exit 1; }
grep -q '^Icon=auritype-pinyin$' "${app_desktop}" \
  || { echo "ERROR: ${app_desktop} 的 Icon 应为 auritype-pinyin" >&2; exit 1; }
grep -q '<icon>auritype-pinyin</icon>' "${xml}" \
  || { echo "ERROR: IBus 引擎图标应为 auritype-pinyin" >&2; exit 1; }
echo "OK  icon name auritype-pinyin"

about="${ROOT}/bridge/src/auri/preference/pages/about.py"
grep -q 'package_version()' "${about}" \
  || { echo "ERROR: 关于页未读取 package_version()" >&2; exit 1; }
if grep -Eq '版本[[:space:]]+[0-9]' "${about}"; then
  echo "ERROR: 关于页写死了版本号" >&2
  exit 1
fi
echo "OK  about page reads package version"

# Cross-repo pin consistency: packaging/upstream-pins.env must agree with
# sibling checkouts' single sources of truth when they are present
# (auritype-data data-manifest.json tags, libauri VERSION). Standalone
# clones without siblings skip silently.
PINS_FILE="${ROOT}/packaging/upstream-pins.env"
pin_val() { sed -n "s/^$1=//p" "${PINS_FILE}" | head -n1; }
DATA_MANIFEST="${AURITYPE_DATA_SRC:-${ROOT}/../auritype-data}/data-manifest.json"
if [ -f "${DATA_MANIFEST}" ] && command -v python3 >/dev/null 2>&1; then
  want_lex="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("lexicons_tag",""))' "${DATA_MANIFEST}")"
  want_model="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("model_4m_tag",""))' "${DATA_MANIFEST}")"
  if [ -n "${want_lex}" ] && [ "$(pin_val AURITYPE_DATA_LEXICONS_TAG)" != "${want_lex}" ]; then
    echo "ERROR: upstream-pins AURITYPE_DATA_LEXICONS_TAG=$(pin_val AURITYPE_DATA_LEXICONS_TAG) ≠ auritype-data lexicons_tag=${want_lex}" >&2
    exit 1
  fi
  if [ -n "${want_model}" ] && [ "$(pin_val AURITYPE_DATA_MODEL_TAG)" != "${want_model}" ]; then
    echo "ERROR: upstream-pins AURITYPE_DATA_MODEL_TAG=$(pin_val AURITYPE_DATA_MODEL_TAG) ≠ auritype-data model_4m_tag=${want_model}" >&2
    exit 1
  fi
  echo "OK  upstream-pins data tags match sibling auritype-data manifest"
fi
LIBAURI_ROOT_PIN="${LIBAURI_SRC:-${ROOT}/../libauri}"
if [ -f "${LIBAURI_ROOT_PIN}/VERSION" ]; then
  lib_ver="$(tr -d '[:space:]' < "${LIBAURI_ROOT_PIN}/VERSION")"
  if [ "$(pin_val LIBAURI_DEB_VERSION)" != "${lib_ver}" ] \
    || [ "$(pin_val LIBAURI_TAG)" != "v${lib_ver%%-*}" ]; then
    echo "ERROR: upstream-pins libauri pins (TAG=$(pin_val LIBAURI_TAG) DEB_VERSION=$(pin_val LIBAURI_DEB_VERSION)) ≠ sibling libauri VERSION=${lib_ver}" >&2
    exit 1
  fi
  echo "OK  upstream-pins libauri ${lib_ver} matches sibling libauri VERSION"
fi

if [ -n "${PKG_DIR}" ]; then
  [ -d "${PKG_DIR}" ] || { echo "ERROR: packages 目录不存在: ${PKG_DIR}" >&2; exit 1; }
  shopt -s nullglob
  debs=(
    "${PKG_DIR}"/ibus-auritype_*.deb
    "${PKG_DIR}"/ibus-auritype-setup_*.deb
    "${PKG_DIR}"/auritype_*.deb
  )
  shopt -u nullglob
  [ "${#debs[@]}" -gt 0 ] || { echo "ERROR: ${PKG_DIR} 无 ibus-auritype/auritype .deb" >&2; exit 1; }
  for deb in "${debs[@]}"; do
    v="$(dpkg-deb -f "${deb}" Version)"
    if [ "${v}" != "${expected}" ]; then
      echo "ERROR: $(basename "${deb}") Version=${v} ≠ VERSION=${expected}" >&2
      exit 1
    fi
  done
  echo "OK  ${#debs[@]} frontend/bundle package(s) Version=${expected}"
fi
