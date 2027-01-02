/** The Stock on Hand report: the report kit's list (KSW_report_kit) with two
 *  cells and one rule of its own.
 *
 *  The rule: a group heading states a quantity only under one item. Six tyres
 *  and four filters are not ten of anything, so under a warehouse or a
 *  category the heading carries the value alone; under an item (in every
 *  stock that holds it) it carries what there is of it in all.
 */
import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { formatFloat } from "@web/core/utils/numbers";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { dayOf, labelOf, nameOf, textOf } from "@KSW_report_kit/kit/cells";
import { ReportListRenderer, reportListView } from "@KSW_report_kit/kit/report_list";

const QUANTITIES = ["qty", "reserved", "free", "incoming", "outgoing"];

// ---------------------------------------------------------------------------
// On hand: the figure over its unit. Always stated (a stock that ran out
// holds 0, and says so); below zero it is a stock that went negative.
// ---------------------------------------------------------------------------
export class OnHandCell extends Component {
    static template = "KSW_stock_movement.OnHandCell";
    static props = { ...standardFieldProps };

    get value() {
        return this.props.record.data[this.props.name] || 0;
    }

    get text() {
        const digits = this.props.record.fields[this.props.name].digits;
        return formatFloat(this.value, { digits });
    }

    get unit() {
        return nameOf(this.props.record.data.uom_id);
    }
}

// ---------------------------------------------------------------------------
// Last movement: the day, then what it was and how long before the day of
// the report. Marked when the item has not moved for too long.
// A list that is not this report's says which of its fields to read:
//   options.operation  what the movement was (a selection or a text)
//   options.days       how many days ago
//   options.idle       whether that is too long
// ---------------------------------------------------------------------------
export class LastMoveCell extends Component {
    static template = "KSW_stock_movement.LastMoveCell";
    static props = {
        ...standardFieldProps,
        operation: { type: String, optional: true },
        days: { type: String, optional: true },
        idle: { type: String, optional: true },
    };

    get data() {
        return this.props.record.data;
    }

    get day() {
        return dayOf(this.data[this.props.name]);
    }

    get operation() {
        if (this.props.operation) {
            return textOf(this.props.record, this.props.operation);
        }
        return labelOf(this.props.record, "last_operation") || labelOf(this.props.record, "last_kind");
    }

    get days() {
        const days = this.data[this.props.days || "idle_days"];
        return days > 0 ? _t("%s days", days) : "";
    }

    get idle() {
        return Boolean(this.data[this.props.idle || "idle"]);
    }

    get hint() {
        return [this.data.last_reference, this.operation].filter(Boolean).join(" · ");
    }
}

export class StockOnHandRenderer extends ReportListRenderer {
    formatGroupAggregate(group, column) {
        if (QUANTITIES.includes(column.name) && !this.kswGroupChain(group).includes("product_id")) {
            return { value: "" };
        }
        return super.formatGroupAggregate(group, column);
    }

    /** What a closed group is worth opening for. */
    kswGroupChips(group) {
        const chain = this.kswGroupChain(group);
        const sums = group.aggregates;
        const chips = [];
        // A group that is a stock status already says which rows it holds.
        if (chain[chain.length - 1] !== "state" && sums.negative_rows) {
            chips.push({ key: "negative", tone: "bad", text: _t("Below zero %s", sums.negative_rows) });
        }
        if (sums.idle_rows) {
            chips.push({ key: "idle", tone: "warn", text: _t("Not moving %s", sums.idle_rows) });
        }
        return chips;
    }
}

export const stockOnHandListView = {
    ...reportListView,
    Renderer: StockOnHandRenderer,
};

registry.category("views").add("ksw_stock_onhand_list", stockOnHandListView);

// Widths: see the note in the kit's cells.js. With every column shown at
// once (a shelf, reserved, on the way in and out, value) the nine of them
// leave the item more than 250 px on a 1366 px screen.
//
// The last movement has one fixed width ("Internal Transfer" and a count of
// days): as a text column it shared the spare room with the item, and with
// every group closed (no row to measure) it took half the page and left the
// group names cut.
const fields = registry.category("fields");
fields.add("ksw_oh_qty", {
    component: OnHandCell,
    supportedTypes: ["float"],
    listViewWidth: 88,
});
fields.add("ksw_oh_last", {
    component: LastMoveCell,
    supportedTypes: ["date"],
    listViewWidth: 172,
    extractProps: ({ options }) => ({
        operation: options.operation,
        days: options.days,
        idle: options.idle,
    }),
});
