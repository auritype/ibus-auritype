# RPM spec for ibus-auritype (Linux IBus frontend + native candidate panel)
#
# Built via `scripts/build-rpms.sh` (which supplies _pkg_version, _pkg_release,
# and _src_tree from the repository root) or directly from an offline vendored
# source tarball.
#
# Core engine (libauri1, libauri-common, auritype-personalizationd,
# auritype-cloud-helper) lives in https://github.com/auritype/libauri.
# Lexicon and 4M rerank model packages live in https://github.com/auritype/auritype-data.
#
# Conditional build switches:
#   --with nodbg  Disable cargo release debuginfo & RPM debuginfo packages (fast dev builds)

%bcond_with nodbg

%if %{with nodbg}
%global debug_package %{nil}
%endif

%global pkg_version %{?_pkg_version}%{!?_pkg_version:2.0.1}
%global pkg_release %{?_pkg_release}%{!?_pkg_release:1}

Name:           ibus-auritype
Version:        %{pkg_version}
Release:        %{pkg_release}%{?dist}
Summary:        Chinese Pinyin and Wubi input method for IBus
License:        GPL-3.0-only AND LicenseRef-Alibaba-PuHuiTi
URL:            https://github.com/auritype/ibus-auritype

BuildRequires:  cairo-devel
BuildRequires:  cairo-gobject-devel
BuildRequires:  fontconfig-devel
BuildRequires:  gcc
BuildRequires:  glib2-devel
BuildRequires:  make
BuildRequires:  pango-devel
BuildRequires:  pkgconf-pkg-config
BuildRequires:  python3

Requires:       libauri1 >= 2.0.0
Requires:       libauri-common >= 2.0.0
Requires:       auritype-personalizationd >= 2.0.0
Requires:       auritype-pinyin-data >= 2026.0.0
Requires:       cairo
Requires:       fontconfig
Requires:       glib2
Requires:       ibus
Requires:       pango
Requires:       python3
Requires:       python3-gobject
Recommends:     ibus-auritype-setup = %{version}-%{release}
Recommends:     auritype-model-4m >= 2026.0.0
Recommends:     auritype-cloud-helper >= 2.0.0
Recommends:     auritype-wubi-data >= 2026.0.0
Recommends:     libxcb
Recommends:     ibus-gtk4
Recommends:     xdg-desktop-portal

%description
AuriType is a Chinese Pinyin and Wubi input method for Linux based on the IBus
framework. This core package provides the IBus engine, Python platform bridge,
native Wayland/X11 candidate panel binary (auritype-panel), GNOME Shell caret
helper, optional XIM bridge, and Alibaba PuHuiTi 3.0 default candidate font.

It intentionally omits GTK4 / libadwaita dependencies so it installs cleanly
on LTS and Xinchuang distributions (openEuler, Kylin, UOS, Debian 12, Ubuntu 22.04)
and pure Wayland sessions. Install ibus-auritype-setup for the GTK4 GUI.

%package setup
Summary:        GTK4/libadwaita graphical settings tool for ibus-auritype
License:        GPL-3.0-only
BuildArch:      noarch
Requires:       %{name} = %{version}-%{release}
Requires:       gtk4
Requires:       libadwaita >= 1.4
Requires:       python3-gobject

%description setup
Optional GTK4 / libadwaita (>= 1.4) graphical preferences window for
ibus-auritype (auritype-setup / auritype-pinyin-setup).

%prep
%global src_root %{?_src_tree}%{!?_src_tree:%{_sourcedir}}
test -f "%{src_root}/VERSION" || { echo "ERROR: _src_tree missing VERSION: %{src_root}" >&2; exit 1; }

%build
set -euo pipefail

SRC_ROOT="%{src_root}"
export PANEL_TARGET_DIR="${PANEL_TARGET_DIR:-%{_builddir}/panel-target}"
export CARGO_HOME="${CARGO_HOME:-%{_builddir}/cargo-home}"
export CARGO_INCREMENTAL=0
%if %{with nodbg}
export CARGO_PROFILE_RELEASE_DEBUG=false
%else
export CARGO_PROFILE_RELEASE_DEBUG=true
%endif

mkdir -p "${PANEL_TARGET_DIR}" "${CARGO_HOME}"
CARGO_JOBS="-j%{?_smp_build_ncpus}%{!?_smp_build_ncpus:2}"

OFFLINE_FLAGS=""
if [ -d "${SRC_ROOT}/vendor" ] || [ -f "${SRC_ROOT}/.cargo/config.toml" ]; then
  OFFLINE_FLAGS="--offline --locked"
fi

cargo build \
  --manifest-path "${SRC_ROOT}/panel/Cargo.toml" \
  --release \
  -p auritype-panel \
  ${OFFLINE_FLAGS} \
  ${CARGO_JOBS} \
  --target-dir "${PANEL_TARGET_DIR}"

test -f "${PANEL_TARGET_DIR}/release/auritype-panel" || {
  echo "ERROR: cargo did not produce auritype-panel" >&2
  exit 1
}

