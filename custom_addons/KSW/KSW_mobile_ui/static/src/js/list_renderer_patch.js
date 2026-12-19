import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";

const MOBILE_HIDE = "ksw_m_hide";
const PHONE_HINTS = ["ksw_m_title", "ksw_m_status"];

function isMobileHidden(node) {
    return (node.className || "").split(" ").includes(MOBILE_HIDE);
}

// On a phone, drop what a view marks as low priority (class="ksw_m_hide").
// Doing it here rather than in CSS keeps the header, the cells and the
// totals row aligned. Adjacent buttons share one column, so buttons are
// filtered one by one and the column goes only when none are left.
patch(ListRenderer.prototype, {
    getActiveColumns() {
        const columns = super.getActiveColumns(...arguments);
        if (!this.env.isSmall) {
            return columns;
        }
        const kept = [];
        for (const col of columns) {
            if (col.type === "button_group") {
                const buttons = col.buttons.filter((b) => !isMobileHidden(b));
                if (buttons.length === col.buttons.length) {
                    kept.push(col);
                } else if (buttons.length) {
                    kept.push({ ...col, buttons });
                }
            } else if (!isMobileHidden(col)) {
                kept.push(col);
            }
        }
        return kept;
    },

    // ksw_m_title / ksw_m_status (mobile.scss) must reach the cell even when
    // the column has a widget: core adds a column's class to plain cells only.
    getCellClass(column, record) {
        let classNames = super.getCellClass(...arguments);
        if (this.env.isSmall && column.type === "field") {
            for (const hint of PHONE_HINTS) {
                if ((column.attrs?.class || "").split(" ").includes(hint) && !classNames.includes(hint)) {
                    classNames = `${classNames} ${hint}`;
                }
            }
        }
        return classNames;
    },
});
