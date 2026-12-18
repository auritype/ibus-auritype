---
metadata-version: "1"
title: platform-abi
kind: architecture
authority: normative
lifecycle: effective
scope:
  - runtime
  - c-abi
document-role: canonical-topic
baseline: "3.3"
canonical-topics:
  - authority-and-reading-order
  - sem-projection-index
  - abi-conv-summary
  - capability-degrade-index
  - wrapper-authority
  - unique-corestate
  - focus-stash
  - platform-protocol-binding
  - c-abi-architectural-projection
  - frame-ready-marshal
  - outcome-evidence
  - platform-adaptation
  - c-abi-alignment
legacy-sections:
  - "9.6-focus-boundary"
  - "15"
status: normative
owner: platform
traces-to:
  - docs/specs/contracts/platform-c-abi.md
  - docs/architecture/libauri.md
---

# platform-abi

> **Agent / 实现者的首要文档。** 关于 Wrapper↔Runtime 行为，**先读本文件**，再仅在需要布局/签名/枚举时打开 [`docs/c-abi-spec.md`](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md)。除非需要历史验证矩阵，否则不要通读 Universal SEM 论文。

本文档是 baseline 3.3 中**当前平台 Wrapper 与 ABI 架构语义（系统如何行为）的规范性权威**。二进制布局、导出签名、枚举编码与兼容性机制由 [`docs/c-abi-spec.md`](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md) 独家拥有。

ABI v5 吸收了 [Amendment 0002](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md) 与 [Amendment 0003](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md)。Live Frame `mode` 的含义遵循 [Amendment 0004](platform-abi.md) 与 [Amendment 0005](platform-abi.md)。实现 MUST NOT 在 size-versioned 的 v5 表面之外发明、重命名或扩展协议实体。

相关 Runtime 内部主题（Adapter 接线不需要）：core-runtime、[commit-presentation](commit-presentation.md)、concurrency-reliability、lifecycle-security、performance-verification。Baseline 登记表：runtime-architecture.md。

## 权威与阅读顺序

```text
THIS DOCUMENT (platform-abi)     → architectural meaning, ordering, evidence, projections
docs/c-abi-spec.md               → binary layout, auri_* signatures, status/enum values
Amendment 0002 / 0003            → ratified ABI v5 / primitive projection decisions
Amendment 0004 / 0005            → live Frame mode = InputState Native|Direct; 0 is not Chinese or IME engagement
docs/universal-platform-semantic-contract.md  → TRACE/reference only: 30 SEM meanings,
                                                 six-platform VERIFIED/CONDITIONAL matrix,
                                                 EVD IDs. Not the current ABI emit surface.
```

**冲突规则：** 若 Universal 文本与本文档或 `docs/specs/contracts/platform-c-abi.md` 在 *ABI 如何行为* 上存在分歧，实现以本文档 + Amendments + `c-abi-spec` 为准。Universal 对“语义*意味着*什么”与平台残余目录仍然有用；它不是发出保留处置或为每个 `CoreEvent` 发明导出的许可。

**只在以下需求出现时才打开这些文件：**

| 需求 | 打开 |
| --- | --- |
| 处置 / Frame / H-Q / Outcome / Stash / Session | **本文件** |
| `sizeof`、字段偏移、精确 `AURI_ERR_*` 数值、回调原型 | `docs/specs/contracts/platform-c-abi.md` / `auri.h` |
| 历史 SEM 论文或 EVD 矩阵 | Universal contract（可选） |
| Reducer / Fence / ranking 内部机制 | 其他 `architecture/*` 主题 |

## SEM 投影索引

三十个 Universal SEM-* 名称如下投影进本架构。**平台可见的处置是二值的**；Deferred/Stashed 不是 ABI 发出值。

