import {
    actorUsable,
    clampGeneration,
    clampInt,
    clampRect,
    createMachine,
    frameOffset,
    fromFrameOffset,
    onFocusOut,
    onHidePreedit,
    onPreedit,
    onRelative,
    onSendSkipped,
    lookupLastCaret,
    rememberPerWindow,
    seedPreedit,
    shellCursorRect,
    stagePoint,
    stageRect,
} from './caretMachine.js';

function assert(cond, msg) {
    if (!cond)
        throw new Error(msg);
}

function rect(x, y) {
    return {x, y, w: 2, h: 18};
}

// 光标先到：预编辑开始时发出暂存。
{
    const state = createMachine();
    assert(onRelative(state, rect(10, 20)).length === 0, 'idle stores only');
    const ev = onPreedit(state, true);
    assert(ev.length === 1 && ev[0].kind === 'caret', 'preedit emits stash');
    assert(ev[0].rect.x === 10 && ev[0].rect.y === 20, 'stash point');
    assert(ev[0].generation === 1, 'generation starts at 1');
    assert(onRelative(state, rect(30, 40)).length === 0, 'later caret is not sent');
    assert(state.stash.x === 30, 'later caret updates stash');
}

// 预编辑先到：下一份光标才发送。
{
    const state = createMachine();
    assert(onPreedit(state, true).length === 0, 'preedit without stash waits');
    const ev = onRelative(state, rect(4, 5));
    assert(ev.length === 1 && ev[0].rect.x === 4, 'first caret emits');
    assert(onRelative(state, rect(8, 9)).length === 0, 'second caret dropped');
}

// 隐藏保留暂存；焦点切换才清除。
{
    const state = createMachine();
    onRelative(state, rect(1, 2));
    onPreedit(state, true);
    const cleared = onHidePreedit(state);
    assert(cleared.length === 1 && cleared[0].kind === 'clear', 'hide clears generation');
    assert(cleared[0].generation === 1, 'clear carries this generation');
    assert(state.stash.x === 1, 'stash survives hide');
    const again = onPreedit(state, true);
    assert(again.length === 1 && again[0].generation === 2, 'next composition reuses stash');
    const focus = onFocusOut(state);
    assert(focus[0].kind === 'clear' && focus[0].generation === 2, 'focus clears active generation');
    assert(state.stash === null, 'focus drops stash');
    assert(onPreedit(state, true).length === 0, 'no stash after focus');
}

{
    const point = stagePoint(1920, 232, 15, 40);
    assert(point.x === 1935 && point.y === 272, 'actor plus relative');
}

// 发出失败则回到 Composing，同一代次的下一份相对光标仍发送。
{
    const state = createMachine();
    onRelative(state, rect(3, 4));
    const first = onPreedit(state, true);
    assert(first.length === 1 && first[0].generation === 1, 'first emit');
    onSendSkipped(state);
    assert(state.phase === 'composing', 'skipped send stays composing');
    assert(state.generation === 1, 'generation kept');
    const retry = onRelative(state, rect(9, 8));
    assert(retry.length === 1 && retry[0].generation === 1, 'retry uses same generation');
    assert(retry[0].rect.x === 9, 'retry uses the new rect');
}

{
    const idle = createMachine();
    onSendSkipped(idle);
    assert(idle.phase === 'idle', 'skip while idle is a no-op');
}

{
    assert(actorUsable({destroyed: false, hidden: false, mapped: true}), 'mapped actor');
    assert(actorUsable({destroyed: false, hidden: false}), 'mapped defaults to usable');
    assert(!actorUsable(null), 'missing actor');
    assert(!actorUsable({destroyed: true, hidden: false, mapped: true}), 'destroyed');
    assert(!actorUsable({destroyed: false, hidden: true, mapped: true}), 'hidden');
    assert(!actorUsable({destroyed: false, hidden: false, mapped: false}), 'unmapped');
}

// 48+ protocol_to_stage_rect + resource_scale；45–47 回退 actor.x + relX。
{
    const legacy = stageRect(null, {x: 1920, y: 232}, {x: 15, y: 40, w: 2, h: 18});
    assert(legacy.x === 1935 && legacy.y === 272 && legacy.w === 2 && legacy.h === 18,
        'legacy stageRect');

    const scaled = stageRect(
        {
            protocol_to_stage_rect(box) {
                return {
                    x: 100 + box.x,
                    y: 200 + box.y,
                    width: box.width,
                    height: box.height,
                };
            },
        },
        {x: 100, y: 200, get_resource_scale: () => 2},
        {x: 30, y: 80, w: 4, h: 36});
    assert(scaled.x === 115 && scaled.y === 240 && scaled.w === 2 && scaled.h === 18,
        '48+ protocol_to_stage_rect with scale=2');
}

// 发射边界：非有限值拒绝，越界夹到 int32 / uint32。
{
    assert(clampInt(5, 0, 10) === 5, 'in range');
    assert(clampInt(50, 0, 10) === 10, 'clamp high');
    assert(clampInt(-50, 0, 10) === 0, 'clamp low');
    assert(clampInt(2.6, 0, 10) === 3, 'rounds');
    assert(clampInt(NaN, 0, 10) === null, 'NaN rejected');
    assert(clampInt(Infinity, 0, 10) === null, 'Infinity rejected');
    assert(clampInt(null, 0, 10) === null, 'null rejected');
    assert(clampInt('5', 0, 10) === null, 'string rejected');
}

