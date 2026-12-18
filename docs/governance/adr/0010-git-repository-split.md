---
metadata-version: "1"
title: "ADR-0010: 多端开源分仓（Hub-and-Spoke）架构"
kind: adr
authority: normative
status: accepted
owner: architecture
traces-to:
  - docs/architecture/repository-layout.md
---

# ADR-0010：多端开源分仓（Hub-and-Spoke）架构

## 背景

AuriType 需要同时支撑 Linux（IBus、Fcitx5、原生 Wayland）、Android、iOS 与 Windows TSF 多端前端，并满足信创/涉密离线构建、DFSG 仓库合规与 GitHub 仓库体量健康度要求。早期的单仓 + `deps/libauri` submodule 方案存在以下结构性缺陷：

1. 非 Linux 前端被迫拉取 IBus/Python/GTK 资产，或面临 submodule 版本错位。
2. 超过 100 MB 的 `.alx` 词库、4M 权重与 30 MB 字体直接进入 Git 历史，导致 clone 膨胀且混杂不同许可（BSD / GPL / CC-BY-4.0 / non-free 模型 / 字体许可）。
3. `ibus-auritype` 直接拥有 `config.toml`、`emoji.bin`、`symbol.bin` 与 `auritype-personalizationd`，阻碍 `fcitx5-auritype` 同机并存。

## 决策

采用 **Hub-and-Spoke（两上游仓 + N 个独立前端仓，零 Git submodule）** 架构：

1. **`auritype/libauri`（100% BSD-3-Clause 代码 + Apache-2.0 `ferrous-opencc`）**：
   - 承载核心引擎、C-ABI 契约（`libauri.map` 符号白名单 + `AURI_API` + `auri_abi_version()`）、跨平台 `docs/specs/`、`auritype-personalizationd`、`auritype-cloud-helper` 与 `libauri-common`。
   - 每次 Release 产出低 glibc 基线 Linux `.deb`/`.rpm`（含 `libauri-dev`）、Android Prefab AAR（16 KiB 对齐与无版本 SONAME）、iOS 静态 XCFramework、Windows MSVC SDK 与离线 vendored 源码包。
2. **`auritype/auritype-data`（多许可、可镜像、DFSG 隔离）**：
   - 托管词库清单/许可、4M 精排模型元数据、schema v1 `data-manifest.json`（相对文件名 + `AURI_DATA_MIRROR` / `file://` 离线覆盖），并在 Release 发布 `.alx` / `.alx.zst`、权重与 DFSG 分离的 `auritype-pinyin-data`、`auritype-wubi-data`、`auritype-model-4m`。
3. **`auritype/ibus-auritype`（GPL-3.0-only，纯 Linux IBus 前端）**：
   - 移除 `deps/libauri` submodule 与共享资产；普惠体字体外置到 `fonts-v1` Release。
   - 拆出可选 `ibus-auritype-setup` 以解除核心包对 `gir1.2-adw-1 (>= 1.4)` 的硬依赖；移除虚假 X11/XCB 硬依赖并给 `auritype-xim.service` 加 `ConditionEnvironment=DISPLAY`。
   - 将 `auritype-model-4m` 降为 `Recommends`，保证核心套件满足 DFSG `main` 标准；同时保留 `auritype_*.deb/.rpm` 作为离线/公测单文件合包。

## 后果

- 全部核心与前端仓均保持极小 Git 体积（无大二进制 blob），且支持 100% 断网 vendored 源码重建。
- `ibus-auritype` 与未来 `fcitx5-auritype` / `wayland-auritype` 共享 `libauri1` + `libauri-common` + `auritype-personalizationd`，同机并存零路径冲突。
- 首次公开均通过干净 orphan `main` 历史发布，消除历史大文件与本机私有路径。