| SEM | 名称 | 落点（本文档 / ABI） | 当前投影规则 |
| --- | --- | --- | --- |
| SEM-INPUT-01 | InputEvent | 稀疏 `process_key` / `process_text`；仅 L0 规范化 | Wrapper MUST NOT 预组合 IME `CoreEvent` |
| SEM-DISPO-01 | EventDisposition | Frame `disposition` | 只发出 `PASSED_THROUGH` \| `CONSUMED`。`DEFERRED`/`STASHED` 为保留值。Adapter-Stash ≠ 处置 |
| SEM-COMP-01 | CompositionSession | Core Composition；`reset` / focus-leave 清除 | 禁止静默截断/复活；Session ≠ 宿主 focus id |
| SEM-CARET-01 | Caret | `e_caret_bounds`、周边 cursor/anchor | Utf8Offset；UI 锚点使用 Logical rect + scale |
| SEM-COMMIT-01 | Commit | Frame `commit`（+ `cursor_offset`） | Commit barrier；FrameReady MUST NOT 携带新提交 |
| SEM-ACK-01 | MutationAck | `e_host_outcome` / 精简 `e_ack` | 绝不把 fire-and-forget 发送当作 `Observed` |
| SEM-FOCUS-01 | FocusTransition | `e_focus` / `e_focus_ex` + ContextGeneration | 硬边界；缺失原生代次 → Runtime 保守失效 |
| SEM-MUT-01 | Mutation | Frame commit/preedit + H `delete_surrounding` / `set_*` | 在 Observed 之前为投机；非法范围 → 弃置 |
| SEM-SURR-01 | SurroundingText | Q `get_surrounding_text` / E surrounding | 仅观察；`before`/`after` 划分（CONV-06） |
| SEM-TXN-01 | Transaction | Host serial + Outcome；平台 txn（若有） | 无 txn 原语 → 单变更保守路径 |
| SEM-EPOCH-01 | Epoch | Frame `auri_epoch_t` 四元组 | 不是全局整数；seq 只在有效前缀内定序 |
| SEM-SPEC-01 | SpeculativeProposal | Frame `preedit`（+ 可选 Ghost `prediction`） | 视觉 ≠ 提交；显式 Commit 晋升 |
| SEM-CTX-01 | Context | content-type / caps / surrounding 观察 | Stale 上下文失效关闭；TextDirection 取自 content-type |
| SEM-SEL-01 | Selection | E/Q selection | 可选能力；不要假设宿主保留 selection |
| SEM-CAP-01 | Capability | `auri_caps_t` 12 个能力域 | `UNKNOWN≠SUPPORTED`；禁止虚构 FULL |
| SEM-CAPDEG-01 | CapabilityDegradation | Runtime 降级路径 | 显式 降级→替代→禁用+诊断；禁止静默降级 |
| SEM-HOST-01 | HostInteraction | E focus/surrounding/caps + reset | 宿主 reset 无条件；相对按键路径非阻塞 |
| SEM-ECHO-01 | EchoSuppression | `e_change_cause` + Runtime token 过滤 | Echo ≠ 新输入 |
| SEM-FAIL-01 | Failure | `auri_status_t` / Outcome `reason` | 禁止伪造成功；留下诊断 |
| SEM-FAILLAD-01 | FailureLadder | Runtime 内部 L1–L4 | ABI 只暴露最终 status |
| SEM-LIFE-01 | Lifecycle | create/activate/deactivate/destroy/reset | 确定性转移；禁止静默复活 |
| SEM-SESSINT-01 | SessionIntegrity | `session_uid` + focus-out 时显式 clear/commit | Session ≠ 进程/窗口 id |
| SEM-ORDER-01 | Ordering | EventId / serial / 各轴 | 禁止跨轴权威重排 |
| SEM-CONC-01 | Concurrency | 单写者；Critical MUST NOT H/Q | 禁止重入；Adapter-Stash |
| SEM-POPUP-01 | CandidateWindow | `set_candidate_window` | 仅呈现；无 Host serial/Outcome |
| SEM-REPEAT-01 | KeyRepeat | `e_repeat_info` | 观察；缺失 → 不要发明 repeat |
| SEM-AVAIL-01 | Availability | `e_available` | 不可用 → 拒绝变更 + 诊断 |
| SEM-CHANGECAUSE-01 | ChangeCause | `e_change_cause` | Unknown → 按宿主来源对待 |
| SEM-RECONV-01 | Reconversion | `AURI_CAP_RECONVERSION` / `UNSUPPORTED` | **禁止** Delete+Insert 模拟（CONV-05） |
| SEM-CAND-01 | CandidateSelection | `e_candidate_*` | 无协议 → IME 内部；经由 Commit barrier 提交 |

## ABI-CONV 约定摘要

冻结的跨边界约定（完整字段规则见 `docs/specs/contracts/platform-c-abi.md`）。Adapter 负责转换；Core 只消费以下各项：

| ID | 规则 |
| --- | --- |
| ABI-CONV-01 | 索引/范围 = **UTF-8 字节偏移**。UCS4/UTF-16/grapheme 保留在 Adapter 内部。 |
| ABI-CONV-02 | 几何 = **Logical 像素 + 缩放因子**（ABI 中无裸物理像素）。 |
| ABI-CONV-03 | Commit 携带相对 `cursor_offset`；preedit 携带缓冲区内 Utf8 cursor。 |
| ABI-CONV-04 | Context 携带 **TextDirection** LTR/RTL/Auto。 |
| ABI-CONV-05 | 不支持的 reconversion → `UNSUPPORTED`；绝不 Delete+Insert 伪造。 |
| ABI-CONV-06 | surrounding 拉取按 `before`/`after` 字节预算划分（防 OOM）。 |
| ABI-CONV-07 | Epoch = focus/session/composition 范围 + 因果 seq —— 不是分布式“纪元”。 |