%install
set -euo pipefail

SRC_ROOT="%{src_root}"
PANEL_TARGET_DIR="${PANEL_TARGET_DIR:-%{_builddir}/panel-target}"

# Core binaries & Python bridge
install -D -m 755 "${PANEL_TARGET_DIR}/release/auritype-panel" \
  "%{buildroot}%{_libexecdir}/auritype-panel"
install -D -m 755 "${SRC_ROOT}/bridge/bin/ibus-auritype" \
  "%{buildroot}%{_libexecdir}/ibus-auritype"
install -D -m 755 "${SRC_ROOT}/bridge/bin/auritype-xim" \
  "%{buildroot}%{_libexecdir}/auritype-xim"

install -d "%{buildroot}/usr/share/auritype/python"
cp -a "${SRC_ROOT}/bridge/src/auri" "%{buildroot}/usr/share/auritype/python/"
find "%{buildroot}/usr/share/auritype/python" -type d -name __pycache__ -prune -exec rm -rf {} +

install -D -m 755 "${SRC_ROOT}/bridge/bin/auri-doctor" \
  "%{buildroot}%{_bindir}/auri-doctor"

# Optional GTK4 setup entrypoints (packaged in ibus-auritype-setup)
install -D -m 755 "${SRC_ROOT}/bridge/bin/auritype-pinyin-setup" \
  "%{buildroot}%{_bindir}/auritype-pinyin-setup"
install -D -m 755 "${SRC_ROOT}/bridge/bin/auritype-setup" \
  "%{buildroot}%{_bindir}/auritype-setup"
install -D -m 644 "${SRC_ROOT}/bridge/data/desktop/auritype-pinyin-setup.desktop" \
  "%{buildroot}%{_datadir}/applications/auritype-pinyin-setup.desktop"
install -D -m 644 "${SRC_ROOT}/bridge/data/desktop/com.auritype.Setup.desktop" \
  "%{buildroot}%{_datadir}/applications/com.auritype.Setup.desktop"

# Optional XIM bridge user unit (ConditionEnvironment=DISPLAY) & environment.d
install -D -m 644 "${SRC_ROOT}/bridge/data/systemd/user/auritype-xim.service" \
  "%{buildroot}/usr/lib/systemd/user/auritype-xim.service"
install -D -m 644 "${SRC_ROOT}/bridge/data/environment.d/50-auritype.conf" \
  "%{buildroot}/usr/lib/environment.d/50-auritype.conf"

# Frontend version marker (distinct from libauri-common to avoid collisions)
install -D -m 644 "${SRC_ROOT}/VERSION" \
  "%{buildroot}/usr/share/auritype/ibus-VERSION"

# Default candidate font (Alibaba PuHuiTi 3.0)
for font in AlibabaPuHuiTi-3-55-Regular.ttf AlibabaPuHuiTi-3-55-Regular-L3.ttf; do
  test -f "${SRC_ROOT}/panel/data/fonts/${font}" || {
    echo "ERROR: missing candidate font ${SRC_ROOT}/panel/data/fonts/${font} (run scripts/fetch-fonts.sh)" >&2
    exit 1
  }
  install -D -m 644 "${SRC_ROOT}/panel/data/fonts/${font}" \
    "%{buildroot}/usr/share/auritype/fonts/${font}"
done

# IBus component, icons, GNOME Shell caret extension, and license metadata
install -D -m 644 "${SRC_ROOT}/bridge/data/ibus/com.auritype.ibus.xml" \
  "%{buildroot}/usr/share/ibus/component/com.auritype.ibus.xml"
install -D -m 644 "${SRC_ROOT}/bridge/data/ibus/icons/auritype-pinyin.svg" \
  "%{buildroot}/usr/share/icons/hicolor/scalable/apps/auritype-pinyin.svg"
install -D -m 644 "${SRC_ROOT}/bridge/data/ibus/icons/auritype-pinyin-48.png" \
  "%{buildroot}/usr/share/icons/hicolor/48x48/apps/auritype-pinyin.png"
install -D -m 644 "${SRC_ROOT}/bridge/data/ibus/icons/auritype-wubi.svg" \
  "%{buildroot}/usr/share/icons/hicolor/scalable/apps/auritype-wubi.svg"
install -D -m 644 "${SRC_ROOT}/bridge/data/ibus/icons/auritype-wubi-48.png" \
  "%{buildroot}/usr/share/icons/hicolor/48x48/apps/auritype-wubi.png"

ext_src="${SRC_ROOT}/bridge/gnome-shell/auritype-window-origin@auritype"
ext_dst="%{buildroot}/usr/share/gnome-shell/extensions/auritype-window-origin@auritype"
install -d "${ext_dst}"
for file in metadata.json extension.js caretRoot.js caretMachine.js shellIbus.js; do
  install -D -m 644 "${ext_src}/${file}" "${ext_dst}/${file}"
done

