import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import * as IBusManager from 'resource:///org/gnome/shell/misc/ibusManager.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {
    actorUsable,
    clampGeneration,
    clampRect,
    createMachine,
    frameOffset,
    fromFrameOffset,
    lookupLastCaret,
    onFocusOut,
    onHidePreedit,
    onPreedit,
    onRelative,
    onSendSkipped,
    rememberPerWindow,
    seedPreedit,
    shellCursorRect,
    stageRect,
} from './caretMachine.js';
import {
    candidatePopup,
    closePopup,
    createHealth,
    engineName as readEngineName,
    panelAttachAction,
    panelDetachAction,
    managerReadyAction,
    panelIsUsable,
    panelService,
    releaseHandlers,
    resolveManager,
    restoreVisibility,
    shouldSuppressBuiltin,
    snapshotHealth,
    wrapDestroy,
    wrapVisibility,
} from './shellIbus.js';

const IFACE = `<node>
  <interface name="com.auritype.CaretRoot">
    <method name="StageCaret">
      <arg type="i" direction="in" name="x"/>
      <arg type="i" direction="in" name="y"/>
      <arg type="i" direction="in" name="width"/>
      <arg type="i" direction="in" name="height"/>
      <arg type="u" direction="in" name="flags"/>
      <arg type="i" direction="out" name="x"/>
      <arg type="i" direction="out" name="y"/>
      <arg type="i" direction="out" name="width"/>
      <arg type="i" direction="out" name="height"/>
    </method>
    <method name="GetHealth">
      <arg type="b" direction="out" name="bus_owned"/>
      <arg type="b" direction="out" name="manager_present"/>
      <arg type="b" direction="out" name="panel_attached"/>
      <arg type="b" direction="out" name="popup_wrapped"/>
      <arg type="s" direction="out" name="engine_name"/>
      <arg type="u" direction="out" name="generation"/>
      <arg type="s" direction="out" name="last_error"/>
    </method>
    <method name="RestoreLastCaret">
      <arg type="b" direction="out" name="ok"/>
      <arg type="u" direction="out" name="generation"/>
      <arg type="i" direction="out" name="x"/>
      <arg type="i" direction="out" name="y"/>
      <arg type="i" direction="out" name="width"/>
      <arg type="i" direction="out" name="height"/>
    </method>
    <signal name="CaretRoot">
      <arg type="u" name="generation"/>
      <arg type="i" name="x"/>
      <arg type="i" name="y"/>
      <arg type="i" name="width"/>
      <arg type="i" name="height"/>
    </signal>
    <signal name="CaretRootClear">
      <arg type="u" name="generation"/>
    </signal>
  </interface>
</node>`;

// flags bit0：调用方的矩形已经可能是舞台坐标。只有它落在焦点窗口外、
// 且该窗口是 Wayland 客户时，才加上 actor 原点。bit0 为 0 时矩形是表面相对坐标，必须加。
const STAGE_MAY_BE_GLOBAL = 1;
const DEBUG = GLib.getenv('AURITYPE_CARET_DEBUG') === '1';

let impl = null;
let owner = 0;
let machine = null;
// ── 数据生命周期（扩展进程）──────────────────────────────────────────
// lastCarets: 每窗口最后相对光标；键=stable_sequence；写=StageCaret/相对信号；
//             读=RestoreLastCaret（Bridge 切回）；清=disable/removeCaretRoot / LRU。
// machine:    PanelService 组合发射 FSM（相对/可见 preedit）；与 RestoreLastCaret 无关。
// _cache 在 Bridge：见 caret_root.py；focus token 只清 Bridge，不清 lastCarets。
// lastStageCarets: 每窗口最后舞台绝对光标（Shell 转发的 Wayland text-input，如 Electron），
//             存窗口框偏移；只供 RestoreLastCaret 在 lastCarets 未命中时用。IBus 重启后
//             Shell 不补发光标，宿主光标不动就不再上报，靠它接住首次组合。
// textInputCaret: Clutter `cursor-location-changed` 的最新一份（含当时的窗口）。与 IBus
//             是否连着无关；Shell 的 `_cursorRect` 在 IBus 断开期间不更新（如在终端里
//             `ibus restart` 回车后的新提示符），这份能接住。清=disable/removeCaretRoot。
const lastCarets = new Map();
const lastStageCarets = new Map();
const LAST_CARETS_MAX = 16;
let textInputCaret = null;
let textInputCaretId = 0;
let attached = null;
let attachedIds = [];
// destroy() 已经开始的那份 PanelService。此后只许做引用比较，不许再调用它。
let condemned = null;
let watchedManager = null;
let managerReadyId = 0;
let wrappedPopup = null;
// IBus 面板是否处于可用世代。destroy/_clear 一开始就置 false，避免候选窗
// 包装在 dispose 同步栈里 close() 导致 gnome-shell SIGSEGV。
let ibusReady = false;
let health = createHealth();