**机械性附加约定（ABI，非 Universal）：** 入站字符串为合法 UTF-8、无内嵌 NUL；`keycode` 在 `process_key` 之前规范化为 **XKB/X11 Keysym**；目标 ABI 采用小端序。

## 能力降级索引

当平台缺失原生原语时，显式降级（绝不发明对称性）：

| 缺口（典型平台） | 要求的行为 |
| --- | --- |
| 无真正的 commit/变更 ack（IBus/Wayland/IMK/Fcitx） | 仅在发送时 `Submitted`；终态经由观察或 `Unknown`→Reconciliation —— **绝不合成 Observed** |
| 无原生 epoch/serial（IBus/IMK/Fcitx 部分支持） | Runtime 负责签发/保守失效；stale → `AURI_ERR_STALE` |
| 无事务/回滚（IBus/IMK/Fcitx） | 单变更投机路径；禁止伪造原子多编辑 |
| 无 reconversion（IBus/Wayland/IMK/Fcitx） | `UNSUPPORTED` / 拒绝；禁止 Delete+Insert |
| 无候选协议（Wayland/Android 部分支持） | 候选 UI 内部；selection 经由 Commit 提交 |
| 无 repeat_info（多数非 Wayland 平台） | 由 OS 合成 repeat；Runtime 不发明速率/延迟 |
| 无 content-type / 分级 caps（IMK 部分支持） | 将方法级信号映射 → FULL/PARTIAL/LIMITED/UNSUPPORTED 或降级 |
| focus 竞态 / 非单调 id（IBus/Fcitx ICUUID） | Wrapper/Runtime 代次 + 保守失效 |
| Android 弹窗 | IME 侧 view；平台只提供 caret 锚点；rect 不良时隐藏/回退 |

错误投影速查表：`InvalidSession` = 非法/已销毁的 sid；**代次/前缀不匹配 = `STALE` (-10)**；宿主拒绝原因优先使用 `HOST_REJECTED` (-11) 配 `HOST_OP_REJECTED`；在观察之前取消 = `CANCELLED` (-12)。精确数值：`docs/specs/contracts/platform-c-abi.md` §8。

## Wrapper 范围

- Platform Adapter 将原生输入规范化为稀疏 ABI 载体并渲染不可变 DTO。它 MUST NOT 组合 IME 语义（`InsertText`、`DeleteBackward`、`CommitClause`、依赖 Composition 的模式/候选命令），也 MUST NOT 实现音节切分、解码、排序、学习或记忆策略。
- Core 与 Render MUST 不含任何 IBus、Fcitx、Wayland、XIM、TSF 或 IMK 知识。只有平台层可以持有原生对象、cookie、edit-session 句柄与线程亲和机制。
- C-ABI 是 Adapter 与 Core 之间唯一的交互边界。
- focus 变更是硬上下文边界。Core 仍是唯一的处置权威；当同步判定安全时，Wrapper 将输入转发给 Core，否则 Core 返回保守 `PassedThrough`。上下文转移工作保持非阻塞。
- 同一 Frame 内的 render 与提交命令指向该 Frame。呈现证据与宿主变更证据彼此独立。
- 打包与 Adapter 源码布局是工程选择；权威、信任、线程亲和与定序是架构约束。

<a id="INV-WRAPPER-AUTHORITY"></a>
<a id="wrapper-authority"></a>

## Wrapper 权威

语义权威专属 Core；平台权威专属 Wrapper。

| 状态类别 | Wrapper 可拥有 | 权威规则 |
| --- | --- | --- |
| Semantic State | 否 | Composition、候选排序、CommitTarget、策略与学习保留在 Core。 |
| Render Mirror | 是 | 只可为呈现与陈旧性检查保留一份拷贝的不可变投影。 |
| Platform Resource | 是 | 原生对象、事件循环句柄、edit session 与平台线程状态保留在 Wrapper。 |
| Platform Protocol Binding | 是 | Runtime 身份只能在下方绑定规则之下与原生协议令牌关联。 |

`Wrapper Semantic State Count = 0` 是硬预算。Render 镜像、平台资源与绑定 MUST NOT 决定或重建 Core 语义。Backspace 是 `DeleteBackward` 还是 `PassedThrough`、Space 是 `CommitClause` 还是字面文本，是 Core 的决定。

入口分两段。它们 MUST NOT 被合并为“Wrapper 发出 CoreEvent”：

