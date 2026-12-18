---
metadata-version: "1"
title: Symbol Input Panel
kind: architecture
authority: normative
status: normative
owner: platform
traces-to:
  - docs/specs/protocols/panel-protocol.md
  - docs/architecture/ui-native-panel.md
  - docs/governance/adr/0013-presentation-channel-ownership.md
---

# Symbol Input Panel（SymbolPad）

同进程独立符号输入表面：分类浏览、Recent MRU、鼠标点选上屏。与 ROW3 表情联想互不依赖。

## 1. 所有权（ADR-0013）

| 层 | 拥有 |
| --- | --- |
| Runtime | `symbol.bin` 格式与 packer；可选 capabilities browse/MRU |
| Bridge | ViewState、session/frame、分页物化、`commit_text`、键盘路由 |
| Panel | 独立布局、PangoCairo 文本、命中；不内置词表 |

## 2. Composition Policy v2：只在没有组合时打开

SymbolPad 是独立的插入工具，不与组合融合：**有拼音在组合时不打开**，也不替用户上屏、取消或改动组合。候选是否正确由用户在候选窗里决定；选定上屏后再打开面板，符号自然落在词之后。

（v1 的 KeepComposition 在组合中打开面板、保留组合，符号会先于还没选定的词上屏，已废弃。）

符号经 Bridge `engine.commit_text(surface)` 插入光标处；Escape、关闭按钮，或 X11 上点在面板外面关闭；PageUp/PageDown 翻页且不关 Pad（翻页后焦点落到新页第一格）；方向键在**当前页网格**内移动键盘焦点（←→ 整页线性换行环绕，↑↓ 到顶/底停住；颜文字按 2 列，其余按 8 列）；Enter/空格上屏当前格且保持打开；普通字符键先关 Pad 再处理该键一次；**宿主失焦必须关 Pad**（插入目标随焦点走；X11 外点关闭还握着指针）。Wayland 上 FocusOut 后常插一拍 `fake` FocusIn：无 Pad 时取消离开以保组合锚点；有 Pad 时重新武装离开，避免真切应用后面板留在画面上却点不进字。假回弹后同一 client 回来仍取消离开、Pad 可续用。Wayland layer-shell 收不到面板外的点击，关闭按钮是那条路径上的退路。密码框里不打开。v1 「最近使用」与分类/分组不进方向键漫游（仍鼠标）。

定位：每次打开时由 Presenter 按**此刻的文本光标**开新 epoch 并锁定 `SetAnchor`，与候选窗同一套光标解析与降级（窗口内落点 / HUD），不沿用上一次组合的锚点。面板打开期间上屏带动光标右移不重发锚点，面板不在指针下跳动；关闭后下一次组合照常开自己的 epoch。

## 3. 入口

- 快捷键（Bridge 匹配，不进 Runtime）：默认 `Ctrl+;`，`[hotkeys] symbol_pad` 可改，空串关闭；输入设置「快捷键」页可改。没有组合时开/关面板（Toggle）；组合中原样交给 Runtime。不用 `Ctrl+.`（VS Code 快速修复）。冷启动时首帧未 Ack 前连按不当成关，避免「开了又被第二下关掉」
- 托盘 / IBus 属性菜单「符号与表情」：菜单收起约 150ms 后按同样条件打开
- 候选窗组合行**不再**放表情按钮。旧面板仍可能发 `UserAction(OpenEmoji=0)`，Bridge 按同样条件处理（组合中拒绝）
- 停止默认桌面 Emoji picker 转发；组合中想要表情走 ROW3 内联建议（如「高兴」→ 😄）

## 4. 协议

