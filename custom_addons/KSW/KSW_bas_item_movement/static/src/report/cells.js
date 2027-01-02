/** The one cell that is the BAS Item Movement report's own: a distance
 *  multiplier. The rest are the report kit's (KSW_report_kit).
 *
 *  The report exists to set two multipliers side by side: the one the invoice
 *  was issued with and the customer's as it stands now. The invoice's cell
 *  says, under the figure, when the two are not the same, and says so in the
 *  figure's place when the invoice has none.
 *    options.compare  the multiplier to compare with
 *    options.missing  the field that says this one is absent
 */
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { formatFloat } from "@web/core/utils/numbers";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

export class FactorCell extends Component {
    static template = "KSW_bas_item_movement.FactorCell";
    static props = {
        ...standardFieldProps,
        compare: { type: String, optional: true },
        missing: { type: String, optional: true },
    };

    get data() {
        return this.props.record.data;
    }

    get value() {
        return this.data[this.props.name] || 0;
    }

    get text() {
        return this.value ? formatFloat(this.value, { digits: [16, 2] }) : "";
    }

    get isMissing() {
        return Boolean(this.props.missing && this.data[this.props.missing]);
    }

    /** +0.25 / -1.00: how far this multiplier is from the other. */
    get difference() {
        if (!this.props.compare || this.isMissing) {
            return "";
        }
        const gap = this.value - (this.data[this.props.compare] || 0);
        if (Math.abs(gap) < 0.0001) {
            return "";
        }
        return `${gap > 0 ? "+" : "-"}${formatFloat(Math.abs(gap), { digits: [16, 2] })}`;
    }
}

registry.category("fields").add("ksw_bas_factor", {
    component: FactorCell,
    supportedTypes: ["float"],
    listViewWidth: 136,
    extractProps: ({ options }) => ({ compare: options.compare, missing: options.missing }),
});