```text
native platform event
  → L0 carrier normalization (keymap / encoding / host-fact packing)
  → sparse ABI I/E entry
  → L1 Runtime: carrier + CoreState → CoreEvent
  → output Frame
  → Consumed | PassedThrough
```

L0 可以把 IBus `keyval`、Win `VK` 或 Darwin keycode 转换为 ABI `process_key` 元组，并可以让 OSK/dead-key 的 UTF-8 经由 `process_text` 通过。L0 MUST NOT 为每个 `CoreEvent` 变体发明新的 ABI 入口。C-ABI 是跨平台桥接；其输入表面保持稀疏。`CoreEvent` 在 Runtime 内部装配，不作为二进制协议导出。

观察与宿主 Outcome 的 E 入口遵循同一 Session Actor 定序，但产出的是内部处理结果而非平台输入处置。其返回的 Frame 可为二进制兼容携带一个未变更的保守处置字段，但该字段没有事件处理含义。输入处置在架构层面是终局且二值的。`Complete | Refining(mask)` 是正交的执行状态。Focus Stash 是内部队列状态，MUST NOT 成为第三种处置。

同步 Base Frame 与异步 FrameReady Frame 使用同一套不可变 Frame 值语义。它们 MUST NOT 共享可变的发布缓冲。帧提交是命令，不是成功的证明。Wrapper 返回独立的呈现与提交证据；它 MUST NOT 再通过 H 回调执行同一提交。

<a id="PR-UNIQUE-CORESTATE"></a>

## 唯一 CoreState

**PR-UNIQUE-CORESTATE.** Runtime `CoreState` 是唯一的交互状态。平台 Wrapper（包括 IBus 在内）MUST NOT 持有第二份 mode、preedit、候选、语义翻页、selection 或 CommitTarget 的副本，也 MUST NOT 从这种副本路由按键。

这是 INV-03 加上 wrapper 权威，以操作性规则的形式陈述：

| Wrapper 可持有 | Wrapper MUST NOT 持有 |
| --- | --- |
| 最后接受的 Frame（render 镜像、陈旧性） | 用于路由的 `current_page`、候选列表、preedit 字符串 |
| IBus/GLib 部件、idle source、重入 stash | 本地的“是否在组合 / 第几页”状态机 |
| INV-22 协议绑定 | 从 wrapper 内存重建 `FlipCandidatePage` / `SelectCandidate` |
| 待上报的宿主事实（content-type、caps、caret） | 把 H `set_candidate_window` 或空 KeyRelease 帧当作第二次组合 |

语义翻页与数字提交只能经由 Runtime 推进（`process_key` 重写或 `e_candidate_*`）。空的 I/E 投影意味着“没有新绘制”，而不是“CoreState 已清空”，除非该 Frame 携带提交或显式清除。已被 Consumed 的物理翻页键 MUST NOT 在同一轮内再作为 `e_candidate_page` 应用（事件合并，而非页索引）。

Live Frame `mode` 只是 `InputState.mode`：Native（`AURI_MODE_NATIVE`）或 Direct（`AURI_MODE_DIRECT`）。组合阶段、IME engagement 与 Caps Lock MUST NOT 编码在其中。Caps 灯观察是 Frame `lock_obs`（`AURI_LOCK_OBS_CAPS`），仅由 `KeyboardContext.lock_keys.caps_lock` 的 Known(true) 绘制。`AURI_MODE_PASSTHROUGH`（0）是空/错误快照，不是中文、不是 IME engagement、不是 Caps，且 MUST NOT 翻转 OS 「中/英」指示符或发明 Caps 徽标。IME engagement 是 Effective Policy，不是 `ActivationCapability`，不是 SEM-AVAIL-01，也不是 SEM-LIFE-01。Wrapper MUST 在每次 `process_key` 上把平台 Caps 灯位（`LOCK_MASK` 或等价物）映射为 `AURI_MOD_CAPS_LOCK`；Runtime MUST NOT 丢弃它。Caps 不是 Direct。参见 [Amendment 0004](platform-abi.md)、[Amendment 0005](platform-abi.md)、[Amendment 0006](platform-abi.md)。

## Focus Stash

在 focus、窗口、字段或硬上下文转移期间，每个物理输入仍恰好获得一次同步 Core 处置：

```text
barrier input
├── Core can establish required Fact now → process normally; never stash the input
└── context is insufficient              → PassedThrough; never stash or replay the input
```

每 Session 的有界 Focus Stash 只包含非输入的语义观察、尚未获得平台处置的重入事件，以及已确立 Fact 的续延标记。续延标记可以恢复被推迟的上下文/Reconciliation 工作，但 MUST NOT 重新应用其原始输入事件。

