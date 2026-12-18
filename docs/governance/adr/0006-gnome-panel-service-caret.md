---
metadata-version: "1"
title: ADR-0006 GNOME PanelService 光标换算
kind: adr
authority: normative
lifecycle: accepted
scope:
  - platforms
  - panel
document-role: design-record
accepted-at: "2026-10-17"
status: normative
owner: core
---

# ADR-0006：GNOME 上用 IBus PanelService 与合成器 actor 换算相对光标

## 状态

已接受（2026-10-17）。同日按实现复核修订：不可用的 actor 不发出；Shell 候选窗改为拦住 `_updateVisibility`；`xwayland-native-scaling` 仍走面板已有的 `L → X`；屏外锚点仍由 `place` 收到工作区内。GNOME 46 的 `main.js` 不导出 `ibusManager`，扩展改走 `IBusManager.getIBusManager()`。

本决策是 [ADR-0002](0002-wayland-relative-caret.md) 路径 B 在 GNOME 上的落地，并取代 [ADR-0003](0003-session-anchor-lock.md) 中「扩展只反射 `frame_rect` / `buffer_rect`」那一条。自绘面板、会话锁、HUD 仍然有效。非 GNOME 不加载本扩展；那些桌面的面板 Surface 走合成器提供的 Wayland 协议。

## 背景

自绘面板（[ADR-0001](0001-native-candidate-panel.md)）在 GNOME Wayland 上用 XWayland override-redirect 窗口放置自己。GTK4 原生应用（`gtk4-im:gnome-text-editor`）只发 `SetCursorLocationRelative`，AT-SPI 的 `SCREEN` 原点经常是 `(0,0)`，窗口在同一块屏内移动后面板停在编辑器刚打开的位置。

在 GNOME 46 / Mutter 14 上核对过的事实：

1. `gnome-text-editor` 不走 `zwp_text_input_v3`。`Main.inputMethod` 的 `cursor-location-changed` 对这条客户不发出。该信号一旦发出，矩形已经是舞台坐标。
2. Shell 候选窗 `ibusCandidatePopup` 听的是 IBus 管理器 `_panelService` 的 `set-cursor-location-relative`。换算是焦点窗口合成器 actor 的位置相加：`window.x + x`，`window.y + y`。`window` 来自 `focus_window.get_compositor_private()`。`actor.x` / `actor.y` 是相对父级 `MetaWindowGroup` 的位置。桌面状态下该组在舞台原点、缩放为 1，因此等于舞台坐标。工作区切换动画平移的是克隆容器（克隆坐标为 `actor.x - monitor.x`），不改 `actor.x`。分屏贴靠把 `actor.x` 设成目标 buffer rect，滑行量在 `translation_x` / `translation_y`，不在 `actor.x` 里。
3. GTK 的相对矩形已经包含 `gtk_native_get_surface_transform`（表面内部的阴影和标题栏）。actor 原点是这块表面在舞台上的位置。再加 `get_frame_rect()` 会把框的偏移算第二次，面板离光标过远。
4. `Clutter.InputMethod` 没有组合开始或结束信号。PanelService 有 `show-preedit-text`、`update-preedit-text`、`hide-preedit-text`。Auritype 每个进程只发一次空的、不可见的 `update-preedit-text`，再 `hide-preedit-text`。拼音画在自绘面板 header，不靠这些信号显示。
5. 同一组预编辑信号会把 Shell 自带候选窗打开。它的显示条件是预编辑、辅助文本或候选区任一可见。
6. 面板进程已经能用 `ConfigureWindow` 把自己放到 X11 根坐标。普通 Wayland `xdg_toplevel` 不能自定位，还会抢走键盘焦点。GNOME 46 没有 layer-shell。`move_frame` 因此不作为面板的移动方式。
7. GNOME 46 默认未启用 `xwayland-native-scaling`，舞台坐标与 X11 根坐标相同（`X == L`）。该实验项从 GNOME 44 起可由 `org.gnome.mutter experimental-features` 打开；打开后 XWayland 使用整数倍率，`X = L × k`。`CaretRoot` 仍报 `L`。倍率由面板已有的 `logical_to_x` 按 Mutter 逻辑布局与 X11 显示器宽度的比值确定。扩展和 Bridge 不读取这个 gsettings 键。