{
    assert(clampRect({x: 1, y: 2, w: 3, h: 4}).x === 1, 'rect passes');
    assert(clampRect({x: 1, y: 2, w: Infinity, h: 4}) === null, 'rect non-finite');
    assert(clampRect(null) === null, 'rect null');
    assert(clampRect({x: 2147483648, y: 0, w: 3, h: 4}).x === 2147483647, 'rect clamps int32');
}

{
    assert(clampGeneration(7) === 7, 'generation in range');
    assert(clampGeneration(-1) === 0, 'generation clamps low');
    assert(clampGeneration(NaN) === 0, 'generation non-finite -> 0');
    assert(clampGeneration(4294967296) === 4294967295, 'generation clamps to uint32 max');
}

// seedPreedit：有/无记忆、phase 重启、hasLast。
{
    const last = new Map();
    last.set('w1', {x: 11, y: 22, w: 3, h: 18});
    const state = createMachine();
    state.stash = {x: 99, y: 99, w: 1, h: 1};
    const miss = seedPreedit(last, 'w2', state);
    assert(!miss.hasLast && state.stash === null, 'no memory clears stash');
    const hit = seedPreedit(last, 'w1', state);
    assert(hit.hasLast && hit.rect.x === 11 && state.stash.x === 11, 'memory seeds stash');
}

{
    const last = new Map();
    last.set('w1', {x: 5, y: 6, w: 2, h: 18});
    const state = createMachine();
    onRelative(state, {x: 1, y: 2, w: 2, h: 18});
    onPreedit(state, true);
    assert(state.phase === 'emitted', 'phase emitted before restart seed');
    const seeded = seedPreedit(last, 'w1', state, {restart: true});
    assert(state.phase === 'idle', 'restart forces idle');
    assert(seeded.hasLast && state.stash.x === 5, 'restart still seeds');
    const ev = onPreedit(state, true);
    assert(ev.length === 1 && ev[0].kind === 'caret' && ev[0].rect.x === 5, 'hasLast emits');
}

{
    const last = new Map();
    last.set('w9', {x: 7, y: 8, w: 2, h: 18});
    assert(lookupLastCaret(last, 'w9').x === 7, 'lookup hit');
    assert(lookupLastCaret(last, 'w0') === null, 'lookup miss');
    assert(lookupLastCaret(last, null) === null, 'lookup null wid');
    const state = createMachine();
    state.phase = 'emitted';
    // RestoreLastCaret 不改 phase；lookup 与 machine 正交。
    assert(lookupLastCaret(last, 'w9').x === 7 && state.phase === 'emitted', 'lookup ignores phase');
}

// 舞台绝对光标按窗口框记偏移；窗口挪动后恢复到同一相对位置。
{
    const frame = {x: 100, y: 50, width: 1600, height: 1000};
    const off = frameOffset(frame, {x: 1278, y: 1019, w: 0, h: 16});
    assert(off && off.x === 1178 && off.y === 969 && off.w === 0 && off.h === 16, 'offset from frame');
    const moved = fromFrameOffset({x: 300, y: 80, width: 1600, height: 1000}, off);
    assert(moved.x === 1478 && moved.y === 1049 && moved.h === 16, 'restore follows the frame');
    assert(frameOffset(frame, {x: 50, y: 60, w: 0, h: 16}) === null, 'outside frame is not remembered');
    assert(frameOffset(frame, {x: 200, y: 60, w: 0, h: 0}) === null, 'zero height is not remembered');
    assert(frameOffset(null, {x: 200, y: 60, w: 0, h: 16}) === null, 'no frame');
}

// Shell 输入法记着的光标：IBus 重启后仍在，只认焦点窗口框内、且 text-input 有焦点的。
{
    const frame = {x: 0, y: 0, width: 2560, height: 1080};
    const im = {currentFocus: {}, _cursorRect: {x: 317, y: 978, width: 0, height: 18}};
    const r = shellCursorRect(im, frame);
    assert(r && r.x === 317 && r.y === 978 && r.w === 0 && r.h === 18, 'shell cursor used');
    assert(shellCursorRect({...im, currentFocus: null}, frame) === null, 'no text-input focus');
    assert(shellCursorRect({currentFocus: {}, _cursorRect: null}, frame) === null, 'never reported');
    assert(shellCursorRect(im, {x: 0, y: 0, width: 300, height: 300}) === null, 'stale rect outside frame');
    assert(shellCursorRect({currentFocus: {}, _cursorRect: {x: 1, y: 1, width: 0, height: 0}}, frame) === null, 'zero height');
    assert(shellCursorRect(null, frame) === null, 'no input method');
}

{
    const map = new Map();
    for (let i = 0; i < 5; i++)
        rememberPerWindow(map, `w${i}`, i, 3);
    assert(map.size === 3 && !map.has('w0') && !map.has('w1'), 'oldest windows evicted');
    rememberPerWindow(map, 'w2', 9, 3);
    rememberPerWindow(map, 'w5', 5, 3);
    assert(map.has('w2') && map.get('w2') === 9 && !map.has('w3'), 'rewrite refreshes recency');
}

print('caretMachine ok');
