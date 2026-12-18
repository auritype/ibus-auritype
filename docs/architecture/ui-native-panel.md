---
metadata-version: "1"
title: ui-native-panel
kind: architecture
authority: normative
lifecycle: effective
scope:
  - platforms
  - panel
document-role: canonical-topic
baseline: "1.0"
canonical-topics:
  - candidate-panel-ownership
  - candidate-anchor
  - candidate-font
  - panel-fault-model
status: normative
owner: platform
traces-to:
  - docs/governance/adr/0001-native-candidate-panel.md
  - docs/governance/adr/0013-presentation-channel-ownership.md
---

# 自绘候选面板架构

## 1. 权威与阅读顺序

1. 需求：[REQ-1 候选框锚定组合起点](../governance/requirements/candidate-window-anchored-to-composition-start.md)、[REQ-3 候选框字体自定义](../governance/requirements/candidate-font.md)。
2. 决策：[ADR-0001 自绘候选面板](../governance/adr/0001-native-candidate-panel.md)、[ADR-0002 Wayland 相对光标](../governance/adr/0002-wayland-relative-caret.md)、呈现所有权 [ADR-0013](../governance/adr/0013-presentation-channel-ownership.md)。
3. 线格式：[Panel Protocol v1](../specs/protocols/panel-protocol.md)。
4. 本文与 [`platform-abi.md`](platform-abi.md)、[`commit-presentation.md`](commit-presentation.md)、[ADR-0013](../governance/adr/0013-presentation-channel-ownership.md) 冲突时，呈现所有权以 ADR-0013 为准，其余以后两者为准；本文不改变 C-ABI。

## 2. 分层与所有权

呈现所有权四分法以 [ADR-0013](../governance/adr/0013-presentation-channel-ownership.md) 为准：libauri 拥有 WHAT 与**逻辑呈现面**；Bridge 只做**物理交付**与宿主适配；面板只做 HOW（定位、排版、字体、颜色、动画）。IBus host API 与 Panel Protocol 是 Bridge 上的两条传输，不是 Runtime 可直接调用的 API。

```text
宿主应用 ──text-input / XIM / im-module──▶ IME 框架（IBus）
                                              │
                                              ▼
                               平台 Bridge（ibus）
              物理交付：preedit/commit / focus / 锚点 / 面板生命周期
                         │  C-ABI                         │  Panel Protocol（socketpair）
                         ▼                                ▼
              Runtime Library（runtime/）        候选面板进程（panel，auritype-panel）
         解码 / Frame(WHAT + 逻辑面意图)          显示器模型 / 定位避让 / 排版 / 绘制 / 指针
```

| 层 | 拥有 | MUST NOT |
| --- | --- | --- |
| Runtime + C-ABI | 解码、Frame、候选 DTO、逻辑呈现面意图、`presented_frame` 证据 | 窗口、字体栅格、到面板的 IPC、直接调用 IBus / Panel Protocol |
| Bridge | 物理交付、锚点状态机与坐标来源、面板拉起/看门狗、协议客户端、`frame_id` 校验、字体配置解析、宿主适配 | 发明或改写 WHAT / 逻辑面；像素布局；调用 IME 框架自带候选窗（IBus LookupTable / auxiliary text） |
| 面板 | 显示器与工作区模型、定位避让、排版绘制（HOW）、点选与滚轮 | 解码、提交语义、按按键/拼音/模式/质量推导输入语义、读取 Runtime 状态 |

**Linux 唯一候选呈现路径 = 自绘面板。** IBus `update_lookup_table` / `show_lookup_table` / `hide_lookup_table` / `update_auxiliary_text` 在 Bridge 中 MUST NOT 调用。

## 3. 部署拓扑（Linux）

- 启用且有可用呈现后端时，引擎进程（`ibus-auritype`）预拉起 `/usr/libexec/auritype-panel --ipc-fd 3`，两者经 `socketpair(SOCK_SEQPACKET)` 一对一连接；面板不可用不得阻止引擎启动或核心输入。Hide 后默认 10 min 空闲退出（`AURITYPE_PANEL_IDLE_EXIT_MS`，`0` 关闭），下次 opening 再拉起。进程级启动/看门狗/退出见 [`process-lifecycle.md`](process-lifecycle.md)。
- 面板为单线程 glib 主循环，统一处理显示连接、IPC fd 与 Mutter D-Bus 信号。
- 面板窗口按探测链选择。合成器广告 `zwlr_layer_shell_v1` 时用 overlay：不接收键盘焦点，用锚点与边距放到根坐标。否则为 XWayland / X11 override-redirect、32 位 ARGB visual、`_NET_WM_WINDOW_TYPE_POPUP_MENU`。两条路径都不选择键盘事件、不获取焦点；接收指针按下、移动、滚轮。

## 4. 后端探测与回退

| 维度 | 后端策略 | 本期实现 |
| --- | --- | --- |
| Renderer | Vulkan / Skia GL / Cairo（按环境能力选择） | Cairo（PangoCairo + Fontconfig） |
| Surface | 合成器管理的 Wayland 原生输入面板（按桌面环境与协议能力启用）/ Wayland layer-shell / X11 | layer-shell（广告了 `zwlr_layer_shell_v1` 时）；否则 X11。input-popup 仍未实现 |

