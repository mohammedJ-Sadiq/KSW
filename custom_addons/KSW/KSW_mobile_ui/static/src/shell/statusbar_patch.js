import { FormCompiler } from "@web/views/form/form_compiler";
import { StatusBarButtons } from "@web/views/form/status_bar_buttons/status_bar_buttons";
import { patch } from "@web/core/utils/patch";

// The step's way out (Refuse, Reject, Decline), found by its method name.
const SECOND_ACTION = /refuse|reject|decline/i;

/**
 * A record's action bar on a phone (Dec 2026, KSW Mobile Blueprint): the
 * step's main button AND its Refuse sit under the thumb, the rest under ⋯.
 * Core shows only the first button on a phone; the compiler now tags the
 * slot whose button refuses, so the bar can keep it beside the first.
 */
patch(FormCompiler.prototype, {
    compileHeader(el, params) {
        const statusBar = super.compileHeader(...arguments);
        const buttons = statusBar.querySelector("StatusBarButtons");
        for (const slot of buttons?.children || []) {
            const button = slot.firstElementChild;
            const params = button?.getAttribute("clickParams") || "";
            if (SECOND_ACTION.test(params)) {
                slot.setAttribute("kswSecond", "true");
            }
        }
        return statusBar;
    },
});

patch(StatusBarButtons.prototype, {
    /** On a phone: the first visible button and the first visible refuse. */
    get kswBarSlotNames() {
        const names = this.visibleSlotNames;
        if (!names.length) {
            return [];
        }
        const second = names.slice(1).find((name) => this.props.slots[name].kswSecond);
        return second ? [names[0], second] : [names[0]];
    },

    get kswMoreSlotNames() {
        const bar = this.kswBarSlotNames;
        return this.visibleSlotNames.filter((name) => !bar.includes(name));
    },
});
