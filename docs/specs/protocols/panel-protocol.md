---
metadata-version: "1"
title: AuriType Candidate Panel Protocol
kind: specification
authority: normative
lifecycle: effective
version: "1.0"
scope:
  - platforms
  - panel
document-role: canonical-topic
status: normative
owner: platform
---

# 候选面板协议（Panel Protocol）v1

本协议定义平台 Bridge 与独立候选面板进程（Linux 为 `auritype-panel`）之间的线格式与时序。架构背景见 [`ui-native-panel.md`](../../architecture/ui-native-panel.md)，决策见 [`ADR-0001`](../../governance/adr/0001-native-candidate-panel.md)、[`ADR-0002`](../../governance/adr/0002-wayland-relative-caret.md)、[`ADR-0003`](../../governance/adr/0003-session-anchor-lock.md)、呈现所有权 [`ADR-0013`](../../governance/adr/0013-presentation-channel-ownership.md)。

关键字 MUST / MUST NOT / SHOULD / MAY 按 RFC 2119 解释。

## 1. 宿主无感约束

- 协议 MUST NOT 携带任何 IME 框架概念（IBus、GObject、D-Bus 名、LookupTable、TSF、IMK）。
- 面板 MUST NOT 解释候选语义；候选只是待绘制的字符串与样式。
- `Show` 载荷中的 `preedit` / 辅助建议 / `candidates` 字段均为 Bridge 已物化的呈现物；面板 MUST NOT 从文本、按键、拼音、输入模式或候选质量推断输入语义（ADR-0013）。面板只负责 HOW（定位、排版、字体、颜色、动画）。
- 任何 Bridge 实现（IBus、text-input-v3、Fcitx5、TSF、IMK）MUST 能在不修改面板的前提下使用本协议。

## 2. 传输

- Bridge 创建 `socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC)`，把子端作为 fd 3 交给面板进程：`auritype-panel --ipc-fd 3`。
- 一个 SEQPACKET 报文恰好承载一帧；帧 MUST NOT 跨报文，也 MUST NOT 合并。
- 单帧总长（含头）MUST ≤ 65536 字节。超限时发送方 MUST 截断候选并记录日志，MUST NOT 发送超长帧；接收方收到超长帧 MUST 丢弃。
- Bridge 写端 MUST 为非阻塞；写入返回 `EAGAIN` 时只保留最新一帧待发，由可写回调补发，MUST NOT 阻塞按键路径。

## 3. 帧格式

所有整数为小端。

| 偏移 | 字段 | 类型 | 说明 |
| --- | --- | --- | --- |
| 0 | `magic` | u32 | `0x4E505541`（字节序列 `A U P N`） |
| 4 | `version` | u16 | 协议主版本，本文为 `1` |
| 6 | `type` | u16 | 消息类型（§5） |
| 8 | `length` | u32 | 载荷字节数（不含 16 字节头） |
| 12 | `seq` | u32 | 发送方单调递增序号（仅诊断） |

`magic` 或 `version` 不符、`length` 与报文实际长度不符的帧 MUST 丢弃。

## 4. 载荷基本类型

| 类型 | 编码 |
| --- | --- |
| `u8` `i8` `u16` `u32` `i32` `u64` `f32` | 小端定长 |
| `bool` | `u8`，0 = false，1 = true；其他值视为非法帧 |
| `str` | `u32` 字节长度 + UTF-8 字节，无结尾 NUL；非法 UTF-8 视为非法帧 |
| `opt<T>` | `u8` 标志（0 无 / 1 有）+ 有时紧跟 `T` |
| `list<T>` | `u32` 元素数 + 元素顺序排列 |
| `rect` | `i32 x, i32 y, i32 w, i32 h` |
| `rgba` | `u32`，`0xRRGGBBAA` |

载荷解码完毕后若仍有剩余字节，接收方 MUST 忽略剩余字节（为同主版本内追加字段保留）。

## 5. 消息

### 5.1 下行（Bridge → Panel）

