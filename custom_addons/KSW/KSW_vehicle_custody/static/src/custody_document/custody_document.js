/** The Document column of the custody history: the number opens the workshop
 * request or handover form behind the line. Plain text when there is none
 * (a starting custodian) or the user may not open it: x_document_ref, which
 * must be in the view, is empty then.
 */
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { Many2One } from "@web/views/fields/many2one/many2one";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

export class CustodyDocumentField extends Component {
    static template = "KSW_vehicle_custody.CustodyDocumentField";
    static components = { Many2One };
    static props = { ...standardFieldProps };

    get text() {
        return this.props.record.data[this.props.name] || "";
    }

    get link() {
        const ref = this.props.record.data.x_document_ref;
        return (
            ref && {
                readonly: true,
                canOpen: true,
                relation: ref.resModel,
                value: { id: ref.resId, display_name: this.text },
                openActionContext: () => ({}),
                update: () => {},
            }
        );
    }
}

registry.category("fields").add("ksw_custody_document", {
    component: CustodyDocumentField,
    supportedTypes: ["char"],
});
