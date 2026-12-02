SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

VENV := $(CURDIR)/.venv
PYTHON := $(VENV)/bin/python
RUFF := $(VENV)/bin/ruff
MYPY := $(VENV)/bin/mypy

DEV_STAMP := $(VENV)/.dev-installed

# 正式安装路径，用于本机安装调试
INSTALL_DIR := /usr/share/auritype/python

# GNOME 光标扩展（ADR-0006）；与 deb 安装路径一致
GNOME_EXT_UUID := auritype-window-origin@auritype
GNOME_EXT_SRC := $(CURDIR)/gnome-shell/$(GNOME_EXT_UUID)
GNOME_EXT_DST := /usr/share/gnome-shell/extensions/$(GNOME_EXT_UUID)
GNOME_EXT_FILES := metadata.json extension.js caretRoot.js caretMachine.js shellIbus.js

# Isolate IBus tests from the user's desktop input method service.
TEST_ENV := IBUS_ADDRESS=none XMODIFIERS=@im=none

.DEFAULT_GOAL := check-all
.DELETE_ON_ERROR:

# 让调试/测试时直接读取 src/ 源码，无需打包安装
export PYTHONPATH := $(CURDIR)/src

GNOME_EXT_USER := $(HOME)/.local/share/gnome-shell/extensions/$(GNOME_EXT_UUID)

.PHONY: help init lint lint-fix format format-check fix typecheck test coverage check-all ci \
	dev-install dev-install-gnome-ext dev-clean-gnome-ext-shadow clean clean-venv

help:
	@echo "Usage: make [target]"
	@echo ""
	@echo "Targets:"
	@echo "  init                  Initialize venv with system site-packages"
	@echo "  check-all             Run format-check, lint, typecheck and test"
	@echo "  format                Format codebase using Ruff"
	@echo "  lint                  Run Ruff linter"
	@echo "  typecheck             Run Mypy type checker"
	@echo "  test                  Run unit tests in isolated IBus environment"
	@echo "  coverage              Run tests with coverage report"
	@echo "  dev-install           Sync src/auri → $(INSTALL_DIR) (needs sudo)"
	@echo "  dev-install-gnome-ext Install GNOME caret extension → $(GNOME_EXT_DST)"
	@echo "                        (needs sudo; refuses ~/.local shadow unless"
	@echo "                         AURITYPE_ALLOW_SHADOW=1; then log out/in)"
	@echo "  dev-clean-gnome-ext-shadow  Remove user-dir shadow of $(GNOME_EXT_UUID)"
	@echo "  clean                 Remove lint/test caches（保留 .venv；仓库根 make clean 会调用）"
	@echo "  clean-venv            Remove virtual environment completely"

# Allow the venv to access Debian's system-installed PyGObject.
$(PYTHON):
	@python3 -c "import gi; gi.require_version('IBus', '1.0'); from gi.repository import IBus" 2>/dev/null || { \
		echo "ERROR: Missing PyGObject/IBus system bindings."; \
		echo "Please run: sudo apt install python3-gi gir1.2-ibus-1.0"; \
		exit 1; \
	}
	python3 -m venv --system-site-packages $(VENV)

$(DEV_STAMP): $(PYTHON) requirements-dev.txt
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -r requirements-dev.txt
	touch $(DEV_STAMP)

init: $(DEV_STAMP)

lint: $(DEV_STAMP)
	$(RUFF) check src tests

lint-fix: $(DEV_STAMP)
	$(RUFF) check --fix src tests

format: $(DEV_STAMP)
	$(RUFF) format src tests

format-check: $(DEV_STAMP)
	$(RUFF) format --check src tests

# 提供一个一键修复入口给开发者本地使用
fix: lint-fix format

typecheck: $(DEV_STAMP)
	$(MYPY) src tests

test: $(DEV_STAMP)
	$(TEST_ENV) $(PYTHON) -m pytest tests

coverage: $(DEV_STAMP)
	$(TEST_ENV) $(PYTHON) -m pytest \
		--cov=auri \
		--cov-report=term-missing \
		--cov-report=xml \
		tests

check-all: format-check lint typecheck test

ci: format-check lint typecheck coverage

# 仅用于本地调试：把 src/auri 同步到系统安装路径
# 注意：会先清空目标目录，再整目录拷贝
# cp 会保留源码权限。600 的文件变成 root 所有后，普通用户读不了，偏好设置导入即退出。
# 执行后请 ibus restart（从普通终端，不要在 IDE/agent shell 里执行）
dev-install:
	sudo rm -rf $(INSTALL_DIR)/auri
	sudo cp -r ./src/auri $(INSTALL_DIR)/auri
	sudo find $(INSTALL_DIR)/auri -name '__pycache__' -type d -exec rm -rf {} +
	sudo chown -R root:root $(INSTALL_DIR)/auri
	sudo chmod -R a+rX $(INSTALL_DIR)/auri
	@echo "Installed to $(INSTALL_DIR)/auri (dev copy, NOT a deb install)"
	@echo "Next: ibus restart   # run it from a plain terminal"

# 仅删除本 UUID 的用户目录副本（GNOME 优先加载 ~/.local，会 shadow /usr/share）。
dev-clean-gnome-ext-shadow:
	@if [ -e "$(GNOME_EXT_USER)" ]; then \
		rm -rf "$(GNOME_EXT_USER)"; \
		echo "Removed shadow $(GNOME_EXT_USER)"; \
	else \
		echo "No shadow at $(GNOME_EXT_USER)"; \
	fi

# 仅用于本地调试：把仓库内 GNOME 光标扩展安装到 deb 同路径（禁止同步到 ~/.local）。
# GNOME 不重载已导入的扩展脚本 → 拷完必须注销再登录才生效（ibus restart 不行）。
# 用户目录若已有同 UUID，Shell 会忽略 /usr/share；默认拒绝安装，先跑 clean-shadow。
dev-install-gnome-ext:
	@test -f "$(GNOME_EXT_SRC)/extension.js" || { \
		echo "ERROR: missing $(GNOME_EXT_SRC)/extension.js" >&2; exit 1; }
	@if [ -e "$(GNOME_EXT_USER)" ] && [ "$${AURITYPE_ALLOW_SHADOW:-}" != "1" ]; then \
		echo "ERROR: $(GNOME_EXT_UUID) is shadowed by $(GNOME_EXT_USER)" >&2; \
		echo "       GNOME loads ~/.local over /usr/share; system install would not run." >&2; \
		echo "       Fix: make -C bridge dev-clean-gnome-ext-shadow" >&2; \
		echo "       Or set AURITYPE_ALLOW_SHADOW=1 to install anyway (not recommended)." >&2; \
		exit 1; \
	fi
	sudo install -d "$(GNOME_EXT_DST)"
	@for f in $(GNOME_EXT_FILES); do \
		sudo install -m 644 "$(GNOME_EXT_SRC)/$$f" "$(GNOME_EXT_DST)/$$f"; \
	done
	sudo chown -R root:root "$(GNOME_EXT_DST)"
	@echo "Installed $(GNOME_EXT_UUID) → $(GNOME_EXT_DST) (dev copy, NOT a deb install)"
	@echo "Next: log out and log back in (Shell does not hot-reload extension JS)"
	@echo "      then: ibus restart   # run it from a plain terminal"

clean:
	rm -rf .mypy_cache .pytest_cache .ruff_cache
	rm -rf .coverage coverage.xml build dist
	find . -type d -name "__pycache__" -prune -exec rm -rf {} +

clean-venv: clean
	rm -rf $(VENV)