/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDate, formatDate } from "@web/core/l10n/dates";
import { download } from "@web/core/network/download";
import { registry } from "@web/core/registry";
import { formatFloat } from "@web/core/utils/numbers";
import { useService } from "@web/core/utils/hooks";
import { useDebounced } from "@web/core/utils/timing";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const MONTHS = Array.from({ length: 12 }, (_, i) =>
    new Date(2000, i, 1).toLocaleString(undefined, { month: "short" })
);

/**
 * Sales Target vs Actual per salesperson, month and year to date, without
 * VAT — the commission summary's basis. Figures from ksw.sales.target.
 */
export class KswSalesTarget extends Component {
    static template = "KSW_customer_reps.SalesTarget";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        this.months = MONTHS;
        this.state = useState({
            loading: true, data: null, open: {},
            options: { month: false, salesperson: false, search: "", mine: true },
        });
        this.labels = {
            title: _t("Sales Target"),
            withoutVat: _t("Without VAT, as in the commission summary"),
            salesperson: _t("Salesperson"),
            allSalespeople: _t("All salespeople"),
            mine: _t("My customers"),
            search: _t("Search customer or account…"),
            excel: _t("Excel"),
            sales: _t("Sales"),
            target: _t("Target"),
            actual: _t("Actual"),
            achieved: _t("Achieved"),
            gap: _t("Difference"),
            ytd: _t("Year to date"),
            annual: _t("Year target"),
            daysLeft: _t("days left"),
            perDay: _t("needed per day"),
            monthOver: _t("month closed"),
            onTrack: _t("On track"),
            onTrackHelp: _t("Salespeople whose sales have kept pace with the share of the month already gone"),
            of: _t("of"),
            noSalesperson: _t("Sales with no salesperson"),
            noSalespersonHelp: _t("Sales on a BAS code with no employee or a No Commission code: shown apart, not in the totals"),
            byMonth: _t("By month"),
            bySalesperson: _t("By salesperson"),
            customer: _t("Customer"),
            thisMonth: _t("This month"),
            share: _t("Share"),
            thisYear: _t("This year"),
            lastInvoice: _t("Last invoice"),
            customers: _t("customers"),
            noProfile: _t("no target set"),
            dataTo: _t("BAS data up to"),
            noData: _t("No sales or targets for this month"),
            clear: _t("Clear"),
            total: _t("Total"),
            openPartner: _t("Open customer"),
            invoices: _t("Invoices"),
            withTarget: _t("salespeople with a target"),
            otherSales: _t("Other sales"),
            otherSalesHelp: _t("Sales of people with no sales target (e.g. collectors) and of BAS codes with no employee: not compared with any target"),
            allSales: _t("All sales"),
            monthEnd: _t("BAS invoices credit customers at month end: this month fills in about 10 days after it closes"),
        };
        this.debouncedLoad = useDebounced(() => this.load(), 350);
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("ksw.sales.target", "get_report", [this.state.options]);
        this.state.options.month = data.options.month;
        this.state.data = data;
        this.state.loading = false;
    }

    set(name, value) {
        this.state.options[name] = value;
        this.load();
    }

    onMonth(ev) {
        if (ev.target.value) {
            this.set("month", `${ev.target.value}-01`);
        }
    }

    get monthValue() {
        return (this.state.options.month || "").slice(0, 7);
    }

    get monthIndex() {
        return Number(this.monthValue.slice(5, 7)) || 0;
    }

    onSearch(ev) {
        this.state.options.search = ev.target.value;
        this.debouncedLoad();
    }

    clearFilters() {
        Object.assign(this.state.options, { salesperson: false, search: "", mine: false });
        this.load();
    }

    get filtered() {
        const o = this.state.options;
        return Boolean(o.salesperson || o.search);
    }

    isOpen(p) {
        const v = this.state.open[p.key];
        return v === undefined ? this.state.data.people.length === 1 : v;
    }

    toggle(p) {
        this.state.open[p.key] = !this.isOpen(p);
    }

    get kpi() {
        return this.state.data?.kpi;
    }

    get assigned() {
        return this.state.data.people.filter((p) => !p.no_salesperson && p.annual_target > 0);
    }

    get unassigned() {
        return this.state.data.people.filter((p) => p.no_salesperson);
    }

    // --- chart -------------------------------------------------------

    /** Columns for a 12-month strip: actual bar + target tick, as % of the max. */
    strip(trend) {
        const max = Math.max(1, ...trend.map((t) => Math.max(t.target || 0, t.actual || 0)));
        return trend.map((t, i) => ({
            i,
            label: this.months[i],
            actual: t.actual,
            target: t.target,
            h: t.actual === null ? 0 : Math.max(0, (t.actual / max) * 100),
            tick: t.target ? (t.target / max) * 100 : null,
            future: t.actual === null,
            hit: t.actual !== null && t.target > 0 && t.actual >= t.target,
            current: i + 1 === this.monthIndex,
            title: `${this.months[i]} · ${this.labels.actual} ${t.actual === null ? "–" : this.amount(t.actual)} · ${this.labels.target} ${this.amount(t.target)}`,
        }));
    }

    // --- drill-downs -------------------------------------------------

    async openInvoices(row, ytd) {
        const action = await this.orm.call("ksw.sales.target", "action_invoices", [row.account, this.state.options, ytd]);
        return this.action.doAction(action);
    }

    openPartner(row) {
        if (row.partner_id) {
            return this.action.doAction({ type: "ir.actions.act_window", res_model: "res.partner", res_id: row.partner_id, views: [[false, "form"]] });
        }
    }

    async exportExcel() {
        this.ui.block();
        try {
            await download({ url: "/ksw/sales_target/xlsx", data: { options: JSON.stringify(this.state.options) } });
        } finally {
            this.ui.unblock();
        }
    }

    // --- display -----------------------------------------------------

    amount(v) {
        if (!v || Math.abs(v) < 0.005) {
            return "–";
        }
        return formatFloat(v, { digits: [16, this.state.data.currency.digits] });
    }

    compact(v) {
        if (!v || Math.abs(v) < 0.005) {
            return "0";
        }
        return formatFloat(v, { humanReadable: true, decimals: 1 });
    }

    pct(v) {
        return `${formatFloat(v || 0, { digits: [16, 1] })}%`;
    }

    date(v) {
        return v ? formatDate(deserializeDate(v)) : "";
    }

    bar(v) {
        return `width: ${Math.max(0, Math.min(v || 0, 100))}%`;
    }

    gapClass(v) {
        return v >= 0 ? "text-success" : "text-danger";
    }
}

registry.category("actions").add("ksw_sales_target", KswSalesTarget);
