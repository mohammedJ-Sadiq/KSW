/** A KSW report: Odoo's own list (grouping, sorting, search, export, pivot and
 *  graph beside it) with three things added.
 *
 *   - above it, the selection in words and the figures of what is shown
 *     (band.js);
 *   - cells that carry two lines, so the columns fit the page (cells.js);
 *   - a click on a row opens it beside the list instead of leaving the list
 *     (peek.js), with the documents the row came from and led to.
 *
 *  Use: js_class="ksw_report_list" on the <list>. A report with a cell or a
 *  group figure of its own extends ReportListRenderer.
 */
import { useEffect, useState, useSubEnv } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { ListController } from "@web/views/list/list_controller";
import { ListRenderer } from "@web/views/list/list_renderer";
import { listView } from "@web/views/list/list_view";
import { ReportBand } from "./band";
import { ReportPeek } from "./peek";

/** The rows on screen, top to bottom, through whichever groups are open. */
export function rowsOf(list, rows = []) {
    if (list.isGrouped) {
        for (const group of list.groups) {
            if (!group.isFolded) {
                rowsOf(group.list, rows);
            }
        }
    } else {
        rows.push(...list.records);
    }
    return rows;
}

export class ReportListController extends ListController {
    setup() {
        super.setup();
        // Which row is open beside the list. Shared with the renderer, which
        // draws the panel and marks the row.
        this.kswPeek = useState({ resId: null });
        useSubEnv({ kswPeek: this.kswPeek });
    }

    /** A click (or Enter) on a row: a report row has no page of its own. */
    async openRecord(record) {
        this.kswPeek.resId = record.resId;
    }
}

export class ReportListRenderer extends ListRenderer {
    static template = "KSW_report_kit.ListRenderer";
    static groupRowTemplate = "KSW_report_kit.ListRenderer.GroupRow";
    static components = { ...ListRenderer.components, ReportBand, ReportPeek };

    setup() {
        super.setup();
        this.kswPeek = useState(this.env.kswPeek);
        useEffect(
            (resId) => {
                const row = resId && this.rootRef.el && this.rootRef.el.querySelector(".o_ksw_rk_row_open");
                if (row) {
                    row.scrollIntoView({ block: "nearest" });
                }
            },
            () => [this.kswPeek.resId]
        );
    }

    /** Under a group's own heading, the column of the field it is grouped
     *  by repeats the heading on every row. A column that says nothing else
     *  asks to be left out then: options="{'hide_grouped': True}", or, for
     *  a column of words that stands for a relation, the field the list is
     *  grouped by: options="{'hide_grouped': 'partner_id'}". */
    getActiveColumns() {
        const grouped = this.props.list.groupBy.map((spec) => spec.split(":")[0]);
        const repeats = (column) => {
            const field = column.options && column.options.hide_grouped;
            return field && grouped.includes(field === true ? column.name : field);
        };
        return super.getActiveColumns().filter((column) => !repeats(column));
    }

    getRowClass(record) {
        const classes = super.getRowClass(record);
        return this.kswPeek.resId === record.resId ? `${classes} o_ksw_rk_row_open` : classes;
    }

    /** What a group's name is the value of, where the name alone does not
     *  say: "1.5" under Invoice Multiplier, "Yes" under a tick box. */
    kswGroupLabel(group) {
        const field = group.groupByField;
        return ["float", "integer", "monetary", "boolean"].includes(field.type) ? field.string : "";
    }

    /** Short facts of a group, drawn after its name and count: what a
     *  closed group is worth opening for ("Absent 2", "Missing punch 1").
     *  A report says its own: ``[{ key, text, tone }, ...]``, read from the
     *  group's aggregates (a hidden column with an aggregator is enough). */
    kswGroupChips(group) {
        return [];
    }

    /** A sum of nothing is not a figure: the cell stays empty, as it does on
     *  a row, and the sums that are there are the ones read. */
    formatGroupAggregate(group, column) {
        const figure = super.formatGroupAggregate(group, column);
        return group.aggregates[column.name] === 0 ? { ...figure, value: "" } : figure;
    }

    /** The fields this group is inside of, outermost first ("date:month"
     *  reads "date"): what a group figure of a report's own may depend on. */
    kswGroupChain(group) {
        return this.props.list.groupBy
            .slice(0, this.getGroupLevel(group) + 1)
            .map((spec) => spec.split(":")[0]);
    }

    get kswIndex() {
        return rowsOf(this.props.list).findIndex((row) => row.resId === this.kswPeek.resId);
    }

    get kswHasPrevious() {
        return this.kswIndex > 0;
    }

    get kswHasNext() {
        const index = this.kswIndex;
        return index > -1 && index < rowsOf(this.props.list).length - 1;
    }

    kswStep(delta) {
        const rows = rowsOf(this.props.list);
        const next = rows[this.kswIndex + delta];
        if (next) {
            this.kswPeek.resId = next.resId;
        }
    }

    kswSelect(resId) {
        this.kswPeek.resId = resId;
    }

    kswClose() {
        this.kswPeek.resId = null;
    }

    /** The row was changed from its panel (a dialog it opened, a step taken
     *  on it): the list asks again. A row that is no longer listed (a review
     *  queue: it was accepted) gives way to the row that took its place, so
     *  a queue is worked through without going back to the list each time. */
    async kswChanged() {
        const at = this.kswIndex;
        await this.props.list.load();
        const rows = rowsOf(this.props.list);
        if (this.kswPeek.resId && !rows.some((row) => row.resId === this.kswPeek.resId)) {
            const next = rows[Math.min(at, rows.length - 1)];
            this.kswPeek.resId = next && at > -1 ? next.resId : null;
        }
    }
}

export const reportListView = {
    ...listView,
    Controller: ReportListController,
    Renderer: ReportListRenderer,
};

registry.category("views").add("ksw_report_list", reportListView);
