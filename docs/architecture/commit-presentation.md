---
metadata-version: "1"
title: commit-presentation
kind: architecture
authority: normative
lifecycle: effective
scope:
  - runtime
document-role: canonical-topic
baseline: "3.3"
canonical-topics:
  - output-policy
  - render-boundary
  - conservative-base-frame
  - presentation-projection
  - stable-and-speculative-slots
  - commit-target
  - commit-anchor
  - visual-and-presented-frame-anchoring
  - clause-commit
  - prediction-acceptance
legacy-sections:
  - "6.14-6.15"
  - "7.5"
  - "8.7"
  - "12.6"
  - "13.3"
  - "14"
  - "15.3.1"
  - "15.3.5"
  - "18.1"
status: normative
owner: core
traces-to:
  - docs/architecture/libauri.md
  - docs/governance/adr/0013-presentation-channel-ownership.md
---

# 提交与呈现架构

> **2026-11-12 冻结合同补充**：候选身份、展示分组、默认提交目标、交互动作与异步建议边界以
> `candidate-commit-async-contract.md` v1.0.1 为准。
> `CommitAnchor` 是当前 SyncFrame 的默认完整提交目标，不是所有提交操作的唯一目标；
> Async 只写 `SuggestionFrame`；与本文冲突处，以冻结合同为准。

> **ADR-0007（2026-10-22 已写入正文）**：槽 0 默认稳定。pre-commit 软晋升只在 ADR-0007 决策 2 的四项同时成立时改写屏幕上的槽 0。空格提交按键时屏幕上显示的槽 0。IBus 不承诺 post-commit 撤销。异步精化仍不得改 `StableSlot`。候选窗不可见、密码框、Secret 只走 Amber。

