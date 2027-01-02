/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDate } from "@web/core/l10n/dates";
import { dateColumnWidth, dayOf, figureOf } from "@KSW_report_kit/kit/cells";
import { download } from "@web/core/network/download";
import { registry } from "@web/core/registry";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { formatFloat } from "@web/core/utils/numbers";
import { useService } from "@web/core/utils/hooks";
import { useDebounced } from "@web/core/utils/timing";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { ReportPanel, usePagePanel } from "@KSW_report_kit/kit/peek";

const CREDITS = -1;
// The documents of one age listed beside the table before "and N more".
const PANEL_DOCUMENTS = 40;

/**
 * Aged Partner Balance: one row per partner, age columns that fit the page,
 * and a click opens the partner beside the table: who he is, what he owes by
 * age and every open document, each a link to itself (the report kit's
 * panel). The server (ksw.aged.balance.get_report) does all the arithmetic,
 * so the page, the PDF and the Excel file always show the same numbers; the
 * page only sorts and draws.
 */
export class KswAgedBalance extends Component {
    static template = "KSW_accounting_ux.AgedBalance";
    static props = { ...standardActionServiceProps };
    static components = { Dropdown, DropdownItem, ReportPanel };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        this.panel = usePagePanel(() => this.rowsOnScreen);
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
            collapsed: {},
            sortKey: "total",
            sortDesc: true,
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
            terms: _t("Payment terms"),
            limit: _t("Credit limit"),
            lastPayment: _t("Last payment"),
            excel: _t("Excel"),
            pdf: _t("PDF"),
            partner: _t("Partner"),
            unapplied: _t("Unapplied"),
            unappliedHelp: _t("Payments and credit notes not yet matched to an invoice"),
            unappliedNote: _t("not matched yet"),
            unappliedShort: _t("unapplied"),
            total: _t("Total"),
            overdueHelp: _t("Overdue as a share of the open items"),
            totalBalance: _t("Total balance"),
            overdue: _t("Overdue"),
            over90: _t("Over 90 days overdue"),
            dso: _t("Days to collect"),
            dpo: _t("Days to pay"),
            dsoHelp: _t("Days of sales outstanding: balance ÷ sales of the last 90 days × 90"),
            dpoHelp: _t("Days of payables outstanding: balance ÷ purchases of the last 90 days × 90"),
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
            balance: _t("Balance"),
            about: _t("About"),
            phone: _t("Phone"),
            email: _t("Email"),
            customer: _t("Customer"),
            vendor: _t("Vendor"),
            openDocuments: _t("Open documents"),
            asList: _t("Open as a list"),
            andMore: _t("And more:"),
            exportPartners: _t("Partners"),
            exportDocuments: _t("Partners and their documents"),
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
            this.panel.close();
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

    /** The partner rows on screen, top to bottom: what the panel steps through. */
    get rowsOnScreen() {
        const rows = [];
        for (const group of this.groups) {
            if (this.grouped && this.state.collapsed[group.key]) {
                continue;
            }
            for (const partner of group.partners) {
                rows.push({ key: this.partnerKey(group, partner), group, partner });
            }
        }
        return rows;
    }

    overduePct(acc) {
        return acc.open_items > 0 ? (acc.overdue / acc.open_items) * 100 : 0;
    }

    // ------------------------------------------------------------------
    // The partner opened beside the table
    // ------------------------------------------------------------------

    get partnerKind() {
        return {
            receivable: this.labels.customer,
            payable: this.labels.vendor,
            both: this.labels.partner,
        }[this.state.options.mode];
    }

    partnerSubtitle(partner) {
        const terms = partner.payment_term
            ? partner.payment_term + (partner.grace_days ? ` +${partner.grace_days} ${this.labels.grace}` : "")
            : "";
        return [partner.ref, terms].filter(Boolean).join(" · ");
    }

