/** The cells that are the Monthly Attendance Report's own. The rest (day,
 *  employee, hours, minutes, deduction) are the report kit's (KSW_report_kit).
 */
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { labelOf } from "@KSW_report_kit/kit/cells";

// ---------------------------------------------------------------------------
// Status: the word for the day, in its colour; underneath, what covers the
// day or why it is counted the way it is (the leave, "One punch, to be
// decided", "Counted as absent").
// ---------------------------------------------------------------------------
export class StatusCell extends Component {
    static template = "KSW_attendance_report.StatusCell";
    static props = { ...standardFieldProps };

    get label() {
        return labelOf(this.props.record, this.props.name);
    }

    get tone() {
        return this.props.record.data.tone || "muted";
    }

    get note() {
        return this.props.record.data.note || "";
    }
}

// ---------------------------------------------------------------------------
// In / Out: the punches, over the hours that were planned. One under the
// other, so a late arrival is read off the two lines.
// ---------------------------------------------------------------------------
export class PunchesCell extends Component {
    static template = "KSW_attendance_report.PunchesCell";
    static props = { ...standardFieldProps };

    get data() {
        return this.props.record.data;
    }

    get punches() {
        return [this.data.check_in, this.data.check_out].filter(Boolean).join(" – ");
    }

    get planned() {
        return this.data.planned || "";
    }
}

// Widths: see the note in the kit's cells.js (a minimum only for text, one
// fixed width for compact columns, never a [min, max] range).
const fields = registry.category("fields");
fields.add("ksw_ar_status", {
    component: StatusCell,
    supportedTypes: ["selection"],
    listViewWidth: [168],
});
fields.add("ksw_ar_punches", {
    component: PunchesCell,
    supportedTypes: ["char"],
    listViewWidth: 150,
});
