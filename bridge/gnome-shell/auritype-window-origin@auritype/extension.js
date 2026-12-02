import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {installCaretRoot, removeCaretRoot} from './caretRoot.js';

export default class AuriWindowOrigin extends Extension {
    enable() {
        installCaretRoot();
    }

    disable() {
        removeCaretRoot();
    }
}
