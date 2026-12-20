/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { KswBarChart, money, number, openRecords } from "@KSW_erp_dashboard/common/dashboard_common";

export class KswDeductionDashboard extends Component {
    static template = "KSW_deduction_dashboard.Overview";
    static components = { KswBarChart };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.labels = {
            outstanding: _t("Outstanding installments"), due: _t("Due in this payroll"),
            overdue: _t("Overdue installments"), collected: _t("Collected last month"),
            missed: _t("Not collected last month"), consent: _t("Loans without the signed consent"),
            added: _t("Added this month"), collectedSeries: _t("Collected"), pendingSeries: _t("To collect"),
        };
        this.state = useState({ data: null, loading: true });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("ksw.deduction.dashboard", "get_deduction_data", []);
        this.state.loading = false;
    }

    m(value, short = true) {
        return money(value, this.state.data?.currency, short);
    }

    n(value) {
        return number(value);
    }

    width(value, rows, key = "amount") {
        const max = Math.max(...rows.map((r) => Math.abs(r[key])), 1);
        return `${Math.round((Math.abs(value) / max) * 100)}%`;
    }

    openLines(name, domain) {
        return openRecords(this.action, name, "ksw.deduction.line", domain);
    }

    openDeductions(name, domain) {
        return openRecords(this.action, name, "ksw.deduction", domain);
    }

    openStandard() {
        return this.action.doAction("KSW_deduction.action_ksw_deduction_all");
    }

    get trendLabels() {
        return this.state.data.trend.map((t) => t.label);
    }

    get trendSeries() {
        const t = this.state.data.trend;
        return [
            { label: this.labels.collectedSeries, data: t.map((r) => r.collected), color: "#10b981" },
            { label: this.labels.pendingSeries, data: t.map((r) => r.pending), color: "#3b82f6" },
        ];
    }
}

registry.category("actions").add("ksw_deduction_dashboard", KswDeductionDashboard);
