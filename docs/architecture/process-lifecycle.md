---
metadata-version: "1"
title: 部署与进程生命周期矩阵（P2-2）
kind: architecture
authority: normative
status: normative
owner: runtime
traces-to:
  - docs/governance/adr/0012-personalization.md
  - docs/governance/adr/0013-presentation-channel-ownership.md
---

# 部署与进程生命周期矩阵（P2-2）

| 项目 | 内容 |
| --- | --- |
| 状态 | 生效（P2-2 收尾：a/b/c 代码；d/e/f 说明与验收） |
| 日期 | 2026-11-03 |
| 关联 | `architecture-map.md`、[`ui-native-panel.md`](ui-native-panel.md)、`personalization-multi-process-service.md`、`personalization-boundaries.md`、`lifecycle-security.md`、ADR-0001、ADR-0012 |
| 决策 | **不合并** Panel 与 Personalizationd（延续 ADR-0001 / ADR-0013）；本文件只整理生命周期与故障恢复 |

## 1. 管理者分层

| 管理者 | 管辖对象 | 不管辖 |
| --- | --- | --- |
| IBus（`ibus-daemon`） | `ibus-auritype` 引擎进程的激活 / 销毁 | Panel、personalizationd、AI Worker |
| systemd `--user` | `auritype-personalization.socket` + `.service`、`auritype-xim.service` | Panel、IBus Engine、libauri 内部线程 |
| 引擎进程（Python Bridge） | `auritype-panel` 子进程（posix_spawn + 看门狗 + 空闲退出） | personalizationd 写盘 |
| libauri Session | 进程内 AI Worker 线程 | 任何 OS 级守护进程 |

```text
graphical-session.target / sockets.target
  ├─ auritype-personalization.socket    (ListenStream=%t/auritype/personalization.sock)
  │    └─ auritype-personalization.service   (Restart=on-failure；SIGTERM → 最终 flush)
  └─ auritype-xim.service               (Restart=on-failure；可选)

ibus-daemon
  └─ ibus-auritype                      (Engine 进程)
        ├─ auritype-panel               (子进程 · socketpair fd 3 · 可空闲退出)
        └─ libauri.so
              └─ auri-ai-worker         (线程 · 非独立进程)
```

## 2. 进程生命周期矩阵（现状）

| 组件 | 形态 | 启动条件 | 退出条件 | 异常恢复 | 备注 |
| --- | --- | --- | --- | --- | --- |
| **IBus Engine**（`ibus-auritype`） | OS 进程 | IBus 激活组件 / 工厂创建引擎 | Engine destroy、bus 断开、SIGTERM/SIGINT | IBus 再激活；launcher 再跑 | launcher 幂等 start socket/service |
| **Panel**（`auritype-panel`） | Engine 子进程 | 服务启动预拉起；空闲退出后再 Show 时 `start()` | Engine `shutdown`；Hide 后空闲超时（默认 10 min）；崩溃 | Bridge 退避重启；永久退出码 2/3/5 禁用；空闲为 park 不重启 | `AURITYPE_PANEL_IDLE_EXIT_MS`（0=关） |
| **Personalizationd** | systemd user 服务 + socket | `WantedBy=graphical-session` / `sockets.target`；或 launcher `start` socket\|service；`LISTEN_FDS` 激活 | 用户会话结束；显式 stop；SIGTERM | `Restart=on-failure`（2 s，`StartLimitBurst=5`/60 s） | 停机 `flush_all`；自建 socket 才 unlink |
| **On-device Worker / CloudMux** | 进程级 std 线程（首次使用时懒启动，无 tokio） | `Session::assemble` → `ondevice_worker::shared_sender`；云端 `cloud_mux::submit` | 随进程；Session Drop 注销并发 `CancelSession` | 单任务 `catch_unwind`，线程存活；helper 缺失 → 云端 no-op（`HelperMissing`） | 异步增强可丢弃（P2-2-f 接受） |
| **UserDict（WAL）** | Engine/`libauri` 进程内 | Runtime 打开 Profile | 随 Session/进程；单条写已 `sync_data` | 下次 `open`：快照 → 重放 WAL | **不在** personalizationd；退出不做隐式压实 |
| **XIM 桥** | systemd user 服务 | 图形会话 + `WAYLAND_DISPLAY` | 会话结束 | `Restart=on-failure`（有 StartLimit） | 不加载 libauri |

