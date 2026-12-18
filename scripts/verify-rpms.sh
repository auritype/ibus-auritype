#!/usr/bin/env bash
# Verify RPM packages produced by scripts/build-rpms.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RPM_DIR="${1:-${ROOT}/dist/rpms}"

die() { echo "FAIL: $*" >&2; exit 1; }
ok()  { echo "  OK: $*"; }
[ -d "${RPM_DIR}" ] || die "directory not found: ${RPM_DIR}"
RPM_DIR="$(cd "${RPM_DIR}" && pwd)"

if ! command -v rpm >/dev/null 2>&1 || ! command -v rpm2cpio >/dev/null 2>&1; then
  command -v docker >/dev/null 2>&1 || die "need rpm/rpm2cpio or docker"
  BASE_IMAGE="${RPM_BASE_IMAGE:-fedora:42}"
  safe_tag="$(printf '%s' "${BASE_IMAGE}" | tr ':/' '__')"
  VERIFY_IMAGE="$(docker images --format '{{.Repository}}:{{.Tag}}' \
    | grep -E "^auritype-ibus-rpm-builder:${safe_tag}" | head -n1 || true)"
  VERIFY_IMAGE="${VERIFY_IMAGE:-${BASE_IMAGE}}"
  exec docker run --rm \
    -v "${ROOT}:/src:ro" \
    -v "${RPM_DIR}:/rpms:ro" \
    "${VERIFY_IMAGE}" \
    bash /src/scripts/verify-rpms.sh /rpms
fi

shopt -s nullglob
ibus_rpms=("${RPM_DIR}"/ibus-auritype-[0-9]*.rpm)
setup_rpms=("${RPM_DIR}"/ibus-auritype-setup-*.rpm)
shopt -u nullglob

[ "${#ibus_rpms[@]}" -ge 1 ] || die "missing ibus-auritype RPM"
IBUS_RPM="${ibus_rpms[0]}"
ibus_list="$(rpm -qlp "${IBUS_RPM}")"

for path in \
  /usr/libexec/ibus-auritype \
  /usr/libexec/auritype-panel \
  /usr/libexec/auritype-xim \
  /usr/bin/auri-doctor \
  /usr/share/auritype/ibus-VERSION \
  /usr/lib/systemd/user/auritype-xim.service \
  /usr/share/ibus/component/com.auritype.ibus.xml
do
  echo "${ibus_list}" | grep -Fq "${path}" || die "ibus-auritype missing ${path}"
done

for forbidden in /usr/share/auritype/config/config.toml /usr/share/auritype/emoji/emoji.bin /usr/share/auritype/models/ /usr/share/auritype/lexicons/ /usr/libexec/auritype-personalizationd; do
  echo "${ibus_list}" | grep -Fq "${forbidden}" && die "ibus-auritype must NOT own ${forbidden}"
done

reqs="$(rpm -qp --requires "${IBUS_RPM}")"
for forbidden_req in libadwaita gtk4 libX11 libxcb auritype-model-4m; do
  printf '%s\n' "${reqs}" | grep -Eq "^${forbidden_req}( |$)" \
    && die "ibus-auritype must NOT hard-require ${forbidden_req}"
done
ok "$(basename "${IBUS_RPM}"): payload, zero overlap, Wayland/Xinchuang/DFSG gates"

if [ "${#setup_rpms[@]}" -ge 1 ]; then
  ok "$(basename "${setup_rpms[0]}"): optional GTK4 setup subpackage present"
fi

echo "== verify-rpms: ALL PASSED =="
