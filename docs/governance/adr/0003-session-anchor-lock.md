---
metadata-version: "1"
title: ADR-0003 会话锚点锁定与自绘 HUD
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

# ADR-0003：组合期内锁定锚点；无原点时用自绘 HUD

## 状态

已接受（2026-10-10）。会话锁与 HUD 仍然有效。GNOME 上 `RelativeSurface` 的根坐标、以及「有 `CaretRoot` 总线名时不得再加 AT-SPI 原点」以 [ADR-0006](0006-gnome-panel-service-caret.md) 为准。扩展反射 `frame_rect` / `buffer_rect` 的要求作废。

## 背景

[ADR-0001](0001-native-candidate-panel.md) 的自绘面板不再是过渡方案。系统候选窗做不到两件事：

1. GNOME Shell 的 St/Clutter 只能用桌面字体栈。CJK 扩展区、异体、方言注音和专业字库会变成豆腐块。自绘面板的 HarfBuzz/FreeType 回退链是字形完整性的唯一路径。
2. IBus / Wayland 的默认跟随是每输入一个字符就重定位一次。长拼音、光标横移和行尾折行会造成逐字爬行和上下横跳。

因此不得把绘制交回 LookupTable 或 Shell UI。

原点获取也受此约束。候选框在一次组合里不跟随光标。GNOME 上相对光标的根坐标来自 ADR-0006 的 `CaretRoot`，不再把 AT-SPI 原点加到相对矩形上。`CaretRoot` 总线名不存在时，才在焦点变化时做一次顶层窗口 `getExtents(SCREEN)`，组合期间为零次调用。Snap Firefox 不在辅助功能树里时，这条回退失败，面板改走 HUD，而不是右下角安全区，也不是跟着指针走。

## 决策

### 会话锁

一次组合从面板隐藏变为可见开始，到提交或取消结束。

```text
Idle --第 1 个有效锚点--> Composing_Locked --提交或取消--> Idle

Composing_Locked:
  有 com.auritype.CaretRoot 总线名:
    Anchor = CaretRoot（舞台坐标 L）
    不得再加 AT-SPI 原点或 frame rect
  否则:
    Anchor = SurfaceOrigin + SurfaceRelative（或绝对根 caret）
  之后的击键只更新候选和尺寸
  不得刷新锚点坐标
```

- `CaretRoot` 总线名不存在时：尚无根锚点就发一次 `quality=2`。同一周期不重复发送。绝对根坐标或「原点 + 相对光标」随后到达时，允许升级为 `quality=0` 一次，然后锁定。
- 总线名存在时：第一次显示按 ADR-0006 在 W0 内等待 `CaretRoot`，等待期间不发 `quality=2`。超时才 HUD。已经发出的 HUD 仍允许被随后的 `CaretRoot`，或一份 `StageCaret` 成功的相对光标，升级一次，然后锁定。`StageCaret` 失败不消耗这一次。无总线名时不走这条升级。
- 锁定之后，光标右移、窗口平移、迟到的原点都不重发 `SetAnchor`。
- 右边缘超出当前屏幕时，由面板 `place` 做一次向左夹紧或改到锚点上方。这是尺寸变化触发的，不是每个字符触发的。

### 原点

- GNOME 上、`com.auritype.CaretRoot` 有 owner 时，`RelativeSurface` 的根坐标就是这份 `CaretRoot`。不读 `getExtents(SCREEN)`，不加窗口框。
- 该总线名不存在时：焦点进入读取顶层窗口 `getExtents(SCREEN)`，缓存到本次焦点结束。击键路径只做加法。
- 不遍历控件树，组合期间不轮询。
- Snap Firefox 不在 AT-SPI 桌面树中。这是采样结果，不是再去遍历的理由。扩展不反射 `frame_rect` / `buffer_rect`。

### HUD

`quality=2` 时，面板在指针所在显示器（没有指针则主屏）的工作区上取一点：水平居中，自上而下 2/3。该点在本 `epoch` 第一次降级时写入，之后的重绘不再读取指针。字体栈与组合起点模式相同。

CaretRoot 在线且焦点窗口 actor 可用时，超时不发 `quality=2`。Bridge 把 actor 原点加上固定表面内缩，经 `StageCaret` 换成舞台坐标，以 `quality=3` 发出。这个点在窗口里，不是插入符，不锁定。同一 epoch 内随后一份成功的 `StageCaret` 仍可升级为 `quality=0` 一次。actor 不可用时才发 `quality=2`。

## 后果

- 取代 ADR-0002 的 P3 轮询跟随，以及「指针附近 / 右下安全区」放置。
- [`panel-protocol.md`](../../specs/protocols/panel-protocol.md) 的 `quality=2` 与 [`ui-native-panel.md`](../../architecture/ui-native-panel.md) §6.1 按本决策描述。
- `quality=3` 只表示焦点窗口内的降级点。它不占用组合锁。指针 HUD 仍只由 `quality=2` 表示。

## 备选方案

| 方案 | 结论 |
| --- | --- |
| 交回系统 LookupTable | 拒绝。字形和抗抖都做不到 |
| 击键期间持续 AT-SPI | 拒绝。会话锁使它没有收益，且有延迟和 Shell 崩溃风险 |
| 右下角安全区或吸附指针 | 拒绝。安全区像定位失败；吸附指针本身会晃 |
| 独立面板创建 `zwp_input_popup_surface_v2` | 不可行。该表面必须与输入法在同一个 `wl_client` |
