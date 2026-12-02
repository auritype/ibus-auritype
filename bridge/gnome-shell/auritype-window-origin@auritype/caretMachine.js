// ADR-0006 组合光标状态机。不引用 Shell，供 gjs 直接测试。

export function createMachine() {
    return {
        phase: 'idle',
        generation: 0,
        stash: null,
    };
}

export function stagePoint(actorX, actorY, relX, relY) {
    return {
        x: Math.round(actorX + relX),
        y: Math.round(actorY + relY),
    };
}

// 48+ 的 setCursorLocationRelative 先 protocol_to_stage_rect 再除 resource_scale。
// 老版本或方法缺失时退回 actor.x + relX。
export function stageRect(win, actor, rel) {
    const x = Number(rel.x) || 0;
    const y = Number(rel.y) || 0;
    const w = Number(rel.w) || 0;
    const h = Number(rel.h) || 0;
    const scale = actor && typeof actor.get_resource_scale === 'function'
        ? Number(actor.get_resource_scale())
        : 1;
    const step = scale > 0 ? scale : 1;
    if (win && typeof win.protocol_to_stage_rect === 'function') {
        try {
            const box = win.protocol_to_stage_rect({
                x: Math.floor(x / step),
                y: Math.floor(y / step),
                width: Math.ceil(w / step),
                height: Math.ceil(h / step),
            });
            if (box && Number.isFinite(box.x) && Number.isFinite(box.y)) {
                return {
                    x: Math.round(box.x),
                    y: Math.round(box.y),
                    w: Math.round(Number.isFinite(box.width) ? box.width : w),
                    h: Math.round(Number.isFinite(box.height) ? box.height : h),
                };
            }
        } catch (e) {
        }
    }
    const point = stagePoint(actor ? actor.x : 0, actor ? actor.y : 0, x / step, y / step);
    return {
        x: point.x,
        y: point.y,
        w: Math.round(w / step),
        h: Math.round(h / step),
    };
}

// destroyed / hidden / 未映射时 actor.x 不能当舞台坐标。mapped 缺省视为已映射。
export function actorUsable(flags) {
    return !!flags && !flags.destroyed && !flags.hidden && flags.mapped !== false;
}

// D-Bus 线格式：坐标/尺寸是 i(int32)，generation 是 u(uint32)。发射前夹到
// 可表示范围；非有限值无法映射，clampRect 返回 null 让调用方跳过。
const INT32_MIN = -0x80000000;
const INT32_MAX = 0x7fffffff;
const UINT32_MAX = 0xffffffff;

export function clampInt(value, min, max) {
    if (typeof value !== 'number' || !Number.isFinite(value))
        return null;
    return Math.min(max, Math.max(min, Math.round(value)));
}

export function clampRect(rect) {
    if (!rect)
        return null;
    const x = clampInt(rect.x, INT32_MIN, INT32_MAX);
    const y = clampInt(rect.y, INT32_MIN, INT32_MAX);
    const w = clampInt(rect.w, INT32_MIN, INT32_MAX);
    const h = clampInt(rect.h, INT32_MIN, INT32_MAX);
    if (x === null || y === null || w === null || h === null)
        return null;
    return {x, y, w, h};
}

export function clampGeneration(generation) {
    const g = clampInt(generation, 0, UINT32_MAX);
    return g === null ? 0 : g;
}

// 这次根坐标没发出去。阶段回到 Composing，代次保留，下一份相对光标仍可发送。
export function onSendSkipped(state) {
    if (state.phase === 'emitted')
        state.phase = 'composing';
}

function emit(state) {
    return {
        kind: 'caret',
        generation: state.generation,
        rect: state.stash,
    };
}

function clearEvent(generation) {
    return {kind: 'clear', generation};
}

export function onRelative(state, rect) {
    state.stash = rect;
    if (state.phase !== 'composing')
        return [];
    state.phase = 'emitted';
    return [emit(state)];
}

/**
 * 读 lastCarets（不改 machine）。RestoreLastCaret 与 seedPreedit 共用。
 *
 * @param {Map|object} lastCarets windowId → {x,y,w,h}
 * @param {string|null|undefined} wid
 * @returns {{x:number,y:number,w:number,h:number}|null}
 */