滚动后的 `GtkTextView` 可能报出超出表面的 `relY`，包括很大的负数。Shell 候选窗会把这个值原样加上。扩展同样不把 `relX` / `relY` 夹进窗口。面板 `place` 已把落在所有屏外的锚点收到最近一台显示器的工作区边缘，面板矩形留在该工作区内。会话锁锁定的是锚点；窗口不会因此停在屏外。不在 `L → X` 上再夹一次。

## 决策

### 面板与状态机留在原处

1. 候选仍只由 `auritype-panel` 绘制。扩展不创建 St/Clutter 候选窗，不调用 `move_frame`，不接管面板的显示与隐藏。
2. 会话锁仍按 ADR-0003：一个组合周期的第一份 `quality=0` 根锚点锁定，之后的光标与原点更新不移动面板。
3. 总线名不存在时（扩展未加载，或 PanelService 尚未就绪），相对光标走 AT-SPI；失败则 `quality=2` HUD。总线名存在时，不得用 AT-SPI 发出这份 `quality=0`。该次组合的 `CaretRoot` 还没到，就按下面的 Bridge 规则等待，超时才 HUD。

### 扩展

扩展仍是 `auritype-window-origin@auritype`。`shell-version` 为 45–51（ESM；已对过 45–51.1 的 `ibusManager.js` 与 `ibusCandidatePopup.js`）。它在 Shell 进程内运行，启用时占用下面的总线名。运行时按能力取 IBus 管理器、PanelService 和候选弹窗入口，不按 Shell 版本号分支。取不到管理器时仍导出 `StageCaret`，只跳过 PanelService 附着。D-Bus 导出失败则不占用总线名，引擎走 AT-SPI / HUD。

GNOME 45–51 的 `js/ui/main.js` 都不导出 `ibusManager`。IBus 管理器是 `IBusManager.getIBusManager()` 返回的单例；`Main.ibusManager` 只作探测回退。候选窗、PanelService、当前引擎名和 `ready` 都在这个对象上，字段名先认下划线私有再认公开名。48+ 若焦点窗口提供 `protocol_to_stage_rect` 与 `get_resource_scale`，相对光标与 `StageCaret` 走同一换算；老版本退回 `actor.x + relX`。`GetHealth` 给 `auri-doctor` 报出 `manager`、`panel`、`popup`、当前引擎、代次和最后一条异常。

`_panelService` 在 IBus 连上之后才创建，断开时销毁并新建。扩展不得只在 `enable()` 读取一次。`enable()` 以及该单例的 `ready` 信号上都要附着；对象换成新的，先卸掉旧信号再连。`enable()` 时还是 `null`，就等到 `ready`。不监听 `Main.inputMethod`。

| 信号 | 动作 |
| --- | --- |
| `set-cursor-location-relative(x, y, w, h)` | 记下这份相对矩形。见下方状态机 |
| `set-cursor-location` | 忽略。绝对光标仍由引擎的 `do_set_cursor_location` 处理，禁止再加 actor 位置 |
| `show-preedit-text` | 若当前为 Idle，进入 Composing |
| `update-preedit-text(text, cursor, visible)` | `visible == true` 且当前为 Idle 时进入 Composing；`visible == false` 时回到 Idle |
| `hide-preedit-text` | 回到 Idle |

宿主不再画 preedit，引擎发送的是 `visible == false`。CaretRoot 的预编辑闸门因此不打开。切回恢复：Bridge W0 在现成相对光标失败后调用 `RestoreLastCaret`，**只读** `lastCarets`（`stable_sequence`）换算并同步返回舞台矩形——不驱动扩展 `caretMachine` 相位、不发 `CaretRoot` 信号（避免 `call_sync` 重入）。`caretMachine` 仍只服务 PanelService 相对/可见 preedit 冷路径。无记忆则仍走绝对光标、AT-SPI 或 HUD。

只在当前引擎名以 `auritype-` 开头时处理上表（`auritype-pinyin`、`auritype-wubi`）。其他引擎不改信号、不关 Shell 候选窗。引擎名读该单例的 `_currentEngineName`。

### 换算

```text
actor = global.display.focus_window.get_compositor_private()
root  = (round(actor.x + relX), round(actor.y + relY), relW, relH)
```

GNOME 46 把多块显示器拼在同一个舞台里。副屏窗口的 `actor.x` / `actor.y` 已经是全局位置，跨屏不再按单台显示器重算原点。

下列情况这次不发送，阶段回到 Composing，代次保留。下一份相对光标在 actor 可用时发出同一代次：

