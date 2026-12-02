// GNOME 45–51 的 IBus 胶水。按能力取字段，不按 Shell 版本号分支。
// 不 import Shell，gjs 可以直接测。

export const PANEL_KEYS = ['_panelService', 'panelService'];
export const ENGINE_KEYS = ['_currentEngineName', 'currentEngineName'];
export const POPUP_KEYS = ['_candidatePopup', 'candidatePopup'];
export const VISIBILITY_KEYS = ['_updateVisibility', '_update'];

// 出站字符串消毒：GetHealth 的 engineName / lastError 会被 auri-doctor 原样
// 打印到终端并写日志。剥掉 C0/C1 控制符（换行、ESC 等）与 bidi 方向控制符，
// 防日志/终端注入与 Trojan Source 视觉欺骗。长度不裁剪，保留原值。
const UNSAFE_TEXT_CHARS =
    /[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g;

export function sanitizeText(text) {
    if (typeof text !== 'string')
        return '';
    return text.replace(UNSAFE_TEXT_CHARS, ' ').trim();
}

export function createHealth() {
    return {
        busOwned: false,
        managerPresent: false,
        panelAttached: false,
        popupWrapped: false,
        engineName: '',
        generation: 0,
        lastError: '',
    };
}

export function snapshotHealth(state) {
    const h = state || createHealth();
    return {
        busOwned: Boolean(h.busOwned),
        managerPresent: Boolean(h.managerPresent),
        panelAttached: Boolean(h.panelAttached),
        popupWrapped: Boolean(h.popupWrapped),
        engineName: sanitizeText(h.engineName),
        generation: Number(h.generation) || 0,
        lastError: sanitizeText(h.lastError),
    };
}

export function pick(obj, keys) {
    if (!obj)
        return undefined;
    for (const key of keys) {
        if (obj[key] !== undefined && obj[key] !== null)
            return {key, value: obj[key]};
    }
    return undefined;
}

export function resolveManager(ibusMod, main) {
    if (ibusMod && typeof ibusMod.getIBusManager === 'function') {
        try {
            const manager = ibusMod.getIBusManager();
            if (manager)
                return manager;
        } catch (e) {
        }
    }
    if (main && main.ibusManager)
        return main.ibusManager;
    return null;
}

export function panelService(manager) {
    const hit = pick(manager, PANEL_KEYS);
    return hit ? hit.value : null;
}

// IBusManager._clear() 先 PanelService.destroy()，再把字段置空，然后才 emit
// 'ready'. ready 回调里对象已经 dispose。GJS 1.80 对已销毁对象的方法调用
// （get_object_path、disconnect，以及 ref_count）只打 CRITICAL、不抛异常，
// try/catch 接不住；gnome-shell 接着 SIGSEGV，Wayland 会话退出。
// 已销毁对象上的 handler 会随 dispose 一起消失。Shell 不再持有该实例时，
// 忘记 id，禁止再碰它。只有 Shell 仍持有、且 destroy 尚未执行时才 disconnect。

// shell 字段仍指向它，且我们还没把它标成“即将 destroy”。引用比较，不读对象。
export function panelIsUsable(shellPointsAtIt, condemned) {
    return Boolean(shellPointsAtIt) && !condemned;
}

export function panelDetachAction(shellStillHolds, handlerCount) {
    if (!shellStillHolds || !handlerCount)
        return 'forget';
    return 'release';
}

// holdsNext：这次要附着的对象就是 manager 上的当前 PanelService。
// sameAttached：它和我们已经挂上的是同一个引用。
// handlerCount：当前还记着的 handler。换了实例时旧实例已经不在 manager 上，
// 只能 forget，不能 release。
export function panelAttachAction(holdsNext, sameAttached, handlerCount) {
    if (!holdsNext)
        return 'forget';
    if (sameAttached && handlerCount > 0)
        return 'keep';
    if (handlerCount > 0)
        return 'replace';
    return 'attach';
}

// allow 必须是调用方用“Shell 仍持有该实例”证明过的 true。本函数不探测对象。
export function releaseHandlers(service, ids, allow) {
    if (allow !== true)
        return false;
    if (!service || typeof service.disconnect !== 'function')
        return false;
    const list = ids || [];
    for (let i = 0; i < list.length; i++) {
        try {
            service.disconnect(list[i]);
        } catch (e) {
            return false;
        }
    }
    return true;
}

// 在 Shell 调用 destroy() 之前摘掉我们的 handler。回调换到实例上，扩展重载后
// 仍走新的 detach。re-entry 只执行一次真正的 destroy。
export function wrapDestroy(service, beforeDestroy) {
    if (!service || typeof service.destroy !== 'function')
        return false;
    service._auriBeforeDestroy = beforeDestroy;
    if (service._auriOrigDestroy)
        return true;
    const orig = service.destroy;
    let entered = false;
    let finished = false;
    service._auriOrigDestroy = orig;
    service.destroy = function auriWrappedDestroy(...args) {
        if (finished)
            return undefined;
        if (entered) {
            finished = true;
            service.destroy = orig;
            service._auriOrigDestroy = null;
            service._auriBeforeDestroy = null;
            return orig.apply(this, args);
        }
        entered = true;
        const hook = service._auriBeforeDestroy;
        try {
            if (typeof hook === 'function')
                hook(service);
        } catch (e) {
        }
        if (finished)
            return undefined;
        finished = true;
        service.destroy = orig;
        service._auriOrigDestroy = null;
        service._auriBeforeDestroy = null;
        return orig.apply(this, args);
    };
    return true;
}

export function engineName(manager) {
    const hit = pick(manager, ENGINE_KEYS);
    return hit && hit.value ? String(hit.value) : '';
}

export function candidatePopup(manager) {
    const hit = pick(manager, POPUP_KEYS);
    return hit ? hit.value : null;
}

// IBusManager._clear() 顺序：PanelService.destroy() → 字段置空 →
// setPanelService(null) → emit('ready', false)。destroy 期间 PanelService 仍可能
// 向 CandidatePopup 投递 hide-preedit 等信号，进而调用 _updateVisibility。
// 若此时我们 close() 候选窗，会在已 dispose 的 IBus 对象上 g_object_ref →
// gnome-shell SIGSEGV，整桌面退出。因此：ibus 未 ready 时绝不 suppress/close，
// 把路径退回 Shell 原实现。
export function shouldSuppressBuiltin(ibusReady, auritypeActive) {
    return Boolean(ibusReady) && Boolean(auritypeActive);
}

export function wrapVisibility(popup, shouldSuppress) {
    if (!popup)
        return false;
    if (popup._auritypeOrigVisibility)
        return true;
    for (const name of VISIBILITY_KEYS) {
        if (typeof popup[name] !== 'function')
            continue;
        const orig = popup[name];
        popup._auritypeOrigVisibility = orig;
        popup._auritypeVisibilityName = name;
        popup[name] = function () {
            // shouldSuppress 必须在 PanelService.destroy 一开始就变 false
            // （见 caretRoot markIbusOffline）：此时走 orig，禁止 close。
            let suppress = false;
            try {
                suppress = Boolean(shouldSuppress());
            } catch (e) {
                suppress = false;
            }
            if (!suppress) {
                try {
                    return orig.apply(this, arguments);
                } catch (e) {
                    return undefined;
                }
            }
            try {
                closePopup(this);
            } catch (e) {
            }
            return undefined;
        };
        return true;
    }
    return false;
}

// ready 信号：_clear 发 false，_initPanelService 成功发 true。false 时禁止附着。
export function managerReadyAction(readyFlag) {
    return readyFlag ? 'online' : 'offline';
}

export function closePopup(popup) {
    if (!popup || typeof popup.close !== 'function')
        return;
    try {
        popup.close(0);
        return;
    } catch (e) {
    }
    try {
        popup.close({animate: false});
    } catch (e) {
    }
}

export function restoreVisibility(popup) {
    if (!popup || !popup._auritypeOrigVisibility)
        return;
    const name = popup._auritypeVisibilityName || '_updateVisibility';
    popup[name] = popup._auritypeOrigVisibility;
    delete popup._auritypeOrigVisibility;
    delete popup._auritypeVisibilityName;
}
