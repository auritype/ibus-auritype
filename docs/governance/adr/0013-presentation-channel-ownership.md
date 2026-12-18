---
metadata-version: "1"
title: ADR-0013 前端呈现所有权
kind: adr
authority: normative
lifecycle: accepted
scope:
  - runtime
  - platforms
  - panel
document-role: design-record
accepted-at: "2026-11-03"
related:
  - docs/governance/adr/0001-native-candidate-panel.md
  - docs/architecture/ui-native-panel.md
  - docs/architecture/commit-presentation.md
  - docs/architecture/platform-abi.md
  - docs/specs/protocols/panel-protocol.md
status: normative
owner: core
---

# ADR-0013：统一前端呈现所有权（逻辑呈现面 vs 物理交付）

## 状态

已接受（2026-11-03）。本 ADR 为呈现边界的规范性补充；与 [ADR-0001](0001-native-candidate-panel.md)、[`ui-native-panel.md`](../../architecture/ui-native-panel.md)、[`commit-presentation.md`](../../architecture/commit-presentation.md)、[`panel-protocol.md`](../../specs/protocols/panel-protocol.md) 冲突时，以本 ADR 对「所有权四分法」的表述为准，其余专题仍以后者为准。

## 背景

现行路径总体正确：

```text
libauri → 不可变 Frame → Python frame_renderer
                              ├── IBus host APIs（preedit / commit）
                              └── Panel Protocol v1 → auritype-panel
```

但前端同时存在 Python 呈现路由与独立 Rust Panel。已出现过的边界摩擦包括：宿主拼音 preedit、面板组合 header、宿主 preedit 抑制、Ghost 建议行、Panel Frame 与 IBus Frame 的关系。若无明确所有权，同一状态容易被两处各自解释。

另外，「按能力选择 IBus 还是 Panel Protocol」容易被误读为 libauri 应直接调用两条传输。需要把**逻辑呈现面**与**物理交付**拆开。

## 决策

### 1. 四分法（钉死）

| 层 | 含义 | 所有者 |
| --- | --- | --- |
| WHAT | preedit / commit / candidates / ghost 文本与语义字段 | libauri |
| 逻辑呈现面 | 内容应出现在 HostPreedit / PanelComposition / PanelCandidates / PanelGhost 中的哪些面 | **libauri**（读 CapabilitySnapshot / 产品策略） |
| 物理交付 | 调用 IBus GObject / 写 Panel Protocol SEQPACKET、pending commit、串号竞态 | **Python Bridge**（`frame_renderer` 等） |
| HOW | 定位、排版、字体、颜色、动画 | Panel |

```text
CapabilitySnapshot ──▶ libauri ──▶ Frame(WHAT + 逻辑面意图)
                                      │
                                      ▼
                            Python frame_renderer
                         （物理交付 + 宿主适配 ONLY）
                           │                    │
                           ▼                    ▼
                    IBus host APIs      Panel Protocol v1
                                               │
                                               ▼
                                         auritype-panel HOW
```

### 2. 数据所有权表

| 数据 | WHAT / 逻辑面 | 物理交付 | 绘制 |
| --- | --- | --- | --- |
| Preedit 内容 / kind / caret / spans | libauri | Python → Host 和/或 Panel | 宿主控件 / Panel |
| Commit | libauri | Python → IBus | 宿主文档 |
| 候选 | libauri | Python → Panel Protocol | Panel |
| Ghost | libauri | Python → Panel Protocol | Panel |
| 锚点 / 位置 | 平台适配器观测 | Python → Panel Protocol | Panel |
| 字体 / 颜色 / 动画 | — | — | Panel |

### 3. 双通道合法，双重语义非法

- **合法**：同一 Frame 可同时驱动 IBus commit 与 Panel `Show`；组合拼音可只画在 PanelComposition 并抑制 HostPreedit（现行产品行为，目标上由 libauri 逻辑面表达）。
- **非法**：Panel 根据按键、拼音、输入模式、候选质量自行推导输入语义；Python 根据 Panel 状态重算候选/ghost；两处各自解释同一状态。

### 4. libauri 与能力

- libauri **可以且应当**根据平台喂入的 CapabilitySnapshot（如 `PreeditCapability.visible` / `can_set_text`、`CandidateUICapability`）决定**逻辑呈现面**。
- libauri **不得**直接绑定或调用 IBus host channel 与 Panel Protocol；二者是 Bridge 上的传输，不是 Runtime API。同步入口只返回不可变 Frame；`FrameReady` 不是调用平台 API 的许可（见 [`platform-abi.md`](../../architecture/platform-abi.md)）。