| type | 名称 | 载荷 |
| --- | --- | --- |
| `0x0001` | `Hello` | `proto_version u16, bridge_pid u32` |
| `0x0002` | `SetStyle` | `Style`（§5.3） |
| `0x0003` | `SetAnchor` | `epoch u64, rect rect, scale f32, coord_space u8, quality u8` |
| `0x0004` | `Show` | `frame_id u64, epoch u64, highlight i32, page u32, page_count u32, candidates list<Candidate>, aux opt<str>, preedit opt<Preedit>, aux_badge u8, edge i8`；其后 MAY 有 preedit 尾部与固定 5 槽 `suggestions`（见下） |
| `0x0005` | `Hide` | `epoch u64` |
| `0x0006` | `Heartbeat` | 空 |
| `0x0007` | `Shutdown` | 空 |
| `0x0008` | `PayloadRef` | 保留给共享内存载荷；v1 面板 MUST 回 `Log(code=UNSUPPORTED)` 并丢弃 |
| `0x0009` | `ShowSymbolPad` | `session_id u64, frame_id u64, active_category u16, categories list<{id u16, label str}>, recent list<str>, page_items list<str>, page u32, page_count u32`；其后 MAY 有 `groups` 与 `focus_index`（见下） |
| `0x000A` | `HideSymbolPad` | `session_id u64` |

- `epoch`：组合周期号。Bridge 在每次组合开始（含 focus 切换后的首次组合）时递增；`SetAnchor`/`Show`/`Hide` 携带所属周期。
- `coord_space`：`0` = 合成器全局逻辑坐标，`1` = X11 根窗口坐标。Surface 相对坐标不得出现在本字段；Bridge 须先换算为 `0`/`1` 或走 `quality=2`（ADR-0002）。
- `quality`：历史字段名；取值为**分类控制码**，不构成有序「质量评分」。
  - `0`（枚举名 `Composition`）：本 `epoch` **首次锁定**的可信根锚点（FirstLockedAnchor）。Bridge 选定后本周期 MUST NOT 再因 caret 移动改锚点（ADR-0003）。线格式枚举名保持 `Composition` 以兼容既有编解码；**不**保证该矩形在几何上等于组合开始时刻的插入符（CompositionStartAnchor 为产品目标，另议）。
  - `1`（`Caret`）：根坐标可用且语义为当前 caret；现行会话锁下组合内通常不发送。
  - `2`（`None`）：无可用根锚点，且没有可用的焦点窗口降级点。面板 MUST 使用 HUD（指针所在显示器工作区水平居中、自上而下 2/3；本 `epoch` 内 MUST NOT 再跟随指针，ADR-0003）。`quality=2` **同时**表示无锚点与「按 HUD 放置」的呈现指令（线格式历史耦合；放置失败不得用本值冒充）。
  - `3`（`Window`）：焦点窗口表面内的降级点，不是插入符，也不是组合锁。`rect` 是舞台坐标，`coord_space` MUST 为 `0`。接收端 MUST 用该矩形放置，MUST NOT 改走指针 HUD。同一 `epoch` 内随后一条 `quality=0` MUST 替换它一次；再往后的光标 MUST NOT 移动面板。本词没有 `quality=0` 时，该点保持到周期结束。
- `quality=2` 时几何字段对定位无意义。发送端 MUST 使用下列**规范占位**（均为既有合法编码）：`rect = (0,0,0,0)`，`coord_space = 1`（X11 根），`scale = 1.0`。接收端 MUST NOT 用 `rect`/`coord_space`/`scale` 参与定位；MUST NOT 依赖占位值的几何含义。发送端 MUST NOT 携带上一有效锚点的残留几何。`quality=3` 不使用这组占位。
- `scale`：`quality∈{0,1}` 时为宿主上报的缩放因子，未知时为 `1.0`；`quality=2` 时固定为占位 `1.0`；`quality=3` 时为 `1.0`。
- `highlight`：页内高亮下标；`-1` 表示无高亮。
- `page` 从 0 起；`page_count` 为 0 表示未知。

`Candidate` = `label str, text str, reading str, badge u8`。`badge`：`0` 无，`1` 云端增强，`2` 端侧神经精排，`3` 用户词；未知值按 `0` 绘制。

`Preedit` = `text str, cursor u32`（`cursor` 为字符下标）。组合期间 Bridge MUST 填写。宿主不绘制这份字符串。面板把它画在顶边 header；`cursor` 是组合条里的插入点。空组合不填。

`Show` 在 `aux_badge` / `edge` 之后 MAY 追加 preedit 尾部（WI-P2-1a，同主版本可扩展）：

