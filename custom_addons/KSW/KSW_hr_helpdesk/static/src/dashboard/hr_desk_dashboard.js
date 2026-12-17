/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { KswBarChart, number, openRecords } from "@KSW_erp_dashboard/common/dashboard_common";

export class KswHrDeskDashboard extends Component {
    static template = "KSW_hr_helpdesk.Overview";
    static components = { KswBarChart };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.labels = {
            open: _t("Open HR requests"), toAssign: _t("To Assign"), overdue: _t("Overdue HR requests"),
            waiting: _t("Waiting for the employee"), resolved: _t("Resolved this month"),
            rated: _t("Rated requests"), approval: _t("Waiting for approval"), handed: _t("Handed over"), received: _t("Received"), resolvedSeries: _t("Resolved"),
            reopened: _t("Reopened requests"), handedResolved: _t("Resolved after a hand-over"),
        };
        this.state = useState({ data: null, loading: true });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("ksw.hr.desk.dashboard", "get_hr_desk_data", []);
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
        return openRecords(this.action, name, "ksw.hr.ticket", domain);
    }

    openAll() {
        return this.action.doAction("KSW_hr_helpdesk.action_hr_ticket_all");
    }

    get weekLabels() {
        return this.state.data.weeks.map((w) => w.label);
    }

    get weekSeries() {
        const w = this.state.data.weeks;
        return [
            { label: this.labels.received, data: w.map((r) => r.received), color: "#3b82f6" },
            { label: this.labels.resolvedSeries, data: w.map((r) => r.resolved), color: "#10b981" },
        ];
    }
}

registry.category("actions").add("ksw_hr_desk_dashboard", KswHrDeskDashboard);
