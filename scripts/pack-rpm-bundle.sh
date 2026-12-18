#!/usr/bin/env bash
# Assemble the single-file offline / public-beta RPM bundle:
#
#   libauri1 + libauri-common + auritype-personalizationd
#   + auritype-pinyin-data + auritype-wubi-data [+ auritype-model-4m]
#   + ibus-auritype
#   -> auritype-<ibus_ver>-<ibus_rel>.<arch>.rpm
#
# Upstream packages may carry independent versions; each bundled package's
# real version is preserved in Provides.
set -euo pipefail
umask 022

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RPM_DIR="${1:-${ROOT}/dist/rpms}"

die() { echo "ERROR: $*" >&2; exit 1; }
[ -d "${RPM_DIR}" ] || die "rpms directory not found: ${RPM_DIR}"

if ! command -v rpm >/dev/null 2>&1 \
  || ! command -v rpmbuild >/dev/null 2>&1 \
  || ! command -v rpm2cpio >/dev/null 2>&1; then
  command -v docker >/dev/null 2>&1 || die "need rpm/rpmbuild/rpm2cpio or docker"
  BASE_IMAGE="${RPM_BASE_IMAGE:-fedora:42}"
  safe_tag="$(printf '%s' "${BASE_IMAGE}" | tr ':/' '__')"
  IMAGE="$(docker images --format '{{.Repository}}:{{.Tag}}' \
    | grep -E "^auritype-ibus-rpm-builder:${safe_tag}" | head -n1 || true)"
  IMAGE="${IMAGE:-${BASE_IMAGE}}"
  exec docker run --rm \
    -v "${ROOT}:/src:ro" \
    -v "${RPM_DIR}:/rpms" \
    -e "HOST_UID=$(id -u)" \
    -e "HOST_GID=$(id -g)" \
    "${IMAGE}" \
    bash -euo pipefail -c '
      bash /src/scripts/pack-rpm-bundle.sh /rpms
      chown -R "${HOST_UID}:${HOST_GID}" /rpms 2>/dev/null || true
    '
fi

filter_main() {
  local f
  for f in "$@"; do
    case "$(basename "${f}")" in
      *-debuginfo-*.rpm|*-debugsource-*.rpm) continue ;;
      *) printf '%s\n' "${f}" ;;
    esac
  done
}

one_rpm() {
  local pattern="$1" label="$2"
  local raw=() main=()
  shopt -s nullglob
  # shellcheck disable=SC2206 # ${pattern} is an intentional unquoted glob
  raw=("${RPM_DIR}"/${pattern})
  shopt -u nullglob
  mapfile -t main < <(filter_main "${raw[@]}")
  [ "${#main[@]}" -eq 1 ] || die "expected 1 ${label} (${pattern}), found ${#main[@]}"
  printf '%s\n' "${main[0]}"
}

opt_rpm() {
  local pattern="$1" label="$2"
  local raw=() main=()
  shopt -s nullglob
  # shellcheck disable=SC2206 # ${pattern} is an intentional unquoted glob
  raw=("${RPM_DIR}"/${pattern})
  shopt -u nullglob
  mapfile -t main < <(filter_main "${raw[@]}")
  [ "${#main[@]}" -le 1 ] || die "expected <=1 ${label} (${pattern}), found ${#main[@]}"
  [ "${#main[@]}" -eq 1 ] && printf '%s\n' "${main[0]}" || true
}

LIB_RPM="$(one_rpm 'libauri1-*.rpm' 'libauri1')"
COMMON_RPM="$(one_rpm 'libauri-common-*.noarch.rpm' 'libauri-common')"
PERS_RPM="$(one_rpm 'auritype-personalizationd-*.rpm' 'auritype-personalizationd')"
DATA_RPM="$(one_rpm 'auritype-pinyin-data-*.noarch.rpm' 'auritype-pinyin-data')"
WUBI_RPM="$(one_rpm 'auritype-wubi-data-*.noarch.rpm' 'auritype-wubi-data')"
IBUS_RPM="$(one_rpm 'ibus-auritype-[0-9]*.rpm' 'ibus-auritype')"
SETUP_RPM="$(opt_rpm 'ibus-auritype-setup-*.noarch.rpm' 'ibus-auritype-setup')"
MODEL_RPM="$(opt_rpm 'auritype-model-4m-*.noarch.rpm' 'auritype-model-4m')"

query() { rpm -qp --qf "$2" "$1"; }
IBUS_VER="$(query "${IBUS_RPM}" '%{VERSION}')"
IBUS_REL="$(query "${IBUS_RPM}" '%{RELEASE}')"
IBUS_ARCH="$(query "${IBUS_RPM}" '%{ARCH}')"
LIB_ARCH="$(query "${LIB_RPM}" '%{ARCH}')"
[ "${LIB_ARCH}" = "${IBUS_ARCH}" ] || die "arch mismatch: ${LIB_ARCH} vs ${IBUS_ARCH}"

BUNDLED_RPMS=("${LIB_RPM}" "${COMMON_RPM}" "${PERS_RPM}" "${DATA_RPM}" "${WUBI_RPM}" "${IBUS_RPM}")
[ -n "${SETUP_RPM}" ] && BUNDLED_RPMS+=("${SETUP_RPM}")
[ -n "${MODEL_RPM}" ] && BUNDLED_RPMS+=("${MODEL_RPM}")

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/auri-rpm-bundle-XXXXXX")"
cleanup() { rm -rf "${STAGE}"; }
trap cleanup EXIT