Linux Wayland 的长期集成方向是使用合成器管理的原生输入面板。Surface 与 Renderer 是独立的呈现后端维度；同一构建可提供多个后端，并在运行时按桌面环境、协议和设备能力选择组合。候选语义、Panel Protocol 与 Runtime/C-ABI 不依赖具体后端。原生面板是可选呈现能力，不是引擎启动、按键处理、组合或提交的前提；X11/XWayland 呈现继续作为兼容路径。

探测失败只在本维度内降级并回 `Log`；全部面板后端均不可用时，面板以退出码 4/5 退出，Bridge 记录降级日志，不回退 IME 框架候选窗，核心输入继续工作。面板可用但锚点无法可靠定位时，按 §6.1 使用确定性的 `quality=2` HUD 降级。

## 5. 坐标与显示器模型

| 空间 | 来源 | 用途 |
| --- | --- | --- |
| 合成器逻辑坐标 `L` | gnome-shell 转发的绝对 caret；GNOME 上 `StageCaret` / `CaretRoot` 的舞台坐标（ADR-0006）；Mutter `DisplayConfig` 的逻辑显示器 | 选屏、避让 |
| X11 根坐标 `X` | XWayland/X11 应用直连上报的绝对 caret；RandR、`_GTK_WORKAREAS_D0`、`_NET_WORKAREA` | 窗口放置 |
| Surface 相对坐标 `R` | `SetCursorLocationRelative`（Wayland 上 GTK3/VTE 等）；仅 Bridge 内部缓存，**不得**原样写入面板锚点 | 待换算为 `L`/`X` |
| 设备像素 | 所在显示器 scale `s_m` | 字号与栅格 |

- Bridge 内部 caret 状态 MUST 带 `CoordSpace ∈ {None, AbsoluteRoot, RelativeSurface}`（`AbsoluteRoot` 再映射到协议 `coord_space` 的 `L`/`X`）。
- Bridge 依据 `focus_in_id` 的 client 名给**已换算的根锚点**打协议 `coord_space`：`gnome-shell` → `L`，`gtk*`/`xim`/`qt*`/`QIBus*` → `X`（已验证/兼容规则，见 RFC snap-host-candidate-anchor §7.2）。**无法识别时不得按会话类型静默归一化为 `L`/`X`**；绝对 caret 保持未分类，不得发为有效根锚点（降级 `quality=2` HUD）。`XDG_SESSION_TYPE` 仅作诊断日志。焦点切换时丢弃上一宿主的 caret（gnome-shell 输入上下文被所有 Wayland 应用共用）。
- **硬约束（ADR-0002）**：纯 Wayland 客户端无跨进程可读的窗根几何时，「`R` + 自行猜窗偏移」不可行。`RelativeSurface` MUST NOT 直接当作 `L`/`X` 发给面板。GNOME 上 `com.auritype.CaretRoot` 有 owner 时，根锚点先取 `StageCaret`（焦点窗口 `actor.x` / `actor.y` 加上相对矩形），调用失败再用 `CaretRoot` 信号。协议 `coord_space` 为 `L`，不得再加 AT-SPI 原点，也不把 frame rect 当作原点（ADR-0006）。该总线名不存在时才用 AT-SPI `getExtents(SCREEN)`。失败则走 §6.1 优雅降级，不得工作区居中。
- 面板缩放来源优先级：Mutter `DisplayConfig`（仅当窗口管理器为 Mutter/GNOME Shell）→ `Xft.dpi` → `1.0`。非 GNOME 环境不订阅 session 总线上的 Mutter，避免 Xvfb/嵌套会话读到宿主桌面。
- Mutter `layout-mode`：
  - **physical**（常见于 GNOME 46）：`X == L`，均为物理像素；面板按该屏 scale 绘制。
  - **logical** 且启用 Xwayland 原生缩放（GNOME ≥ 47 `xwayland-native-scaling`）：`X = L × k`（`k` 为 Xwayland 整数缩放）；面板以 `k` 绘制，合成器再按屏缩小。
  - **logical** 且未启用原生缩放：`X == L`，XWayland 窗口由合成器放大；面板回 `Log(code=SCALE_LIMITATION)`（位置/尺寸正确，文字可能被放大）。
- 相对矩形多为 Surface **逻辑**坐标；换算到面板坐标系时 MUST 按目标 monitor scale 处理，避免与 XWayland 整数/分数缩放混用导致偏斜。
- 工作区 MUST 逐屏获取：优先 `_GTK_WORKAREAS_D0`，否则 RandR 显示器矩形 ∩ `_NET_WORKAREA`。`_NET_WORKAREA` 在多屏下是单一矩形，MUST NOT 直接作为某块屏的工作区。
- 坐标全程有符号 32 位，允许负坐标与屏缝；Bridge 另拒绝超出 X11 `int16`/`uint16` 范围的 caret。

## 6. 锚点（REQ-1）

### 6.1 Bridge 状态机

