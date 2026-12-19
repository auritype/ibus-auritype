# AuriType 聆风 (`ibus-auritype`)

聆风（AuriType）Linux IBus 输入法前端：原生 Wayland / X11 自绘候选面板（`auritype-panel`）、IBus 引擎桥接、GNOME Shell 光标扩展与可选 GTK4 设置工具。

## 开源多仓架构（Hub-and-Spoke）

AuriType 采用清晰的多端开源分仓架构（零 Git submodule、零大二进制 blob 入库）：

| 仓库 | 许可 | 职责 |
| --- | --- | --- |
| [`auritype/libauri`](https://github.com/auritype/libauri) | **BSD-3-Clause** (+ Apache-2.0 `ferrous-opencc`) | 跨平台核心 C-ABI 引擎、`auritype-personalizationd`、可选 `auritype-cloud-helper`、`libauri-common` 共享目录/配置、跨平台规范 `docs/specs/`，产出 Linux `.deb`/`.rpm`（含 `libauri-dev` + `auri.pc` + CMake）、Android Prefab AAR、iOS XCFramework、Windows MSVC SDK 与离线 vendored 源码包 |
| [`auritype/auritype-data`](https://github.com/auritype/auritype-data) | CC-BY-4.0 / GPL-3.0 / Unlicense / `LicenseRef-AuriRerank-Model`（DFSG 隔离） | 全平台静态词库（`.alx` / `.alx.zst` / `auritype-pinyin-data` / `auritype-wubi-data`）、4M 神经精排模型（`auritype-model-4m`，独立非自由分包）与可镜像 `data-manifest.json` |
| **`auritype/ibus-auritype`**（本仓库） | **GPL-3.0-only** | Linux IBus 前端、Wayland/X11 候选面板、`ibus-auritype-setup` 可选设置窗、普惠体 `fonts-v1` 发行资产与单文件离线合包编排 |
| 生态规划前端 | LGPL / GPL / Apache / MIT | `fcitx5-auritype`（KDE/UKUI/UOS Treeland/wlroots 原生 Wayland）、`wayland-auritype`、`android-auritype`、`ios-auritype`、`windows-auritype` |

## Wayland 原生与信创 / LTS 兼容特性

- **纯 Wayland 友好**：核心包无 `libx11` / `libxcb` 硬依赖；`auritype-xim.service` 声明 `ConditionEnvironment=DISPLAY`，无 XWayland 时静默跳过；`auritype-panel` 原生支持 Wayland 与 X11。
- **信创与 LTS 桌面零门槛安装**：可选 GTK4/libadwaita 设置窗拆分为 `ibus-auritype-setup`，核心包 `ibus-auritype` 不再硬依赖 `gir1.2-adw-1 (>= 1.4)`，可直接安装于 Debian 12、Ubuntu 22.04、麒麟 Kylin V10、统信 UOS V20 与 openEuler 22.03。
- **DFSG 合规隔离**：`auritype-model-4m` 为 `Recommends` 而非硬 `Depends`，缺失模型时引擎天然 fail-open 降级；核心套件完全满足 Debian `main` / Fedora / openEuler 仓库准入要求。
- **零冲突并存**：所有共享配置与目录（`/usr/share/auritype/{config,emoji,symbol,models/channel-cost-v1.txt}`）统一归 `libauri-common`，与 `fcitx5-auritype` 同机安装零路径冲突。
- **断网可构建 & 镜像解耦**：合包有双模式——默认（CI/单仓）按 `packaging/upstream-pins.env` 从 Release/镜像下载钉扎包，`make bundle-deb UPSTREAM=local`（或 `AURI_UPSTREAM_SOURCE=local`）从同级 `libauri/dist` 与 `auritype-data/dist` 复制已经打好的包。词库与字体可用 `AURI_DATA_MIRROR` / `AURI_FONT_MIRROR` / `AURI_LIBAURI_MIRROR`（含本地 `file://`），或一次设置 `AURI_MIRROR` 指向一个扁平单目录（全部资产按文件名平铺，由 `auritype-data` 的 `make export-mirror` 一键生成目录或单个 `.tar.zst`）。另提供 `make vendored-tarball` 离线源码包。

## 快速开始

### 推荐安装方式

- **单文件安装**：从 [GitHub Releases](https://github.com/auritype/ibus-auritype/releases) 下载 `auritype_<version>_<arch>.deb` 或 `.rpm`，执行 `sudo apt install ./auritype_*.deb`（已内置引擎、候选面板、词库、4M 模型与图形设置入口；其中 GTK4 / libadwaita 依赖降级为 `Recommends`，Ubuntu 24.04+ / Debian 13+ / Fedora 41+ 自动获得完整设置界面，Debian 12 / Ubuntu 22.04 / 麒麟 / 统信 / openEuler 等 LTS 与信创系统同样单文件无报错安装）。
- **分包安装**：同一 Release 也提供 `ibus-auritype`、`ibus-auritype-setup` 分包，需同时安装对应版本的 `libauri1`、`libauri-common`、`auritype-personalizationd` 与 `auritype-pinyin-data`。签名 APT / DNF 软件源尚未提供，不能直接 `apt install ibus-auritype`。

### 本地开发、测试与打包

详见 [`docs/build.md`](docs/build.md)（先按其 §1 安装系统依赖，并准备可加载的 `libauri.so`；`make test` 不需要 libauri 源码树。真机运行输入法还需要词库包，见 [`CONTRIBUTING.md`](CONTRIBUTING.md) 首次初始化）。

```bash
# 1. 拉取普惠体字体（支持 AURI_FONT_MIRROR=file:///... 离线镜像）
make fetch-fonts

# 2. 运行面板 Rust 与桥接 Python 单元测试（不需要 libauri 源码树，但需要可加载的 libauri.so）
make test

# 3. 打包分包（ibus-auritype + ibus-auritype-setup）并校验门禁
make deb && make verify-debs

# 4. 组装离线单文件合包 auritype_*.deb（默认消费上游 pinned 包；本地多仓联调加 UPSTREAM=local）
make bundle-deb && make verify-debs
# make bundle-deb UPSTREAM=local   # 从 ../libauri/dist + ../auritype-data/dist 复制已打好的包

# 5. 生成断网可编译的 vendored 源码包
make vendored-tarball
```

## 文档导航

- 多仓开发与贡献指南：[`CONTRIBUTING.md`](CONTRIBUTING.md)
- 构建与打包指南：[`docs/build.md`](docs/build.md)
- 仓库与生态布局：[`docs/architecture/repository-layout.md`](docs/architecture/repository-layout.md)
- 跨平台规范索引：[`docs/specs/README.md`](docs/specs/README.md)（权威源位于 `auritype/libauri`）
- 开源分仓决策记录：[`docs/governance/adr/0010-git-repository-split.md`](docs/governance/adr/0010-git-repository-split.md)
- IBus 前端架构：[`docs/architecture/bridge.md`](docs/architecture/bridge.md)

## LICENSE

Copyright (C) 2026 AuriType Group <dev@auritype.com>

- 本仓库全部代码（`panel/`、`bridge/`、`packaging/`、`scripts/`）采用 **GPL-3.0-only**（见 [`LICENSE.GPLv3`](LICENSE.GPLv3)）。
- 候选面板默认字体 **Alibaba PuHuiTi 3.0** 作为独立 `fonts-v1` 发行资产按原样随安装包分发，遵循阿里普惠体许可协议（`LicenseRef-Alibaba-PuHuiTi`，详见 `packaging/debian/copyright` 与 `panel/data/fonts/README.md`）。
- 核心运行时 [`auritype/libauri`](https://github.com/auritype/libauri) 采用 **BSD-3-Clause**（内嵌 `ferrous-opencc` 为 Apache-2.0）；词库与 4M 模型位于 [`auritype/auritype-data`](https://github.com/auritype/auritype-data)。
