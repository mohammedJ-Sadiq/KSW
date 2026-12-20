/** @odoo-module **/
// A status bar leaves out the steps the record's business unit switched off
// (Dec 2026): <field name="state" widget="statusbar" options="{'skip_field': 'x_skipped_steps'}"/>,
// with x_skipped_steps (ksw.unit.steps.mixin) in the view. The current status always shows.
import { patch } from "@web/core/utils/patch";
import { StatusBarField, statusBarField } from "@web/views/fields/statusbar/statusbar_field";

StatusBarField.props = { ...StatusBarField.props, skipField: { type: String, optional: true } };

const extractProps = statusBarField.extractProps;
statusBarField.extractProps = (fieldInfo, dynamicInfo) => ({
    ...extractProps(fieldInfo, dynamicInfo),
    skipField: fieldInfo.options.skip_field,
});

patch(StatusBarField.prototype, {
    getAllItems() {
        const items = super.getAllItems();
        const raw = this.props.skipField && this.props.record.data[this.props.skipField];
        if (!raw) {
            return items;
        }
        const skipped = raw.split(",");
        return items.filter((item) => item.isSelected || !skipped.includes(item.value));
    },
});