下文保留的历史 `S*` 与 `G*` 标签仅为 trace 标识，不是权威。Runtime 状态权威以 Core Runtime 为准，异步结果适用性以 Inference and Ranking 为准，C-ABI 架构语义以 [Platform ABI](platform-abi.md) 为准，二进制实体/布局以 [`docs/c-abi-spec.md`](https://github.com/auritype/libauri/blob/main/docs/specs/contracts/platform-c-abi.md) 为准。

## 呈现边界

呈现是派生投影，不是第二个状态中心。

- Render 拥有纯 Render DTO 物化，不接收 `&CoreState`。
- Render 没有平台或 IBus 依赖。
- 平台渲染 DTO，可以保留一份记录实际呈现内容的 Render 镜像，但该镜像不能决定候选选中、语义翻页、提交内容、模式、组合或推理准入。
- 候选选中与语义翻页通过 `CoreEvent` 推进，并从 Core 拥有的候选状态投影得出。
- `CandidateProjection` 是 Core 拥有的、供 Render 使用的语义输入，而不是 Render 拥有的呈现状态。`BaseProjectionApply` 在同步帧发布之前写入其当前 revision 的稳定基础；`AdmissionApply` 只可写入其声明的精化覆盖层。
- 像素布局、可见槽位、动画与平台对象是呈现细节。

### 前端交付（ADR-0013）

Runtime 投影离开 C-ABI 之后的前端路径：

```text
Frame(WHAT + 逻辑呈现面意图)
  → Bridge 物理交付（Linux：frame_renderer）
      → IBus host APIs 和/或 Panel Protocol v1
          → 宿主控件 / auritype-panel（HOW）
```

- **逻辑呈现面**（HostPreedit / PanelComposition / PanelCandidates / PanelGhost）由 libauri 按 CapabilitySnapshot 与产品策略决定；不得由 Bridge 或 Panel 各自发明。
- Bridge 只把意图落到具体传输，并做宿主适配（pending commit、串号、抑制表面等）；不得改写 WHAT。
- 双通道（同一 Frame 同时触达 Host 与 Panel）合法；两处各自解释同一状态非法。细则见 [ADR-0013](../governance/adr/0013-presentation-channel-ownership.md)。

Prediction 只拥有独立的 Ghost Text 通道。它不拥有 preedit、候选窗口、Slot 0 或 Core 状态。其推理与上下文策略以 Inference and Ranking 为准。

## 输出策略

输出变换跟随解码：

```text
Decode
→ Canonical Chinese Candidate
→ Script Transformation (Simplified / Traditional / Taiwan / Hong Kong)
→ Width / Punctuation / CommitStyle
→ Render Candidate
```

`ScriptMapper` 是呈现后处理：`Traditional` 走内嵌 OpenCC S2t（ferrous-opencc），非手维护一对一字表。词法存储不重复保存简繁两套词典。`OutputPolicy` 是呈现语义：变更它会使输出 epoch 失效并重新渲染派生视图，而不修改 Composition、不使其 revision 递增、也不重新解码。

<a id="INV-CONSERVATIVE-PRESENTATION"></a>
## 保守呈现不变量

Base Frame 是同步契约，不是尽力而为的 UI 建议。

| 字段 | 同步返回规则 | 禁止 |
| --- | --- | --- |
| `preedit` | 源自已提交的当前 Composition Fact；revision 等于当前 revision | 新 preedit 携带旧 revision 标识 |
| `candidates` | 只有预算内完成的当前 revision 结果；可为空 | 将旧 revision 候选当作当前候选复用 |
| `StableSlot` | 当前 revision 的有效基础结果，否则为空；是展示槽 0 的 NoiseFilter 保护名，不是 `DefaultCommitAnchor` | 来自 enhancement 或先前 revision 的值 |
| `selection/page` | 源自 Core 候选投影 | Wrapper 从 Render 镜像推进它 |
| `execution_state` | `Complete` 或 `Refining(mask)` | 用 `DEFERRED` 改变按键处置语义 |

预算耗尽梯是固定的：

```text
reduce candidate count
→ stop fuzzy/edit widening
→ lexical-frequency base rank
→ empty candidates while preserving current preedit
```

每一级都保持 revision 一致。Enhancement 只更新独立建议/呈现（`SuggestionFrame`；历史名 Slot 1..N）或一个独立的 `SpeculativeSlot`；异步 Enhancement 不改变 `StableSlot`，也不写同步候选/`sentence`/commit anchor。Fast plane 紧凑神经若作为基座评分器，只在 Base Frame 发布前参与槽 0，不走 Enhancement 写路径。空候选不蕴含 `PassedThrough`，也不重放原按键。

每个 Presentation Projection 都携带：

```text
{
  intent_token,
  composition_revision,
  candidate_set_revision,
  frame_id
}
```

平台只呈现 revision 仍适用且单调更新的 `frame_id` 值。它丢弃陈旧的 `FrameReady` 值。

## Base Frame 与 Enhancement 帧分离

对一个被消费的事件，Runtime 先推进 Composition Fact，并同步返回同 revision 的 Base Frame。可选的延迟工作稍后可发布一个已通过校验的 Enhancement 帧。Enhancement 不能：

- 回滚原始输入、caret、选中、分段或 preedit 事实；
- 替换 Stable Slot；
- 改变已捕获的 Commit Anchor；
- 把 `Consumed` 变为另一种处置；
- 复用较旧 revision 的候选；
- 绕过 Scheduler 准入。

Enhancement NACK 或陈旧结果被拒绝，而 Base Frame 保持有效。宿主变更失败遵循 Concurrency and Reliability 中独立的补偿/Reconciliation 协议。

## Slot 模型

Slot 0 分解为三个概念：

```text
StableSlot       stable candidate anchored for muscle memory
SpeculativeSlot  visibly separate AI suggestion
CommitTarget     target selected by commit adjudication
```

视觉稳定性与提交正确性是分离的。异步精化不能修改 Slot 0，不能写同步候选/`sentence`/commit anchor；它只更新独立建议/呈现（`SuggestionFrame`；历史名 Slot 1..N）和视觉上分离的 Speculative Slot。pre-commit 软晋升若保留，是 Sync 决策并经 `CommitAnchorSelector`，不是异步写槽 0。

## 投机呈现轨道

`QuiescentState` 为：

```text
idle_timer ≥ 100ms
∧ no pending InputEvent
∧ no active FocusBoundary
∧ stable revision
∧ no pending CommitCandidate
```

静默态可以强调 Speculative Slot 或 Ghost Text。静默态、G7、G9 本身不解锁槽 0 改写。

pre-commit 软晋升只在以下四项同时成立时改写屏幕上的槽 0：组合尚未提交；新槽 0 已完整显示 ≥150 ms；设置项开启（默认关闭）；发布前 A/B 通过，运行期以实验分配或开关体现。动画或淡入未完成时按空格，提交旧槽 0。空格提交的是按键时屏幕上显示的槽 0。Tab 或显式手势仍采纳 Speculative / Ghost。候选窗不可见、密码框、Secret 只走 Amber，不软晋升。Esc 取消并保留组合；Backspace 或继续键入按正常编辑处理，并取消尚未提交的晋升。IBus 不承诺 post-commit 撤销，也不伪造 Backspace。

当本地置信度低且 AI 分离度高时，系统可以让一条独立的建议以动画呈现。在 Active Tail 编辑期间，不因置信度抢占槽 0；整句全局重分段以 Ghost Text 预览的形式出现，而不是替换 Slot 0。

AI 建议只在节奏爆发从高频输入转变为超过 200 ms 的暂停之后才淡入。高速盲打没有建议闪烁。软晋升不是这条淡入的别名。

<a id="INV-COMMIT-ANCHOR"></a>
## CommitAnchor 不变量

当 Space/Enter 提交到达 Scheduler 时，Scheduler 原子捕获 `CommitAnchor`。此后到达的每个 AI 结果都被禁止影响该提交决策。正确性绑定到锚点，而不是 UI 更新的偶然时序。

捕获与平台向 Scheduler 的下发发生在同一转移瞬间：

- 它是至多两缓存行的纯栈值拷贝；
- 它不执行分配、锁获取或同步等待；
- 捕获之后，Runtime 将提交内容物理冻结于有界 `HostOperationRecord`；
- 同步 Base Frame 携带提交 DTO，并在任何独立的 H Host Operation 下发之前返回；
- 返回之后，Runtime 只按 Effect 顺序下发该 Frame 未表示的 Host Operation；
- 宿主完成可以是立即的或 Pending，但总是通过宿主结果模型终止；同步平台不绕过它。

```text
Commit event
→ FactTransition + CommitAnchor capture
→ BaseProjectionApply + immutable Frame(commit DTO)
→ synchronous return
→ host execution
→ OutcomeEvidence event
→ OutcomeTransition / Reconciliation
```

帧内提交与 H 回调 MUST NOT 表达同一宿主变更。

### 视觉提交规则

提交目标等于视觉上已固化的焦点。在动画期间或新 Frame 未获确认时，提交使用旧焦点。提交 DTO 与 Render Frame 共享同一个不可变帧引用。

### 已呈现帧锚定

`rendered_focus` 绑定到最近确认的已呈现帧，该帧由平台返回的 `presented_frame_id` 标识。若不存在确认，则保守地使用上一个已呈现帧，而绝不仅仅是最近发出的帧。

### 显式焦点确认

显式的呈现帧确认是首要信号。时序推断只是针对确认滞后的一个有界启发式：

- 只有影响内容的事件才会中断推断出的稳定性；
- 候选导航、翻页或槽位选中总是物理地打断推断窗口；
- 时序推断不能覆盖在途的更新帧或有歧义的呈现证据。

## 提交与结果分离

Commit 是宿主操作，不是推理结果。

- `TransactionOutcome` 是 enhancement 的 `ACK/NACK`。
- `HostOperationOutcome` 是宿主变更或帧内提交的结果。
- `PresentedFrameObservation` 表示一个 Frame 变为可见。
- `FocusObservation` 表示观察到焦点/上下文。

这些载体不能相互替代。向平台提交本身并不证明宿主变更或呈现。Outcome 证据与平台令牌绑定由 [Platform ABI](platform-abi.md) 定义；Unknown/NACK 之后的恢复由 Concurrency and Reliability 定义。

## Prediction 接受

候选通道与 Prediction 通道是并行的：

```text
Candidate Channel  candidate window, Stable/Speculative slots
Prediction Channel Ghost Text suffix after committed text
```

接受是无歧义的：

| 输入 | 动作 |
| --- | --- |
| Space | 提交按键时屏幕上显示的槽 0 |
| Tab | 显式接受建议的词组 |
| Right Arrow | 显式接受建议的后缀 |

`AcceptSuggestion` 是显式用户行为，进入 Commit 语义，并可在隐私/学习政策允许时成为 Observed Memory 证据。Ghost Text 绝不修改 preedit，也不进入候选窗口的 Slot 0。

## Clause Commit

```text
CommitClause(range)
→ extract committed semantics
→ append SessionContext
→ freeze/remove committed span
→ reanchor Caret
→ re-decode remaining Composition
→ new CandidateSet / Lattice
```

Clause Commit 是局部状态转移，不是带特殊分支的普通 Commit。它保留当前 Intent，使 `CompositionRevision` 递增，并使受影响 Composition 的较旧异步结果失效。`FrozenSpan` 留在 Composition 内部；已提交跨度离开 Composition，进入 `DocumentContext.committed_history`。

## 呈现安全规则

以下各项被禁止：

- 用异步精化替换已呈现的 Slot 0；
- 把空闲、静默态、G7 或 G9 当作修改 Stable Slot 的许可；
- 允许 Active Tail 或置信度逻辑抢占 Slot 0；
- 在 ADR-0007 决策 2 的四项未同时成立时软晋升；
- 依赖动画终点或未呈现的模型结果，而不是按键时屏幕上的文本和原子 `CommitAnchor`；
- 提交未完成或动画中的投机实体；
- 伪造 Backspace，或把宿主 undo 写成 IME 的 post-commit 承诺；
- 从不同的 Frame 生成 Commit DTO 与 Render 内容；
- 把焦点锚定到发出的帧而不是已呈现的帧；
- 在提交路径上分配或深拷贝长文本；
- 从平台 serial/frame 标识派生组合或 CommitTarget；
- 把借用的 Frame 指针保留到回调生命周期之外；
- 从 worker 或 FrameReady 完成线程调用平台 UI API。

完整的规范禁止条款登记表是 Forbidden Designs，跨文档不变量由 Invariants and Decisions 索引。
