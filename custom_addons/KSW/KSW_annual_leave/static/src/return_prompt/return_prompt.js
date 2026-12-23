import { onMounted, onPatched, status } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";

/**
 * The leave manager opening a vacation whose return is due gets the return
 * dialog (ksw.leave.return.prompt): the day the employee came back and
 * Confirm Return, Extend Vacation, or Close to only look. Every time he
 * opens the request until he confirms; hr.leave.x_prompt_return decides
 * (the same rule as his Home item), so nothing here repeats it.
 */
patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.props.resModel !== "hr.leave" || this.env.inDialog) {
            return;
        }
        this._kswReturnPromptedFor = null;
        const prompt = () => this._kswPromptReturn();
        onMounted(prompt);
        onPatched(prompt);
    },

    _kswPromptReturn() {
        const record = this.model.root;
        if (!record?.resId || !record.data.x_prompt_return) {
            return;
        }
        // Once per opening of a record, not on every re-render of it.
        if (this._kswReturnPromptedFor === record.resId) {
            return;
        }
        this._kswReturnPromptedFor = record.resId;
        this.actionService.doAction("KSW_annual_leave.action_ksw_leave_return_prompt", {
            additionalContext: { default_leave_id: record.resId },
            // Only a form that stays on screen reloads. Extend Vacation leaves
            // the page: the action service then closes the dialog with
            // noReload, before this form is destroyed. The reload is never
            // returned either: the dialog is removed only once onClose has
            // finished, and a reload of a page being replaced may never
            // finish, which left the dialog lying over the extension form
            // (opened from the phone's waiting list, Dec 2026).
            onClose: (params) => {
                if (!params?.noReload && status(this) !== "destroyed") {
                    record.load();
                }
            },
        });
    },
});