证据入口：

- Panel：`bridge/src/auri/panel/client.py`、`adapters/service/ibus_service.py`
- Personalization：`bin/ibus-auritype`、`data/systemd/user/auritype-personalization.{socket,service}`、`deps/libauri/crates/personalizationd`
- Remote outbox：`deps/libauri/c-abi/src/abi/shim/remote.rs`、`personalization-boundaries.md` §5
- On-device Worker / CloudMux：`deps/libauri/c-abi/src/abi/shim/{session,ondevice_worker,cloud_mux,session_registry}.rs`
- UserDict WAL：`deps/libauri/crates/lexical/src/userdict.rs`

## 3. 故障隔离检查（P2-2 五问）

### 3.1 Panel 崩溃是否影响输入？

**否（核心输入继续；候选 UI 短暂缺失）。** Bridge 不依赖 Panel 可用性；丢失后只退避重启或空闲 park。

### 3.2 Personalizationd 崩溃是否影响按键？

**否。** 读缓存、写出 outbox；不回退本地 writer。

### 3.3 服务重启后客户端能否自动恢复？

| 客户端 | 行为 | 限制 |
| --- | --- | --- |
| Engine → personalizationd | 重连 + `hello` + `flush_outbox`；幂等 `(client_id, event_id)` | outbox **仅进程内**（见 §5 P2-2-d） |
| Engine → Panel | 退避 `start()` 或 opening 路径 `start()`；重放 style/anchor/Show | 崩溃/park 窗口无候选 UI |
| Session → AI Worker | 随 Session 重建 | 在途增强按 fence 丢弃 |
| systemd | `Restart=on-failure`；socket 可再次激活 | `StartLimitBurst` 耗尽需干预 |

### 3.4 IBus Engine 重建后是否会重复启动守护进程？

**不会双 personalizationd writer；Panel 一对一替换。** `systemctl start` 幂等；`.personalization.lock` fail fast；新 Engine 再拉 Panel。

### 3.5 用户注销时 WAL / 持久化是否有充分关闭与恢复保证？

| 数据 | 正常会话结束 | 崩溃 / kill -9 | 恢复 |
| --- | --- | --- | --- |
| **Habit / History** | 写时 `flush_both` + SIGTERM `Registry::flush_all` | 上次成功 flush 前可能丢 | `Service::open` 读 `.bin` + inbox |
| **UserDict WAL** | 单条 `sync_data`；退出不做隐式压实 | 已 sync 可重放；截断 Batch 丢弃 | 快照 → generation 跳过旧 WAL → 重放 |
| **Panel / AI** | 无持久化 | — | — |

## 4. 与「合并进程」的关系

合并 Panel 与 Personalizationd **不能**替代本矩阵：故障域、管理者与重启策略均不同。

## 5. 缺口跟踪

| ID | 状态 | 说明 |
| --- | --- | --- |
| **P2-2-a** | **已做** | Hide 后默认 10 min（600 000 ms）空闲退出（`AURITYPE_PANEL_IDLE_EXIT_MS`，0=关）；下次 opening `start()` |
| **P2-2-b** | **已做** | `auritype-personalization.socket`；`LISTEN_FDS` 继承；launcher 优先 start socket；postinst `--global enable` |
| **P2-2-c** | **已做** | SIGTERM/SIGINT → `flush_all`；`KillSignal=SIGTERM` + `TimeoutStopSec=10s`；自建 socket 才 unlink |
| **P2-2-d** | **产品说明** | outbox 保持进程内有界队列；**不**落盘。daemon 宕机期间 Engine 退出可能丢未 Ack 学习事件；设置页已提示只读。跨设备/权威账本不在范围 |
| **P2-2-e** | **验收步骤** | 见 `personalization-p3-acceptance.md` §注销时序 |
| **P2-2-f** | **接受现状** | Worker panic/退出不监督重启；增强可丢、按键不挡 |

## 6. 非目标

- 合并 Panel 与 Personalizationd。
- 系统级（root）多租户个性化服务。
- 跨设备同步或跨进程记录合并。
- 把 UserDict WAL 迁入 personalizationd。
- outbox 跨 Engine 持久化（P2-2-d 明确不做）。