| 事件 | 动作 |
| --- | --- |
| focus token 变 | token=`(client, path)` **仅作清空比较**（不是宿主身份）。token 变：清空 caret/origin/fallback、取消 W0、`CaretRoot.clear_all()`，按 client 重定 `CoordSpace`。token 同：保留，不调 `clear_all()` |
| 绝对 `SetCursorLocation` | 缓存为 `AbsoluteRoot`；组合开始或尚无根锚点时发 `SetAnchor`；已冻结则忽略 |
| 相对 `SetCursorLocationRelative` | 缓存为 `RelativeSurface`；**不**直接 `SetAnchor`。`CaretRoot` 有 owner 时先调用 `StageCaret`，失败再等该信号（下限 300ms，期间不读 AT-SPI），以 `L` 发 `SetAnchor`；否则 AT-SPI 换算为 `X` |
| 组合开始（preedit 由空变非空） | `epoch` 递增；锚点 = 已换算的有效根矩形；发 `SetAnchor(epoch, quality=0)` 并冻结 |
| 组合内 caret 移动 / 插入 / 删除 / 候选刷新 / 翻页 | 不发 `SetAnchor`（真实 `cursor_pos` 会带动宿主 caret） |
| 组合内窗口移动 / 光标右移 | 不重发 `SetAnchor`。锚点在本 epoch 第一次捕获后锁定（ADR-0003） |
| 组合结束 / focus_out | `Hide`；清除冻结锚点 |
| 有相对矩形、旁路换算成功 | 以换算后的根矩形发 `SetAnchor(quality=0)` |
| 无可用根锚点 | CaretRoot 在线且焦点 actor 可用时，`quality=3` 落在该窗口表面内，不锁定，随后一份真光标可升级一次。否则降级 `quality=2`：当前显示器工作区水平居中、自上而下 2/3 的自绘 HUD（ADR-0003） |
| purpose ∈ {PASSWORD, PIN} | 不显示 |

**数据生命周期（五槽，禁止混用）**

| 槽 | 进程 | 键 | 写 | 读 | 清 |
| --- | --- | --- | --- | --- | --- |
| `lastCarets` | Shell 扩展 | `stable_sequence` | StageCaret / 相对信号（`w>0`） | **RestoreLastCaret** | 扩展 disable；LRU≤16 |
| `lastStageCarets` | Shell 扩展 | `stable_sequence` | StageCaret `may_be_global`（Shell 转发的 Wayland text-input，如 Electron），存窗口框偏移；Shell 自身输入框有键盘焦点时不写 | **RestoreLastCaret**（`lastCarets` 未命中时，加回当前窗口框） | 扩展 disable；LRU≤16 |
| `caretMachine` | Shell 扩展 | 代次/相位 | PanelService 相对/可见 preedit | `CaretRoot` 信号 | hide/focus-out |
| Bridge `_cache` | ibus 引擎 | generation | `publish`（信号或 Restore 同步） | `_root_caret` / W0 | focus token→`clear_all`；hide→`clear_generation` |
| Bridge `_recent` | ibus 引擎 | `(path,member)`+client | 窃听抢跑 ≤2s | `bind` flush | TTL；Factory `detach` |

`path` / focus token 只作**清空比较**，不是记忆键。Presenter `_caret` 是当前 IC 瞬时值，随 token 变或引擎销毁丢弃。

**调用链（切回缺新鲜光标）**

```text
present 无根 → _arm_w0
  ① _try_finish_w0        # 现成相对 + StageCaret / 已有 _cache
  ② _try_restore_last_caret
       → restore_last_caret → Ext.RestoreLastCaret(lookupLastCaret)
       → publish(notify=False) → _try_finish_w0 → ANCHOR_LOCKED
  ③ 16ms StageCaret 重试 / W0 超时 → WINDOW_FALLBACK 或 HUD
```

`RestoreLastCaret` 按可信度取：① 扩展订阅的 Clutter `cursor-location-changed` 最新一份（同一窗口）→ ② Shell 输入法记着的 `Main.inputMethod._cursorRect` → ③ `lastCarets` → ④ `lastStageCarets`；①② 仅在 text-input 有焦点（`currentFocus` 非空）且落在焦点窗口框内时采用，Shell 自身输入框有键盘焦点时不记。IBus 重启后 Shell 重建 IC，但只在下一次 `focus_in → update()` 才补发 `_cursorRect`，Electron 等宿主光标不动也不再上报；且 `_cursorRect` 在 IBus 断开期间不更新（在终端里 `ibus restart` 回车后新提示符的位置会丢），①与 IBus 连接无关，能接住这段。符号面板打开（`anchor_symbol_pad`）不进 W0，缺根锚点时同样先调 `RestoreLastCaret`。SymbolPad 的 `frame_id` / Ack 合同见 [`symbol-input-panel.md`](symbol-input-panel.md) §4。

PanelService 可见 preedit 是冷路径（自绘面板不走）；引擎销毁 `Presenter.dispose()` 摘 CaretRoot 单槽监听。`~/.local` shadow 见 [`docs/build.md`](../build.md)。