ROOTFS="${STAGE}/root"
SPEC="${STAGE}/auritype-bundle.spec"
TOPDIR="${STAGE}/rpmbuild"
mkdir -p "${ROOTFS}" "${TOPDIR}"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}

for r in "${BUNDLED_RPMS[@]}"; do
  (cd "${ROOTFS}" && rpm2cpio "${r}" | cpio -idm --quiet)
done

if [ -f "${ROOTFS}/usr/share/doc/ibus-auritype/copyright" ]; then
  mkdir -p "${ROOTFS}/usr/share/doc/auritype"
  cp -a "${ROOTFS}/usr/share/doc/ibus-auritype/copyright" "${ROOTFS}/usr/share/doc/auritype/copyright"
fi

META_FILE="${STAGE}/meta.inc"
python3 - "${META_FILE}" "${BUNDLED_RPMS[@]}" <<'PY'
import subprocess
import sys

out_path = sys.argv[1]
rpms = sys.argv[2:]

def q(rpm, fmt):
    return subprocess.check_output(["rpm", "-qp", "--qf", fmt, rpm], text=True).strip()

def lines_of(rpm, *flags):
    out = subprocess.check_output(["rpm", "-qp", *flags, rpm], text=True)
    return [ln.strip() for ln in out.splitlines() if ln.strip()]

bundled = {q(r, "%{NAME}"): f"{q(r, '%{VERSION}')}-{q(r, '%{RELEASE}')}" for r in rpms}

def dep_name(item):
    head = item.split(" or ", 1)[0].strip()
    for sep in (" = ", " >= ", " <= ", " > ", " < "):
        if sep in head:
            return head.split(sep, 1)[0].strip()
    return head

def keep(item):
    n = dep_name(item)
    return n not in bundled and not n.startswith(("rpmlib(", "config("))

reqs, recs = [], []
seen_req, seen_rec = set(), set()
for r in rpms:
    name = q(r, "%{NAME}")
    if name == "ibus-auritype-setup":
        for item in lines_of(r, "--requires"):
            if keep(item) and item not in seen_req and item not in seen_rec:
                seen_rec.add(item); recs.append(item)
    else:
        for item in lines_of(r, "--requires"):
            if keep(item) and item not in seen_req:
                seen_req.add(item); reqs.append(item)
    for item in lines_of(r, "--recommends"):
        if keep(item) and item not in seen_req and item not in seen_rec:
            seen_rec.add(item); recs.append(item)

with open(out_path, "w", encoding="utf-8") as fh:
    for d in reqs:
        fh.write(f"Requires:       {d}\n")
    for d in recs:
        fh.write(f"Recommends:     {d}\n")
    for name, evr in bundled.items():
        fh.write(f"Provides:       {name} = {evr}\n")
        fh.write(f"Conflicts:      {name}\n")
        fh.write(f"Obsoletes:      {name} <= {evr}\n")
PY

FILELIST="${STAGE}/files.list"
(cd "${ROOTFS}" && find . -not -type d | sed 's|^\./|/|' | sort) > "${FILELIST}"

cat > "${SPEC}" <<EOF
Name:           auritype
Version:        ${IBUS_VER}
Release:        ${IBUS_REL}
Summary:        Chinese input methods for IBus (offline / public-beta single-file bundle)
License:        GPL-3.0-only AND BSD-3-Clause AND Apache-2.0 AND CC-BY-4.0 AND LicenseRef-Alibaba-PuHuiTi
URL:            https://github.com/auritype/ibus-auritype
BuildArch:      ${IBUS_ARCH}
AutoReq:        no
AutoProv:       yes
$(cat "${META_FILE}")

%description
Single-file offline / public-beta bundle containing libauri1, libauri-common,
auritype-personalizationd, Pinyin/Wubi lexicons, optional 4M neural reranker,
and ibus-auritype. Prefer the split packages from a DNF repository for
multi-frontend (IBus + Fcitx5) installations.

%prep
%build
%install
rm -rf "%{buildroot}"
mkdir -p "%{buildroot}"
cp -a "${ROOTFS}/." "%{buildroot}/"

%post
/sbin/ldconfig
if command -v systemctl >/dev/null 2>&1; then
  systemctl --global enable auritype-personalization.socket >/dev/null 2>&1 || true
  systemctl --global enable auritype-xim.service >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi

%preun
if [ "\$1" -eq 0 ] && command -v systemctl >/dev/null 2>&1; then
  systemctl --global disable auritype-xim.service >/dev/null 2>&1 || true
  systemctl --global disable auritype-personalization.socket >/dev/null 2>&1 || true
fi

%postun
/sbin/ldconfig
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi

%files -f ${FILELIST}
EOF

rpmbuild -bb --define "_topdir ${TOPDIR}" --define "_build_id_links none" --define "debug_package %{nil}" "${SPEC}"
rm -f "${RPM_DIR}"/auritype-[0-9]*.rpm
find "${TOPDIR}/RPMS" -type f -name 'auritype-*.rpm' -exec install -m 644 {} "${RPM_DIR}/" \;
echo "OK  Built auritype bundle RPM in ${RPM_DIR}"