function noteError(err) {
    health.lastError = String(err && err.message ? err.message : err);
    logError(err);
}

function ibus() {
    const manager = resolveManager(IBusManager, Main);
    health.managerPresent = Boolean(manager);
    return manager;
}

function engineName() {
    const name = readEngineName(ibus());
    health.engineName = name;
    return name;
}

function auritypeActive() {
    return engineName().startsWith('auritype-');
}

function suppressBuiltinNow() {
    return shouldSuppressBuiltin(ibusReady, auritypeActive());
}

function markIbusOffline() {
    ibusReady = false;
}

function focusedWindow() {
    try {
        return global.display ? global.display.focus_window : null;
    } catch (e) {
        logError(e);
        return null;
    }
}

function focusActor() {
    try {
        const focus = focusedWindow();
        const actor = focus ? focus.get_compositor_private() : null;
        if (!actor)
            return null;
        const destroyed = typeof actor.is_destroyed === 'function' && actor.is_destroyed();
        const hidden = typeof focus.is_hidden === 'function' && focus.is_hidden();
        return {win: focus, actor, destroyed, hidden, mapped: actor.mapped};
    } catch (e) {
        noteError(e);
        return null;
    }
}

function windowContainsPoint(win, x, y) {
    try {
        const frame = win.get_frame_rect();
        return x >= frame.x && y >= frame.y &&
            x < frame.x + frame.width && y < frame.y + frame.height;
    } catch (e) {
        return false;
    }
}

function isWaylandClient(win) {
    try {
        return win.get_client_type() === Meta.WindowClientType.WAYLAND;
    } catch (e) {
        return false;
    }
}

function rememberLastCaret(x, y, w, h) {
    // 排除 w=0 的降级点（WINDOW_FALLBACK 用 (48,72,0,18)）。
    if (!(w > 0))
        return;
    const wid = focusedWindowId();
    if (wid === null) {
        log(`auritype-caret remember SKIP no-wid rect=(${x},${y} ${w}x${h})`);
        return;
    }
    rememberPerWindow(lastCarets, wid, {x, y, w, h}, LAST_CARETS_MAX);
    log(`auritype-caret remember wid=${wid} rect=(${x},${y} ${w}x${h})`);
}

function frameOf(win) {
    try {
        return win ? win.get_frame_rect() : null;
    } catch (e) {
        return null;
    }
}

// Shell 自己的输入框（概览搜索、运行对话框）同名 gnome-shell，光标不属于焦点窗口。
function shellChromeHasKeyFocus() {
    try {
        const focus = global.stage.get_key_focus();
        return focus !== null && focus !== global.stage;
    } catch (e) {
        return true;
    }
}

function rememberStageCaret(win, rect) {
    if (shellChromeHasKeyFocus())
        return;
    const wid = focusedWindowId();
    const offset = frameOffset(frameOf(win), rect);
    if (wid === null || !offset)
        return;
    rememberPerWindow(lastStageCarets, wid, offset, LAST_CARETS_MAX);
    if (DEBUG)
        log(`auritype-caret remember-stage wid=${wid} offset=(${offset.x},${offset.y} ${offset.w}x${offset.h})`);
}