`note_focus` / AT-SPI 原点仍按 **client** 键（平台限制）；两同 client 窗口在非 CaretRoot 路径无法区分。

宿主不画 preedit。拼音画在面板里朝向锚点的那一行，随 `Show.preedit` 下发。光标矩形不可靠时面板可能盖住宿主插入点，组合串仍在面板内可见。锚点继续按 ADR-0003 在组合起点冻结，不因组合期内的 caret 移动而改。本组合内窗口平移和文本滚动都不移动候选框。

X11 上 `_NET_WM_NAME` 写成当前组合串（空组合恢复 `auritype-panel`）。这是给辅助技术的名字，与「要不要写进宿主」分开。组合条不拿键盘焦点；光标位置来自 `Preedit.cursor`，方向键仍按 [REQ-2](../governance/requirements/preedit-inline-editing.md)。点在组合条上不选候选。引擎还没有导出移动组合光标的调用，所以这次点击不改光标。

无效矩形：`(0,0,0,0)`、零宽高且位于原点、超出 X11 `int16`/`uint16` 的绝对矩形。未换算的相对矩形对面板而言等同「无根锚点」。

### 6.2 面板定位（纯函数）

```text
place(anchor, monitors, content_size, sticky) -> (rect, sticky')
1. 选屏 m：包含 anchor 左下角的屏；否则距 anchor 最近的屏，anchor 夹到其边缘
2. W = workarea(m) ∩ monitor(m)
3. 以 s_m 排版得 (w, h)，w 不低于本周期出现过的最大宽度与最小宽度（见 §7「尺寸稳定」）；超出 W：首候选先截到行宽约 3/5（见 §7「截断」），再减少可见候选数；只剩一个候选仍放不下时省略中段
4. 纵向：sticky 为空时 below 放得下优先，其次 above，皆不下取空间大者；写入 sticky
5. 横向：x = anchor.left − 首候选内边距；右界判定用 sticky.max_w（只增不减）；溢出左移，再夹 W.left
6. 不变式：不跨屏、不遮挡 anchor、对齐设备像素
```

### 6.3 显示变化

下列事件任一触发即重建显示器模型；面板可见时以原锚点重算：

| 来源 | 事件 |
| --- | --- |
| RandR | `ScreenChangeNotify` / `Notify`（输出/CRTC 变化） |
| X11 根窗口 | 工作区属性 `PropertyNotify`（`_GTK_WORKAREAS_D*`、`_NET_WORKAREA`、`_NET_CURRENT_DESKTOP`）；`RESOURCE_MANAGER`（`Xft.dpi`）；`_NET_SUPPORTING_WM_CHECK`（WM 切换） |
| X11 `_NET_WM_CM_Sn` | XFixes `SelectionNotify`（合成器晚于面板启动，或中途退出）。面板重建窗口：有合成器则 32 位 ARGB（圆角与阴影），否则直角不透明 |
| X11 根窗口 | `ConfigureNotify`（RandR 1.5 `SetMonitor`/`DeleteMonitor` 只发此事件，不发 RandR 通知） |
| Mutter | `MonitorsChanged`（仅 WM 为 Mutter 时订阅） |

锚点所在屏被移除时取最近屏；无任何屏时隐藏并 `Log(code=DISPLAY)`。

## 7. 字体与样式（REQ-3）