- `focus_window` 或 `actor` 缺失
- `actor` 已销毁
- `focus_window.is_hidden()` 为真（Mutter 的 hidden：已隐藏、最小化，或不在当前工作区）
- `actor.mapped === false`（尚未映射时 `actor.x` 可能仍是 0）

窗口真实位于舞台原点时 `mapped` 为真，坐标 0 可以发出。禁止使用：

- `win.get_frame_rect()`、`get_buffer_rect()` 作为本锚点的原点
- `apply_relative_transform_to_point`
- `translation_x` / `translation_y`（贴靠动画的滑行量；加进换算会把会话锁钉在滑到一半的位置）
- 显示器原点的第二次相加
- 按窗口宽高夹紧 `relX` / `relY`

结果是 Mutter 舞台坐标，协议坐标空间为 `L`。面板按已有的 `L → X` 规则放置。不因为客户名是 `gtk4-im` 就把这份舞台坐标标成 `X`。启用 `xwayland-native-scaling` 时也不在扩展里改坐标空间。

### 一次发送

```text
Idle --预编辑变为可见--> Composing --发出第一份 root--> Emitted
Emitted --预编辑隐藏或 visible=false--> Idle
Composing --预编辑隐藏或 visible=false--> Idle

Idle:
  相对光标只暂存，不发送
Composing:
  进入时若已有暂存，立刻发送并进入 Emitted
  否则等待下一份相对光标，发送那一份并进入 Emitted
Emitted:
  后续相对光标只更新暂存，不发送
回到 Idle:
  发送带本代次的 CaretRootClear
  保留暂存，供下一次组合在预编辑先到时使用
焦点切换:
  丢掉暂存，代次作废，并发送 CaretRootClear
```

从 Idle 进入 Composing 时把代次加一。这一笔的 `CaretRoot` 和随后的 `CaretRootClear` 都带这个代次。actor 不可用而没发出去时，代次不加第二次，阶段回到 Composing。

预编辑通知常常早于本击键的光标。Composing 且尚未发送时，第一份相对光标必须发出。已经发送之后，拼音变长不得再发。组合进行中后到的光标仍写入暂存，否则提交后的插入点会在隐藏时丢失，下一笔只能锚到上一笔的起点。

### 总线

扩展拥有 `com.auritype.CaretRoot`，对象路径 `/com/auritype/CaretRoot`。

```text
method StageCaret(x: int32, y: int32, width: int32, height: int32, flags: uint32)
  -> (x: int32, y: int32, width: int32, height: int32)
method GetHealth()
  -> (bus_owned: bool, manager_present: bool, panel_attached: bool, popup_wrapped: bool,
      engine_name: string, generation: uint32, last_error: string)
signal CaretRoot(generation: uint32, x: int32, y: int32, w: int32, h: int32)
signal CaretRootClear(generation: uint32)
```

每个预编辑可见周期最多一条 `CaretRoot`。`w`、`h` 沿用相对矩形的宽高。`generation` 从 1 起，进入新的 Composing 时加一，焦点切换后作废。

`org.auritype.WindowOrigin.GetFocusedFrame` 退出放置路径。实现删除对它的调用，以及据此记下的窗口尺寸和 `clamp_relative_caret`。不要把它叠在 `CaretRoot` 上。

### Bridge