- 默认容量是 32 events，但容量是平台 profile 参数而非正确性常量。每个 profile 声明 `max_events` 与 `max_age_ms`；禁止无界外溢。
- 只有可证明已被取代的宿主观察才可以合并。续延标记与改变语义的 ContextEvent MUST NOT 合并。
- 50% 占用时 Wrapper 调度一次排空。75% 时它抑制所有新的 Enhancement 下发。barrier 清除之后，事件按 EventId 顺序排空。
- 溢出置位 `EventGapDetected` 并发出诊断。重新观察宿主事实可确立一致的起点，但无法找回丢失的按键。
- 默认溢出响应是失效关闭复位。具备可靠原始事件重投递的平台可以尝试一次有界补偿；否则它 MUST NOT 声称无损确定性重同步。
- 已返回为 `PassedThrough` 的事件 MUST NOT 稍后进入 stash、排空、补偿重放或 Reducer。已返回为 `Consumed` 的输入已完成其 Fact 转移，MUST NOT 再次应用。
- `stash_overflow_rate`、高水位、年龄、缺口计数与排空时长都是可观察量。容量变更是证据驱动的工程决策。

Reconciliation 流程与 barrier 限制由 concurrency-reliability 拥有。

## PlatformProtocolBinding

Wrapper 只保留完成异步平台协议所需的非语义关联：

```text
PlatformProtocolBinding {
    sid,
    frame_id or host_serial,
    runtime_epoch,
    platform_object_generation,
    platform_serial_or_cookie,
    evidence_state,
    expires_at
}
```

- 键由 Runtime 身份与平台对象代次组合而成。单独的 Wayland serial、帧 ID 或时间戳并不足够。
- 只有 Runtime 命令或 Frame 才创建绑定。平台观察推进 Outcome Evidence。终态、FocusOut、对象销毁或 TTL 到期会移除它。
- 绑定 MUST NOT 保留排序、Composition、CommitTarget 或策略。它们保留在不可变 Frame 或 Host Operation 中。
- Wayland activation 或代理替换会创建新的 `platform_object_generation`。`done` 只更新该对象的 serial/cookie。代次变更会拒绝或置为 Unknown 所有更早的绑定；旧 serial MUST NOT 重新绑定到新命令。
- Wrapper 重启或 Session 销毁会清除所有绑定。新的 `session_uid` 阻止旧证据回流 Core。
- 默认上限是每 Session 32 条绑定。达到上限时，Runtime 停止下发宿主变更并进行 Reconciliation；它 MUST NOT 驱逐未完成的提交并报告成功。

## C-ABI 架构投影

架构经由 C 边界投影以下语义类别。此处展示的名称标识角色，而非更改二进制协议的权威。

| 类别 | 架构角色 |
| --- | --- |
| Lifecycle | 创建/销毁 Runtime 与 Session；在兼容性与能力握手之后 activate/deactivate。 |
| I 输入 | 同步处理规范化按键载体或直接 UTF-8 文本。Runtime 组合 IME 语义。 |
| S 复位 | 清除组合并返回相应的保守 Frame。 |
| E 宿主事件 | focus、候选动作、上下文观察、能力变更、帧已应用证据与宿主 Outcome 证据。 |
| H 宿主变更 | Frame 无法表达的异步宿主操作。 |
| Q 上下文获取 | 仅由 Context Acquisition 或 Reconciliation 使用的异步请求。 |
| FrameReady | 将已获准入的不可变 Enhancement Frame 推送给 Wrapper。 |

架构入口如下映射到 Core；具体导出名称与签名仍仅存在于二进制规格中。本表是稀疏 ABI 调用之后 Runtime 的内部路由。它不是为每个 `CoreEvent` 导出一个函数的许可。

| ABI 角色 | 由谁决定 | 内部路由 |
| --- | --- | --- |
| process key | Wrapper：仅 keymap。Runtime：IME 含义 | 规范化的 `KeyEvent` 载体；随后 Runtime 可以从 `CoreState` 发出 `InsertText` / `DeleteBackward` / `CommitClause` / `CommandEvent` |
| process text | Wrapper：仅 UTF-8 载荷（无 keycode）。Runtime：IME 含义 | 文本载体；Runtime 将其当作可插入文本，而不是预先决定的 Composition 编辑 |
| reset | 宿主硬复位 | `on_core_event(Command::Clear)` |
| focus true | 宿主 focus 事实 | 校验并推进 ContextGeneration；重新求值 AppContextKey。 |
| focus false | 宿主 focus 事实 | 撤销 Intent、清除 Composition 并进入 Context Barrier。 |
| selection | 宿主 selection 事实（不是按键） | 按二进制入口的规定执行 `SelectRange` 观察/命令 |
| surrounding text、capability 与其他观察 | 宿主事实 | 更新 Session 宿主观察并返回空/适用的 Frame。 |
| 候选 selected/page/deleted | 宿主 UI 动作（不是按键） | `select_candidate` / `flip_page` / `delete_candidate` |
| 宿主证据 | 仅 Wrapper 证据 | 推进与其 serial 关联的 Host Operation Outcome。 |
| 帧已应用证据 | 仅 Wrapper 证据 | 独立推进 PresentedFrameObservation 与任何帧提交 HostOperationOutcome。 |