### 5. Python `frame_renderer` 的存在理由

仅保留为：

1. 把 Frame（含未来的逻辑面意图）落到 IBus 与 Panel Protocol（拷出、epoch、`frame_id` 校验）；
2. 宿主工程适配（Wayland `im_serial`、GTK4 commit 叠旧 preedit、terminal 上 clear_preedit 误清、pending commit idle flush、面板生命周期与锚点）。

Python MUST NOT 发明或改写 WHAT / 逻辑面。产品「panel-first / 不默认 OR HOST」由 libauri `preedit_surfaces_for_kind` 表达；Bridge 热点须标 `delivery-only`，残留兼容须标 `KNOWN_DEBT`，禁止扩大。

### 6. Panel 与协议

- Panel 只负责 HOW；MUST NOT 解释候选/组合/建议语义。
- Panel Protocol 保持独立、版本化、golden 可验证。
- **不得**为减少 IPC 把 Panel 改成 Python 内嵌窗口或并入 libauri（延续 ADR-0001 进程隔离）。

## 后果

- 修订 [`ui-native-panel.md`](../../architecture/ui-native-panel.md) §2、[`panel-protocol.md`](../../specs/protocols/panel-protocol.md) §1、`architecture-map.md`、[`commit-presentation.md`](../../architecture/commit-presentation.md)「呈现边界」，与本 ADR 四分法对齐。**已做。**
- `frame_renderer.py` / Panel `layout.rs` 热点加 delivery-only / KNOWN_DEBT 标注，防止债务扩散。**已做**。
  允许残留（禁止扩大）：① 旧帧整段括号 reading 识别后丢弃、不嵌候选 text；② 无 spans 时浅底仅按 `dim_from`/整段前缀（不分类拼音/汉字）。
- 后续工作项（本 ADR 接受时**不**改 C-ABI）：

| ID | 内容 | 状态 |
| --- | --- | --- |
| **WI-P2-1a** | 组合 preedit 着色 / dim / 音节高亮改为消费 Frame spans；Panel 删除或降级 `is_pinyin_char` / `preedit_runs` 启发式 | **已落地并收口**：绘制只消费 spans；无 spans 不猜拼音（浅底仅 `dim_from`/整段前缀）；`is_pinyin_char`/`preedit_runs` 仅 legacy/测试 |
| **WI-P2-1b** | 任何 hint / `match_quality` → 面板文案须在 Bridge 物化为协议字段后下发；Panel 不得读质量枚举做产品文案 | **已落地并收口**：`_reserved0`→ABI；模糊内嵌读音嵌候选 text；紧凑拼音→`Preedit.hint`/`[ui] show_reading` 已拆除；Panel 仍可绘制协议 hint（次级色） |
| **WI-P2-1c** | 回归：同一 Frame 下 HostPreedit 与 PanelComposition 不得出现互相矛盾的组合正文（允许一侧为空 = 抑制） | **已落地**（`_deliver_preedit` 同文不变量 + `WiP21cCompositionConsistencyTests`） |
| **WI-P2-1d** | 逻辑呈现面进入 Frame / ABI（`auri_preedit_t._reserved1` = `AURI_PREEDIT_SURFACE_*`）；Python 按位掩码交付 | **已落地**：surfaces + Bridge 按位交付；`AURI_CAP_PREEDIT`→`CapabilitySnapshot.preedit`；`host_preedit_writable` 门控 HOST（产品仍 panel-first，不默认 OR HOST） |

## 不做

- 合并 Panel 进 Python 或 libauri。
- 回退 IBus LookupTable / auxiliary text 作为候选路径。
- 让 Runtime 在持锁或借用 Frame 期间调用宿主 / 面板 IPC。
- 扩 struct 尺寸表达逻辑面（已用 `auri_preedit_t._reserved1` 位掩码，见 WI-P2-1d）。

## 备选方案

| 方案 | 结论 |
| --- | --- |
| 继续由 Python 同时拥有产品路由与物理交付 | 拒绝作为目标态；与能力模型及多 Bridge 复用冲突 |
| libauri 直接选并调用 IBus 或 Panel Protocol | 拒绝；破坏 C-ABI 边界与平台可替换性 |
| 取消独立 Panel、内嵌绘制 | 拒绝；违反 ADR-0001 进程隔离 |
