---
metadata-version: "1"
title: ADR-0001 自绘候选面板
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

# ADR-0001：禁用 IME 框架候选窗，采用独立自绘候选面板

## 状态

已接受（2026-10-10）。自绘面板仍是唯一候选呈现路径。GNOME Shell 扩展不绘制候选；它只为相对光标提供定位，规则以 [ADR-0006](0006-gnome-panel-service-caret.md) 为准。

## 背景

REQ-1 要求候选框锚定组合起点并在多显示器、高 DPI 下正确避让；REQ-3 要求候选字体可自定义、热更新、跨屏按 DPI 适配。现行 Linux 实现把候选交给 IBus LookupTable，由 IBus 面板或 gnome-shell 绘制：

- 字体、行距、颜色、回退链不受输入法控制；
- 定位与避让策略由面板实现决定，无法保证组合内不跳动、不跨屏；
- 无法实现点选校验、角标与辅助行的统一呈现。

约束：UI 不依赖任何跨平台 UI 框架；直接使用平台原生绘图与窗口 API；UI 与引擎进程隔离，UI 故障不得卡死输入。

GNOME（mutter）不向客户端提供 input-method-v2 弹出面与 wlr-layer-shell，`xdg_toplevel` 无法绝对定位且会获取焦点，纯 Wayland 客户端在 GNOME 上无法实现锚定候选窗。

## 决策

1. 新增独立进程 `auritype-panel`（Rust，`panel/`），只负责显示器模型、定位避让、排版与绘制；Bridge 经 `socketpair(SOCK_SEQPACKET)` 按 [Panel Protocol v1](../../specs/protocols/panel-protocol.md) 推送候选、锚点与样式。
2. Linux Bridge 禁用 IBus LookupTable 与 auxiliary text；自绘面板是唯一候选呈现路径。面板故障时不回退 IBus 候选窗。
3. 首期 Surface 为 XWayland / X11 override-redirect 窗口；Wayland input-popup 与 layer-shell 后端留探测位。
4. 渲染回退链 Vulkan → Skia GL → Cairo；首期仅实现 Cairo（PangoCairo + Fontconfig）。
5. 面板协议对 IME 框架无感，锚点只传逻辑矩形 + scale + 坐标来源；日后替换 Bridge 时面板与协议零改动。
6. Runtime 与 C-ABI 不变：不新增符号，不引入窗口、字体或 GPU 依赖。

## 后果

- 修订 [`repository-layout.md`](../../architecture/repository-layout.md)：`panel/` 为独立 Cargo workspace（L0 呈现可执行体），与 `deps/libauri/` 互不依赖；`deps/libauri/c-abi` 仍是运行时库唯一打包目标。
- 打包新增 `/usr/libexec/auritype-panel`；构建依赖新增 Cairo、Pango、Fontconfig 开发包。
- Bridge 新增面板生命周期、看门狗与协议客户端；Rust 与 Python 两端协议编解码以 golden vectors 保持一致。
- REQ-3 AC-6 首期承诺范围：100% 缩放，以及 mutter 支持 `xwayland-native-scaling`（GNOME ≥ 47）的环境；GNOME 46 缩放屏为已知限制。
- 候选面板随包带上阿里巴巴普惠体 3.0 的两份 TTF（55 Regular 与 55 Regular L3），家族名相同。`family` 留空时先用这个家族，再回退系统 `sans-serif`。源文件在 `panel/data/fonts/`，发布时装到 `/usr/share/auritype/fonts/`（`ibus-auritype`）。面板进程内注册，不改系统字体。
- 两份需求中「仓颉 UI 框架」验收项改为原生面板口径。

## 备选方案

| 方案 | 结论 |
| --- | --- |
| 继续使用 IBus LookupTable，仅调样式 | 字体与定位不可控，不满足 REQ-1/REQ-3 |
| 纯 Wayland 客户端 | GNOME 上无法绝对定位且抢焦点 |
| GNOME Shell 扩展绘制候选 | 拒绝。字体、动效与首字锁定都在自绘面板。扩展只做定位雷达，见 [ADR-0006](0006-gnome-panel-service-caret.md) |
| 跨平台 UI 框架（GTK/Qt/Flutter 等） | 违反「不依赖 UI 框架」约束，体积与延迟不可控 |
| 面板运行在引擎进程内 | UI 故障会拖垮输入，违反进程隔离约束 |
