---
metadata-version: "1"
title: Runtime 环境变量与产物解析
kind: architecture
authority: informative
status: active
owner: build
traces-to:
  - docs/architecture/repository-layout.md
---

# Runtime 环境变量与产物解析

## 为何存在

输入法进程会从 **IDE/agent shell** 继承 `CARGO_TARGET_DIR` 等工具链变量。
若 ctypes 优先加载沙箱里的旧 `libauri.so`，会出现「单测已是新池、实机仍像
`page_size×6`」却难排查的现象。

对策：单一模块 [`bridge/src/auri/runtime_bootstrap.py`](../../bridge/src/auri/runtime_bootstrap.py)
集中登记、解析、记 reason，并按**生产卫生**控制日志。

## 模式

| mode | 判定 | `CARGO_TARGET_DIR` |
|------|------|-------------------|
| `installed` | `auri` 包位于 `/usr/share/auritype/python` | **忽略**（启动器亦 `unset`） |
| `dev` | 源码检出 `bridge/src/auri` | 可参与候选 |

显式 override 永远优先：`AURI_CABI_LIB`、`AURITYPE_PANEL`、`AURI_LEXICON_ROOT`、
`AURI_CONFIG_PATH` / `AURI_SYSTEM_CONFIG_PATH`。

### 本机换库（铁律）

| 允许 | 禁止 |
|------|------|
| 在同级 libauri 检出执行 `sudo make -C ../libauri reload`（或重装 `libauri1` 包）后普通终端 `ibus restart` | 把 `AURI_CABI_LIB` 等写入 `~/.config/systemd/user/**/*.service.d/*.conf` |
| 当前 shell **一次性** `AURI_CABI_LIB=… command` | 写入 `~/.config/environment.d/*.conf` 或其它登录期长期继承 |

临时环境不得固化。违规时 `ResolvedRuntime.anomalies` 含 `persisted_artifact_env_dropin`，
`auri-doctor --runtime` 会列出具体文件。

## 生产卫生

- **干净安装启动**：默认不向 journal 打印路径 / env 清单。
- **有 anomalies**（例如忽略了工具链泄漏、安装模式开了非默认 override）：
  仅 **一条 WARN**，引导 `auri-doctor --runtime`，不刷 tried-paths。
- **完整快照**：只出现在 `auri-doctor --runtime` 的 stdout，或用户显式
  `AURI_DEBUG=1` 的日志。
- **不落盘**：不把 runtime dump 写进 `~/.config/auritype` 等用户目录。

## 重载引擎与 daemon 会话安全

装包或在同级 libauri 检出执行 `sudo make -C ../libauri reload` 之后，用 `ibus restart` 重载引擎：daemon 由 systemd 用户单元
`org.freedesktop.IBus.session.GNOME.service` 托管，会重新拉起引擎与面板；
`auritype-xim.service` 的监督循环会在 30s 内补起 `ibus-x11`。
**不要**为换库在该单元下长期挂 `Environment=AURI_CABI_LIB=…` drop-in。

**历史坑（已修）**：旧版光标扩展在 `IBusManager._clear()` 的 `PanelService.destroy()`
同步栈里调用已 dispose 的 IBus 对象，GJS 只打 CRITICAL 不抛异常，随后 gnome-shell
SIGSEGV、整桌面退出，未保存文档一并丢失。扩展侧已按 ADR-0006 的会话安全约束修掉
（destroy hook 先摘 handler、`ready(false)` 只做 offline/detach、offline 时禁止
suppress/close），当前版本重启 daemon 不再影响 Shell。

仍需遵守的两条：

- **在普通终端里重启**。从 **IDE/agent shell**（带 `CARGO_TARGET_DIR`、`CURSOR_*`、
  `VSCODE_*`）执行 `ibus restart`，污染环境会经 daemon 传给整棵子树：引擎加载沙箱旧
  `libauri`（或 anomalies 报警）。生产启动器（`ibus-auritype` / `auritype-xim`）会
  `unset` 这些变量，但挡不住已污染的 daemon 父进程。daemon 已经被污染时，退出后用
  干净的 systemd 用户会话环境重新拉起：

  ```bash
  ibus exit
  ibus-daemon -drx
  ```
- **避开按键中途**。重启落在 Enter 按下与抬起之间时，**key-up 丢失 → 终端持续自动回车**。

## 排障

```bash
auri-doctor              # 含一行 Runtime 摘要
auri-doctor --runtime    # 完整 lib / panel / lexicon / ignored / anomalies / env
ibus restart             # 装包/dev-install 后重载引擎（普通终端里执行）
```

引擎日志中若出现：

```text
auri.runtime: anomalies=toolchain_CARGO_TARGET_DIR_ignored — run `auri-doctor --runtime`
```

说明生产进程曾看到工具链污染且已忽略；用 `--runtime` 核对实际加载的 `libauri`。

## 注册表约定

新增会影响产物或进程身份的变量时：

1. 先写入 `ENV_REGISTRY`（name / kind / scope / summary / inherited_toolchain）
2. 在 `resolve_runtime` 中消费并写入 `ResolvedRuntime` 的 reason / ignored / anomalies
3. 不要在业务代码里再散落一套「偷偷读 env 改路径」逻辑

`kind=debug` 的开关（如 `AURI_DEBUG`、`AURI_W0_WAIT_MS`）可仍在原模块读取，
但须登记，便于 doctor 列出「当前已设置的相关变量」。

## 与 Rust 侧的关系

C-ABI / kernel 仍直接读 `AURI_LEXICON_ROOT` 等。Python bootstrap 在需要时
`setdefault` 探测结果并记入 `mutations`，保证宿主与 Runtime 看到同一词典根。
本文件不替代 Rust 配置协议；TOML 仍是用户配置主路径。
