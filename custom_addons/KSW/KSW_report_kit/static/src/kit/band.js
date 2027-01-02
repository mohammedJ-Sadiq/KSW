/** What a report says about itself, above the list: the selection in words,
 *  and the figures of the rows currently shown.
 *
 *  Both come from the server as text (`ksw_selection` on the selection screen,
 *  `ksw_summary` on the rows), so a report decides its own figures and this
 *  band only draws them. The figures follow the search (they are asked again
 *  for the list's own domain), and one that is a question in itself (what is
 *  not invoiced yet) is a button that narrows the list to it.
 */
import { Component, onWillStart, onWillUpdateProps, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

export class ReportBand extends Component {
    static template = "KSW_report_kit.Band";
    static props = { list: Object };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ summary: null, selection: [] });
        this.domainKey = null;
        onWillStart(() => Promise.all([this.loadSelection(), this.loadSummary(this.props)]));
        // Not awaited: the list does not wait for its own summary.
        onWillUpdateProps((next) => {
            this.loadSummary(next);
        });
    }

    /** The selection screen of this report: what the rows' wizard_id points to. */
    get wizardModel() {
        const field = this.props.list.fields.wizard_id;
        return field ? field.relation : false;
    }

    get wizardId() {
        const fromContext = this.props.list.context.ksw_rk_wizard_id;
        if (fromContext) {
            return fromContext;
        }
        const leaf = this.props.list.domain.find(
            (term) => Array.isArray(term) && term[0] === "wizard_id" && term[1] === "="
        );
        return leaf ? leaf[2] : false;
    }

    async loadSelection() {
        if (this.wizardModel && this.wizardId) {
            this.state.selection = await this.orm.call(this.wizardModel, "ksw_selection", [
                [this.wizardId],
            ]);
        }
    }

    async loadSummary(props) {
        const domain = props.list.domain;
        const key = JSON.stringify(domain);
        if (key === this.domainKey) {
            return;
        }
        this.domainKey = key;
        // With the list's own context: a model that carries more than one
        // page (delivery notes and stock transfers are both stock.picking)
        // tells them apart by a key of the page's action (`ksw_page`).
        const summary = await this.orm.call(props.list.resModel, "ksw_summary", [domain], {
            context: props.list.context,
        });
        if (key === this.domainKey) {
            this.state.summary = summary;
        }
    }

    get figures() {
        return (this.state.summary.figures || []).filter(
            (figure) => !figure.optional || figure.values.length || this.isOn(figure.filter)
        );
    }

    get shortcuts() {
        const shortcuts = this.state.summary.shortcuts || [];
        return shortcuts.length > 1 ? shortcuts : [];
    }

    toneOf(figure) {
        return figure.values.length && figure.tone ? `is_${figure.tone}` : "";
    }

    // ------------------------------------------------------------------
    // Figures as filters
    // ------------------------------------------------------------------
    searchItem(name) {
        return name && this.env.searchModel.getSearchItems((item) => item.name === name)[0];
    }

    isOn(name) {
        const item = this.searchItem(name);
        return Boolean(
            item && this.env.searchModel.query.some((entry) => entry.searchItemId === item.id)
        );
    }

    toggle(name) {
        const item = this.searchItem(name);
        if (item) {
            this.env.searchModel.toggleSearchItem(item.id);
        }
    }

    // ------------------------------------------------------------------
    // Ask again, from here
    // ------------------------------------------------------------------
    changeSelection() {
        this.action.doAction(
            {
                type: "ir.actions.act_window",
                name: _t("Change Selection"),
                res_model: this.wizardModel,
                res_id: this.wizardId,
                views: [[false, "form"]],
                target: "new",
                context: { ksw_rk_replace: true },
            },
            {
                onClose: (infos) => {
                    if (infos && infos.ksw_rk_action) {
                        this.action.doAction(infos.ksw_rk_action, {
                            stackPosition: "replaceCurrentAction",
                        });
                    }
                },
            }
        );
    }
}