// Bridge 已经有光标矩形，这里只补焦点窗口的舞台原点。
function StageCaret(x, y, w, h, flags) {
    const win = focusedWindow();
    const sample = focusActor();
    const usable = actorUsable(sample);
    const mayBeGlobal = (Number(flags) & STAGE_MAY_BE_GLOBAL) !== 0;
    let add = usable && !mayBeGlobal;
    if (usable && mayBeGlobal && isWaylandClient(win) && !windowContainsPoint(win, x, y))
        add = true;
    if (!usable && !mayBeGlobal)
        throw new Error('no usable focus window');
    // 真实相对光标才记忆；比 panel 信号更可靠。
    if (!mayBeGlobal)
        rememberLastCaret(x, y, w, h);
    const out = add
        ? stageRect(win, sample.actor, {x, y, w, h})
        : {x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h)};
    const rect = clampRect(out);
    if (!rect)
        throw new Error('non-finite caret rect');
    if (mayBeGlobal && usable)
        rememberStageCaret(win, rect);
    if (DEBUG)
        log(`auritype StageCaret (${x},${y}) -> (${rect.x},${rect.y}) add=${add}`);
    return [rect.x, rect.y, rect.w, rect.h];
}

function GetHealth() {
    engineName();
    health.generation = machine ? machine.generation : 0;
    const snap = snapshotHealth(health);
    return [
        snap.busOwned,
        snap.managerPresent,
        snap.panelAttached,
        snap.popupWrapped,
        snap.engineName,
        snap.generation,
        snap.lastError,
    ];
}

// 焦点窗口的舞台光标，按可信度依次取：Shell 输入法记着的 text-input 光标 →
// lastCarets（相对）→ lastStageCarets（窗口框偏移）。
function restoredStageCaret(sample, wid) {
    const frame = frameOf(sample.win);
    const im = Main.inputMethod;
    if (textInputCaret && textInputCaret.wid === wid) {
        const tracked = shellCursorRect(
            {currentFocus: im && im.currentFocus, _cursorRect: textInputCaret.rect}, frame);
        if (tracked)
            return {source: 'text-input', rect: tracked};
    }
    const shell = shellCursorRect(im, frame);
    if (shell)
        return {source: 'shell-cursor', rect: shell};
    const last = lookupLastCaret(lastCarets, wid);
    if (last)
        return {source: 'rect', rect: stageRect(sample.win, sample.actor, last)};
    const lastStage = lookupLastCaret(lastStageCarets, wid);
    if (lastStage && frame)
        return {source: 'frame-offset', rect: fromFrameOffset(frame, lastStage)};
    return null;
}

// Bridge 缺根锚点（W0、打开符号面板）：只读 → 换算 → 同步返回。
// 不改 machine.phase（那是 PanelService FSM）；不发 CaretRoot（避免 call_sync 重入）。
function RestoreLastCaret() {
    if (!auritypeActive()) {
        log('auritype-caret restore SKIP inactive');
        return [false, 0, 0, 0, 0, 0];
    }
    const wid = focusedWindowId();
    const sample = focusActor();
    if (!actorUsable(sample)) {
        log(`auritype-caret restore SKIP no-actor wid=${wid}`);
        return [false, clampGeneration(machine.generation), 0, 0, 0, 0];
    }
    let found;
    try {
        found = restoredStageCaret(sample, wid);
    } catch (e) {
        noteError(e);
        return [false, clampGeneration(machine.generation), 0, 0, 0, 0];
    }
    if (!found) {
        log(`auritype-caret restore miss wid=${wid} hasLast=false`);
        return [false, clampGeneration(machine.generation), 0, 0, 0, 0];
    }
    const clamped = clampRect(found.rect);
    if (!clamped)
        return [false, clampGeneration(machine.generation), 0, 0, 0, 0];
    log(`auritype-caret restore hit wid=${wid} source=${found.source}`);
    // 代次只服务 Bridge _cache 新旧比较；不驱动 machine 组合相位。
    machine.generation += 1;
    const generation = clampGeneration(machine.generation);
    health.generation = generation;
    log(`auritype-caret restore ok wid=${wid} gen=${generation} stage=(${clamped.x},${clamped.y} ${clamped.w}x${clamped.h})`);
    return [true, generation, clamped.x, clamped.y, clamped.w, clamped.h];
}

function suppressBuiltinPopup() {
    // 仅在 IBus online 时关窗；_clear/destroy 路径禁止 close。
    const popup = candidatePopup(ibus());
    if (wrappedPopup && wrappedPopup !== popup)
        restoreVisibility(wrappedPopup);
    if (!wrapVisibility(popup, suppressBuiltinNow)) {
        health.popupWrapped = false;
        return;
    }
    wrappedPopup = popup;
    health.popupWrapped = true;
    if (!suppressBuiltinNow())
        return;
    closePopup(popup);
}

