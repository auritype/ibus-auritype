import {
    candidatePopup,
    closePopup,
    createHealth,
    engineName,
    managerReadyAction,
    panelAttachAction,
    panelDetachAction,
    panelIsUsable,
    panelService,
    pick,
    releaseHandlers,
    resolveManager,
    sanitizeText,
    wrapDestroy,
    restoreVisibility,
    shouldSuppressBuiltin,
    snapshotHealth,
    wrapVisibility,
} from './shellIbus.js';

function assert(cond, msg) {
    if (!cond)
        throw new Error(msg);
}

{
    const obj = {_panelService: 'ps'};
    const hit = pick(obj, ['_panelService', 'panelService']);
    assert(hit.key === '_panelService' && hit.value === 'ps', 'private panel first');
    assert(pick({panelService: 'alt'}, ['_panelService', 'panelService']).value === 'alt',
        'public panel fallback');
    assert(pick({}, ['_panelService']) === undefined, 'missing');
}

{
    const manager = {id: 1};
    assert(resolveManager({getIBusManager: () => manager}, null) === manager,
        'getIBusManager');
    assert(resolveManager({}, {ibusManager: manager}) === manager, 'Main.ibusManager');
    assert(resolveManager({getIBusManager: () => {
        throw new Error('gone');
    }}, {ibusManager: manager}) === manager, 'throw falls back');
    assert(resolveManager({}, {}) === null, 'nothing');
}

{
    const manager = {
        _panelService: 'svc',
        _currentEngineName: 'auritype-pinyin',
        _candidatePopup: {id: 9},
    };
    assert(panelService(manager) === 'svc', 'panel');
    assert(engineName(manager) === 'auritype-pinyin', 'engine');
    assert(candidatePopup(manager).id === 9, 'popup');
    assert(engineName({currentEngineName: 'rime'}) === 'rime', 'public engine');
}

{
    const calls = [];
    const popup = {
        _updateVisibility() {
            calls.push('orig');
        },
        close() {
            calls.push('close');
        },
    };
    assert(wrapVisibility(popup, () => true), 'wrap 46 entry');
    popup._updateVisibility();
    assert(calls.join(',') === 'close', 'suppress skips open');
    restoreVisibility(popup);
    popup._updateVisibility();
    assert(calls.join(',') === 'close,orig', 'restore');
}

{
    const popup = {
        _update() {
        },
        close() {
        },
    };
    assert(wrapVisibility(popup, () => false), 'wrap legacy _update');
    assert(popup._auritypeVisibilityName === '_update', 'legacy name');
    restoreVisibility(popup);
    assert(typeof popup._update === 'function', 'legacy restored');
}

{
    assert(!wrapVisibility({close() {}}, () => true), 'no visibility method');
}

{
    const args = [];
    closePopup({
        close(arg) {
            args.push(arg);
        },
    });
    assert(args.length === 1 && args[0] === 0, 'close NONE');
}

{
    const args = [];
    closePopup({
        close(arg) {
            args.push(arg);
            if (arg === 0)
                throw new Error('params object');
        },
    });
    assert(args.length === 2 && args[1].animate === false, 'close params fallback');
}

{
    const h = createHealth();
    h.busOwned = true;
    h.panelAttached = true;
    h.engineName = 'auritype-pinyin';
    h.generation = 7;
    const snap = snapshotHealth(h);
    assert(snap.busOwned && snap.panelAttached && !snap.managerPresent, 'health flags');
    assert(snap.engineName === 'auritype-pinyin' && snap.generation === 7, 'health values');
}

{
    assert(panelIsUsable(true, false), 'held and not condemned');
    assert(!panelIsUsable(true, true), 'condemned is not usable');
    assert(!panelIsUsable(false, false), 'shell dropped it');
    assert(panelDetachAction(false, 3) === 'forget', 'dead panel is forgotten');
    assert(panelDetachAction(true, 0) === 'forget', 'nothing to release');
    assert(panelDetachAction(true, 2) === 'release', 'held panel is released');
    assert(panelAttachAction(false, false, 4) === 'forget', 'no next panel');
    assert(panelAttachAction(true, true, 2) === 'keep', 'same live panel');
    assert(panelAttachAction(true, false, 2) === 'replace', 'new panel drops old ids');
    assert(panelAttachAction(true, false, 0) === 'attach', 'first attach');
    assert(panelAttachAction(true, true, 0) === 'attach', 'same panel without handlers');
}