1. 监视该总线名。有 owner 时，`RelativeSurface` 的根锚点来自 Shell 的 `StageCaret`：Bridge 把已经窃听来的相对矩形交回去，扩展用上面的公式加上焦点窗口 actor 后返回舞台坐标。推送的 `CaretRoot` 只作这次调用失败时的后备。不得再加 AT-SPI 原点、Shell frame，也不得先用 AT-SPI 结果发出 `quality=0`。这条覆盖 ADR-0003 里「锚点 = 原点 + 相对光标」的公式。`gnome-shell` 客户的绝对矩形若已经落在焦点窗口里，原样当作舞台坐标；落在窗口外且窗口是 Wayland 客户时，同样加上 actor，避免面板留在另一块屏。
2. `CaretRoot` 缓存在 Bridge。缓存已在时，组合的第一次呈现发 `SetAnchor(quality=0, coord_space=L)`，然后按 ADR-0003 锁定。
3. 有 owner 且缓存还空时，第一次显示停在等待里，直到本代次的 `CaretRoot` 到达或超时。等待期间不发 `quality=2`，也不读 AT-SPI，避免面板先出现在屏幕 2/3 处或锁在 `(0,0)` 再跳到光标。这次等待的下限是 300ms。AT-SPI 路径上的 80ms 盖不住「预编辑到 Shell、GTK 再补相对光标、`CaretRoot` 回到 Bridge」这一趟，不得拿来做这次等待。超时才按 ADR-0003 发 HUD。焦点 actor 可用时，这一次超时改为 `quality=3` 的窗口表面内缩点，不发指针 HUD，也不锁定。已经发出的 HUD 或 `quality=3` 若随后等到本代次的 `CaretRoot`，或等到一份能由 `StageCaret` 换成舞台坐标的相对光标，允许升级为 `quality=0` 一次，然后锁定。`StageCaret` 失败不消耗这一次，也不得改用缓存里更早的 `CaretRoot`。已经锁定的 `quality=0` 不被后来的光标挪动。无总线名时，迟到的相对光标不得靠这次调用升级，超时仍是指针 HUD。
4. `CaretRootClear(generation)` 只丢掉同一代次的缓存。上一笔的清除晚到时，不得擦掉已经在等的新代次。焦点切换丢掉全部代次。引擎侧组合结束同样按代次丢缓存，不得无代次地清空。扩展侧的相对光标暂存只在焦点切换时丢掉。
5. 面板的显示与隐藏仍只走 Panel Protocol。扩展不直接对面板进程发移动或关闭。

### Shell 自带候选窗

GNOME 46 里 `CandidatePopup.setPanelService` 先连上 PanelService，`IBusManager` 随后才发 `ready`。扩展在 `ready` 上附着，同一信号里晚于弹窗的 `_updateVisibility`。处理函数末尾的 `close()` 只能关上这一次已经 `open()` 的弹窗。

Auritype 为当前引擎时，扩展替换该实例的 `_updateVisibility`：调用 `close()` 后返回，不执行原来的 `open()`。引擎名仍读 `_currentEngineName`，只匹配 `auritype-` 前缀。其他引擎走原来的函数。禁用扩展时把方法放回去。不断开 PanelService 上已有的处理函数。GNOME 46 的入口是 `_updateVisibility`，没有 `_update`。

`update-auxiliary-text` 与 `update-lookup-table` 也会进入 `_updateVisibility`。当前引擎不发送这两条；压制不依赖这一点。

Bridge 继续不调用 `update_lookup_table` / `show_lookup_table`（ADR-0001）。

### 非 GNOME

KDE、wlroots 以及其他合成器不加载本扩展，也不实现一套 Shell 雷达。`gtk4-im` 在那些桌面上同样可能只发 `SetCursorLocationRelative`，但这不是把 Mutter actor 加法搬过去的理由。

面板 Surface 仍按 [ADR-0001](0001-native-candidate-panel.md) 的探测链：Wayland input-popup、Wayland layer-shell、然后才是 X11。非 GNOME 要适配的是这条链上的 Wayland 协议。

1. `zwp_input_popup_surface_v2` 必须和输入法在同一个 `wl_client`。独立面板进程创建不了它，探测失败是预期结果，不得为了它把面板并回引擎进程。
2. 非 GNOME 上落地的协议是 `zwlr_layer_shell_v1`（KDE 与 wlroots 提供，GNOME 46 不提供）。Surface 为 overlay，不接收键盘焦点，用锚点与边距把窗口放到根坐标。放置仍由面板自己的 `present` 完成。字体、绘制和会话锁不变。
3. 这些桌面上没有 `CaretRoot`。相对光标的根坐标继续走 AT-SPI；失败则 HUD。layer-shell 解决的是窗口能绝对定位且不抢焦点，不代替缺了的光标原点。
4. 两条 Wayland 探测都失败时，保持现有 XWayland override-redirect。

## 后果

