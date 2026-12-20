/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDate, formatDate } from "@web/core/l10n/dates";
import { download } from "@web/core/network/download";
import { registry } from "@web/core/registry";
import { browser } from "@web/core/browser/browser";
import { formatFloat } from "@web/core/utils/numbers";
import { useService } from "@web/core/utils/hooks";
import { useDebounced } from "@web/core/utils/timing";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const CREDITS = -1;
const COLUMNS_KEY = "ksw_aged_balance_columns";
const OPTIONAL_COLUMNS = ["salesperson", "collector", "terms", "limit", "last_payment"];

/**
 * Aged Partner Balance: one row per partner, age columns, unapplied credits
 * apart, partner context, and every figure opens the items behind it.
 * The server (ksw.aged.balance.get_report) does all the arithmetic, so the
 * page, the PDF and the Excel file always show the same numbers; the page
 * only sorts, unfolds and draws.
 */
export class KswAgedBalance extends Component {
    static template = "KSW_accounting_ux.AgedBalance";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        const ctx = this.props.action?.context || {};
        this.state = useState({
            loading: true,
            data: null,
            options: {
                mode: ctx.default_mode || "receivable",
                date_at: false,
                basis: "due",
                period: 30,
                config_id: false,
                group_by: "none",
                search: "",
                bucket: null,
                overdue_only: false,
                over_limit_only: false,
            },
            details: false,
            expanded: {},
            collapsed: {},
            sortKey: "total",
            sortDesc: true,
            columns: this.loadColumns(),
            columnsMenu: false,
        });
        this.labels = {
            receivable: _t("Receivable"),
            payable: _t("Payable"),
            both: _t("Both"),
            asOf: _t("As of"),
            basedOn: _t("Aged by"),
            dueDate: _t("Due date"),
            docDate: _t("Document date"),
            period: _t("Period"),
            days: _t("days"),
            groupBy: _t("Group by"),
            none: _t("Partner"),
            salesperson: _t("Salesperson"),
            collector: _t("Collector"),
            collectionTarget: _t("Collection Target"),
            branch: _t("Branch"),
            account: _t("Account"),
            search: _t("Search partner or reference…"),
            overdueOnly: _t("Overdue only"),
            overLimitOnly: _t("Over credit limit"),
            details: _t("Show documents"),
            columns: _t("Columns"),
            terms: _t("Payment terms"),
            limit: _t("Credit limit"),
            lastPayment: _t("Last payment"),
            excel: _t("Excel"),
            pdf: _t("PDF"),
            partner: _t("Partner"),
            unapplied: _t("Unapplied"),
            unappliedHelp: _t("Payments and credit notes not yet matched to an invoice"),
            total: _t("Total"),
            overduePct: _t("Overdue %"),
            totalBalance: _t("Total balance"),
            overdue: _t("Overdue"),
            over90: _t("Over 90 days overdue"),
            dso: _t("DSO"),
            dpo: _t("DPO"),
            dsoHelp: _t("Days of sales outstanding: balance ÷ sales of the last 90 days × 90"),
            dpoHelp: _t("Days of payables outstanding: balance ÷ purchases of the last 90 days × 90"),
            last90: _t("last 90 days"),
            top10: _t("Top 10 partners"),
            ofBalance: _t("of the balance"),
            ofOpen: _t("of open items"),
            overLimit: _t("Over credit limit"),
            customers: _t("partners"),
            inclOpening: _t("incl. opening balances"),
            agingTitle: _t("Open items by age"),
            filteredBy: _t("Filtered by"),
            clear: _t("Clear"),
            noData: _t("Nothing open on this date"),
            noMatch: _t("No partner matches the filters"),
            openPartner: _t("Open partner"),
            statement: _t("Statement of account"),
            ledger: _t("Partner ledger"),
            allItems: _t("All open items"),
            opening: _t("Opening balance"),
            daysLate: _t("days late"),
            dueIn: _t("due in"),
            due: _t("Due"),
            of: _t("of"),
            showing: _t("Showing"),
            noPartner: _t("No partner"),
            overLimitBadge: _t("Over limit"),
            grace: _t("grace"),
            print: _t("Print"),
            config: _t("Intervals"),
            byPeriod: _t("Every"),
        };
        this.debouncedLoad = useDebounced(() => this.load(), 350);
        onWillStart(() => this.load());
    }

    // ------------------------------------------------------------------
    // Data
    // ------------------------------------------------------------------

    get requestOptions() {
        return { ...this.state.options };
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("ksw.aged.balance", "get_report", [this.requestOptions]);
        this.state.options.date_at = data.options.date_at;
        this.state.data = data;
        this.state.loading = false;
    }

    setOption(name, value) {
        this.state.options[name] = value;
        if (name === "mode") {
            // A bucket or an over-limit filter from the other side means nothing here.
            this.state.options.bucket = null;
            this.state.options.over_limit_only = false;
            this.state.expanded = {};
        }
        this.load();
    }

    onDateChange(ev) {
        if (ev.target.value) {
            this.setOption("date_at", ev.target.value);
        }
    }

    /** "p30" = every 30 days, "c7" = Aged Report Intervals configuration 7. */
    onPeriodChange(value) {
        if (value.startsWith("c")) {
            this.state.options.config_id = Number(value.slice(1));
        } else {
            this.state.options.config_id = false;
            this.state.options.period = Number(value.slice(1));
        }
        this.state.options.bucket = null;
        this.load();
    }

    onSearchInput(ev) {
        this.state.options.search = ev.target.value;
        this.debouncedLoad();
    }

    toggleOption(name) {
        this.setOption(name, !this.state.options[name]);
    }

    toggleBucket(index) {
        this.setOption("bucket", this.state.options.bucket === index ? null : index);
    }

    clearFilters() {
        Object.assign(this.state.options, {
            search: "", bucket: null, overdue_only: false, over_limit_only: false,
        });
        this.load();
    }

    get hasFilters() {
        const o = this.state.options;
        return Boolean(o.search || o.bucket !== null || o.overdue_only || o.over_limit_only);
    }

    get filterChips() {
        const o = this.state.options;
        const chips = [];
        if (o.bucket !== null) {
            chips.push(o.bucket === CREDITS ? this.labels.unapplied : this.columns[o.bucket]?.label);
        }
        if (o.overdue_only) {
            chips.push(this.labels.overdueOnly);
        }
        if (o.over_limit_only) {
            chips.push(this.labels.overLimitOnly);
        }
        if (o.search) {
            chips.push(`“${o.search}”`);
        }
        return chips;
    }

    // ------------------------------------------------------------------
    // Columns
    // ------------------------------------------------------------------

    loadColumns() {
        const defaults = { salesperson: false, collector: false, terms: true, limit: true, last_payment: true };
        try {
            const saved = JSON.parse(browser.localStorage.getItem(COLUMNS_KEY) || "{}");
            for (const key of OPTIONAL_COLUMNS) {
                if (typeof saved[key] === "boolean") {
                    defaults[key] = saved[key];
                }
            }
        } catch {
            // Storage unavailable: the defaults are fine.
        }
        return defaults;
    }

    toggleColumn(key) {
        this.state.columns[key] = !this.state.columns[key];
        try {
            browser.localStorage.setItem(COLUMNS_KEY, JSON.stringify(this.state.columns));
        } catch {
            // Not remembered, still applied.
        }
    }

    show(key) {
        if (key === "limit" && !this.hasLimits) {
            return false;
        }
        return this.state.columns[key];
    }

    /** Credit limits only exist on the customer side, and often nowhere at all. */
    get hasLimits() {
        if (this.state.options.mode === "payable" || !this.state.data) {
            return false;
        }
        return this.state.data.groups.some((g) => g.partners.some((p) => p.credit_limit));
    }

    get optionalColumns() {
        return [
            { key: "salesperson", label: this.labels.salesperson },
            { key: "collector", label: this.labels.collector },
            { key: "terms", label: this.labels.terms },
            { key: "limit", label: this.labels.limit },
            { key: "last_payment", label: this.labels.lastPayment },
        ].filter((c) => c.key !== "limit" || this.hasLimits);
    }

    get infoColspan() {
        return 1 + OPTIONAL_COLUMNS.filter((k) => this.show(k)).length;
    }

    get columns() {
        return this.state.data?.columns || [];
    }

    get splitCredits() {
        return this.state.options.mode !== "both";
    }

    get periodChoices() {
        return [7, 15, 30, 60, 90];
    }

    // ------------------------------------------------------------------
    // Rows
    // ------------------------------------------------------------------

    sortBy(key) {
        if (this.state.sortKey === key) {
            this.state.sortDesc = !this.state.sortDesc;
        } else {
            this.state.sortKey = key;
            this.state.sortDesc = key !== "name";
        }
    }

    sortIcon(key) {
        if (this.state.sortKey !== key) {
            return "";
        }
        return this.state.sortDesc ? "fa-caret-down" : "fa-caret-up";
    }

    sortValue(p, key) {
        if (key.startsWith("b")) {
            return p.buckets[Number(key.slice(1))] || 0;
        }
        if (key === "name") {
            return (p.name || "").toLowerCase();
        }
        if (key === "last_payment_date") {
            return p.last_payment_date || "";
        }
        return p[key] || 0;
    }

    get groups() {
        const data = this.state.data;
        if (!data) {
            return [];
        }
        const key = this.state.sortKey;
        const dir = this.state.sortDesc ? -1 : 1;
        return data.groups.map((g) => ({
            ...g,
            partners: [...g.partners].sort((a, b) => {
                const va = this.sortValue(a, key);
                const vb = this.sortValue(b, key);
                return (va < vb ? -1 : va > vb ? 1 : 0) * dir;
            }),
        }));
    }

    get grouped() {
        return this.state.options.group_by !== "none";
    }

    partnerKey(group, partner) {
        return `${group.key}-${partner.id}`;
    }

    isExpanded(group, partner) {
        const toggled = this.state.expanded[this.partnerKey(group, partner)];
        return toggled === undefined ? this.state.details : toggled;
    }

    toggleExpanded(group, partner) {
        const key = this.partnerKey(group, partner);
        this.state.expanded[key] = !this.isExpanded(group, partner);
    }

    toggleDetails() {
        this.state.details = !this.state.details;
        this.state.expanded = {};
    }

    toggleGroup(group) {
        this.state.collapsed[group.key] = !this.state.collapsed[group.key];
    }

    // ------------------------------------------------------------------
    // Drill-downs
    // ------------------------------------------------------------------

    linesIn(lines, bucket) {
        return lines.filter((l) => bucket === undefined || l.bucket === bucket).map((l) => l.id);
    }

    openLines(lines, bucket, title) {
        const ids = this.linesIn(lines, bucket);
        if (!ids.length) {
            return;
        }
        return this.orm
            .call("ksw.aged.balance", "action_open_lines", [ids, title])
            .then((action) => this.action.doAction(action));
    }

    openPartnerLines(partner, bucket) {
        const label = bucket === undefined ? this.labels.allItems
            : bucket === CREDITS ? this.labels.unapplied : this.columns[bucket].label;
        return this.openLines(partner.lines, bucket, `${partner.name} · ${label}`);
    }

    openGroupLines(group, bucket) {
        const lines = group.partners.flatMap((p) => p.lines);
        const label = bucket === undefined ? this.labels.total
            : bucket === CREDITS ? this.labels.unapplied : this.columns[bucket].label;
        return this.openLines(lines, bucket, `${group.name || this.labels.allItems} · ${label}`);
    }

    openTotalLines(bucket) {
        const lines = this.groups.flatMap((g) => g.partners.flatMap((p) => p.lines));
        const label = bucket === undefined ? this.labels.allItems
            : bucket === CREDITS ? this.labels.unapplied : this.columns[bucket].label;
        return this.openLines(lines, bucket, label);
    }

    openMove(line) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "account.move",
            res_id: line.move_id,
            views: [[false, "form"]],
        });
    }

    openPartner(partner) {
        if (!partner.id) {
            return;
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "res.partner",
            res_id: partner.id,
            views: [[false, "form"]],
        });
    }

    async openStatement(partner) {
        const action = await this.orm.call("ksw.aged.balance", "action_open_statement", [partner.id, this.requestOptions]);
        return this.action.doAction(action);
    }

    async openLedger(partner) {
        const action = await this.orm.call("ksw.aged.balance", "action_open_ledger", [partner.id, this.requestOptions]);
        return this.action.doAction(action);
    }

    // ------------------------------------------------------------------
    // Export
    // ------------------------------------------------------------------

    get exportOptions() {
        return {
            ...this.requestOptions,
            details: this.state.details,
            sort: this.state.sortKey.startsWith("b") ? "total" : this.state.sortKey,
            sort_desc: this.state.sortDesc,
            columns: this.state.columns,
        };
    }

    async exportExcel() {
        this.ui.block();
        try {
            await download({
                url: "/ksw/aged_balance/xlsx",
                data: { options: JSON.stringify(this.exportOptions) },
            });
        } finally {
            this.ui.unblock();
        }
    }

    exportPdf() {
        return this.action.doAction({
            type: "ir.actions.report",
            report_type: "qweb-pdf",
            report_name: "KSW_accounting_ux.report_aged_balance",
            report_file: "KSW_accounting_ux.report_aged_balance",
            data: { options: this.exportOptions },
        });
    }

    // ------------------------------------------------------------------
    // Display
    // ------------------------------------------------------------------

    /** The Collection Target page lives in KSW_customer_reps, when installed. */
    get hasCollectionTarget() {
        return registry.category("actions").contains("ksw_collection_target");
    }

    openCollectionTarget() {
        return this.action.doAction({ type: "ir.actions.client", tag: "ksw_collection_target" });
    }

    get title() {
        return {
            receivable: _t("Aged Receivables"),
            payable: _t("Aged Payables"),
            both: _t("Aged Partner Balance"),
        }[this.state.options.mode];
    }

    get kpi() {
        return this.state.data?.kpi;
    }

    amount(value) {
        if (!value || Math.abs(value) < 0.005) {
            return "–";
        }
        return formatFloat(value, { digits: [16, this.state.data.currency.digits] });
    }

    compact(value) {
        if (!value || Math.abs(value) < 0.005) {
            return "0";
        }
        return formatFloat(value, { humanReadable: true, decimals: 1 });
    }

    pct(value) {
        return `${formatFloat(value || 0, { digits: [16, 1] })}%`;
    }

    date(value) {
        return value ? formatDate(deserializeDate(value)) : "";
    }

    share(value) {
        const open = this.kpi?.open_items || 0;
        return open > 0 ? (Math.max(value, 0) / open) * 100 : 0;
    }

    /** Stacked bar: only the buckets that hold something, as % of open items. */
    get agingSegments() {
        const kpi = this.kpi;
        if (!kpi) {
            return [];
        }
        return this.columns.map((col, index) => ({
            index,
            label: col.label,
            amount: kpi.buckets[index] || 0,
            share: this.share(kpi.buckets[index] || 0),
            tone: this.tone(index),
        }));
    }

    tone(index) {
        // 0 = not due (neutral); overdue columns step through one ramp, darker = older.
        return index === 0 ? "o_ksw_ag_t0" : `o_ksw_ag_t${Math.min(index, 5)}`;
    }

    lateText(line) {
        if (line.overdue_days > 0) {
            return `${line.overdue_days} ${this.labels.daysLate}`;
        }
        if (line.overdue_days < 0) {
            return `${this.labels.dueIn} ${-line.overdue_days} ${this.labels.days}`;
        }
        return this.labels.due;
    }

    lateClass(line) {
        if (line.overdue_days > 90) {
            return "text-danger fw-semibold";
        }
        if (line.overdue_days > 0) {
            return "text-warning-emphasis";
        }
        return "text-muted";
    }

    get emptyText() {
        return this.hasFilters ? this.labels.noMatch : this.labels.noData;
    }
}

registry.category("actions").add("ksw_aged_balance", KswAgedBalance);