- `ShowSymbolPad` / `HideSymbolPad` / `UserSelectSymbol` / `UserSymbolNav`
- 身份：`session_id`（每次打开）+ `frame_id`（每次内容变化，取自进程级 `PanelClient.next_frame_id`，与候选 Show 同一计数器；不得按引擎实例从 1 重计，否则新终端首帧会被面板 `last_symbol_frame_id` 丢掉且不 Ack）；点击须双匹配且 index 在界内。面板侧新 `session_id` 也接受任意 `frame_id` 作为兜底
- Ack 合同：面板**接受**一帧 `ShowSymbolPad` 后必须回 `Ack`（绘制失败也回 `w=h=0`），桥端才不会把快捷键 Toggle 卡在「等 Ack」。同 session 的陈旧 `frame_id` 可静默丢弃且不 Ack；桥端等 Ack 上限约 500ms，超时后允许再 Toggle。收到空 Ack（`w=0` 或 `h=0`）时收回 Bridge `visible`，下次快捷键直接开而不是先空关
- 双端强制同版本配套升级；golden 在 `panel/proto/tests/golden/`

### 鲁棒性（已踩过的坑）

| 现象 | 原因 | 对策 |
| --- | --- | --- |
| 新终端快捷键打不开，`ibus restart` 后才好 | 新引擎 `frame_id` 从 1 重计，常驻面板按全局水位丢帧且不 Ack | 进程级 `frame_id`；新 session 接受任意 frame；接受后必 Ack |
| 冷启动连按像没打开 | Toggle：第二下在首帧画出前关掉 | 未 Ack 前连按只吞键；Ack 超时放行 |
| 拉起面板失败后快捷键要多按一次 | `open()` 已 `visible=True`，`start()` 失败未回滚 | `start()` 失败则 `close()` 收回 |

## 5. 数据

- 独立 `data/symbol/symbol.bin`（`AURISYM1`，位于 libauri 仓），16 个商业级主类 + 二级子分组：表情 / 颜文字 / 全角 / 半角 / 特殊 / 序号 / 数学 / 单位 / 角标 / 箭头 / 制表 / 拼音 / 希腊 / 外文 / 音标 / 盲文
- Recent：`~/.local/share/auritype/symbol-recent.bin`（`AURISMR1`），MRU 16，原子写；存 surface 非分页 index
- 打包只吃 pinned `symbol.bin`；导入失败不得静默缺表

## 6. 渲染

- Cairo：玻璃/阴影/边框；PangoCairo：字形整形与回退
- 字体路由：「表情」分类（及「最近使用」中的彩色 Emoji）优先系统彩色 emoji 字体（如 Noto Color Emoji）并回退正文字体；其余 15 个符号分类统一走候选窗单色正文字体，避免 `©`、`♥`、`⬅` 等字符在单色符号网格中混出突兀彩色位图
- 颜文字两列五行（10/页），字号自适应缩入宽格；其余分类是 8×5 方格（40/页）。左侧 16 个主分类呈 2×8 双列排布，与右侧「子分类栏 + 5 行网格 + 翻页栏」底边齐平，无空白死区。切换分类、「最近使用」是否为空都不改变面板尺寸（空时两行区显示占位说明）
- 自上而下：最近使用两行（右端关闭）→ 分割线 → 左列双排主分类、右列二级子分类标签栏与网格、底部翻页。表情显示图标分组跳转（😀 笑脸 … 🏁 旗帜），其余分类显示中文二级子标签；翻页处显示当前子组名与组内页码
- 层级：内容格静止只有淡底、无逐格描边；导航（分类、分组、翻页、关闭）静止透明、悬停出底。当前分类为实心强调，当前分组为淡色底加底部指示条。高对比度主题改用边框区分
- 滚轮、PageUp/PageDown 翻页；再次打开回到上次的分类与页；打开时网格焦点在第一格
- 键盘焦点经 `ShowSymbolPad.focus_index` 绘制（与鼠标 hover 可并存；按下态优先）；点选网格时 Bridge 记下该格供后续方向键起步，但不为焦点单独发帧
- 点选后立即把该符号提到「最近使用」并刷新画面；若本来就是 MRU 首位则不发新帧，连点同一符号不会因 frame_id 过期被丢弃
- 动效（桌面允许动效且非高对比度时）：点选内容格时强调块从 0.9 倍弹回并淡出（约 220ms）；翻页时网格内容沿翻页方向滑入并淡入、换分类只淡入（约 160ms），格子本身不动。关闭动效时按下态静态停留约 140ms
- Spike：`panel/app/tests/symbol_pad_spike.rs`
