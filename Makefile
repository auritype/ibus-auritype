# ibus-auritype (Linux IBus frontend + native Wayland/X11 candidate panel)
#
# Core engine (libauri1, libauri-dev, libauri-common, auritype-personalizationd,
# auritype-cloud-helper) lives in https://github.com/auritype/libauri.
# Lexicons & 4M neural reranker live in https://github.com/auritype/auritype-data.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

ROOT     := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
DIST     := $(ROOT)/dist
PKG_DIR  := $(DIST)/packages
PROFILE  ?= release

.DEFAULT_GOAL := help

.PHONY: help clean distclean fetch-fonts test check-version \
        deb debs bundle-deb verify-debs rpm rpms bundle-rpm verify-rpms \
        vendored-tarball dev-install

help:
	@echo "Usage: make [target]"
	@echo ""
	@echo "Frontend targets:"
	@echo "  fetch-fonts      Download Alibaba PuHuiTi 3.0 fonts (supports AURI_FONT_MIRROR)"
	@echo "  test             Run panel Rust tests + bridge Python tests"
	@echo "  check-version    Check VERSION <-> packaging/debian/changelog <-> IBus XML"
	@echo "  dev-install      Build panel & install frontend to system paths (do not sudo)"
	@echo "  clean            Remove panel/bridge/packaging build caches (keeps dist/)"
	@echo "  distclean        clean + remove dist/"
	@echo ""
	@echo "Packaging targets:"
	@echo "  deb              Build split ibus-auritype + ibus-auritype-setup .debs"
	@echo "  bundle-deb       Build split .debs + fetch upstream .debs + pack auritype_*.deb"
	@echo "  verify-debs      Verify split/bundle .debs (Wayland/Xinchuang/DFSG/overlap gates)"
	@echo "  rpm              Build split ibus-auritype + ibus-auritype-setup .rpms"
	@echo "  bundle-rpm       Build split .rpms + pack auritype-*.rpm"
	@echo "  verify-rpms      Verify .rpm packages"
	@echo "  vendored-tarball Build offline air-gapped ibus-auritype-X.Y.Z-vendored.tar.xz"

clean:
	$(MAKE) -C "$(ROOT)/panel" clean
	$(MAKE) -C "$(ROOT)/packaging" -f clean-cache.mk clean-cache
	$(MAKE) -C "$(ROOT)/bridge" clean
	@echo "clean: caches removed; dist/ kept"

distclean: clean
	rm -rf "$(DIST)"

fetch-fonts:
	bash "$(ROOT)/scripts/fetch-fonts.sh"

test:
	bash "$(ROOT)/scripts/test-all.sh"

check-version:
	bash "$(ROOT)/scripts/check-version.sh"

dev-install:
	bash "$(ROOT)/scripts/dev-install.sh"

deb: debs

debs:
	bash "$(ROOT)/scripts/build-debs.sh" --profile="$(PROFILE)" "$(DIST)"

bundle-deb:
	bash "$(ROOT)/scripts/build-debs.sh" --profile="$(PROFILE)" --bundle "$(DIST)"

verify-debs:
	bash "$(ROOT)/scripts/verify-debs.sh" "$(PKG_DIR)"

rpm: rpms

rpms:
	bash "$(ROOT)/scripts/build-rpms.sh" --profile="$(PROFILE)" "$(DIST)"

bundle-rpm:
	bash "$(ROOT)/scripts/build-rpms.sh" --profile="$(PROFILE)" --bundle "$(DIST)"

verify-rpms:
	bash "$(ROOT)/scripts/verify-rpms.sh" "$(DIST)/rpms"

vendored-tarball:
	bash "$(ROOT)/scripts/make-vendored-tarball.sh" "$(DIST)/source"
