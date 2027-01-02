/** One row of the report, opened beside the list.
 *
 * The list keeps a handful of columns because everything else a row knows is
 * here: the documents before and after it (order, transfer, invoice), each a
 * link to its own page, and every fact the columns leave out. The list stays
 * where it was, so the next row is one click, or the arrows, away.
 *
 * All of it is the row's own `ksw_peek()`: this panel only draws.
 */
import { Component, onWillStart, onWillUpdateProps, useState } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { useService } from "@web/core/utils/hooks";

export class ReportPeek extends Component {
    static template = "KSW_report_kit.Peek";
    static props = {
        resId: Number,
        resModel: String,
        hasPrevious: Boolean,
        hasNext: Boolean,
        onStep: Function,
        onSelect: Function,
        onClose: Function,
        onChanged: { type: Function, optional: true },
        context: { type: Object, optional: true },
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.state = useState({ data: null, busy: false });
        onWillStart(() => this.load(this.props.resId));
        onWillUpdateProps((next) => {
            if (next.resId !== this.props.resId) {
                return this.load(next.resId);
            }
        });
    }

    async load(resId) {
        this.state.data = await this.orm.call(this.props.resModel, "ksw_peek", [[resId]], {
            context: this.props.context || {},
        });
    }

    open(action) {
        if (!action) {
            return;
        }
        if (action.target === "new") {
            // A dialog opened from the row may have changed it (a tanker
            // set up): the list and this panel ask again once it closes.
            return this.action.doAction(action, { onClose: () => this.changed() });
        }
        return this.action.doAction(action);
    }

    async changed() {
        const resId = this.props.resId;
        if (this.props.onChanged) {
            await this.props.onChanged();
        }
        // Still the same row (the list may have stepped to the next one).
        if (this.props.resId === resId) {
            await this.load(resId);
        }
    }

    /** A button of the row (`actions` of its ksw_peek) or a line of one of
     *  its lists: an action it brought along, or a method of the row asked
     *  for one only now (with the entry's own `args`), so that opening a row
     *  does not prepare screens nobody goes to.
     *
     *  A method that answers with no action did its work on the row itself
     *  (a delivery accepted, a location approved): the list and the panel
     *  ask again, and a row that left the list gives way to the next one.
     *  `entry.confirm` is asked first. The server checks who may, as it does
     *  for the same button on the record's own page. */
    async run(entry) {
        if (entry.action) {
            return this.open(entry.action);
        }
        if (!entry.method || this.state.busy) {
            return;
        }
        if (entry.confirm) {
            const agreed = await new Promise((resolve) => {
                this.dialog.add(ConfirmationDialog, {
                    title: entry.label,
                    body: entry.confirm,
                    confirmLabel: entry.label,
                    confirm: () => resolve(true),
                    cancel: () => resolve(false),
                });
            });
            if (!agreed) {
                return;
            }
        }
        this.state.busy = true;
        try {
            const action = await this.orm.call(
                this.props.resModel,
                entry.method,
                [[this.props.resId], ...(entry.args || [])],
                { context: this.props.context || {} }
            );
            if (action && typeof action === "object" && action.type) {
                this.open(action);
            } else {
                await this.changed();
            }
        } finally {
            this.state.busy = false;
        }
    }

    /** Narrow the report to this item, this customer... as if it had been
     *  typed in the search box. */
    only(filter) {
        const search = this.env.searchModel;
        const item = search.getSearchItems(
            (candidate) => candidate.type === "field" && candidate.fieldName === filter.field
        )[0];
        if (item) {
            search.addAutoCompletionValues(item.id, {
                label: filter.label,
                operator: typeof filter.value === "number" ? "=" : "ilike",
                value: filter.value,
            });
        }
    }
}

/** The same panel for a report that is a page of its own (Aged Receivables,
 *  Collection Target...): the page already holds everything the row knows, so
 *  it draws the body itself, with the kit's blocks, and this is the frame: what
 *  the row is, its name, the way to the next row and the way out.
 *
 *  Slots: `actions` (the buttons under the name: where this row leads) and
 *  the default one (o_ksw_rk_block sections).
 */
export class ReportPanel extends Component {
    static template = "KSW_report_kit.Panel";
    static props = {
        kind: { type: String, optional: true },
        chip: { type: [Object, Boolean], optional: true },
        title: String,
        subtitle: { type: String, optional: true },
        hasPrevious: Boolean,
        hasNext: Boolean,
        onStep: Function,
        onClose: Function,
        slots: { type: Object, optional: true },
    };
}

/** Which row of a report page is open beside it, and the steps to the rows
 *  around it. `rows()` gives the rows on screen, top to bottom, each with a
 *  `key` of its own: a row that leaves the screen (a filter, a folded group)
 *  closes its panel.
 */
export function usePagePanel(rows) {
    const panel = useState({ key: null });
    const index = () => rows().findIndex((row) => row.key === panel.key);
    return {
        get key() {
            return panel.key;
        },
        get row() {
            return rows()[index()] || null;
        },
        get hasPrevious() {
            return index() > 0;
        },
        get hasNext() {
            const at = index();
            return at > -1 && at < rows().length - 1;
        },
        isOpen(key) {
            return panel.key === key;
        },
        open(key) {
            panel.key = panel.key === key ? null : key;
        },
        step(delta) {
            const next = rows()[index() + delta];
            if (next) {
                panel.key = next.key;
            }
        },
        close() {
            panel.key = null;
        },
    };
}