1. `dim_from u32`（字符下标）：当前候选未覆盖拼音的起点；**仅当**有 dim 或有 spans 时写入。无 dim 但有 spans 时 MUST 写哨兵 `0xFFFFFFFF`（解码为「无 dim」），以免旧面板把 span 计数误读为 `dim_from`。
2. 可选 `spans`：`n u32` + `n × (start u32, end u32, style u8)`。`start`/`end` 为 `text` 上的 UTF-8 字节区间；`style` 对齐 C-ABI `AURI_SPAN_STYLE_*`（`1` 实线 / `2` 虚线 / `3` 高亮 / `4` dim）。有 spans 或有 hint 时 MUST 写 `n`（可为 0）。面板 MUST 按 spans 着色与画下划线；无 spans 时 MUST NOT 从字符类推断拼音/汉字（整段正文色、无下划线；浅底仅按 `dim_from`/整段前缀）。
3. 可选 `hint opt<str>`（WI-P2-1b）：Bridge 已物化的组合区次级文案（完整展示串，含 ` -> ` 前缀）。面板 MUST 原样以次级色绘制，MUST NOT 解析 `match_quality` 或从 hint 反推输入语义。无 hint、无 spans、仅有 dim 的旧帧不写本段。旧面板读完 `dim_from` / spans 后忽略剩余字节。

`aux` 为**兼容字段**：首个非空建议槽的正文（不带箭头或来源文案）。ROW3 权威载荷是下方 `suggestions` 五槽。空 `aux` 时面板仍可保留建议浅槽占位；**不再**绘制 `Tab` 胶囊。`aux_badge` 复用 `Candidate.badge` 的取值，标首条建议来源。写入端 MUST 带上这个字节。读到 `preedit` 就停的旧面板忽略它。缺少该字节时按 `0`。未知值按 `0`。

`edge` 是边界阻尼。`0` 表示没有，或键盘已经松开。`+1` / `-1` 表示键盘仍按在该方向的边界上（翻页键是页边界，左右键是整表首条或末条）：面板把候选行张紧并在重复帧上顺延松手超时，不重新起跳。`+2` / `-2` 表示同方向的一次撞击。缺此字节时按 `0`。其它值按 `0`。写入端 MUST 写这个字节。旧面板读到 `aux_badge` 后若不再解析，则忽略它。

在 preedit 尾部（或无 preedit 时在 `edge` 之后）之后，`Show` MAY 追加固定 **5** 个建议槽（ADR-0011 三行面板）：

- 每个槽：`u8` 标志 `0` = 空，`1` = 后接 `str` 正文。
- 槽下标 0–4 对应键位标签 `6`/`7`/`8`/`9`/`0`；空槽 MUST 仍占位，不得因空槽前移键位。
- 若全部为空可不写本段；缺字节的旧帧解码为五槽皆空，并可回退用 `aux` 填槽 0。
- 写入端若任一门槽非空，MUST 写满 5 个标志（含空槽的 `0`）。

### 5.2 上行（Panel → Bridge）

| type | 名称 | 载荷 |
| --- | --- | --- |
| `0x0101` | `HelloAck` | `proto_version u16, renderer u8, surface u8` |
| `0x0102` | `Ack` | `frame_id u64, w u32, h u32` |
| `0x0103` | `UserSelect` | `frame_id u64, page_index u32` |
| `0x0104` | `UserPage` | `frame_id u64, dir i8` |
| `0x0105` | `Pong` | 空 |
| `0x0106` | `Log` | `level u8, code u16, detail str` |
| `0x0107` | `UserAction` | `frame_id u64, action u8` |
| `0x0108` | `UserSelectSuggestion` | `frame_id u64, slot_index u32`（ROW3 槽 0–4；空槽 Bridge MUST No-op） |
| `0x0109` | `UserSelectSymbol` | `session_id u64, frame_id u64, section u8, index u32`（`section`：0=recent / 1=grid） |
| `0x010A` | `UserSymbolNav` | `session_id u64, frame_id u64, action u8, …`（1=`SelectCategory`+`category_id u16`；2=Prev；3=Next；4=`SelectPage`+`page u32`；5=`Close`，无附加字段） |

- `renderer`：`0` Cairo，`1` Skia GL，`2` Vulkan。`surface`：`0` X11，`1` Wayland input-popup，`2` Wayland layer-shell。
- `Ack.w/h` 为面板实际尺寸（设备像素）。
- `UserPage.dir`：`+1` 下一页，`-1` 上一页。
- `UserAction.action`：`0` 请求打开 AuriType SymbolPad（Open 语义，非 Toggle；历史名 OpenEmoji；当前面板已不发送，Bridge 在组合中拒绝），`1` 打开 AuriType 输入设置。动作由 Bridge 执行；Panel 不直接启动外部程序。未知值按坏帧拒绝。
- SymbolPad 与候选 `Show` 互斥。`session_id` 每次打开新建；`frame_id` 每次内容变化递增。点选/导航 MUST 匹配当前 session **且** frame；Bridge MUST 校验 index 在界内。未知消息类型：v1 双端强制同版本配套升级。
- 上限：categories ≤16、recent ≤16、page_items ≤64、单 surface ≤256 字节、groups ≤16（icon/label 各 ≤64 字节）。
- `ShowSymbolPad` 尾部：`group_count u32` 后接 `icon str, label str, page u32`。`page` 为该组第一页；Bridge 保证每页只含一个组。Panel 用当前 `page` 落在哪个组来高亮分组、显示组内页码；点分组发 `SelectPage`。再后 MAY 有 `focus_index i32`：当前页网格的键盘焦点下标；`-1` 表示无焦点（空页）。仅作用于 `page_items`，不进最近/分类/分组。缺字节的旧帧按 `-1`。写入端 MUST 写本字段。
- `Log.level`：`0` debug，`1` info，`2` warn，`3` error。`Log.code` 见 §8。