- 配置：用户级 `~/.config/auritype/config.toml` 覆盖全局模板 `/usr/share/auritype/config/config.toml` 的 `[candidate.font]` 段；键名与 REQ-3 FR-4 一致（`family`、`size`、`weight`、`italic`、`lineHeight`、`letterSpacing`、`color`、`fallback`、`scaleWithSystem`）。
- 解析归 Bridge（`user_config.py`），属 wrapper 呈现偏好，不进 `CoreConfig`。非法值回默认并记日志；配置文件损坏时使用默认配置并备份损坏文件。
- 热更新：配置文件变化 → `SetStyle`；面板重建字体描述与字体集，≤ 100 ms；新字体加载失败保留旧样式。
- 字号单位为逻辑像素（REQ-3 FR-2）；设备像素字号 = `size × text-scaling-factor（仅 scaleWithSystem）× s_m`；面板跨屏时按新屏重排。
- 回退链：用户 `family` → 用户 `fallback` → 内置阿里巴巴普惠体 3.0（家族名 `Alibaba PuHuiTi 3.0`）→ 系统 `sans-serif`。内置两份同家族 TTF：`AlibabaPuHuiTi-3-55-Regular.ttf`（常用字）与 `AlibabaPuHuiTi-3-55-Regular-L3.ttf`（GB18030-2022 扩展区）。缺字按字形落到有该字的那一份，再不行才用系统字体。
- 内置文件只注册进面板进程的 Fontconfig，不装进系统字体目录，因此不改变桌面默认字体。源文件在已入库的 `panel/data/fonts/`；deb 把这两个 `.ttf` 装到 `/usr/share/auritype/fonts/`（包 `ibus-auritype`）。开发时可用 `AURITYPE_FONT_DIR` 指向该目录。
- 角色样式：候选词文本 MUST 使用 Style；序号、辅助行与读音由候选词样式派生（同族，较小字号/较淡颜色）。按角色独立配置为后续扩展。
- 主题：深浅色与对比度读门户 `org.freedesktop.appearance` 的 `color-scheme`、`contrast`；门户没有该键时回退 GNOME `org.gnome.desktop.interface`。选中行背景读同命名空间的 `accent-color`（sRGB，三个 0–1 分量）。没有主题色时用品牌**声波蓝**的深阶（`#2A6FE8`，白字对比度 ≥ 4.5:1，满足 WCAG AA；亮阶 `#3B8CFF` 仅作品牌色/光晕，不承载文字）。主题色若与白字对比不足，文字自动改用深色。高对比度不用主题色，仍是黄底黑字。用户 `color` 只改正文。`text-scaling-factor` 仍来自桌面设置。
- **Aura 视觉**：AuriType = Aura（光环 / 气场 / 声场）+ Type。候选面板为无系统窗饰的悬浮层，规格如下：
  - **材质**：冷色竖向渐变 + 上沿高光的「玻璃」，叠加：内侧 1 设备像素受光边（上沿最亮、两侧渐弱、底边近乎消失），约 2–3.5% 的零均值单色颗粒（消除渐变色阶、带磨砂感；种子固定，逐帧一致），以及左上角极淡的品牌径向光。
  - **不透明度与背景模糊**：没有真·背景模糊时（GNOME/XWayland 客户端不可用）不透明度 MUST ≥ 0.92，更透明只会让底下的文字透进来和候选打架。KWin 的 blur 效果在根窗口声明 `_KDE_NET_WM_BLUR_BEHIND_REGION` 时，面板把该属性设成与内容盒同形的圆角横条区域，玻璃降到浅色 0.78–0.82、深色 0.82–0.86；效果开关时实时切换。单测检查两种不透明度在最坏桌面（浅色主题压黑底、深色主题压白底）上正文 ≥ 7:1、来源等 label ≥ 3:1。未选中候选序号更淡，只要求正常不透明度下 ≥ 3:1。
  - **阴影**：主阴影（向下偏移 4 px、模糊 16 px）+ 贴边环境阴影（≈ 2 px）给出高度感，深色主题再叠一层声波蓝→极光紫的极淡光晕。阴影只画在面板外侧，不压暗面板本身。外边距由阴影参数推出，并按设备像素取整，保证内容盒像素对齐。
  - **边缘与圆角**：Light/Dark 在合成环境下不画硬描边，边缘由阴影界定。面板圆角 ≈ 0.625 × 字号（16 px 时为 10），选中块 ≈ 0.375 × 字号（6），内小外大，二者同心。没有合成器时没有 alpha，阴影与圆角都画不出来，退化为直角不透明面板 + 1 设备像素描边。开机时 IBus 常早于合成器取得 `_NET_WM_CM_Sn`；面板订阅该 selection，合成器出现后重建 ARGB 窗口并重绘，不必重启 IBus。
  - **选中块**：声波蓝深阶 `#2A6FE8` → 极光紫深阶 `#6A5AF0` 横向渐变，渐变上每一点白字对比度 ≥ 4.5:1（极光紫原色 `#7B6CFF` 只有 ≈ 3.9:1，不承载文字）；下方一层同色聚焦光，上沿 1 设备像素内高光。用户主题色覆盖时为纯色、不叠品牌渐变。候选文字按选中块精确裁切换色，滑动途中颜色随覆盖范围连续变化。
  - **布局（ADR-0011 三行）**：候选只横排，并位于组合行与建议行中间。三行共用同一文字左缘（`inset_x`）。组合行只放拼音与光标，不铺底框或状态点；输入设置按钮固定在 **建议行（ROW3）右缘**，使用矢量图标和固定命中区，不参与候选编号。ROW2 每页固定 5 条候选（键 `1`–`5`）。ROW3 为固定五槽（键标签 `6`/`7`/`8`/`9`/`0`），按到达顺序填入；空槽仍占位，键位不前移；**不**绘制 `Tab` 胶囊。建议正文用次要色，过长在槽内省略，不拼进 preedit。面板有候选、组合或建议任一内容时保留建议浅槽；浅槽底色贴齐面板外缘（锚点下方贴下沿，翻到上方贴上沿），外圆角跟面板，靠候选的一边是直边，高对比度只在这条直边上描边。建议文字与槽标签按这条色带垂直居中。已填槽可点击（`UserSelectSuggestion`）；空槽点击 No-op。建议到达不改变面板几何，也不挤动拼音或候选。候选行不铺底，选中块直接落在玻璃上。全宽水平分割线只画在组合行与候选行之间；面板翻转后跟随这两个区域换边，候选与建议行之间始终不画。preedit 下方用设计稿的短虚线段（2.5 开、3.5 空，次要色 0.65），只跟组合文本等宽。面板在锚点下方时顺序是组合、候选、建议；翻到锚点上方时组合行与建议行对调，候选留在中间。对调与窗口翻转同一帧完成，宽高和左缘不变。组合区拼音与已转换汉字都用正文色，音节分隔符 `'` 再用更淡的一档。当前候选盖住的拼音铺一层很淡的底，没盖住的尾部不再铺底并改用次级色。局部上屏后，前面的汉字不铺底，后面还在组合的拼音按新的焦点候选重算盖住范围。分隔位置跟焦点候选对齐。虚线只留在还没上屏的拼音下面，已转换汉字不画。光标是字形「|」（U+007C），跟拼音同一字号，左缘在插入点右侧约 0.12 em（1.5–3 逻辑像素）。未选中序号约 0.8 em、请求 Light 字重，颜色淡于 label，避免和词条抢视线。再小则「7」的顶横在 16 px 正文下只剩 1 设备像素，浅灰色里看不见。内置普惠体只有 Regular，实际笔画仍是这一档，变轻靠字号和颜色。选中序号留在选中块上，用反白。序号使用等宽数字（OpenType `tnum`）。窄宽度优先保留拼音和当前候选，再截断建议槽正文。候选行保留选中块上下内边距，因此高于组合行和建议行。后两行以文字行高为基准；行高与工具按钮都不小于 22 px。翻页按钮是一个候选行高的正方形，内画矢量 chevron（圆头描边，不依赖字体里 ‹ › 的字重），不再另写翻页文字。宽度仍由候选行的最小宽度、2 字台阶和「打字中只增不减」决定，组合行与建议行都不单独把面板撑宽。
  - **尺寸稳定**：原则是「变宽即时、变窄延后且平滑」。候选左对齐，变窄只动右缘与翻页按钮，文字不动。
    - 有最小宽度：约 5 个「序号 + 1.5 字」的候选位加翻页区，末页只剩一两个候选时不缩成一小截，短页与常见整页宽度接近。
    - 宽度按 2 字宽（2 × 字号）台阶向上取整，逐音节变长时隔几键跳一次，而不是每键蠕动几个像素；台阶不越过可用宽度。
    - 打字中（同一 epoch）宽度保持，不随候选变少而变窄；新的输入、字体或样式变化时重置。
    - 停止输入 400 ms 后，保持出来的空白按临界阻尼收回（ζ = 1，速度从 0 开始，约 80–120 ms 停住）。右缘和翻页按钮在原窗口里滑过去，窗口尺寸保持到停住才改一次；连续打字（约 5 键/秒）不会触发。指针在面板上时不收，翻页按钮不从指针下滑走。
    - 空白超过 6 字宽时不等停顿、立即收（同样平滑），给打字中的最坏留白封顶。
    - 变宽一律瞬时；系统关闭动效时收窄改为瞬时，时机不变。横向位置不随收窄回退（§6.2 sticky 只增不减），收窄不会让面板左移。
    依据（2026-10-15，6 段真实输入逐键回放共 186 帧，含整句打完后退格删回；16 px 字号；停顿取整句打完与退格删完两处）：纯按内容定宽时 113 帧改宽（49 次变窄），右缘累计移动 5789 px。最小宽度 + 2 字宽台阶 + 只增不减降到 22 次、全程不变窄，但 37% 的帧留有 > 2 字宽的空白，12 次停顿里 6 次带着空白（最坏 224 px）。按阈值即时收窄（2–4 字宽）会退回 35–62 次改宽、9–24 次变窄。现方案：23 次变宽 + 9 次平滑收窄（5 次封顶、4 次停顿），停顿时零空白，打字中空白 ≤ 96 px。
  - **截断**：首候选过长时只占行宽约 3/5，保证序号 2、3… 对应的候选仍可见；长候选省略中段、保留句首与句尾（句尾是刚输入的部分；自行拼接「…」，不用 Pango 的中段省略，它会在省略号后留出一个字宽的空隙）。组合条过长时在已定宽内省略离光标远的一端，光标附近始终可见。
  - **交互**：指针悬停的候选、工具按钮或可用的翻页按钮铺一层极淡底色（浅色 7%、深色 8%；高对比度改为白色描边），只提示可点，不改候选选中；已选中项不叠悬停态。设置按钮点击后发送带当前 `frame_id` 的 `UserAction`，Bridge 校验新鲜度后打开 AuriType 偏好窗口；面板自身不获取键盘焦点、不直接拉起程序。悬停只由真实的指针移动触发，面板在静止的指针下出现或挪位时不显示悬停。候选命中区左右各外扩半个候选间距，相邻目标之间没有点不中的缝；禁用的翻页按钮吞掉自己的点击并播放一次边界阻尼，不落到相邻按钮。preedit 光标用字形「|」，颜色为声波蓝深阶（深色主题用亮阶，均 ≥ 3:1，WCAG 1.4.11）；用户设了正文色时跟随正文色，用户设了主题色时跟随主题色。
  - **动效**：同一组候选内移动选中时，选中块 110 ms 减速滑到新位置；翻页时候选整体从翻页方向平移 12 px、不透明度 0.35→1，历时 150 ms。到达首尾页后继续翻页，或左右方向键停在整表首条、末条候选上继续按时，候选行是临界阻尼弹簧（ζ = 1），被推到外侧至多 8 逻辑像素，位移和速度连续，不越过这个幅度，不透明度不变，箭头、拼音和 Ghost 不动。按住时平衡点就在这个幅度上，约 80 ms 停住；连发不重置状态，只顺延松手超时。松开后同一条弹簧回到原位。约 1.2 s 没有续报也松手。滚轮和点在禁用翻页按钮上是一次同刚度的撞击，初速刚好到达 8 像素，约 16 ms 到峰、100 ms 内停住，进行中不再叠加。候选、页码或高亮一变，这段位移立即取消。正在组合时，组合光标以 1800 ms 为周期缓慢呼吸（不透明度约 0.62–1），相位不随按键重置；呼吸只按约 30 fps 重画，候选过渡仍为约 60 fps。输入导致的候选变化、面板出现与隐藏一律瞬时，MUST NOT 给击键增加可感知延迟。GNOME `enable-animations` 关闭、门户 `reduced-motion` = 1 或高对比度模式时光标保持常亮，其余动效瞬时，边界阻尼不位移。动效帧复用排版结果与缓存的背板（阴影、玻璃），只重画前景。
  - **输入区**：X11 用 SHAPE 扩展把输入区收窄到内容盒，落在阴影外边距上的点击穿透给宿主应用。
  「无边框」指无系统窗框 + 默认无硬描边，不是改定位算法。定位仍以 §6.2 / `place` 为准（左对齐 + sticky 翻转）；示意用的居中 `floating_origin` 伪代码不是规范。