    partnerFacts(partner) {
        const lastPayment = partner.last_payment_date
            ? `${this.date(partner.last_payment_date)} · ${this.amount(partner.last_payment_amount)}`
            : "";
        return [
            { key: "last", label: this.labels.lastPayment, value: lastPayment },
            { key: "collector", label: this.labels.collector, value: partner.collector },
            { key: "salesperson", label: this.labels.salesperson, value: partner.salesperson },
            { key: "phone", label: this.labels.phone, value: partner.phone, href: partner.phone && `tel:${partner.phone}` },
            { key: "email", label: this.labels.email, value: partner.email, href: partner.email && `mailto:${partner.email}` },
        ].filter((fact) => fact.value);
    }

    /** The open documents by age, oldest age first (what to chase first),
     *  unapplied payments last. A long age lists its first documents and
     *  says how many more: the list of them all is one click away. */
    panelDocuments(partner) {
        const ages = new Map();
        for (const line of partner.lines) {
            if (!ages.has(line.bucket)) {
                ages.set(line.bucket, []);
            }
            ages.get(line.bucket).push(line);
        }
        const order = (bucket) => (bucket === CREDITS ? -1 : bucket);
        return [...ages.entries()]
            .sort((a, b) => order(b[0]) - order(a[0]))
            .map(([bucket, lines]) => ({
                bucket,
                label: bucket === CREDITS ? this.labels.unapplied : this.columns[bucket]?.label,
                tone: bucket === CREDITS ? "" : this.tone(bucket),
                count: lines.length,
                total: lines.reduce((sum, line) => sum + line.residual, 0),
                lines: lines.slice(0, PANEL_DOCUMENTS),
                more: Math.max(0, lines.length - PANEL_DOCUMENTS),
            }));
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

    /** What the page shows, as a file. `details` lists every open document
     *  under its partner. A sheet has the room for every partner column; a
     *  printed page keeps the ones the export itself picks. */
    exportOptions(details, columns) {
        return {
            ...this.requestOptions,
            details,
            sort: this.state.sortKey.startsWith("b") ? "total" : this.state.sortKey,
            sort_desc: this.state.sortDesc,
            columns,
        };
    }

    async exportExcel(details) {
        const columns = { salesperson: true, collector: true, terms: true, limit: true, last_payment: true };
        this.ui.block();
        try {
            await download({
                url: "/ksw/aged_balance/xlsx",
                data: { options: JSON.stringify(this.exportOptions(details, columns)) },
            });
        } finally {
            this.ui.unblock();
        }
    }

    exportPdf(details) {
        return this.action.doAction({
            type: "ir.actions.report",
            report_type: "qweb-pdf",
            report_name: "KSW_accounting_ux.report_aged_balance",
            report_file: "KSW_accounting_ux.report_aged_balance",
            data: { options: this.exportOptions(details, {}) },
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
        return figureOf(formatFloat(value, { digits: [16, this.state.data.currency.digits] }));
    }

    compact(value) {
        if (!value || Math.abs(value) < 0.005) {
            return "0";
        }
        return figureOf(formatFloat(value, { humanReadable: true, decimals: 1 }));
    }

    pct(value) {
        return figureOf(`${formatFloat(value || 0, { digits: [16, 1] })}%`);
    }

    /** The date column is as wide as the widest day of this language. */
    get dateColumn() {
        return `width: ${dateColumnWidth()}px`;
    }

    /** 31 Dec 2026: a month in letters cannot be read as a day. */
    date(value) {
        return value ? dayOf(deserializeDate(value)) : "";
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

    lateTone(line) {
        if (line.overdue_days > 90) {
            return "is_bad";
        }
        return line.overdue_days > 0 ? "is_warn" : "";
    }

    get emptyText() {
        return this.hasFilters ? this.labels.noMatch : this.labels.noData;
    }
}

registry.category("actions").add("ksw_aged_balance", KswAgedBalance);
