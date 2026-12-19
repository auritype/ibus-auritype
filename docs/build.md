---
metadata-version: "1"
title: 构建与打包指南
kind: note
authority: informative
status: active
owner: build
traces-to:
  - docs/architecture/repository-layout.md
---

# 构建与打包指南

本指南面向 `ibus-auritype` 开发者、发行版维护者及信创/涉密离线构建环境。

## 1. 仓库边界与前置依赖

自 Hub-and-Spoke 开源分仓起，`ibus-auritype` **不再包含 `deps/libauri` submodule，也不编译 C-ABI 引擎或打包词库/模型**：

- **核心运行时**：[`auritype/libauri`](https://github.com/auritype/libauri) 提供 `libauri1`、`libauri-dev`、`libauri-common`、`auritype-personalizationd`、`auritype-cloud-helper`。
- **词库与 4M 模型**：[`auritype/auritype-data`](https://github.com/auritype/auritype-data) 提供 `auritype-pinyin-data`、`auritype-wubi-data`、`auritype-model-4m` 及 `data-manifest.json`。
- **本仓库**：仅构建 `auritype-panel`（Rust，MSRV 1.93，见仓库根 `rust-toolchain.toml`）与 Python IBus 桥接，产出 `ibus-auritype` 与可选 `ibus-auritype-setup`，并提供单文件离线合包编排。

### 编译期系统依赖（Debian / Ubuntu / 麒麟 / 统信）

```bash
sudo apt update
sudo apt install -y build-essential debhelper dpkg-dev pkg-config curl \
  libcairo2-dev libpango1.0-dev libglib2.0-dev libfontconfig1-dev \
  fonts-noto-cjk \
  python3 python3-gi python3-gi-cairo python3-venv \
  gir1.2-ibus-1.0 gir1.2-gtk-4.0 gir1.2-adw-1 python3-pytest
```

`make test` 还会加载 `libauri.so`（不需要 libauri 源码树）。单仓开发时安装与 `packaging/upstream-pins.env` 钉扎版本一致的 `libauri1`：

```bash
# shellcheck source=packaging/upstream-pins.env
. packaging/upstream-pins.env
curl -fsSL -o /tmp/libauri1.deb \
  "https://github.com/auritype/libauri/releases/download/${LIBAURI_TAG}/libauri1_${LIBAURI_DEB_VERSION}_$(dpkg --print-architecture).deb"
sudo apt install -y /tmp/libauri1.deb
```

并排检出时，先在同级 `libauri` 执行 `make build`，桥接测试会找到 `../libauri/target/release/libauri.so`。也可以设置 `AURI_CABI_LIB` 指向某个 `libauri.so`。

### 编译期系统依赖（Fedora / RHEL 系）

```bash
sudo dnf install gcc pkgconf-pkgconfig cairo-devel pango-devel glib2-devel \
  fontconfig-devel google-noto-sans-cjk-fonts gtk4 libadwaita \
  python3 python3-gobject ibus-devel python3-pytest curl
```

RPM 机器上的 `libauri` 运行库来自对应的 `libauri1` RPM，或同样使用已构建的同级 `../libauri/target/release/libauri.so`。

> 注意：不再需要 `libx11-dev` / `libxcb*-dev` 编译依赖。工具链由仓库根 `rust-toolchain.toml` 钉版（panel MSRV 1.93，rustup 自动安装）；发行版 `rustc >= 1.93` 亦可（此时该文件被忽略）。引擎侧 libauri 的钉版/MSRV 见其仓库根 `rust-toolchain.toml`（1.98）。

## 2. 字体资产获取（可镜像 / 支持离线）

Alibaba PuHuiTi 3.0 字体不进入 Git 历史，构建安装包前通过校验脚本获取：

```bash
# 默认从 GitHub Releases (fonts-v1) 拉取并校验 SHA-256
make fetch-fonts

# 内网 / 离线环境使用本地目录或自建镜像
AURI_FONT_MIRROR=file:///path/to/fonts-v1 make fetch-fonts

# 一次设置覆盖三仓的统一镜像根：首选扁平布局（一个目录按文件名平铺全部资产），
# <root>/<repo>/releases/download/<tag>/… 的 org 布局仍可自动回退。
# 扁平镜像目录/单包可用 auritype-data 仓一键生成：
#   make -C ../auritype-data export-mirror            # -> dist/mirror/
#   make -C ../auritype-data export-mirror TAR=zst    # -> dist/auritype-assets.tar.zst
AURI_MIRROR=file:///mnt/mirror/auritype make -C ../auritype-data fetch
AURI_MIRROR=file:///mnt/mirror/auritype make fetch   # 字体 + panel Cargo 依赖
# 已校验的资产按 SHA-256 缓存在 ~/.cache/auritype（AURI_CACHE_DIR 可改、off 禁用）
```

## 3. 多仓日常开发、联调与外部贡献

完整的多仓并排目录结构、本机首次初始化、单仓快速联调、多仓发版顺序以及外部贡献者按需克隆指南，请直接查阅仓库根目录的 [`CONTRIBUTING.md`](../CONTRIBUTING.md)。

> 只克隆本仓时：`make test` 不需要 libauri 源码树，但桥接测试要能加载
> `libauri.so`（安装钉扎的 `libauri1`，或使用同级已构建的 `../libauri`），
> 面板布局测试需要 Noto Sans CJK，桥接测试需要 GTK 4 的 GI typelib。
> 缺任何一项时 `make test` 会在开跑前报出要装的包。**运行**输入法还需
> `libauri-common` 与 `auritype-pinyin-data`。`make dev-install` 检测到上游
> 缺失会直接报错并给出下一步命令（纯面板/桥接联调可用
> `AURI_ALLOW_MISSING_UPSTREAM=1` 跳过安装检查）。

快速常用命令：

```bash
# 先拉字体；make test 需要字体、Noto Sans CJK、GTK 4 GI 和可加载的 libauri.so
make fetch-fonts
make test

# 只改了 Python（bridge/src/auri）：秒级同步生效
make -C bridge dev-install && ibus restart

# 只改了面板（panel/）：重编替换面板二进制
make -C panel install && ibus restart

# 首次完整安装前端（需已安装 libauri1 + libauri-common + auritype-personalizationd + auritype-pinyin-data）
make dev-install
ibus restart && ibus engine auritype-pinyin
```

## 4. Debian / RPM 分包与离线合包

### 分包构建（发行版入库与后续软件源）

```bash
# 构建 ibus-auritype（无 GTK4/Adw/X11 硬依赖）与 ibus-auritype-setup
make deb
make verify-debs
```

### 离线 / 公测单文件合包（`auritype_*.deb`）

合包有双模式（`make bundle-deb UPSTREAM=remote|local`，RPM 同理）：

- `remote`（默认，CI/单仓）：按 `packaging/upstream-pins.env` 从 Release 下载钉扎包，支持自定义镜像源（`AURI_MIRROR` 统一根——扁平单目录按文件名平铺即刻可用，org 布局回退——或 `AURI_LIBAURI_MIRROR`/`AURI_DATA_MIRROR` 单独覆盖）或本地目录；下载后按命中位置的 `SHA256SUMS` 校验。
- `local`（多仓本地联调）：从同级 `../libauri/dist` 与 `../auritype-data/dist` 复制已经打好的包，不访问网络；目录里没有包时会先在对应仓库构建。

```bash
# remote（默认）：从镜像或本地目录汇聚上游分包并合成单文件 auritype_*.deb
AURI_LIBAURI_MIRROR=file:///path/to/libauri-v2.1.0 \
AURI_DATA_MIRROR=file:///path/to/auritype-data \
  make bundle-deb

# local：多仓并排检出时直接复用同级仓库 dist/ 里已打好的包
make bundle-deb UPSTREAM=local

make verify-debs
```

> `.deb` 构建在隔离的临时 staging 副本中运行（`scripts/build-debs.sh`），不会在签出目录的 `packaging/debian/` 留下 debhelper/cargo 残留。

> 当前公开发布渠道是 GitHub Releases 上的分包与单文件合包。签名 APT / DNF 仓库尚未提供。分包用于和 `fcitx5-auritype` 同机并存；单文件 `auritype_*.deb/.rpm` 用于一次装齐引擎、词库和前端。

### RPM 构建（Fedora / Rocky / openEuler）

```bash
# 自动在宿主 rpmbuild 或 Docker 容器中构建；可通过 RPM_BASE_IMAGE 切 openEuler/Rocky
RPM_BASE_IMAGE=openeuler/openeuler:22.03-lts-sp4 make rpm
make verify-rpms
```

## 5. 断网 / 信创离线重建（Air-Gapped Build）

每个 Release 同步发布 `ibus-auritype-X.Y.Z-vendored.tar.xz`（含 `vendor/` 与 `.cargo/config.toml`）。离线构建机只需解压后直接运行：

```bash
make vendored-tarball   # 生成离线源码包
# 在完全断网的 Debian/openEuler/Kylin/UOS 构建机上：
tar -xf ibus-auritype-2.0.1-vendored.tar.xz
cd ibus-auritype-2.0.1
AURI_FONT_MIRROR=file:///offline/fonts-v1 bash scripts/build-debs.sh --fetch-fonts dist
```