### 5.3 Style

`families list<str>, fallback list<str>, size f32, weight u16, italic bool, line_height f32, letter_spacing f32, color opt<rgba>, scale_with_system bool, orientation u8`

- `size`：逻辑点，接收方 MUST 夹取到 `[8, 72]`。
- `weight`：CSS 字重 `100..=900`，接收方 MUST 夹取。
- `line_height`：行高倍数，夹取到 `[1.0, 3.0]`。
- `letter_spacing`：逻辑像素，夹取到 `[-2, 10]`。
- `color` 缺省表示跟随主题；系统高对比度开启时面板 MAY 忽略 `color`。
- `orientation`：保留的兼容字节。面板只做横排；`0` 与 `1` 都按横排排版。发送方 SHOULD 写 `0`。

## 6. 时序与语义

1. Bridge 拉起面板后 MUST 先发 `Hello`，随后发 `SetStyle`。面板回 `HelloAck`。主版本不一致时面板 MUST 回 `Log(code=VERSION)` 并以退出码 3 退出。
2. 面板 MUST 只渲染 `frame_id` 严格递增的 `Show`；`frame_id` 不大于已渲染值的 `Show` MUST 丢弃。
3. 面板 MUST 丢弃 `epoch` 早于最近一次 `Hide.epoch` 的 `Show`。
4. `SetAnchor` 不触发显示；它只更新下一次及当前可见面板的锚点。`epoch` 大于当前周期的 `SetAnchor` 开启新的定位周期（清空纵向粘滞与最大宽度）；同一 `epoch` 的 `SetAnchor` 表示宿主滚动或窗口移动，面板 MUST 保留粘滞并按新锚点重算；`epoch` 小于当前周期的 `SetAnchor` MUST 丢弃。
5. 面板对每个被渲染的 `Show` MUST 回 `Ack`。
6. `UserSelect`/`UserPage`/`UserAction` 携带面板当时渲染的 `frame_id`；Bridge MUST 在 `frame_id` 等于当前呈现帧时才执行，否则丢弃。
7. `SetStyle` 可在任何时刻到达；面板 MUST 以新样式重排当前可见内容，锚点不变。新样式加载失败时 MUST 保留旧样式并回 `Log(code=FONT)`。

## 7. 活性与故障

| 情形 | 要求 |
| --- | --- |
| 面板可见 | Bridge 每 500 ms 发 `Heartbeat`；面板 SHOULD 回 `Pong` |
| 面板可见且 2000 ms 未收到任何帧 | 面板 MUST 隐藏窗口 |
| 读到 EOF / `ECONNRESET` | 面板 MUST 立即隐藏；2000 ms 内无新连接（fd 只有一个，实际即进程结束）MUST 退出（退出码 0） |
| 连续 3 个 `Show` 超过 200 ms 无 `Ack` | Bridge MUST 结束面板进程并重启，退避 100 ms 起倍增至 3.2 s 封顶 |
| 面板不可用 | 按键、上屏 MUST 照常。组合串与候选一起暂时不可见，恢复后继续画 header。Bridge MUST NOT 把 preedit 写回宿主，也 MUST NOT 回退到 IME 框架自带候选窗 |

面板空闲（不可见）时双方 MUST NOT 发送周期性帧。

## 8. 退出码与日志码

退出码：`0` 正常，`2` 参数错误，`3` 协议版本不符，`4` 无可用 Surface，`5` 无可用 Renderer。

`Log.code`：`1` VERSION，`2` UNSUPPORTED，`3` BAD_FRAME，`4` FONT，`5` DISPLAY（显示器/工作区不可用），`6` ANCHOR_FALLBACK，`7` SCALE_LIMITATION（缩放屏无法清晰渲染）。

## 9. 一致性

Rust 与 Python 两端的编解码 MUST 通过同一组 golden vectors（`panel/proto/tests/golden/`）的往返测试。