install -D -m 644 "${SRC_ROOT}/LICENSE.GPLv3" \
  "%{buildroot}%{_licensedir}/ibus-auritype/LICENSE.GPLv3"
install -D -m 644 "${SRC_ROOT}/packaging/debian/copyright" \
  "%{buildroot}%{_docdir}/ibus-auritype/copyright"

%post
if command -v systemctl >/dev/null 2>&1; then
  systemctl --global enable auritype-xim.service >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi

%preun
if [ "$1" -eq 0 ]; then
  if command -v ibus >/dev/null 2>&1 && command -v loginctl >/dev/null 2>&1; then
    for session in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
      stype="$(loginctl show-session "${session}" -p Type --value 2>/dev/null || true)"
      uname="$(loginctl show-session "${session}" -p Name --value 2>/dev/null || true)"
      uid="$(id -u "${uname}" 2>/dev/null || true)"
      if { [ "${stype}" = "x11" ] || [ "${stype}" = "wayland" ]; } && [ -n "${uname}" ] && [ -n "${uid}" ] && [ "${uid}" -ge 1000 ]; then
        if [ -e "/run/user/${uid}/bus" ]; then
          cur="$(su - "${uname}" -s /bin/sh -c "DBUS_SESSION_BUS_ADDRESS='unix:path=/run/user/${uid}/bus' ibus engine 2>/dev/null" || true)"
          if [ "${cur}" = "auritype-pinyin" ] || [ "${cur}" = "auritype-wubi" ]; then
            su - "${uname}" -s /bin/sh -c "DBUS_SESSION_BUS_ADDRESS='unix:path=/run/user/${uid}/bus' ibus engine 'xkb:us::eng' 2>/dev/null" || true
          fi
        fi
      fi
    done
  fi
  if command -v systemctl >/dev/null 2>&1; then
    systemctl --global disable auritype-xim.service >/dev/null 2>&1 || true
  fi
fi

%postun
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi

%files
%license %{_licensedir}/ibus-auritype/LICENSE.GPLv3
%doc %{_docdir}/ibus-auritype/copyright
/usr/share/auritype/python/auri
%{_libexecdir}/ibus-auritype
%{_libexecdir}/auritype-panel
%{_libexecdir}/auritype-xim
%{_bindir}/auri-doctor
/usr/lib/systemd/user/auritype-xim.service
/usr/lib/environment.d/50-auritype.conf
/usr/share/auritype/ibus-VERSION
/usr/share/auritype/fonts/AlibabaPuHuiTi-3-55-Regular.ttf
/usr/share/auritype/fonts/AlibabaPuHuiTi-3-55-Regular-L3.ttf
/usr/share/ibus/component/com.auritype.ibus.xml
/usr/share/icons/hicolor/scalable/apps/auritype-pinyin.svg
/usr/share/icons/hicolor/scalable/apps/auritype-wubi.svg
/usr/share/icons/hicolor/48x48/apps/auritype-pinyin.png
/usr/share/icons/hicolor/48x48/apps/auritype-wubi.png
/usr/share/gnome-shell/extensions/auritype-window-origin@auritype

%files setup
%{_bindir}/auritype-pinyin-setup
%{_bindir}/auritype-setup
%{_datadir}/applications/auritype-pinyin-setup.desktop
%{_datadir}/applications/com.auritype.Setup.desktop

%changelog
* Sat Dec 19 2026 Auritype Group <dev@auritype.com> - 2.0.1-6
- Fedora RPMs now published with each release (split + bundle,
  amd64/fc42); upstream RPM fetch handles the .fc42 dist tag.
* Sat Dec 19 2026 Auritype Group <dev@auritype.com> - 2.0.1-5
- Release pipeline: pass --repo to gh release create in publish job
  (no checkout there, so gh could not resolve the repository).
* Sat Dec 19 2026 Auritype Group <dev@auritype.com> - 2.0.1-4
- Re-pin libauri 2.1.0-6 (now publishes arm64 .debs); bundle staging
  fetches data .deb/.rpm assets published on auritype-data releases.
* Sat Dec 19 2026 Auritype Group <dev@auritype.com> - 2.0.1-3
- Bridge CI gates restored and green: pinned dev tools, accumulated
  lint/type fixes, CI installs pinned libauri1 + Gtk4/Adw typelibs.
* Fri Dec 18 2026 Auritype Group <dev@auritype.com> - 2.0.1-2
- Lexicon discovery unified with libauri resolver; dev-install fails fast.
- Documentation completed (Fedora prerequisites); clean/distclean coverage.
* Wed Dec 02 2026 AuriType Group <dev@auritype.com> - 2.0.1-1
- Hub-and-Spoke split: ibus-auritype now consumes libauri and auritype-data
  as independent upstream packages (zero file overlap with libauri-common).
- Split optional GTK4/libadwaita GUI into ibus-auritype-setup and drop false
  X11/XCB hard dependencies for pure Wayland and Xinchuang/LTS compatibility.
- Demote auritype-model-4m to Recommends for DFSG main compliance.
