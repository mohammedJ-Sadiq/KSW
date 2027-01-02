/** @odoo-module **/
import { Component, onWillStart, useEffect, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDate } from "@web/core/l10n/dates";
import { dateColumnWidth, dayOf, figureOf, monthOf } from "@KSW_report_kit/kit/cells";
import { download } from "@web/core/network/download";
import { registry } from "@web/core/registry";
import { formatFloat } from "@web/core/utils/numbers";
import { useService } from "@web/core/utils/hooks";
import { useDebounced } from "@web/core/utils/timing";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { ReportPanel, usePagePanel } from "@KSW_report_kit/kit/peek";

/**
 * Collection Target: per collector, this month's target, what came in and
 * what is left; each collector opens into his customer worklist, largest
 * remaining first, and a customer opens beside the table (the report kit's
 * panel) with how his target is made and the receipts behind what he paid.
 * All figures come from ksw.collection.target.get_report (the commission
 * engine), so the page and the commission sheet agree.
 */
export class KswCollectionTarget extends Component {
    static template = "KSW_customer_reps.CollectionTarget";
    static props = { ...standardActionServiceProps };
    static components = { ReportPanel };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        this.panel = usePagePanel(() => this.rowsOnScreen);
        // The receipts of the customer opened beside the table.
        this.docs = useState({ key: null, loading: false, lines: null, more: 0 });
        useEffect(
            () => {
                this.loadReceipts();
            },
            () => [this.panel.key, this.state.data]
        );
        this.state = useState({
            loading: true,
            data: null,
            options: { month: false, amounts: "gross", scope: "all", collector: false, status: false, search: "", mine: true },
            open: {},
        });
        this.labels = {
            title: _t("Collection Target"),
            month: _t("Month"),
            amounts: _t("Amounts"),
            gross: _t("With VAT"),
            net: _t("Without VAT"),
            netHelp: _t("Without VAT is the commission basis (as in the commission workbook)"),
            scope: _t("Customers"),
            all: _t("All ledgers"),
            commission: _t("Commission ledgers"),
            collector: _t("Collector"),
            allCollectors: _t("All collectors"),
            mine: _t("My customers"),
            search: _t("Search customer or account…"),
            excel: _t("Excel"),
            target: _t("Target"),
            collected: _t("Collected"),
            remaining: _t("Remaining"),
            achieved: _t("Achieved"),
            daysLeft: _t("days left"),
            perDay: _t("needed per day"),
            monthOver: _t("month closed"),
            customers: _t("customers"),
            notStarted: _t("Not started"),
            partial: _t("Partly collected"),
            done: _t("Collected"),
            extra: _t("Paid with no target"),
            noCollector: _t("Defaulted / no collector"),
            noCollectorHelp: _t("Customers on a No Commission code (e.g. defaulted accounts) or on a BAS code with no employee: shown apart, not in the totals"),
            customer: _t("Customer"),
            balance: _t("Balance"),
            balanceHelp: _t("Balance at the end of last month"),
            termLong: _t("Payment term"),
            notDue: _t("Not yet due"),
            notDueHelp: _t("Invoices still inside the payment term"),
            lastReceipt: _t("Last receipt"),
            status: _t("Status"),
            days: _t("days"),
            dataTo: _t("BAS data up to"),
            byCollector: _t("By collector"),
            openPartner: _t("Open customer"),
            statement: _t("Statement of account"),
            ledger: _t("BAS ledger"),
            receipts: _t("Receipts"),
            asList: _t("Open as a list"),
            andMore: _t("And more:"),
            about: _t("About"),
            openAll: _t("Open all"),
            closeAll: _t("Close all"),
            noData: _t("No collection target for this month"),
            clear: _t("Clear"),
            total: _t("Total"),
        };
        this.debouncedLoad = useDebounced(() => this.load(), 350);
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("ksw.collection.target", "get_report", [this.state.options]);
        this.state.options.month = data.options.month;
        this.state.data = data;
        this.state.loading = false;
    }

    set(name, value) {
        this.state.options[name] = value;
        this.load();
    }

    onMonth(ev) {
        // <input type="month"> gives YYYY-MM
        if (ev.target.value) {
            this.set("month", `${ev.target.value}-01`);
        }
    }

    get monthValue() {
        return (this.state.options.month || "").slice(0, 7);
    }

    /** December 2026, in the reader's language. */
    get monthLabel() {
        const month = this.state.options.month;
        return month ? monthOf(deserializeDate(month)) : "";
    }

    onSearch(ev) {
        this.state.options.search = ev.target.value;
        this.debouncedLoad();
    }

    toggleStatus(status) {
        this.set("status", this.state.options.status === status ? false : status);
    }

    toggleGroup(group) {
        this.state.open[group.key] = !this.isOpen(group);
    }

    isOpen(group) {
        const v = this.state.open[group.key];
        // A single collector on screen opens by itself.
        return v === undefined ? this.state.data.groups.length === 1 : v;
    }

    get allOpen() {
        return this.state.data.groups.every((g) => this.isOpen(g));
    }

    toggleAll() {
        const open = !this.allOpen;
        for (const g of this.state.data.groups) {
            this.state.open[g.key] = open;
        }
    }

    get kpi() {
        return this.state.data?.kpi;
    }

    // --- the customer opened beside the table ------------------------

    rowKey(group, row) {
        return `${group.key}|${row.account}`;
    }

    /** The customer rows on screen, top to bottom: what the panel steps through. */
    get rowsOnScreen() {
        const rows = [];
        for (const group of this.state.data?.groups || []) {
            if (this.isOpen(group)) {
                for (const row of group.customers_rows) {
                    rows.push({ key: this.rowKey(group, row), group, row });
                }
            }
        }
        return rows;
    }

    rowSubtitle(open) {
        const term = open.row.term_days ? `${open.row.term_days} ${this.labels.days}` : "";
        return [open.row.account, term].filter(Boolean).join(" · ");
    }

    /** BAS lines are finance's: whoever else reads this page gets the
     *  receipts listed here, not the BAS list itself. */
    get canOpenBas() {
        return this.state.data.can_open_bas !== false;
    }

    async loadReceipts() {
        const open = this.panel.row;
        const key = open && open.row.collected ? `${open.key}|${this.state.options.month}|${this.state.options.amounts}` : null;
        if (key === this.docs.key) {
            return;
        }
        Object.assign(this.docs, { key, lines: null, more: 0, loading: Boolean(key) });
        if (!key) {
            return;
        }
        let result = { lines: null, more: 0 };
        try {
            result = await this.orm.silent.call("ksw.collection.target", "panel_receipts", [open.row.account, this.state.options]);
        } catch {
            // No list: the amount and "Open as a list" still say what came in.
        }
        if (this.docs.key === key) {
            Object.assign(this.docs, { lines: result.lines, more: result.more, loading: false });
        }
    }

    get filtered() {
        const o = this.state.options;
        return Boolean(o.collector || o.status || o.search);
    }

    clearFilters() {
        Object.assign(this.state.options, { collector: false, status: false, search: "", mine: false });
        this.load();
    }

    // --- drill-downs -------------------------------------------------

    async openReceipts(row) {
        const action = await this.orm.call("ksw.collection.target", "action_receipts", [row.account, this.state.options]);
        return this.action.doAction(action);
    }

    async openLedger(row) {
        const action = await this.orm.call("ksw.collection.target", "action_ledger", [row.account, this.state.options]);
        return this.action.doAction(action);
    }

    openPartner(row) {
        if (row.partner_id) {
            return this.action.doAction({
                type: "ir.actions.act_window", res_model: "res.partner",
                res_id: row.partner_id, views: [[false, "form"]],
            });
        }
    }

    async openStatement(row) {
        const action = await this.orm.call("ksw.collection.target", "action_statement", [row.partner_id, this.state.options]);
        if (action) {
            return this.action.doAction(action);
        }
    }

    async exportExcel() {
        this.ui.block();
        try {
            await download({ url: "/ksw/collection_target/xlsx", data: { options: JSON.stringify(this.state.options) } });
        } finally {
            this.ui.unblock();
        }
    }

    // --- display -----------------------------------------------------

    amount(v) {
        if (!v || Math.abs(v) < 0.005) {
            return "–";
        }
        return figureOf(formatFloat(v, { digits: [16, this.state.data.currency.digits] }));
    }

    compact(v) {
        if (!v || Math.abs(v) < 0.005) {
            return "0";
        }
        return figureOf(formatFloat(v, { humanReadable: true, decimals: 1 }));
    }

    pct(v) {
        return figureOf(`${formatFloat(v || 0, { digits: [16, 1] })}%`);
    }

    /** The date column is as wide as the widest day of this language. */
    get dateColumn() {
        return `width: ${dateColumnWidth()}px`;
    }

    /** 31 Dec 2026: a month in letters cannot be read as a day. */
    date(v) {
        return v ? dayOf(deserializeDate(v)) : "";
    }

    bar(v) {
        return `width: ${Math.max(0, Math.min(v || 0, 100))}%`;
    }

    statusLabel(s) {
        return { not_started: this.labels.notStarted, partial: this.labels.partial, done: this.labels.done, extra: this.labels.extra }[s];
    }

    statusTone(s) {
        return { not_started: "bad", partial: "warn", done: "ok", extra: "info" }[s];
    }
}

registry.category("actions").add("ksw_collection_target", KswCollectionTarget);