{
    const dead = {
        get_object_path() {
            throw new Error('disposed');
        },
        disconnect() {
            throw new Error('must not disconnect a disposed panel');
        },
    };
    assert(releaseHandlers(dead, [1], false) === false, 'refuse without proof');
    assert(releaseHandlers(dead, [1]) === false, 'refuse implicit probe');

    const live = {ids: []};
    live.disconnect = function (id) {
        this.ids.push(id);
    };
    assert(releaseHandlers(live, [3, 4], true), 'release live');
    assert(live.ids.join(',') === '3,4', 'disconnected ids');

    const flaky = {
        ids: [],
        disconnect(id) {
            this.ids.push(id);
            if (id === 2)
                throw new Error('handler already gone');
        },
    };
    assert(releaseHandlers(flaky, [1, 2, 3], true) === false, 'stop after throw');
    assert(flaky.ids.join(',') === '1,2', 'no call after throw');
}

{
    // Shell _clear: destroy() while the field is still set, then null, then ready.
    const calls = [];
    const panel = {
        dead: false,
        disconnect(id) {
            if (this.dead)
                throw new Error('disconnect after dispose');
            calls.push(`disconnect:${id}`);
        },
        destroy() {
            this.dead = true;
            calls.push('destroy');
        },
    };
    const manager = {_panelService: panel};
    const ids = [8, 9];
    assert(wrapDestroy(panel, () => {
        const action = panelDetachAction(manager._panelService === panel, ids.length);
        calls.push(action);
        if (action === 'release')
            releaseHandlers(panel, ids, true);
    }), 'arm destroy');
    panel.destroy();
    manager._panelService = null;
    assert(panelDetachAction(manager._panelService === panel, ids.length) === 'forget',
        'ready after clear forgets');
    assert(calls.join(',') === 'release,disconnect:8,disconnect:9,destroy',
        `clear order: ${calls.join(',')}`);
}

{
    let which = '';
    let real = 0;
    const panel = {
        destroy() {
            real += 1;
        },
    };
    assert(wrapDestroy(panel, () => {
        which = 'first';
    }), 'first wrap');
    assert(wrapDestroy(panel, () => {
        which = 'second';
    }), 'refresh hook');
    panel.destroy();
    assert(which === 'second' && real === 1, 'latest hook, one destroy');
    panel.destroy();
    assert(real === 2, 'later destroy is the original');
}

{
    let real = 0;
    const panel = {
        destroy() {
            real += 1;
        },
    };
    wrapDestroy(panel, service => {
        service.destroy();
    });
    panel.destroy();
    assert(real === 1, 're-entered destroy runs once');
}

{
    let real = 0;
    const panel = {
        destroy() {
            real += 1;
        },
    };
    wrapDestroy(panel, () => {
        throw new Error('hook failed');
    });
    panel.destroy();
    assert(real === 1, 'hook failure still destroys');
}

{
    assert(shouldSuppressBuiltin(true, true), 'online auritype suppresses');
    assert(!shouldSuppressBuiltin(false, true), 'offline never suppresses');
    assert(!shouldSuppressBuiltin(true, false), 'other engine passes');
    assert(managerReadyAction(true) === 'online', 'ready true');
    assert(managerReadyAction(false) === 'offline', 'ready false');
    assert(managerReadyAction(undefined) === 'offline', 'ready missing');
}

{
    // 复现 GNOME _clear：destroy 同步栈里 CandidatePopup 调 _updateVisibility。
    // 若仍 suppress+close，会在已 dispose 面板上翻车。门闩必须在 destroy hook
    // 里先关掉，再让 visibility 走 orig。
    const calls = [];
    let ibusReady = true;
    const popup = {
        _updateVisibility() {
            calls.push('orig');
        },
        close() {
            calls.push('close');
            throw new Error('close during dispose would SIGSEGV');
        },
    };
    wrapVisibility(popup, () => shouldSuppressBuiltin(ibusReady, true));
    const panel = {
        destroy() {
            // Shell/C 在 dispose 期间向 popup 投递 hide-preedit → visibility。
            popup._updateVisibility();
            calls.push('destroyed');
        },
    };
    wrapDestroy(panel, () => {
        ibusReady = false;
        calls.push('gate-off');
    });
    panel.destroy();
    assert(calls.join(',') === 'gate-off,orig,destroyed',
        `clear-safe visibility: ${calls.join(',')}`);
}

{
    assert(sanitizeText('auritype-pinyin') === 'auritype-pinyin', 'plain text passes');
    assert(sanitizeText(undefined) === '', 'non-string becomes empty');
    assert(sanitizeText('a\nb') === 'a b', 'newline becomes space');
    assert(sanitizeText('a\u200eb') === 'a b', 'bidi mark becomes space');
    assert(sanitizeText('\u202eelif') === 'elif', 'RLO stripped');
    assert(sanitizeText('\u200espaced\u200e') === 'spaced', 'edge marks trimmed');
    assert(sanitizeText('x'.repeat(500)).length === 500, 'length is preserved');
}

print('shellIbus ok');
