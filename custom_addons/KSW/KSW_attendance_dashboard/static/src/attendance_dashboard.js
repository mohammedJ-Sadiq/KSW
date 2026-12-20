/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { KswBarChart, money, number, openRecords } from "@KSW_erp_dashboard/common/dashboard_common";

export class KswAttendanceDashboard extends Component {
    static template = "KSW_attendance_dashboard.Overview";
    static components = { KswBarChart };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.labels = {
            absent: _t("Absent, no time off"), missing: _t("Missing punch"), lateEarly: _t("Late or left early"),
            deduction: _t("Days with a deduction"), today: _t("Punched today"), sheets: _t("Sheets of the month"),
            todo: _t("Sheets still to send"), overdue: _t("Closed months not sent"), mine: _t("Waiting for me"),
        };
        this.state = useState({ data: null, loading: true, offset: 0 });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("ksw.attendance.dashboard", "get_attendance_data", [this.state.offset]);
        this.state.loading = false;
    }

    shift(delta) {
        this.state.offset = Math.min(this.state.offset + delta, 0);
        return this.load();
    }

    m(value) {
        return money(value, this.state.data?.currency, false);
    }

    n(value) {
        return number(value);
    }

    width(value, rows) {
        const max = Math.max(...rows.map((r) => r.count), 1);
        return `${Math.round((value / max) * 100)}%`;
    }

    openDays(name, domain) {
        return this.action.doAction({
            type: "ir.actions.act_window", name, res_model: "hr.attendance", domain,
            views: [[false, "list"], [false, "form"]], context: { create: false }, target: "current",
        });
    }

    openSheets(name, domain) {
        return openRecords(this.action, name, "ksw.attendance.sheet", domain);
    }

    openWaiting() {
        return this.action.doAction("KSW_attendance_sheet.action_ksw_attendance_sheet_waiting");
    }

    openDaily() {
        return this.action.doAction("KSW_attendance_leave.action_ksw_attendance_daily");
    }

    get trendLabels() {
        return this.state.data.trend.labels;
    }

    get trendSeries() {
        const s = this.state.data.trend.series;
        return [
            { label: this.labels.absent, data: s.absent, color: "#ef4444" },
            { label: this.labels.missing, data: s.missing, color: "#f59e0b" },
            { label: this.labels.lateEarly, data: s.late_early, color: "#3b82f6" },
        ];
    }
}

registry.category("actions").add("ksw_attendance_dashboard", KswAttendanceDashboard);
