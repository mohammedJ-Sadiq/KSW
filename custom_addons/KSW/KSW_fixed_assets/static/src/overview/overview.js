/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDate, formatDate } from "@web/core/l10n/dates";
import { registry } from "@web/core/registry";
import { formatFloat } from "@web/core/utils/numbers";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const MONTHS = Array.from({ length: 12 }, (_, i) => new Date(2000, i, 1).toLocaleString(undefined, { month: "short" }));

/**
 * Fixed Assets Overview: net book value first (SAP Manage Fixed Assets,
 * Dynamics 365 fixed asset workspace), status, value by class, the IAS 16
 * roll-forward for a period, and posted vs planned depreciation by month.
 */
export class KswFixedAssetsOverview extends Component {
    static template = "KSW_fixed_assets.Overview";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.months = MONTHS;
        this.state = useState({ data: null, loading: true, options: { date_from: false, date_to: false } });
        this.labels = {
            title: _t("Fixed Assets"),
            from: _t("From"),
            to: _t("To"),
            cost: _t("Cost"),
            accum: _t("Accumulated Depreciation"),
            nbv: _t("Net Book Value"),
            postedYear: _t("Depreciation posted"),
            plannedYear: _t("still planned this year"),
            lastPosted: _t("Last month posted"),
            due: _t("due, not posted"),
            upToDate: _t("Up to date"),
            run: _t("Run Depreciation"),
            register: _t("Asset Register"),
            running: _t("Running"),
            fully: _t("Fully depreciated (1 SAR)"),
            disposed: _t("Disposed"),
            draft: _t("Draft"),
            assets: _t("assets"),
            byClass: _t("Net book value by class"),
            klass: _t("Class"),
            count: _t("Assets"),
            share: _t("Share"),
            rollForward: _t("Roll-forward (IAS 16)"),
            rollHelp: _t("Read from the general ledger. Opening + additions − disposals = closing, for cost and for accumulated depreciation"),
            opening: _t("Opening"),
            additions: _t("Additions"),
            disposals: _t("Disposals"),
            closing: _t("Closing"),
            charge: _t("Depreciation"),
            byMonth: _t("Depreciation by month"),
            posted: _t("Posted"),
            planned: _t("Planned"),
            total: _t("Total"),
            reconciled: _t("Asset register agrees with the general ledger."),
            glDiff: _t("Asset register differs from the general ledger (register − GL)"),
        };
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("ksw.fixed.asset.overview", "get_data", [this.state.options]);
        Object.assign(this.state.options, data.options);
        this.state.data = data;
        this.state.loading = false;
    }

    setDate(name, ev) {
        if (ev.target.value) {
            this.state.options[name] = ev.target.value;
            this.load();
        }
    }

    get d() {
        return this.state.data;
    }

    // --- navigation ----------------------------------------------------

    openAssets(domain = [], name = null) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: name || this.labels.register,
            res_model: "account.asset",
            views: [[false, "list"], [false, "form"]],
            domain,
            context: { search_default_group_class: 1 },
        });
    }

    openStatus(status) {
        return this.openAssets([["x_status", "=", status]], this.labels[status]);
    }

    openClass(c) {
        return this.openAssets([["profile_id", "=", c.id], ["state", "!=", "draft"]], c.name);
    }

    runDepreciation() {
        return this.action.doAction("account_asset_management.account_asset_compute_action", {
            onClose: () => this.load(),
        });
    }

    // --- display ---------------------------------------------------------

    amount(v) {
        if (!v || Math.abs(v) < 0.005) {
            return "–";
        }
        return formatFloat(v, { digits: [16, this.d.currency.digits] });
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
        return v ? formatDate(deserializeDate(v)) : "–";
    }

    share(c) {
        const total = this.d.totals.nbv || 0;
        return total > 0 ? (c.nbv / total) * 100 : 0;
    }

    statusCount(s) {
        return this.d.status[s]?.count || 0;
    }

    statusNbv(s) {
        return this.d.status[s]?.nbv || 0;
    }

    /** Month columns: posted bar, planned (lighter) stacked above it. */
    get monthCols() {
        const max = Math.max(1, ...this.d.months.map((m) => m.posted + m.planned));
        return this.d.months.map((m, i) => ({
            i,
            label: this.months[i],
            posted: (m.posted / max) * 100,
            planned: (m.planned / max) * 100,
            title: `${this.months[i]} · ${this.labels.posted} ${this.amount(m.posted)} · ${this.labels.planned} ${this.amount(m.planned)}`,
        }));
    }
}

registry.category("actions").add("ksw_fixed_assets_overview", KswFixedAssetsOverview);