export function lookupLastCaret(lastCarets, wid) {
    if (wid === null || wid === undefined)
        return null;
    if (lastCarets && typeof lastCarets.get === 'function')
        return lastCarets.get(wid) || null;
    if (lastCarets && Object.prototype.hasOwnProperty.call(lastCarets, wid))
        return lastCarets[wid] || null;
    return null;
}

/**
 * 舞台绝对光标（Shell 转发的 Wayland text-input）相对窗口框的偏移。
 * 不在框内或高度非正（占位、全零）时返回 null，不得记忆。
 *
 * @param {{x:number,y:number,width:number,height:number}} frame 当前窗口框（舞台坐标）
 * @param {{x:number,y:number,w:number,h:number}} rect 舞台光标
 */
export function frameOffset(frame, rect) {
    if (!frame || !rect || !(rect.h > 0) || !(rect.w >= 0))
        return null;
    const dx = rect.x - frame.x;
    const dy = rect.y - frame.y;
    if (dx < 0 || dy < 0 || dx >= frame.width || dy >= frame.height)
        return null;
    return {x: dx, y: dy, w: rect.w, h: rect.h};
}

/**
 * Shell 输入法记着的宿主光标（`Main.inputMethod._cursorRect`，舞台坐标）。
 * IBus 重启后 Shell 不向新 IC 补发，但这份记录还在，宿主光标没动时它就是当前光标。
 * 只在 text-input 有焦点、且落在焦点窗口框内时采用：焦点切走不清它，可能是别的窗口的。
 *
 * @param {{currentFocus?: object|null, _cursorRect?: {x:number,y:number,width:number,height:number}|null}|null} im
 * @param {{x:number,y:number,width:number,height:number}|null} frame
 */
export function shellCursorRect(im, frame) {
    const r = im && im.currentFocus ? im._cursorRect : null;
    if (!r)
        return null;
    const rect = {x: r.x, y: r.y, w: r.width, h: r.height};
    if (![rect.x, rect.y, rect.w, rect.h].every(Number.isFinite))
        return null;
    return frameOffset(frame, rect) ? rect : null;
}

/** `frameOffset` 的逆：加回窗口框此刻的位置，窗口挪动过也落回原处。 */
export function fromFrameOffset(frame, offset) {
    return {
        x: frame.x + offset.x,
        y: frame.y + offset.y,
        w: offset.w,
        h: offset.h,
    };
}

/** 按窗口记一份，最近写入的排在最后；超出 `max` 丢最旧的。 */
export function rememberPerWindow(map, wid, value, max) {
    map.delete(wid);
    map.set(wid, value);
    while (map.size > max)
        map.delete(map.keys().next().value);
}

/**
 * 按窗口 lastCarets 写入 machine.stash（仅 PanelService 可见 preedit 冷路径）。
 * Bridge 切回恢复走 RestoreLastCaret→lookupLastCaret，不经过本函数。
 *
 * @param {Map|object} lastCarets
 * @param {string|null} wid
 * @param {object} machine createMachine() 状态
 * @param {{restart?: boolean}} [opts]
 */
export function seedPreedit(lastCarets, wid, machine, opts) {
    const restart = !!(opts && opts.restart);
    if (restart && machine.phase !== 'idle')
        machine.phase = 'idle';
    const last = lookupLastCaret(lastCarets, wid);
    machine.stash = last || null;
    return {hasLast: !!last, rect: last || null};
}

export function onPreedit(state, visible) {
    if (!visible)
        return endComposition(state);
    if (state.phase !== 'idle')
        return [];
    state.generation += 1;
    state.phase = 'composing';
    if (!state.stash)
        return [];
    state.phase = 'emitted';
    return [emit(state)];
}

export function onHidePreedit(state) {
    return endComposition(state);
}

function endComposition(state) {
    if (state.phase === 'idle')
        return [];
    const generation = state.generation;
    state.phase = 'idle';
    return [clearEvent(generation)];
}

export function onFocusOut(state) {
    const generation = state.generation;
    const active = state.phase !== 'idle';
    state.phase = 'idle';
    state.stash = null;
    state.generation = 0;
    if (!active || generation <= 0)
        return [];
    return [clearEvent(generation)];
}