E 入口存在是因为 focus、surrounding text、候选点击与证据不是按键。它们 MUST NOT 重载到 `process_key` 上。编辑键（Backspace、Enter、Space、方向键、模式和弦）保持在 `process_key` 上；由 Runtime 组合它们的 `CoreEvent`。实现 MUST NOT 在没有 RFC Amendment 的情况下添加 `auri_process_delete` / `auri_process_commit` / `auri_process_event(CoreEvent)`。

除 lifecycle 外，所有 I/E 入口都携带 Wrapper 签发的 `EventId { sid, frontend_instance_id, monotonic_event_seq }`。Runtime 维护一个每 Session 的有界去重窗口。EventId 不是版本、代次、epoch，也不是 Host Operation serial。

ABI 有效性令牌投影为：

| 令牌分量 | 架构含义 |
| --- | --- |
| `session_uid` | Runtime 签发的 Session 身份；Session 销毁后失效。 |
| `context_generation` | 由 Wrapper 观察、由 Runtime 校验的宿主上下文代次。 |
| `composition_generation` | Runtime 为组合语义变更签发的代次。 |
| `monotonic_seq` | 相关代次内的 Runtime 本地 Frame 定序。 |

该元组不取代 CoreEpoch、CompositionRevision、ContextEpoch、ConfigEpoch、ModelEpoch 或 CandidateSet revision。准入只比较由结果依赖掩码选定的维度。

能力投影有 12 个已定义能力域与 20 个保留槽位。`UNKNOWN = 0` 是保守值。能力描述环境支持，而非用户配置或策略。

Session 生命周期为：

```text
create Runtime and register callbacks/FrameReady
  → create Session(frontend_instance_id, seat_id)
  → activate through ABI/capability handshake
  → process
  → destroy Session
```

Session ID 在普通 focus 变更中存续，而 AppContextKey 随应用或字段变更。

| 处置值 | 架构含义 |
| --- | --- |
| `PASSED_THROUGH` | 保守零值/默认值；平台继续处理该事件。 |
| `CONSUMED` | Runtime 已消费该事件并同步确立了所需事实。 |

<a id="frame-delivery-and-ownership"></a>

## 帧交付与所有权

- 每个同步 I/E 处理入口都返回一个适用 Frame，带执行状态、preedit、候选、提交、有效性令牌、mode 与错误投影。`InputDisposition` 只对携带输入的 I 入口具有语义含义。出现在 E 返回 Frame 上的二进制处置字段是一个保守的表示值，Wrapper MUST 忽略它；它不是观察事件的处理结果。
- 每个 Frame 都携带 `{session_uid, context_generation, composition_generation, monotonic_seq, frame_id}`。Session 绝不复用 `frame_id`。
- 只有当 Frame 的各代次适用且比该范围内最后接受的 Frame 更新时，Wrapper 才接受它。
- 同步 Frame 借用持续到同一 Session 的下一次 ABI 入口开始。FrameReady 借用只持续到回调的动态作用域。保留需要有界拷出；宿主绝不释放 Runtime 内存。
- Session FramePool 至少有相互独立的同步槽与回调槽。已发布内容是不可变的。
- OOM 产生一个静态保守错误 Frame；架构不允许 `NULL` 迫使平台猜测处置。
- FFI 入口点包含 panic/unwind。panic 只损坏并复位受影响的 Session，并使潜在不一致的 Frame 槽失效。
- 保留字段与填充字段清零。哨兵值与零值行为遵循二进制规格。

<a id="INV-FRAME-MARSHAL"></a>

## FrameReady marshal

FrameReady 是跨线程交付边界，而不是允许 Session Actor 调用平台 API 的许可。

1. Session Actor 完成准入并冻结一个 FrameReady 槽。
2. Runtime 在 Session Actor 线程上调用 `frame_ready`。
3. 回调期间，Wrapper 执行有界拷出至 `PlatformDeliveryQueue { sid, frame_id, epoch, copied_frame }`。
4. Wrapper 使用原生唤醒机制，例如 eventfd、GLib source、RunLoop 或 dispatcher。
5. 回调立即返回。它 MUST NOT 等待平台线程、进入 OS edit session，或调用线程亲和的平台 API。
6. 平台事件循环在渲染之前重新校验帧 ID 与各代次。
7. 在队列压力下，Enhancement 下发采用最新适用者胜。FrameReady Frame MUST NOT 引入新提交或 H 宿主变更。

