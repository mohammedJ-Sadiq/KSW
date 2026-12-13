/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { KswBarChart, number } from "@KSW_erp_dashboard/common/dashboard_common";

export class KswLeaveDashboard extends Component {
    static template = "KSW_leave_dashboard.Overview";
    static components = { KswBarChart };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.labels = {
            away: _t("Away today"), back: _t("Back within a week"), waiting: _t("Waiting for approval"),
            mine: _t("Waiting for me"), soon: _t("Starts within 3 days, not approved"),
            returns: _t("Returns not confirmed"), late: _t("Approved after they started"),
            vacation: _t("Vacations"), sick: _t("Sick leave"), other: _t("Other time off"),
        };
        this.state = useState({ data: null, loading: true });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("ksw.leave.dashboard", "get_leave_data", []);
        this.state.loading = false;
    }

    n(value) {
        return number(value);
    }

    width(value, rows) {
        const max = Math.max(...rows.map((r) => r.count), 1);
        return `${Math.round((value / max) * 100)}%`;
    }

    open(name, domain) {
        return this.action.doAction({
            type: "ir.actions.act_window", name, res_model: "hr.leave", domain,
            views: [[false, "list"], [false, "form"]], context: { create: false }, target: "current",
        });
    }

    openWaiting() {
        return this.action.doAction("KSW_annual_leave.action_ksw_leave_waiting");
    }

    get trendLabels() {
        return this.state.data.trend.labels;
    }

    get trendSeries() {
        const t = this.state.data.trend;
        return [
            { label: this.labels.vacation, data: t.vacation, color: "#0ea5e9" },
            { label: this.labels.sick, data: t.sick, color: "#ef4444" },
            { label: this.labels.other, data: t.other, color: "#a3a3a3" },
        ];
    }
}

registry.category("actions").add("ksw_leave_dashboard", KswLeaveDashboard);
