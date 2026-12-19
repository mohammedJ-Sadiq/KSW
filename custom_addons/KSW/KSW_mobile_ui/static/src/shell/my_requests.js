import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const HOME_ACTION = "KSW_backend_theme.action_ksw_home";

/** open | ok | bad: the colour of a request's status chip. */
export function requestTone(row) {
    return row.tone || "open";
}

/**
 * My requests (Dec 2026, after Jisr's "Your requests"): everything the user
 * asked for, across apps, open ones first, then those decided in the last
 * 30 days. Each row says what it is in words, where it stands and who it
 * waits on; the leave balance sits on top.
 */
export class KswMyRequests extends Component {
    static template = "KSW_mobile_ui.MyRequests";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = useState({ data: null, filter: "all" });
        onWillStart(async () => {
            this.state.data = await this.orm.call("res.users", "ksw_my_requests", [], { limit: 60 });
        });
        onMounted(() => document.body.classList.add("ksw_m_full"));
        onWillUnmount(() => document.body.classList.remove("ksw_m_full"));
    }

    get rows() {
        const rows = this.state.data?.rows || [];
        return this.state.filter === "open" ? rows.filter((r) => r.tone === "open") : rows;
    }

    get kswBalanceLabel() {
        const balance = this.state.data?.balance;
        return balance === null || balance === undefined ? "" : _t("%s days", Math.round(balance * 100) / 100);
    }

    kswTone(row) {
        return requestTone(row);
    }

    kswOpenRequest(row) {
        this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: row.model,
            res_id: row.id,
            views: [[false, "form"]],
        });
    }

    newRequest() {
        this.env.bus.trigger("KSW:NEW_SHEET");
    }

    goHome() {
        this.actionService.doAction(HOME_ACTION, { clearBreadcrumbs: true });
    }
}

registry.category("actions").add("ksw_my_requests", KswMyRequests);