- 工单分解见 实施计划。该文件不改变本决策。
- GNOME 的实现落在 `bridge/gnome-shell/auritype-window-origin@auritype/` 与 Linux Bridge 的锚点路径。`place`、字体和 GNOME 上的 XWayland 表面不改。
- 非 GNOME 的 `zwlr_layer_shell_v1` 落在已有的 layer-shell 探测位。这次不实现 `zwp_input_popup_surface_v2`。
- 扩展由自己的 uuid 启用。不把脚本挂进 `kimpanel@kde.org`，也不依赖该扩展已有的 `windowOrigin.js` 钩子。
- GNOME 46 不重新加载已导入的扩展脚本。行为变更在下一次登录后生效。实现阶段不得为了加载脚本而注销会话。
- 修订 [`ui-native-panel.md`](../../architecture/ui-native-panel.md) §5–§6：GNOME 上 `RelativeSurface` 的旁路源改为本总线；AT-SPI 降为该源不可用时的回退。
- 单测覆盖：光标先到、预编辑先到、发送后的第二份光标不移动面板但更新暂存、隐藏后保留暂存、焦点切换才清除暂存、无总线名时仍走 AT-SPI、有总线名且缓存为空时等待期间不读 AT-SPI 也不发 HUD、这次等待下限 300ms、`CaretRoot` 以 `L` 进入锁定且第二次不移动、旧代次的 `CaretRootClear` 不擦掉新代次、已经发出的 HUD 只允许被同一代次的 `CaretRoot` 或一份 `StageCaret` 成功的相对光标升级一次、失败不消耗、无总线名时不升级、`_panelService` 晚到或重建后仍能附着、actor 不可用时不发送且阶段回到 Composing、同一代次的下一份相对光标仍会发送。
- 实机验收：文本编辑器在主屏内移动后，下一次组合的面板出现在组合起点；移到另一块屏同样如此；组合内部面板不跟随光标；Shell 不另开候选窗。另加一项：用 `ibus restart` 重载引擎后不重新登录，下一笔组合的面板仍在组合起点（扩展从 `ready(true)` 重新接到新建的 `_panelService`）。贴靠动画进行中起笔不作为失败条件：`actor.x` 已是目标位置。
- **会话安全（工业约束）**：GNOME Wayland 上 `ibus restart` / 重启 `org.freedesktop.IBus.session.GNOME` 会走 `IBusManager._clear()`：先 `PanelService.destroy()`，再 `emit('ready', false)`。destroy 同步栈里 CandidatePopup 仍可能调用 `_updateVisibility`。扩展若在此时 `close()` 候选窗，会在已 dispose 的 IBus 对象上 `g_object_ref` → gnome-shell SIGSEGV → 整桌面退出、未保存文档丢失。对策：`destroy` hook 立刻 `ibusReady=false`；`ready(false)` 只做 offline/detach；仅 `ready(true)` 再附着；`shouldSuppressBuiltin` 在 offline 时禁止 suppress/close。该约束落在扩展自身（提交 `6098e19`），因此重载引擎走标准的 `ibus restart` 即可，不需要额外的免杀 daemon 工具。

## 备选方案

| 方案 | 结论 |
| --- | --- |
| 继续用 `get_frame_rect()` 当原点 | 拒绝。与 GTK 相对坐标叠加后面板偏离光标 |
| 听 `cursor-location-changed` 或 text-input-v3 | 拒绝。`gtk4-im` 不走这条通道 |
| `apply_relative_transform_to_point` | 拒绝。Shell 候选窗使用 actor 位置相加；矩阵在缩放不为 1 时会岔开 |
| 扩展绘制候选，或 `move_frame` 挪一个普通 Wayland 窗口 | 拒绝。丢失自绘字体与界面；普通顶层窗口抢焦点 |
| 每份相对光标都发给面板，只靠会话锁丢弃 | 拒绝。AT-SPI 的错误原点会先锁定，正确坐标进不来 |
| 按窗口高度夹紧超出表面的 `relY` | 不在本决策内。与 Shell 候选窗保持同一份原始相对矩形。屏外可见性由面板 `place` 负责 |
| 在 Bridge 的 `L → X` 上再夹一次屏幕 | 拒绝。`place` 已把屏外锚点收到最近工作区，再夹会改掉锁定前的锚点 |
| 读取 `xwayland-native-scaling` 这个 gsettings 键 | 拒绝。与面板按显示器宽度算出的 `logical_to_x` 形成第二份倍率 |
| 换算时加上 `translation_x` / `translation_y` | 拒绝。贴靠动画期间会把会话锁钉在滑行中的视觉位置 |
| 替换 `CandidatePopup._update` | 拒绝。GNOME 46 没有这个方法。入口是 `_updateVisibility` |
| 非 GNOME 也做 Shell 扩展 | 拒绝。那些合成器没有这份 PanelService。Surface 用 `zwlr_layer_shell_v1`，光标仍走 AT-SPI |
