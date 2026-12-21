import { onMounted } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { TimeOffCalendarController } from "@hr_holidays/views/calendar/calendar_controller";

// Request Time Off from an attendance day (Dec 2026): the action opens the
// Time Off dashboard and this presses its own "New" once, so the request is
// made in the same dialog as any other, with the day's defaults filled in
// (context `ksw_new_time_off`). The token keeps a breadcrumb back to the
// dashboard from opening it a second time.
const usedTokens = new Set();

patch(TimeOffCalendarController.prototype, {
    setup() {
        super.setup(...arguments);
        const request = this.props.context.ksw_new_time_off;
        if (request && !usedTokens.has(request.token)) {
            onMounted(() => {
                usedTokens.add(request.token);
                this.kswNewTimeOffDefaults = request.defaults;
                this.newTimeOffRequest();
            });
        }
    },

    newTimeOffRequest() {
        const defaults = this.kswNewTimeOffDefaults;
        if (!defaults) {
            return super.newTimeOffRequest(...arguments);
        }
        this.kswNewTimeOffDefaults = null;
        const displayDialog = this.displayDialog;
        this.displayDialog = (Component, props) =>
            displayDialog(Component, { ...props, context: { ...props.context, ...defaults } });
        try {
            return super.newTimeOffRequest(...arguments);
        } finally {
            this.displayDialog = displayDialog;
        }
    },
});
