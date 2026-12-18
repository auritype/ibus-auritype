---
metadata-version: "1"
title: ADR-0002 Wayland 相对光标与锚点解析
kind: adr
authority: normative
lifecycle: accepted
scope:
  - platforms
  - panel
document-role: design-record
accepted-at: "2026-10-10"
status: normative
owner: core
---

# ADR-0002：Wayland 相对光标不得直接当作根坐标；旁路几何换算与非居中兜底

## 状态

已接受（2026-10-10）。组合期内轮询原点并平移锚点（P3），以及「指针附近 / 右下安全区」降级，由 [ADR-0003](0003-session-anchor-lock.md) 取代。GNOME 上的路径 B 由 [ADR-0006](0006-gnome-panel-service-caret.md) 落地。相对坐标不得当作根坐标这一条仍然有效。

## 背景

自绘面板（[ADR-0001](0001-native-candidate-panel.md)）首期 Surface 为 XWayland / X11 override-redirect，定位依赖**全局根坐标**（合成器逻辑 `L` 或 X11 根 `X`）。

实机证据（GNOME Wayland，`gtk3-im:gnome-terminal-server`）：

1. 原生 Wayland GTK3/VTE 经 `im-ibus` 上报 `SetCursorLocationRelative`（相对 Surface 的逻辑矩形），常不发绝对 `SetCursorLocation`。
2. Bridge 仅实现引擎侧 `do_set_cursor_location`；`IBus.Engine` 无相对光标 vfunc。相对路径通常经 InputContext 交给系统 panel，自绘面板禁用 LookupTable 后该路径断掉。
3. Present 时 `_caret` 为空 → `QUALITY_NONE` → 旧实现按**工作区中心**放置，表现为「候选框不跟光标」（P0 已改为指针/安全区）。
4. 纯 Wayland 客户端在 X11 侧**没有**对应 XID；独立面板进程在 Wayland 沙箱下**无法**跨进程读取其他客户端的窗口绝对几何。因此「相对矩形 + 窗根偏移」在无特权几何源时**不可行**。

附加风险：相对矩形通常是 Surface **逻辑**坐标，与 XWayland 面板的 scale 混用会偏斜；窗口移动时相对坐标不变、不会重报，仅靠缓存推算会产生幽灵锚点。

## 决策

### 硬约束

1. Bridge MUST 区分坐标空间：`None` | `AbsoluteRoot`（含协议现有 `L`/`X`）| `RelativeSurface`。
2. `space == RelativeSurface` 时 MUST NOT 把 `rect.x/y` 直接写入以根坐标为基准的 `SetAnchor`（禁止贴到屏幕原点伪锚点）。
3. 「相对矩形 + 自行猜测窗根偏移」而无 AT-SPI / Shell / 合成器等几何源时，视为**不可行路径**，不得进入实现。

### 分阶段落地

| 阶段 | 内容 |
| --- | --- |
| **P0** | 状态机与协议语义：缓存相对 caret 并标记 `RelativeSurface`；focus 清空；绝对/相对互斥以最新有效上报为准；禁止非法混合。 |
| **P1** | 入口：IBus 故意不把相对光标交给 Engine；在 IBus 私有总线窃听 `InputContext.SetCursorLocationRelative`（`eavesdrop`），按 `focus_in_id` 的 IC 路径投递 `set_caret_relative`。AddMatch 失败则记日志并降级。 |
| **P2** | 换算：**A** AT-SPI 聚焦控件 `get_extents(SCREEN)` + 相对 caret → 根坐标（按 `focus` client 名匹配应用，短 TTL 缓存原点）；**B** GNOME 上由 [ADR-0006](0006-gnome-panel-service-caret.md) 提供舞台坐标，A 降为该源不可用时的回退；**C** 失败则优雅降级。换算结果以协议 `L`/`X` 发 `SetAnchor(quality=0)`。 |
| **P3** | HiDPI / 坐标空间：Wayland 上 AT-SPI `SCREEN` 按合成器逻辑坐标发 `coord_space=L`，由面板 `logical_to_x` 换算（flip/clamp 仍在 `place`）。窗口移动无新 relative 时：可见期间轮询刷新 AT-SPI 原点并重发同 `epoch` 的 `SetAnchor`；原点丢失则降级 `quality=2`。 |
| **P∞** | 长期：面板原生化（`zwp_input_method_v2` / input-popup、或 layer-shell 等合成器认可的 Input Panel），由合成器贴 Surface，取消跨进程根坐标换算。与 ADR-0001 Surface 探测链一致。 |

### 优雅降级（替代工作区居中）

当仅有 `RelativeSurface` 且旁路几何不可用时：

1. **禁止**将「无可用根锚点」默认放到**工作区中心**（遮挡终端正文，体验最差）。
2. 优先：吸附当前指针附近的有效工作区位置。
3. 次选：当前 monitor 边缘安全区 / 输入法托盘上方等不挡主内容的位置。
4. 以 `quality=2`（无可用组合锚点）或等价语义上报；面板可半透明/收拢。线格式字段名可不变，**放置策略**按本 ADR 修订（见 [`panel-protocol.md`](../../specs/protocols/panel-protocol.md) 与 [`ui-native-panel.md`](../../architecture/ui-native-panel.md)）。

`GDK_BACKEND=x11` 等强制 X11 仅为用户侧权宜，不作正式修复路径。

## 后果

- 修订 [`ui-native-panel.md`](../../architecture/ui-native-panel.md) §5–§6、§12、§14：相对空间、换算链、非居中兜底、终端已知缺口。
- 修订 [`panel-protocol.md`](../../specs/protocols/panel-protocol.md)：`quality=2` 的放置语义改为「无根锚点时的优雅降级」，不再规范为工作区中心。
- Bridge 实现前须验收：相对入口是否可达；AT-SPI 对 VTE/终端控件 extents 是否可用；辅助功能关闭时的可观测失败。
- 验证矩阵至少覆盖：纯 Wayland 终端贴合；多屏不同 scale；滚屏刷新；关 AT-SPI 非居中回退；纯 X11 / `gnome-shell` 绝对路径无回归。

## 备选方案

| 方案 | 结论 |
| --- | --- |
| 相对坐标直接当根坐标 | 禁止；易贴 `(0,0)` |
| 相对 + 无特权窗几何猜根偏移 | 纯 Wayland 不可行 |
| 仅恢复 IBus LookupTable | 违反 ADR-0001；字体/定位失控 |
| 立即全面改 Wayland 原生 panel | 长期正确，GNOME 上仍受 input-popup 可用性约束；短期以 P0–P2 缓解终端缺口 |
| 仅 GNOME Shell 扩展定位 | GNOME 上由 ADR-0006 实现路径 B；扩展缺失时仍回退 AT-SPI，不作为所有桌面的唯一依赖 |
