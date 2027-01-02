/** Water Delivery ▸ Fleet Management: the tankers on the report kit's list.
 *
 *  The kit's list is read, never written. This one is also where a
 *  supervisor sets a tanker's branch and trip volume, so a click means two
 *  things and the cell says which: a cell he can change is edited in place
 *  (as before, and for several ticked tankers at once), any other cell opens
 *  the tanker beside the list. A driver's clients are a list, not a cell:
 *  their cell opens the Set Up dialog.
 */
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { FloatField, floatField } from "@web/views/fields/float/float_field";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import {
    ReportListController,
    ReportListRenderer,
    reportListView,
} from "@KSW_report_kit/kit/report_list";

export class TankersRenderer extends ReportListRenderer {
    async onCellClicked(record, column, ev, newWindow) {
        if (ev.target.special_click) {
            return;
        }
        const ticked = Boolean(this.props.list.selection.length);
        const changeable = column.type === "field" && !this.isCellReadonly(column, record);
        if (ticked || changeable) {
            // Odoo's own: tick another row, or edit this cell (of every
            // ticked row when this one is ticked).
            return super.onCellClicked(record, column, ev, newWindow);
        }
        if (this.editedRecord) {
            // Leaving a row that is being changed saves it first; a row that
            // cannot be saved keeps the reader where he is.
            if (!(await this.props.list.leaveEditMode())) {
                return;
            }
        }
        this.props.openRecord(record, { newWindow });
    }
}

// ---------------------------------------------------------------------------
// Trip volume: a tanker without one shows nothing, not "0.00".
// ---------------------------------------------------------------------------
export class VolumeField extends FloatField {
    get formattedValue() {
        return this.props.readonly && !this.value ? "" : super.formattedValue;
    }
}

// ---------------------------------------------------------------------------
// The driver's clients: how many, and the first names underneath. The whole
// list, and the way to change it, is the Set Up dialog.
// ---------------------------------------------------------------------------
export class ClientsCell extends Component {
    static template = "KSW_water_delivery.TankerClients";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
    }

    get data() {
        return this.props.record.data;
    }

    get main() {
        return this.data[this.props.name] || "";
    }

    get note() {
        return this.data.x_wt_clients_note || "";
    }

    get tone() {
        return this.data.x_wt_clients_tone || "";
    }

    get canChange() {
        return Boolean(this.main && this.data.x_wt_can_set_up);
    }

    async onChange(ev) {
        // The row itself opens the side panel; this goes to the dialog.
        ev.preventDefault();
        ev.stopPropagation();
        const record = this.props.record;
        const action = await this.orm.call(record.resModel, "action_water_set_up", [[record.resId]]);
        await this.action.doAction(action, { onClose: () => record.model.root.load() });
    }
}

const fields = registry.category("fields");
fields.add("ksw_wt_volume", { ...floatField, component: VolumeField });
fields.add("ksw_wt_clients", {
    component: ClientsCell,
    supportedTypes: ["char"],
    listViewWidth: ({ options }) => (options && options.width) || [200],
});

registry.category("views").add("ksw_water_tankers", {
    ...reportListView,
    Controller: ReportListController,
    Renderer: TankersRenderer,
});