队列默认为每 Session 两个条目，并参与全局背压规则。ABI 握手期间，Wrapper 声明它可拷贝的最大 Frame 尺寸。需要时 Runtime 在物化之前缩减可见 Top-K。禁止在延迟闭包中捕获借用的 Frame 指针。

## 宿主回调模型

- H 回调只携带 Frame 无法表达的宿主变更，例如 delete-surrounding、selection 或组合区域变更。Runtime 在同步 Base Frame 返回之后下发它们，附带 Host serial 与硬超时。
- Q 回调请求 surrounding text、文本范围、caret 边界、selection、content type 或 capability。它们是异步的，且只源自 Context Acquisition 或 Reconciliation。
- Critical 输入处理 MUST NOT 执行 H 或 Q 调用、等待平台完成、进入同步 OS edit session，或执行 IPC。
- 回调被接受只意味着 Wrapper 已将请求入队。它不是宿主状态已变更的证据。
- 回调 MUST NOT 重入同一 Session。重入事件进入有界队列，并在当前调用之后处理。
- Runtime MUST NOT 在持有锁或发布借用 Frame 期间调用宿主代码。

`TransactionOutcome`、`HostOperationOutcome`、`PresentedFrameObservation` 与 `FocusObservation` 是彼此独立的事件类型。不加限定的“ACK” MUST NOT 充当这四者的统称。

<a id="INV-OUTCOME-EVIDENCE"></a>

## Outcome Evidence

```text
Issued
  → Submitted
      ├── Observed
      ├── Rejected
      └── Unknown
             ├── Observed
             └── Rejected
```

- `Submitted` 表示已被 Wrapper 或原生协议接受；它不表示已被宿主应用。
- `Observed` 是唯一的成功终态。`Rejected` 是失败终态。
- `Unknown` 是由超时、focus 丢失或协议证据不足造成的非终态不确定性。它 MUST 进入 Reconciliation，且只能由同代次观察推进。
- TSF 或 IMK 可以同步产出 `Observed | Rejected`，同时保留这同一状态机。
- Wayland 请求 marshal 只产生 `Submitted`。`done` 证明 compositor 的状态代次推进，而不是操作成功。还需要一次针对该操作的观察；发送前 serial 不匹配即为 `Rejected`。
- IBus 发送成功只是 `Submitted`。没有充分的后续观察，它变为 `Unknown`，绝不是合成 `Observed`。
- 证据包含 `{state, platform_generation, observed_at, reason}`。重复是幂等的，代次回退被丢弃，终态不可改写。

无终态证据的宿主变更超时变为 `Unknown` 并触发 Reconciliation。补偿行为由 concurrency-reliability 拥有。

## 平台适配

- **IBus / Fcitx5：** 同步布尔按键处置。Enhancement 只在平台主循环上执行。D-Bus/IPC 超时是 watchdog 上限，不是引擎预算。发送成功 = 仅 `Submitted`。Fcitx5 ICUUID 是身份，不是单调代次 —— Wrapper/Runtime 必须保守失效。surrounding/selection 单位在原生 API 处常为 UCS4 → 在 Adapter（`bridge/src/utf8_offset.py`）中转换为 Utf8Offset（CONV-01）。
- **Wayland text-input / input-method：** `done` 与 commit serial 是 compositor 版本，不是 EventId 或 Host serial。commit/preedit/delete 遵循原生双缓冲定序。serial 不匹配 → Reconciliation。stale-serial 拒绝可能是协议 SHOULD（客户端合规性）—— 按 CONDITIONAL 对待；Runtime 保持保守。候选 selection 常为 IME 内部。
- **X11/XIM：** 同步 filter 处置与 preedit 回调彼此独立。缺失 surrounding text → Unknown Context；MUST NOT 为取回它而阻塞按键路径。
- **Windows TSF：** 输入处置可以发生在允许的同步 edit session 中。非输入宿主变更使用异步 edit session。Edit cookie 仍仅限 Wrapper。HRESULT 可以是真实的 `Observed|Rejected`；仍要通过 Outcome 上报，不要仅凭 H 返回值重载为成功证明。
- **macOS IMK：** marked text、selection 与提交映射到 Frame/宿主 Outcome。主线程亲和由 Wrapper 强制。`insertText` 是 void（无 ack 通道）→ 绝不合成 `Observed`。可选 API 可能为 nil → 映射到能力级别或降级。
- **Android InputConnection：** batch/edit session 可能存在；布尔值通常表示已投递而非缓冲区已确认（虚假置信）。候选弹窗通常是 IME View（无协议弹窗）；仅 caret 锚点。优先在边界处做 Utf16→Utf8 转换（CONV-01）。
- 每个 `(frontend_instance, seat/display, platform input context)` 拥有一个独立的 Session。Session 可以共享不可变的词典/模型快照，但不能共享 Composition、FramePool、短期上下文或去重状态。

