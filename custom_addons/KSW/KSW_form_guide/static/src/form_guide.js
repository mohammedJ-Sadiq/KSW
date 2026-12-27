import { onMounted, onWillUnmount } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { RPCError } from "@web/core/network/rpc";
import { RedirectWarningDialog } from "@web/core/errors/error_dialogs";
import { UncaughtPromiseError } from "@web/core/errors/error_service";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";

/**
 * A server message about one field (KSW_form_guide.at_field) takes the user to
 * that field instead of leaving him to look for it.
 */
const openForms = [];
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const visible = (el) => el && el.getClientRects().length > 0;

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        onMounted(() => {
            openForms.push(this);
            const field = this.props.context?.ksw_show_field;
            if (field) {
                showField(this, { model: this.props.resModel, id: this.model.root.resId, field });
            }
        });
        onWillUnmount(() => {
            const index = openForms.indexOf(this);
            if (index >= 0) {
                openForms.splice(index, 1);
            }
        });
    },
});

/** The element of the field on this form: its own, or a cell of one of its lists. */
function locate(form, { model, id, field }) {
    const page = form.rootRef.el;
    const root = form.model.root;
    if (!page || !root) {
        return null;
    }
    const name = `[name="${CSS.escape(field)}"]`;
    if (root.resModel === model) {
        if (id && root.resId && root.resId !== id) {
            return null;
        }
        return [...page.querySelectorAll(`.o_field_widget${name}`)].find(
            (el) => visible(el) && !el.closest(".o_data_row")
        );
    }
    for (const list of Object.values(root.data)) {
        const line = list?.resModel === model && list.records?.find((r) => r.resId === id);
        if (line) {
            const row = page.querySelector(`.o_data_row[data-id="${CSS.escape(line.id)}"]`);
            return visible(row) ? row.querySelector(`td${name}`) || row : null;
        }
    }
    return null;
}

/** Whether the form is about that record at all (the field may be on a closed tab). */
function concerns(form, { model, id }) {
    const root = form.model.root;
    if (root?.resModel === model) {
        return !id || !root.resId || root.resId === id;
    }
    return Object.values(root?.data || {}).some(
        (list) => list?.resModel === model && list.records?.some((r) => r.resId === id)
    );
}

async function showField(form, place) {
    let el = locate(form, place);
    if (!el) {
        const tabs = [
            ...form.rootRef.el.querySelectorAll(".o_notebook_headers .nav-link:not(.disabled)"),
        ];
        const before = tabs.filter((tab) => tab.classList.contains("active"));
        for (const tab of tabs.filter((t) => !before.includes(t))) {
            tab.click();
            await wait(60);
            el = locate(form, place);
            if (el) {
                break;
            }
        }
        if (!el) {
            before.forEach((tab) => tab.click());
            return false;
        }
    }
    // Only a mark. Odoo's own "invalid field" would also block every other
    // button, and leaving the page, until the field is filled.
    el.classList.add("o_ksw_fill_here");
    const clear = () => el.classList.remove("o_ksw_fill_here");
    el.addEventListener("input", clear, { once: true });
    el.addEventListener("change", clear, { once: true });
    setTimeout(clear, 20000);
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    if (el.matches("td")) {
        el.click(); // opens the line for typing when the list allows it
        await wait(60);
    }
    // A rich text box is drawn a moment after its tab opens.
    for (let tries = 0; tries < 15; tries++) {
        for (const box of el.querySelectorAll(
            "input:not([type=hidden]), textarea, select, [contenteditable=true], button"
        )) {
            box.focus({ preventScroll: true });
            if (el.contains(document.activeElement)) {
                return true;
            }
        }
        await wait(100);
    }
    return true;
}

function fieldErrorHandler(env, error, originalError) {
    if (!(error instanceof UncaughtPromiseError) || !(originalError instanceof RPCError)) {
        return false;
    }
    const place = originalError.data?.context?.ksw_field;
    if (!place) {
        return false;
    }
    error.unhandledRejectionEvent.preventDefault();
    const message = originalError.data.message;
    const dialog = () => {
        const { model, id, field } = place;
        const props = {
            message,
            name: originalError.name,
            exceptionName: originalError.exceptionName,
            subType: originalError.subType,
            traceback: error.traceback,
            type: originalError.type,
        };
        if (!place.can_open) {
            const Warning = registry.category("error_dialogs").get("odoo.exceptions.UserError");
            env.services.dialog.add(Warning, { ...props, data: originalError.data });
            return;
        }
        const action = {
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
            context: { ksw_show_field: field },
        };
        env.services.dialog.add(RedirectWarningDialog, {
            ...props,
            data: { ...originalError.data, arguments: [message, action, _t("Take Me There")] },
        });
    };
    // The page on top only: a field behind an open dialog cannot be filled.
    const form = openForms.at(-1);
    if (!form || !concerns(form, place)) {
        dialog();
        return true;
    }
    showField(form, place).then((shown) => {
        if (shown) {
            env.services.notification.add(message, { type: "danger", sticky: message.length > 140 });
        } else {
            place.can_open = false; // already on its page: no way to offer
            dialog();
        }
    });
    return true;
}
registry.category("error_handlers").add("ksw_field", fieldErrorHandler, { sequence: 90 });