- 面板启动时预热 Fontconfig；缺字由 Pango 回退，MUST NOT 出现方框。

## 8. 故障模型

| 故障 | 结果 |
| --- | --- |
| 面板崩溃 | Bridge 收到 EOF，按退避重启；期间按键与上屏照常。拼音和候选一起暂时不可见，恢复后面板继续画 header。不得把 preedit 写回宿主 |
| 面板挂起 | 连续 3 个 `Show` 无 `Ack` → Bridge 结束并重启面板 |
| 引擎崩溃 / 挂起 | 面板 EOF 立即隐藏并退出；可见时 2 s 无帧隐藏 |
| 写端满 | 只保留最新一帧，不阻塞按键路径 |

`presented_frame` 证据时序不变：投影写入面板 socket 成功即上报；`Ack` 只用于看门狗与尺寸。

## 9. 性能预算（p99）

Bridge 编码 + 写入 ≤ 0.5 ms；面板排版 + 定位 ≤ 3 ms；绘制 + 提交 ≤ 5 ms；按键到面板完成 ≤ 16 ms；字体热更新 ≤ 100 ms；冷启动到首帧 ≤ 300 ms。

## 10. 去 IBus 复用

| 资产 | 换 Bridge（text-input-v3 / Fcitx5）时 |
| --- | --- |
| Runtime + C-ABI | 复用 |
| Panel Protocol | 复用 |
| `auritype-panel` 与渲染回退链 | 复用 |
| 锚点 / 避让 / 字体 | 复用（输入仍为逻辑矩形 + 样式 DTO） |
| IBus Bridge 与 cursor location 采集 | 替换 |