function restoreBuiltinPopup() {
    restoreVisibility(wrappedPopup);
    wrappedPopup = null;
    health.popupWrapped = false;
}

function emitEvents(events) {
    for (const event of events) {
        health.generation = event.generation;
        if (event.kind === 'clear') {
            if (!impl)
                continue;
            impl.emit_signal(
                'CaretRootClear',
                GLib.Variant.new('(u)', [clampGeneration(event.generation)]));
            continue;
        }
        const sample = focusActor();
        if (!impl || !event.rect || !actorUsable(sample)) {
            onSendSkipped(machine);
            continue;
        }
        let rect;
        try {
            rect = stageRect(sample.win, sample.actor, event.rect);
        } catch (e) {
            noteError(e);
            onSendSkipped(machine);
            continue;
        }
        const clamped = clampRect(rect);
        if (!clamped) {
            onSendSkipped(machine);
            continue;
        }
        impl.emit_signal(
            'CaretRoot',
            GLib.Variant.new('(uiiii)', [
                clampGeneration(event.generation),
                clamped.x, clamped.y, clamped.w, clamped.h,
            ]));
    }
}

function focusedWindowId() {
    const win = focusedWindow();
    if (!win)
        return null;
    try {
        if (typeof win.get_stable_sequence === 'function')
            return 'w' + win.get_stable_sequence();
        return 'w' + win.get_id();
    } catch (e) {
        return null;
    }
}

function handleRelative(_service, x, y, w, h) {
    if (!auritypeActive())
        return;
    rememberLastCaret(x, y, w, h);
    emitEvents(onRelative(machine, {x, y, w, h}));
}

function handlePreeditVisible(visible, restart) {
    // 冷路径：自绘面板主恢复走 RestoreLastCaret；此处仅在宿主真发可见 preedit 时生效。
    if (!auritypeActive())
        return;
    if (!visible) {
        emitEvents(onPreedit(machine, false));
        return;
    }
    const wid = focusedWindowId();
    if (restart && machine.phase !== 'idle')
        log(`auritype-caret preedit restart force-idle phase=${machine.phase}`);
    const seeded = seedPreedit(lastCarets, wid, machine, {restart: !!restart});
    if (seeded.hasLast) {
        const r = seeded.rect;
        log(`auritype-caret preedit seed wid=${wid} rect=(${r.x},${r.y} ${r.w}x${r.h})`);
    }
    log(`auritype-caret preedit visible wid=${wid} hasLast=${seeded.hasLast} phase=${machine.phase}`);
    emitEvents(onPreedit(machine, true));
}

function handleHidePreedit() {
    if (!auritypeActive())
        return;
    emitEvents(onHidePreedit(machine));
}

function handleFocusOut() {
    if (!auritypeActive())
        return;
    emitEvents(onFocusOut(machine));
}

function shellHolds(service) {
    return panelIsUsable(
        Boolean(service) && panelService(watchedManager) === service,
        service === condemned);
}

function forgetPanel() {
    attached = null;
    attachedIds = [];
    health.panelAttached = false;
}

function detachService() {
    const service = attached;
    const ids = attachedIds;
    const action = panelDetachAction(shellHolds(service), ids.length);
    forgetPanel();
    if (action !== 'release')
        return;
    releaseHandlers(service, ids, true);
}

function attachService(service) {
    const action = panelAttachAction(
        shellHolds(service), service === attached, attachedIds.length);
    if (action === 'keep')
        return;
    forgetPanel();
    if (action === 'forget' || !service)
        return;
    wrapDestroy(service, dying => {
        // destroy 同步栈的第一件事：关掉 suppress。CandidatePopup 仍可能
        // 收到 hide-preedit；若此时 close() 会 g_object_ref 尸体并踢桌面。
        markIbusOffline();
        // 先在对象仍存活时 disconnect，再定罪。定罪之后的 ready 即使
        // 字段还指着它，也只会 forget，不会再调用任何方法。
        if (dying === attached)
            detachService();
        condemned = dying;
    });
    attached = service;
    attachedIds = [];
    const bindings = [
        ['set-cursor-location-relative', handleRelative],
        ['show-preedit-text', () => handlePreeditVisible(true, true)],
        ['update-preedit-text', (_s, _text, _cursor, visible) => {
            handlePreeditVisible(visible, false);
        }],
        ['hide-preedit-text', handleHidePreedit],
        ['focus-out', handleFocusOut],
    ];
    try {
        for (const [signal, handler] of bindings)
            attachedIds.push(service.connect(signal, handler));
        health.panelAttached = true;
    } catch (e) {
        // connect 失败说明这份对象不能再碰。已经连上的 handler 留给 dispose。
        noteError(e);
        forgetPanel();
    }
}

