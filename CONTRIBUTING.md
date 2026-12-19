# 开发与贡献指南（多仓协作工作流）

AuriType 采用 **Hub-and-Spoke 多仓开源架构**（无 Git submodule、无大二进制 blob 入库）：

| 仓库 | 定位 | 许可 |
| --- | --- | --- |
| [`auritype/libauri`](https://github.com/auritype/libauri) | 跨平台 C-ABI 核心运行时库、`auritype-personalizationd`、可选 `auritype-cloud-helper`、`libauri-common` | BSD-3-Clause (+ Apache-2.0 `ferrous-opencc`) |
| [`auritype/auritype-data`](https://github.com/auritype/auritype-data) | 跨平台静态词库（`.alx` / `.alx.zst`）、4M 神经精排模型与可镜像 `data-manifest.json` | CC-BY-4.0 / GPL-3.0 / Unlicense / `LicenseRef-AuriRerank-Model`（DFSG 隔离） |
| [`auritype/ibus-auritype`](https://github.com/auritype/ibus-auritype) | Linux IBus 前端、原生 Wayland/X11 候选面板、可选 GTK4 设置窗与单文件离线合包编排 | GPL-3.0-only |

---

## 一、核心维护者 / 全栈本机开发

### 1. 推荐同级并排目录结构

三座仓库保持完全独立，推荐并排克隆在同一工作目录下（无需 `git submodule`）：

```bash
mkdir -p ~/projects/auritype && cd ~/projects/auritype
git clone git@github.com:auritype/libauri.git
git clone git@github.com:auritype/auritype-data.git
git clone git@github.com:auritype/ibus-auritype.git
```

目录结构：

```text
~/projects/auritype/
├── libauri/          # 核心运行时 / C-ABI / personalizationd / cloud-helper
├── auritype-data/    # 静态词库 / 4M 模型 / data-manifest.json
└── ibus-auritype/    # IBus 桥接 / Wayland&X11 候选面板 / 设置窗 / 合包编排
```

### 2. 首次初始化本机运行环境（只需做一次）

1. **安装系统级编译与运行依赖（唯一清单见 [`docs/build.md`](docs/build.md) §1）**，按发行版执行其中的 apt 或 dnf 命令。Rust 由仓库根 `rust-toolchain.toml` 钉版（rustup 自动安装；发行版 `rustc` 满足下限亦可）。打正式分包时再装 `debhelper` 或 `rpm-build`。

2. **拉取并安装静态词库与可选 4M 模型**。文件装到 `/usr/share/auritype/lexicons` 与 `models`，deb 与 rpm 机器同一条命令：
   ```bash
   cd ~/projects/auritype/auritype-data
   make fetch          # 默认 GitHub Releases；离线目录用 AURI_DATA_MIRROR=file:///...
   sudo make install
   ```

3. **编译并安装核心运行时 `libauri`**。`sudo make install` 写入 `libauri.so.1`、`auritype-personalizationd`、systemd user unit 和 `libauri-common` 的配置/emoji/symbol。库目录在 Debian 上是 multiarch，在 RPM 上是 `/usr/lib64`：
   ```bash
   cd ~/projects/auritype/libauri
   make build          # 不要 sudo；sudo 环境里没有 rustup
   sudo make install
   ```

4. **拉取候选面板字体并安装 `ibus-auritype` 前端**：
   ```bash
   cd ~/projects/auritype/ibus-auritype
   make fetch-fonts   # 国内或内网可设 AURI_FONT_MIRROR=file:///... 或镜像 URL
   make dev-install   # 不要在前面加 sudo，脚本会在安装阶段自行提权
   ```

5. **在普通终端重启 IBus 启用输入法**（不要在 IDE 集成终端中执行，避免环境变量污染 daemon）：
   ```bash
   ibus restart
   ibus engine auritype-pinyin
   ```

### 3. 日常改代码与快速联调

#### 只改了 `libauri`（Rust 运行时）
```bash
cd ~/projects/auritype/libauri
make test-fast      # 秒级单测（使用内置合成夹具，无需 100MB 大词库）
make check-abi      # 校验 auri.h C11 布局与符号导出
sudo make reload    # 编译并热替换系统 libauri.so.1 与 personalizationd
ibus restart        # 普通终端重启引擎立即生效
```

需要真实大词库跑回归或性能门禁时：
```bash
make fetch-lexicons # 拉取并校验 .alx（支持 AURI_DATA_MIRROR / 本地 file://）
AURI_LEXICON_ROOT="$PWD/data/lexicons" bash scripts/gate-lexicon.sh "$PWD/data/lexicons"
```

#### 只改了 `ibus-auritype`（Python 桥接 / Rust 候选面板）
```bash
cd ~/projects/auritype/ibus-auritype
make test           # 跑 panel Rust 单测 + bridge 全部 pytest（完全脱离 libauri 源码树）

# 只改了 Python（bridge/src/auri）：秒级同步生效
make -C bridge dev-install && ibus restart

# 只改了候选面板（panel/）：重编并替换面板二进制
make -C panel install && ibus restart
```

> 调试未安装到系统的本地 `libauri.so` 时，`runtime_bootstrap.py` 会按「系统 `libauri.so.1` → 同级 `../libauri/target/release/libauri.so`」自动探测，也可以单次通过 `AURI_CABI_LIB=/path/to/libauri.so` 临时指定（切勿固化到 `environment.d` 或 systemd unit 中）。

### 4. 多仓发版顺序

正式发版按 **libauri → auritype-data 数据包 → ibus-auritype** 推进。ibus 合包从已发布的 Release 拉上游包，上游没发完不要打 ibus tag。逐步命令见各仓 [`docs/RELEASING.md`](docs/RELEASING.md)。

1. **`auritype/libauri`**：`bash scripts/set-version.sh X.Y.Z-N "说明"`，确认 `main` CI 绿，打 tag `vX.Y.Z-N`（必须与 `VERSION` 完全一致）。Release workflow 产出 deb/rpm、Android AAR、iOS XCFramework、Windows SDK 与 vendored 源码包。
2. **`auritype/auritype-data`**：词库或模型有变更时，先手工发布 `lexicons-vYYYYMMDD` / `model-4m-vX.Y.Z`（含 `SHA256SUMS` 与 `SHA256SUMS.sig`），并更新 `data-manifest.json`。然后 `bash scripts/set-version.sh YYYY.MM.DD-N "说明"`，打 tag `data-vYYYYMMDD`（日期与 `VERSION` 的日期一致）。只有 `data-v*` 会触发打包 workflow；推 `lexicons-v*` / `model-4m-v*` 不会打 deb/rpm。
3. **`auritype/ibus-auritype`**：更新 `packaging/upstream-pins.env`，`bash scripts/set-version.sh X.Y.Z-N "说明"`，打 tag `vX.Y.Z-N`。产出分包、离线合包与 vendored 源码包。

已发布的 tag 不要移动。

---

## 二、外部开源贡献者按需克隆指南

外部贡献者无需克隆全部仓库或下载大文件，按贡献方向只克隆目标仓库即可：

### 1. 只贡献 `ibus-auritype` 前端（IBus 桥接 / Wayland&X11 面板 / GTK4 设置）

先按 [`docs/build.md`](docs/build.md) §1 装好编译与测试依赖，并准备可加载的 `libauri.so`（安装钉扎的 `libauri1`，或 `make -C ../libauri build`）。运行输入法还需要词库包。然后：

```bash
git clone https://github.com/auritype/ibus-auritype.git
cd ibus-auritype
make fetch-fonts    # 下载并校验普惠体字体（支持 AURI_FONT_MIRROR）
make test           # 面板与桥接单元测试；缺字体、GTK GI 或 libauri.so 时先报错
make deb            # 构建 ibus-auritype + ibus-auritype-setup 分包
make verify-debs    # 校验 Wayland/信创/DFSG/零路径冲突门禁
```

### 2. 只贡献 `libauri` 核心运行时（纯 Rust，BSD-3-Clause）

无需安装 IBus / GTK4 / X11，克隆体积仅 ~2 MiB：

```bash
git clone https://github.com/auritype/libauri.git
cd libauri
cargo test          # 零外部大文件直接全绿（内置 <100 KiB 合成词库夹具）
make check-abi      # 验证 C11 头文件布局与 ABI 版本函数
```

如需运行全量真实词库评测，执行 `make fetch-lexicons` 拉取 `.alx` 后运行对应门禁脚本。

### 3. 全栈贡献者（同时修改核心运行时与 IBus 前端）

并排克隆两座仓库即可：

```bash
git clone https://github.com/auritype/libauri.git
git clone https://github.com/auritype/ibus-auritype.git
```

### 4. 其他平台前端开发者（Fcitx5 / Wayland / Android / iOS / Windows）

无需克隆 `ibus-auritype`：

- **Fcitx5 / 原生 Wayland（C++/CMake）**：安装 `libauri-dev`（或 `libauri-devel`），在 `CMakeLists.txt` 中直接 `find_package(libauri REQUIRED)` 或 `pkg_check_modules(AURI REQUIRED auri)`，运行时共享 `libauri-common` 与 `auritype-personalizationd`（与 `ibus-auritype` 同机并存零路径冲突）。
- **Android**：使用 `auritype/libauri` Release 中的 Prefab AAR（已处理无版本 `libauri.so` SONAME 与 16 KiB 页对齐）。
- **iOS / macOS**：通过 SwiftPM 引入 `auritype/libauri` Release 中的静态 `XCFramework`。
- **Windows TSF**：使用 `auritype/libauri` Release 中的 MSVC SDK 压缩包（含 `auri.dll` / `.lib` / `auri.h` / `libauriConfig.cmake`）。
- **跨平台词库与模型**：统一消费 `auritype/auritype-data` 的 `data-manifest.json`（v1 schema，支持相对文件名与镜像源覆写）。

### 5. 国内镜像加速与信创 / 断网离线构建（OBS / Koji / sbuild）

- **镜像环境变量**：所有资源下载脚本均禁止硬编码单一域名，支持覆盖为国内镜像或本地离线目录（`file:///...`）。优先级：具体变量 > 统一镜像根 > 默认 GitHub Releases：
  - `AURI_MIRROR`（统一镜像根）：设置一次即可。首选**扁平布局**——一个目录/网址里按文件名平铺三仓全部资产（词库 `.alx`、模型、字体、上游 `.deb`/`.rpm` 文件名天然全局唯一）；旧的 org 布局 `<AURI_MIRROR>/<repo>/releases/download/<tag>/…` 及 `<mirror>/<tag>/…` 仍自动回退。镜像目录可用 `auritype-data` 仓的 `make export-mirror`（或 `make export-mirror TAR=zst` 打成单个 `auritype-assets.tar.zst`）一键生成，如 `AURI_MIRROR=file:///mnt/mirror/auritype` 或 `https://你的域名/auritype/`
  - **本地复用**：多仓开发机上 `libauri` 的 `make fetch-lexicons` 会硬链接同级 `../auritype-data/lexicons/` 或系统 `/usr/share/auritype/lexicons` 中已有的词库（`AURI_NO_LEXICON_REUSE=1` 禁用），`make test` 在 `data/lexicons` 缺失时经 `AURI_LEXICON_ROOT` 自动复用同一批文件，不再重复下载第二份
  - `AURI_DATA_MIRROR`：覆盖 `auritype-data` 词库、模型与数据包源
  - `AURI_LIBAURI_MIRROR`：覆盖 `libauri` Release 产物源（合包 remote 模式）
  - `AURI_FONT_MIRROR`：覆盖 `ibus-auritype` `fonts-v1` 字体源
- **共享缓存**：词库/模型/字体按 SHA-256 内容寻址缓存在 `${AURI_CACHE_DIR:-~/.cache/auritype}/sha256/`（`AURI_CACHE_DIR=off` 禁用），跨仓只下载一次；合包 remote 下载改由 Release 的 `SHA256SUMS` 校验完整性。各仓入口统一为 `make fetch`（资产 + Cargo 依赖；ibus 的 Python dev 依赖另行 `make -C bridge init`）。
- **其它常用环境变量**（各脚本头注释为细则）：

  | 变量 | 语义 |
  |---|---|
  | `AURI_LEXICON_ROOT` | 词库根（其下含 `pinyin/`、`wubi86/`、`wubi98/`）；**空串 = 显式禁用全保真加载**（冒烟模式），未设置 = 自动探测链（仓内 → 同级 auritype-data → 系统安装） |
  | `AURI_LEXICON_TAG` / `AURI_FONT_TAG` | 覆盖词库 / 字体 Release tag（缺省从同级 auritype-data 的 `data-manifest.json` 派生 / `fonts-v1`） |
  | `AURI_4M_MODEL` | 4M 模型文件路径（测试定位模型用；缺省 `/usr/share/auritype/models/…`） |
  | `AURI_NO_LEXICON_REUSE=1` | libauri 取词库时不复用同级/系统已有份，强制重新下载到仓内 |
  | `AURI_SKIP_FETCH=1` | libauri 已有词库且 SHA-256 校验通过时跳过下载，缺失则报错（离线 CI 用） |
  | `LIBAURI_SRC` / `AURITYPE_DATA_SRC` / `IBUS_SRC` | 指定同级检出目录（缺省为相对路径的同级仓） |
- **合包双模式**：默认 `remote` 按 `packaging/upstream-pins.env` 从 Release/镜像下载钉扎包（单仓 checkout + CI 即可发版）；多仓本地联调加 `UPSTREAM=local`（如 `make bundle-deb UPSTREAM=local`，或 `AURI_UPSTREAM_SOURCE=local`），只复制同级 `../libauri/dist` 与 `../auritype-data/dist` 里已经打好的 `.deb` 或 `.rpm`（可用 `LIBAURI_SRC` / `AURITYPE_DATA_SRC` 指定检出目录）。目录里还没有包时，会在对应仓库执行 `make debs` 或 `make rpms`。
- **100% 断网源码重建**：每个正式 Release 均同步提供 `libauri-X.Y.Z-vendored.tar.xz` 与 `ibus-auritype-X.Y.Z-vendored.tar.xz`（内置 `vendor/` 与 `.cargo/config.toml`），解压后在无外网构建机上可直接以 `--offline --locked` 完成全部编译与打包。

---

## 三、提交 PR 前的自检清单

- **许可边界**：`libauri` 必须保持 100% BSD-3-Clause（仅含 Apache-2.0 `ferrous-opencc`），禁止引入 GPL 代码或云端网络依赖（`bash scripts/check-libauri-no-cloud.sh`）。
- **零大文件入库**：禁止将 `.alx`、`.safetensors`（除极小合成单测夹具外）、`.ttf`、`.deb`/`.rpm` 提交到 Git。
- **零路径冲突**：前端包不得拥有 `/usr/share/auritype/{config,emoji,symbol,models,lexicons}` 下的共享文件（统一归属 `libauri-common` / `auritype-data`）。
- **纯 Wayland 与信创兼容**：`ibus-auritype` 核心包不得引入 GTK4/libadwaita 或 X11/XCB 硬依赖；GUI 设置窗改动归入 `ibus-auritype-setup`。
