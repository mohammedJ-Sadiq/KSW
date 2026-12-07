import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const { DateTime } = luxon;

// Results recording for the vehicle inspection form (user, 2026-12-07: "look
// how SAP and the other ERPs do it"). Like SAP's Record Inspection Results and
// Dynamics 365 inspections: one row per item, its own input control, a status
// light (grey = to record, green = recorded), required items counted in a
// progress bar, items grouped by kind. Replaces the editable grid, where every
// item showed every column and nothing said where to write.
const SECTIONS = [
    ["percent", _t("Wear"), _t("Percentage worn; it starts at the last inspection's reading.")],
    ["tank", _t("Water Tank"), _t("Condition of the tank.")],
    ["accounting", _t("Accounting"), _t("Date of the last change, entered by Accounting.")],
    ["text", _t("Findings"), _t("What the workshop found.")],
];

export class InspectionChecklist extends Component {
    static template = "KSW_vehicle_custody.InspectionChecklist";
    static props = { ...standardFieldProps };

    get list() {
        return this.props.record.data[this.props.name];
    }
    get parent() {
        return this.props.record.data;
    }
    get canWorkshop() {
        return !this.props.readonly && Boolean(this.parent.x_can_workshop);
    }
    get canAccounting() {
        return !this.props.readonly && Boolean(this.parent.x_can_accounting);
    }
    get sections() {
        const records = this.list.records;
        return SECTIONS.map(([type, title, help]) => ({
            type,
            title,
            help,
            records: records.filter((r) => (r.data.line_type || "text") === type),
        })).filter((s) => s.records.length || (s.type === "text" && this.canWorkshop));
    }

    // What the step the form is at needs on this line (same rule as the
    // server's _ksw_missing, which refuses to move on without it).
    isRequired(rec) {
        const d = rec.data;
        const state = this.parent.state;
        if (state === "workshop") {
            return d.line_type === "tank" || (d.line_type === "text" && !d.is_optional);
        }
        return state === "accounting" && d.line_type === "accounting";
    }
    isRecorded(rec) {
        const d = rec.data;
        switch (d.line_type) {
            case "percent":
                return true;
            case "tank":
                return Boolean(d.tank_state);
            case "accounting":
                return Boolean(d.last_change_date);
            default:
                return Boolean(d.text_value || d.remark);
        }
    }
    status(rec) {
        if (this.isRecorded(rec) && (rec.data.line_type !== "accounting" || rec.data.last_change_date)) {
            return "done";
        }
        return this.isRequired(rec) ? "todo" : "optional";
    }
    get progress() {
        const required = this.list.records.filter((r) => this.isRequired(r));
        const done = required.filter((r) => this.isRecorded(r)).length;
        return {
            total: required.length,
            done,
            percent: required.length ? Math.round((100 * done) / required.length) : 100,
        };
    }

    change(rec) {
        return (rec.data.percent || 0) - (rec.data.previous_percent || 0);
    }
    fmt(value) {
        return Number(value || 0).toLocaleString(undefined, { maximumFractionDigits: 2 });
    }
    dateValue(rec) {
        const value = rec.data.last_change_date;
        return value ? value.toISODate() : "";
    }
    photoUrl(rec) {
        const photo = rec.data.photo;
        if (!photo) {
            return false;
        }
        if (typeof photo === "string" && photo.length > 200) {
            return `data:image/jpeg;base64,${photo}`;
        }
        return rec.resId ? `/web/image/ksw.vehicle.inspection.line/${rec.resId}/photo/96x96` : false;
    }

    // ---- edits --------------------------------------------------------
    setNumber(rec, field, ev) {
        const raw = ev.target.value;
        rec.update({ [field]: raw === "" ? 0 : parseFloat(raw) });
    }
    setText(rec, field, ev) {
        rec.update({ [field]: ev.target.value || false });
    }
    setTank(rec, value) {
        if (this.canWorkshop) {
            rec.update({ tank_state: rec.data.tank_state === value ? false : value });
        }
    }
    setDate(rec, ev) {
        const value = ev.target.value;
        rec.update({ last_change_date: value ? DateTime.fromISO(value) : false });
    }
    async onPhoto(rec, ev) {
        const file = ev.target.files && ev.target.files[0];
        if (!file) {
            return;
        }
        const data = await new Promise((resolve) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result).split(",")[1]);
            reader.readAsDataURL(file);
        });
        rec.update({ photo: data });
        ev.target.value = "";
    }
    removePhoto(rec) {
        rec.update({ photo: false });
    }
    async addFinding() {
        await this.list.addNewRecord({ position: "bottom" });
    }
    removeLine(rec) {
        this.list.delete(rec);
    }
}

registry.category("fields").add("ksw_inspection_checklist", {
    component: InspectionChecklist,
    supportedTypes: ["one2many"],
});