function onManagerReady(_manager, readyFlag) {
    // GNOME：_clear 发 ready(false)；重连成功发 ready(true)。
    // false 时绝不能 attach/close——PanelService 刚 destroy 完。
    if (managerReadyAction(readyFlag) === 'offline') {
        markIbusOffline();
        detachService();
        return;
    }
    ibusReady = true;
    condemned = null;
    attachService(panelService(ibus()));
    suppressBuiltinPopup();
}

function claimBus() {
    impl = Gio.DBusExportedObject.wrapJSObject(IFACE, {StageCaret, GetHealth, RestoreLastCaret});
    impl.export(Gio.DBus.session, '/com/auritype/CaretRoot');
    owner = Gio.bus_own_name(
        Gio.BusType.SESSION,
        'com.auritype.CaretRoot',
        Gio.BusNameOwnerFlags.REPLACE,
        null,
        () => {
            health.busOwned = true;
        },
        () => {
            health.busOwned = false;
        });
    health.busOwned = true;
}

function onTextInputCaret(_im, rect) {
    if (shellChromeHasKeyFocus())
        return;
    try {
        textInputCaret = {
            wid: focusedWindowId(),
            rect: {x: rect.get_x(), y: rect.get_y(), width: rect.get_width(), height: rect.get_height()},
        };
    } catch (e) {
        textInputCaret = null;
    }
}

function watchTextInputCaret() {
    const im = Main.inputMethod;
    if (!im || textInputCaretId)
        return;
    try {
        textInputCaretId = im.connect('cursor-location-changed', onTextInputCaret);
    } catch (e) {
        noteError(e);
        textInputCaretId = 0;
    }
}

function unwatchTextInputCaret() {
    if (textInputCaretId && Main.inputMethod) {
        try {
            Main.inputMethod.disconnect(textInputCaretId);
        } catch (e) {
        }
    }
    textInputCaretId = 0;
    textInputCaret = null;
}

function dropBus() {
    health.busOwned = false;
    if (impl) {
        impl.unexport();
        impl = null;
    }
    if (owner) {
        Gio.bus_unown_name(owner);
        owner = 0;
    }
}

export function installCaretRoot() {
    if (impl)
        return;
    health = createHealth();
    machine = createMachine();
    try {
        claimBus();
    } catch (e) {
        noteError(e);
        dropBus();
        machine = null;
        return;
    }
    watchTextInputCaret();
    const manager = ibus();
    if (!manager) {
        log('auritype: no IBus manager; StageCaret is up, panel attach skipped');
        return;
    }
    try {
        watchedManager = manager;
        managerReadyId = manager.connect('ready', onManagerReady);
    } catch (e) {
        noteError(e);
    }
    // 扩展启用时若 daemon 已在，面板可用；否则等 ready(true)。
    if (panelService(manager)) {
        ibusReady = true;
        attachService(panelService(manager));
        suppressBuiltinPopup();
    } else {
        markIbusOffline();
    }
}

export function removeCaretRoot() {
    markIbusOffline();
    // 先摘 PanelService。watchedManager 还在，Shell 仍持有的实例才能 disconnect。
    detachService();
    if (managerReadyId && watchedManager) {
        try {
            watchedManager.disconnect(managerReadyId);
        } catch (e) {
        }
    }
    watchedManager = null;
    managerReadyId = 0;
    restoreBuiltinPopup();
    machine = null;
    lastCarets.clear();
    lastStageCarets.clear();
    unwatchTextInputCaret();
    dropBus();
    health = createHealth();
}