## 11. 跨平台映射

| 平台 | Bridge | 面板宿主 | 绘制 |
| --- | --- | --- | --- |
| Linux | IBus → 远期 text-input-v3 / Fcitx5 | 独立进程 | Vulkan → Skia → Cairo |
| Windows | TSF | 独立轻量进程 | Direct2D |
| macOS | IMK | 独立面板进程 | Core Animation / Core Text |
| Android | IME Service | 同进程 View | Canvas / Vulkan |
| iOS | Keyboard Extension | 扩展内 UIKit | Core Text |

桌面端 MUST 进程隔离；移动端允许同进程，但仍遵守「薄壳 + 协议 DTO + Core 无 UI」。各平台组合期间都不把 preedit 写进宿主文档：Linux 清空 `update_preedit_text`，Windows TSF 不把阅读串写入文档，macOS 不调用 `setMarkedText`，Android、iOS、OpenHarmony 不调用 composing / marked text。拼音只出现在面板 header。

## 12. 坐标基线（开发机，2026-10-10）

会话：GNOME Shell 46.0 Wayland，`experimental-features=[]`，`text-scaling-factor=1.0`，`color-scheme=prefer-dark`，`high-contrast=false`，`Xft.dpi=96`。

显示器（Mutter `layout-mode=2` physical，两屏 scale 1.0）：

| 连接器 | 几何（X11 根 / 逻辑同值） | 工作区 |
| --- | --- | --- |
| HDMI-1（主） | 1920×1080+0+0 | 1920×1048+0+0（顶栏 32） |
| DP-1 | 1366×768+1920+232 | 同几何 |

`focus_in_id` client 名（本机已安装模块字符串 + IBus 约定；scale=1 时 `L` 与 `X` 数值相同）：

