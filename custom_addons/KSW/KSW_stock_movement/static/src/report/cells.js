/** The cells that are the Stock Movement report's own. The rest (date,
 *  partner, item, quantity, value) are the report kit's (KSW_report_kit).
 */
import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { DocumentCell, dayOf, givingWay, labelOf, nameOf } from "@KSW_report_kit/kit/cells";

// ---------------------------------------------------------------------------
// Document: its number (a link to it), then what it was and where
// ---------------------------------------------------------------------------
export class MovementDocumentCell extends DocumentCell {
    static template = "KSW_stock_movement.DocumentCell";
    static props = { ...standardFieldProps };

    get openMethod() {
        return "action_open_picking";
    }

    get canOpen() {
        return Boolean(this.number && this.data.picking_id);
    }

    get pending() {
        return this.data.state === "pending";
    }

    get operation() {
        return labelOf(this.props.record, "operation");
    }

    /** The stock this row is about; for a transfer between two of our own
     *  stocks, both ends. Where a delivery goes ("Customers") is said by the
     *  word Delivery already. */
    get from() {
        const incoming = this.data.kind === "in" && this.data.other_is_stock;
        return nameOf(incoming ? this.data.other_location_id : this.data.location_id);
    }

    get to() {
        if (!this.data.other_is_stock) {
            return "";
        }
        return nameOf(this.data.kind === "in" ? this.data.location_id : this.data.other_location_id);
    }

    /** The parts of the second line that give way when it is too long. */
    get long() {
        const [operation, from, to] = givingWay([this.operation, this.from, this.to]);
        return { operation, from, to };
    }

    get hint() {
        return [this.operation, [this.from, this.to].filter(Boolean).join(" > ")]
            .filter(Boolean)
            .join(" · ");
    }
}

// ---------------------------------------------------------------------------
// Balance: what was left of the item in this stock right after the movement.
// Empty where there is none to state (an item whose stock is not tracked, a
// transfer not validated yet); below zero it is a stock that went negative.
// ---------------------------------------------------------------------------
export class BalanceCell extends Component {
    static template = "KSW_stock_movement.BalanceCell";
    static props = { ...standardFieldProps };

    get known() {
        return Boolean(this.props.record.data.balance_rows);
    }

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
// Invoice: its number and date, or what is still to be invoiced
// ---------------------------------------------------------------------------
export class InvoiceCell extends Component {
    static template = "KSW_stock_movement.InvoiceCell";
    static props = { ...standardFieldProps, link: { type: Boolean, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
    }

    get data() {
        return this.props.record.data;
    }

    /** The invoice number alone: Odoo's display name adds the reference in
     *  brackets, which the opened row shows in full. */
    get number() {
        const name = this.data[this.props.name] || "";
        const reference = this.data.invoice_ref ? ` (${this.data.invoice_ref})` : "";
        return reference && name.endsWith(reference) ? name.slice(0, -reference.length) : name;
    }

    get canOpen() {
        return Boolean(this.props.link && this.number && this.data.invoice_move_id);
    }

    get day() {
        return dayOf(this.data.invoice_date);
    }

    get chip() {
        const receipt = this.data.operation === "receipt";
        switch (this.data.invoice_status) {
            case "to invoice":
                return { text: receipt ? _t("To bill") : _t("To invoice"), tone: "is_warn" };
            case "invoiced":
                return this.number ? null : { text: receipt ? _t("Billed") : _t("Invoiced"), tone: "is_ok" };
            case "no":
                return this.number ? null : { text: _t("Nothing to invoice"), tone: "is_muted" };
            default:
                return null;
        }
    }

    async onOpen(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        const action = await this.orm.call(this.props.record.resModel, "action_open_invoice", [
            [this.props.record.resId],
        ]);
        if (action) {
            await this.action.doAction(action);
        }
    }
}

// Widths: see the note in the kit's cells.js (fixed for the compact columns,
// a minimum only for the text ones, never a [min, max] range). With every
// column shown at once (In, Out, Multiplier, Balance, Value, Invoice: every
// stock on one day, water and spare parts together) the ten of them are
// 1347 px in Arabic, the wider language, against 1351 with a scrollbar.
const fields = registry.category("fields");
fields.add("ksw_sm_document", {
    component: MovementDocumentCell,
    supportedTypes: ["char"],
    listViewWidth: [152],
});
fields.add("ksw_sm_balance", {
    component: BalanceCell,
    supportedTypes: ["float"],
    listViewWidth: 88,
});
fields.add("ksw_sm_invoice", {
    component: InvoiceCell,
    supportedTypes: ["char"],
    listViewWidth: [128],
    extractProps: ({ options }) => ({ link: Boolean(options.link) }),
});
