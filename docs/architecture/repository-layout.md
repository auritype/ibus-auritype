---
metadata-version: "1"
title: 仓库与多端生态目录布局
kind: design
authority: informative
status: active
owner: architecture
traces-to:
  - docs/governance/adr/0010-git-repository-split.md
---

# 仓库与多端生态目录布局

## 1. Hub-and-Spoke 多仓拓扑

- **`auritype/libauri`**（BSD-3-Clause）：跨平台核心运行时库、C-ABI 契约与头文件（`auri.h` + `libauri.map`）、`auritype-personalizationd`、可选 `auritype-cloud-helper`、跨平台共享配置与目录（`libauri-common`）、规范文档（`docs/specs/`）以及全平台 SDK（Linux `.deb`/`.rpm` + `libauri-dev`、Android Prefab AAR、iOS XCFramework、Windows MSVC SDK、离线 vendored 源码包）。
- **`auritype/auritype-data`**（多许可 DFSG 隔离）：静态词库（`.alx` / `.alx.zst`、`auritype-pinyin-data`、`auritype-wubi-data`）、4M 神经精排模型（`auritype-model-4m`）与可镜像 `data-manifest.json`。
- **`auritype/ibus-auritype`**（GPL-3.0-only，本仓）：Linux IBus 前端、原生 Wayland/X11 候选面板、可选 GTK4 设置窗与单文件离线合包编排。
- **其他独立前端 Spoke**：`fcitx5-auritype`、`wayland-auritype`、`android-auritype`、`ios-auritype`、`windows-auritype`。

## 2. 本仓库目录结构

```text
ibus-auritype/
├── VERSION                     # 前端包版本单一来源（如 2.0.1-1）
├── Makefile                    # 前端构建、测试、分包/合包与离线源码包入口
├── panel/                      # Rust 候选面板 workspace（Wayland layer/popup + X11 + Cairo/Pango）
│   └── data/fonts/             # 普惠体 SHA256SUMS + README（.ttf 不入 Git，挂 fonts-v1 Release）
├── bridge/                     # Python IBus 引擎、偏好设置（GTK4 可选）、XIM 桥接、GNOME Shell 光标扩展
│   ├── bin/                    # ibus-auritype, auritype-xim, auri-doctor, auritype-setup
│   ├── data/                   # IBus XML, icons, desktop entries, auritype-xim.service (DISPLAY guard)
│   ├── src/auri/               # 运行时桥接代码
│   └── tests/                  # 独立单元测试（含最小 symbol.bin 夹具，脱离 libauri 源码树运行）
├── packaging/                  # DEP-14 兼容打包配方（不占仓根 debian/）
│   ├── upstream-pins.env       # 上游 libauri 与 auritype-data 版本钉扎
│   ├── debian/                 # 仅产出 ibus-auritype 与 ibus-auritype-setup
│   └── rpm/                    # 对称 RPM spec 与容器构建文件
├── scripts/                    # fetch-fonts / fetch-upstream-pkgs / build-debs / pack-bundle / verify-* / make-vendored-tarball
├── docs/                       # 前端架构、构建指南、ADR；跨平台 specs 权威源在 libauri
└── dist/                       # 构建产物根目录（gitignore）
```

## 3. Linux 系统路径所有权（多前端零冲突契约）

| 路径 | 归属包 | 说明 |
| --- | --- | --- |
| `/usr/lib/<multiarch>/libauri.so.1` | `libauri1` | 符号版本受控的 BSD 核心库（仅导出 `auri_*`） |
| `/usr/include/auri/auri.h`, `auri.pc`, `libauriConfig.cmake` | `libauri-dev` | 供 `fcitx5-auritype` / `wayland-auritype` 等 C/C++ 前端消费 |
| `/usr/share/auritype/{config,emoji,symbol,models/channel-cost-v1.txt}` | `libauri-common` | 跨前端共享配置与小资产 |
| `/usr/libexec/auritype-personalizationd` + user socket/service | `auritype-personalizationd` | 跨前端共享用户词库/习惯守护进程 |
| `/usr/share/auritype/lexicons/{pinyin,wubi86,wubi98}/` | `auritype-pinyin-data` / `auritype-wubi-data` | DFSG 自由词库包 |
| `/usr/share/auritype/models/auri-rerank-4m.*` | `auritype-model-4m` | 非自由隔离分包（前端仅 `Recommends`） |
| `/usr/libexec/{ibus-auritype,auritype-panel,auritype-xim}`, `/usr/share/auritype/{python/auri,fonts,ibus-VERSION}` | `ibus-auritype` | IBus 核心前端（无 GTK4/Adw/X11 硬依赖） |
| `/usr/bin/auritype-setup`, `*.desktop` | `ibus-auritype-setup` | 可选 GTK4/libadwaita (>= 1.4) 图形设置窗 |