| 宿主 | client 示例 | 协议 `coord_space` | 实际上报 | 备注 |
| --- | --- | --- | --- | --- |
| GTK4 原生 Wayland（如 Text Editor） | `gnome-shell` | `L` | 合成器绝对逻辑 | 经 shell 转发 |
| 多数经 shell 的 Wayland GTK | `gnome-shell` | `L` | 合成器绝对逻辑 | |
| Firefox（Wayland 原生 text-input） | `gnome-shell` | `L` | 合成器绝对逻辑 | |
| Firefox（Snap / XWayland + gtk3-im） | `gtk3-im:firefox_*` | `X` | 常为 `R`（relative） | Snap 不在 AT-SPI 树中；无原点时本周期锁定 HUD |
| GTK3 原生 Wayland 终端（如 gnome-terminal） | `gtk3-im:gnome-terminal-server` | 目标为 `X` | 常为 `R`（relative） | 焦点时一次窗口原点 + relative；失败则 HUD |
| GTK3/4 X11 / XWayland | `gtk3-im:<prog>` / `gtk4-im:<id>` / `gtk-im:<prog>` | `X` | X11 根绝对 | |
| Qt（IBus 平台插件） | `QIBusInputContext` | `X` | X11 根绝对 | |
| 传统 XIM | `xim` | `X` | X11 根绝对 | |

无效 caret：`(0,0,0,0)`、负尺寸、超出 X11 `int16`/`uint16` 范围；未换算的相对矩形。PASSWORD/PIN 不显示面板。

## 13. 兼容矩阵（Linux 首期）

| 桌面 | 会话 | Surface | 缩放来源 | 状态 |
| --- | --- | --- | --- | --- |
| GNOME Shell 46 | Wayland | XWayland OR | Mutter physical + `Xft.dpi` | 开发机验证（双屏、热插拔、DPI） |
| GNOME Shell ≥ 47 | Wayland + `xwayland-native-scaling` | XWayland OR | Mutter logical → `X=L×k` | 单测覆盖；待实机 |
| GNOME Shell | X11 | X11 OR | RandR + `Xft.dpi` | 预期可用（与 XWayland 同路径） |
| KDE Plasma | Wayland | layer-shell overlay；探测失败则 XWayland OR | 输出的逻辑几何（无 Mutter、无 `Xft.dpi` 时 scale 为 1） | 协议测试已核对不抢焦点；桌面冒烟待测 |
| UKUI / DDE | Wayland/X11 | X11 OR | RandR + `Xft.dpi` | 冒烟待测 |

打包：`auritype-panel` 安装到 `/usr/libexec/auritype-panel`（`ibus-auritype` 包）。`AURITYPE_PANEL=none` 禁用拉起。

## 14. 已知限制

- GNOME 46 缩放屏（> 100%）上 XWayland 窗口被合成器放大，位置与尺寸正确但文字不清晰；面板回 `Log(code=SCALE_LIMITATION)`。GNOME ≥ 47 启用 `xwayland-native-scaling` 后消除。
- **纯 Wayland + `gtk3-im` 相对光标（如 gnome-terminal）**：窃听 relative；焦点时一次读取顶层窗口原点，经 frame 尺寸匹配显示器后平移到 X11 根坐标。首次 FocusIn 还没有 AT-SPI focus source 时，focus warm 做一次同步冷查找（不再只等 idle sniff），确保首次输入就有 Origin；切应用时旧 source 属于其他 app 则同样冷查找。CaretRoot 在线时，W0 内还会以 16ms 周期重试首次可能失败的 `StageCaret`，不等 300ms 超时落 HUD。若 W0 仍超时并落到窗口降级点，该次 `StageCaret` 已唤醒服务，随后立即用真实 relative caret 再升级一次；这样组合后取消、不提交也能跟到光标，不必等下一次 commit 开新 epoch。组合开始后不再访问 AT-SPI，锚点保持不动。`fake` focus 不得拆掉 IC 窃听。失败则当前显示器 HUD。
- 宿主滚动或窗口移动但不重报 caret 时，本组合的锚点保持原位，下一次组合再捕获。
- HiDPI：面板仍按 Mutter/`Xft.dpi` 选屏 scale 绘制；Bridge 不在相对路径上擅自乘 scale，避免与 AT-SPI 坐标系双重缩放。
- 非 GNOME 环境无 Mutter `DisplayConfig`，scale 由 RandR 与 `Xft.dpi` 推断。
- 首期不支持拖拽候选框；参考点为面板左缘对齐组合起点左缘、默认位于其下方（回答 REQ-1 §11 待确认问题）。
- 工作区放不下而被排版截掉的候选（`PanelLayout::dropped`）只记日志，Bridge 不知道；按序号键仍会选中看不见的候选。根治需要协议把实际可见数回传（例如 `Ack` 增加 `visible`），Bridge 据此收窄本页。
- 面板没有接入 AT-SPI：读屏软件读不到候选列表与当前选中项。


## 15. 面板 UI/UX

特色：沉浸式
材质：高光边缘 + 细噪点 + 深色角落光源（
选中块：蓝紫渐变（对比度 ≥ 4.5:1）+ 深色聚焦光晕
KDE 真模糊 + 自适应透明度
动效：选中项滑动 + 翻页过渡 + 边界阻尼 + 组合光标呼吸，跟随系统动画开关
排版：等宽序号 + 辅助行字距