## c-abi-alignment

当前的 [C-ABI 规格](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md) 是 ABI v5，是本架构经由 [Amendment 0002](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md) 与 [Amendment 0003](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md) 得到的二进制投影。**Agent：使用下表 + §sem-projection-index；只在需要精确 C 类型/偏移时打开 `c-abi-spec`。**

| 领域 | ABI v5 |
| --- | --- |
| 处置 | 只可发出 `PASSED_THROUGH` 与 `CONSUMED`；`DEFERRED`/`STASHED` 为保留值。 |
| 异步下发 | `frame_ready` 在 callback `size` 之后可选；Enhancement 使用独立的发布槽。 |
| 帧身份 | `frame_id` 会话内唯一；`execution_state` 与处置正交。 |
| 证据 | `auri_e_presented_frame` 与 `auri_e_host_outcome` 是一等 E 入口。 |
| 回调时序 | 输入 Critical 不发出 H/Q；H 跟随 Base Frame 返回；Q 不在 Critical Path 上。 |
| 宿主 Outcome | `auri_e_ack` 是精简 profile；结构化证据使用 `auri_e_host_outcome`。 |
| OOM | 同步入口返回静态保守错误 Frame；绝不 `NULL`。 |
| EventId | 标量 `event_id` 是会话本地身份令牌（可单调分配）；身份是 `(sid, frontend_instance_id, event_id)`。MUST NOT 替代 `serial` / Sequence。 |
| Session | `auri_create_session_ex` 提供 `frontend_instance_id` 与 `seat_or_display_id`。`auri_create_session` 是精简 profile，合成 `(1, 0)`，MUST NOT 声称 AppContextKey 隔离。 |
| 候选窗口 | `set_candidate_window` 是仅呈现的 fire-and-forget：无 Host serial，无 Outcome 路径。 |
| H 接受 | H 回调 `SUCCESS` 只编码 `Submitted`。终态证据使用 `auri_e_host_outcome`；`auri_e_ack` 是精简 profile。 |
| H 代次绑定 | `auri_host_outcome_t.expected_composition_generation` 绑定签发时的组合代次（`0` = 跳过检查）。MUST NOT 命名或当作复合 Epoch 比较。 |
| CoordinateSpace | Core 保留显式坐标空间；C-ABI 经由 `auri_len_t` / `auri_range_t` 单态化为 `Utf8Offset`。Adapter 在边界处转换平台原生单位。 |
| ErrorCode 投影 | 语义 ErrorCode 经由 `auri_status_t`（§8.4）映射：`STALE=-10`、`HOST_REJECTED=-11`、`CANCELLED=-12`；平台 errno MUST NOT 跨越边界。 |
| 入口文本 | 入站 `auri_string_t` MUST 为不含内嵌 NUL 的合法 UTF-8；否则 `AURI_ERR_INVALID_ARG`（不做有损修复）。 |
| Keycode | ABI 处为 XKB/X11 Keysym；原生 VK/scancode 在 Adapter 中转换。 |
| ABI-CONV-01…07 | 全部适用；见 §abi-conv-summary。 |
| E 返回处置 | 观察 E 返回可以携带保守处置字段；Wrapper MUST 忽略它。 |
| ContextGeneration 入口 | 只有 `*_ex` 事件元数据入口与 presented-frame 证据可以推进 Wrapper 签发的 `context_generation`。 |
| FrameReady 载荷 | Enhancement Frame MUST NOT 携带新提交或下发 H 宿主变更。 |
| PresentedFrame.evidence | 二进制字段保持 `auri_status_t`：`SUCCESS`→`Observed`；`TIMEOUT`/`UNAVAILABLE`→`Unknown`；其他错误→`Rejected`。 |

v4 回调表（`size == AURI_HOST_CALLBACKS_V4_SIZE`）仍是精简架构 profile，不含 FrameReady。尚未升级绑定的平台 Adapter 仍不能声称拥有完整的 Enhancement/Outcome 特性集。

## 溯源

遗留提取覆盖范围：§9.6 focus 边界规则与 §§15.1–15.4。历史上的 `S*` 与 `G*` 标识仅为 trace 溯源，在 baseline 3.3 中不携带独立的规范权威。

相对于本文档的 ABI 发出规则，Universal contract 的 SEM 论文与 EVD 矩阵属于**reference/TRACE**（见 §authority-and-reading-order）。
