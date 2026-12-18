# 候选面板 auritype-panel：本机构建与安装到 /usr/libexec（开发路径）。
# 发布请走仓库根 make debs-full（ibus-auritype 包内含面板）。
#
# `sudo make install` 时 root 的 PATH 没有 rustup；本 Makefile 用 SUDO_USER
# 的 ~/.cargo/bin/cargo，并以该用户身份构建，避免产物属主变成 root。
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

PANEL_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
MANIFEST  := $(PANEL_ROOT)/Cargo.toml
# 命令行可覆盖；忽略环境里残留的 CARGO_TARGET_DIR。
CARGO_TARGET_DIR = $(PANEL_ROOT)/target
BIN       := $(CARGO_TARGET_DIR)/release/auritype-panel

DESTDIR  ?=
LIBEXEC  ?= /usr/libexec

# sudo 场景下找调用者的 rustup cargo
INVOKING_USER := $(if $(SUDO_USER),$(SUDO_USER),$(shell id -un))
INVOKING_HOME := $(shell getent passwd "$(INVOKING_USER)" | cut -d: -f6)
CARGO ?= $(firstword \
	$(wildcard $(INVOKING_HOME)/.cargo/bin/cargo) \
	$(shell command -v cargo 2>/dev/null))

.DEFAULT_GOAL := help

.PHONY: help build install install-bin uninstall clean

help:
	@echo "Usage: make -C panel [target]"
	@echo ""
	@echo "Targets:"
	@echo "  build       cargo build --release -p auritype-panel"
	@echo "  install     build + 安装 → \$$DESTDIR\$$LIBEXEC/auritype-panel"
	@echo "              (默认 $(LIBEXEC)/auritype-panel；可直接 sudo make install)"
	@echo "  install-bin 只安装已有 release 二进制（不调用 cargo）"
	@echo "  uninstall   删除已安装的 auritype-panel"
	@echo "  clean       删除 CARGO_TARGET_DIR=$(CARGO_TARGET_DIR)"
	@echo ""
	@echo "装完后建议: ibus restart   # 在普通终端里执行"

build:
	@if [ -z "$(CARGO)" ] || [ ! -x "$(CARGO)" ]; then \
		echo "ERROR: cargo not found (looked at $(INVOKING_HOME)/.cargo/bin/cargo and PATH)." >&2; \
		echo "Install rustup for $(INVOKING_USER), or: make -C panel build && sudo make -C panel install-bin" >&2; \
		exit 1; \
	fi
	@if [ "$$(id -u)" -eq 0 ] && [ -n "$(SUDO_USER)" ]; then \
		sudo -u "$(SUDO_USER)" -- env \
			HOME="$(INVOKING_HOME)" \
			CARGO_TARGET_DIR="$(CARGO_TARGET_DIR)" \
			PATH="$(INVOKING_HOME)/.cargo/bin:$$PATH" \
			"$(CARGO)" build \
				--manifest-path "$(MANIFEST)" \
				--release \
				-p auritype-panel; \
	else \
		CARGO_TARGET_DIR="$(CARGO_TARGET_DIR)" "$(CARGO)" build \
			--manifest-path "$(MANIFEST)" \
			--release \
			-p auritype-panel; \
	fi
	@test -x "$(BIN)" || { echo "ERROR: missing $(BIN)" >&2; exit 1; }

install: build install-bin

install-bin:
	@test -x "$(BIN)" || { \
		echo "ERROR: missing $(BIN); run: make -C panel build" >&2; \
		exit 1; \
	}
	install -D -m 755 "$(BIN)" "$(DESTDIR)$(LIBEXEC)/auritype-panel"
	@echo "Installed $(DESTDIR)$(LIBEXEC)/auritype-panel"
	@echo "Reload to relaunch the panel: ibus restart"

uninstall:
	rm -f "$(DESTDIR)$(LIBEXEC)/auritype-panel"
	@echo "Removed $(DESTDIR)$(LIBEXEC)/auritype-panel"

clean:
	rm -rf "$(CARGO_TARGET_DIR)"
