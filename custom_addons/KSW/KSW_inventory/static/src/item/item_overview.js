/** The head of an item's page: what a storekeeper opens the item for.
 *
 *  How much there is and what it is worth, then three short lists: where it
 *  is (each stock a way into its movements there), what moved last (each
 *  document a link) and what it was last bought for.
 *
 *  All of it is the item's own `ksw_item_overview()`, which reads the Stock
 *  on Hand report's figures: this only draws, with the report kit's blocks
 *  (KSW_report_kit).
 */
import { Component, onWillStart, onWillUpdateProps, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

export class ItemOverview extends Component {
    static template = "KSW_inventory.ItemOverview";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, busy: false });
        this.stamp = null;
        onWillStart(() => this.load(this.props.record));
        // Not awaited: the page does not wait for its own figures.
        onWillUpdateProps((next) => {
            this.load(next.record);
        });
    }

    /** Which item, as last saved: another item, or a change saved on this
     *  one, is a reason to ask again; typing in a field is not. */
    stampOf(record) {
        const written = record.data.write_date;
        return [record.resModel, record.resId, written ? written.toISO() : ""].join();
    }

    async load(record) {
        if (!record.resId) {
            this.stamp = null;
            this.state.data = null;
            return;
        }
        const stamp = this.stampOf(record);
        if (stamp === this.stamp) {
            return;
        }
        if (!this.stamp || !this.stamp.startsWith(`${record.resModel},${record.resId},`)) {
            // Another item: its figures, never the last one's meanwhile.
            this.state.data = null;
        }
        this.stamp = stamp;
        const data = await this.orm.call(record.resModel, "ksw_item_overview", [[record.resId]]);
        if (stamp === this.stamp) {
            this.state.data = data;
        }
    }

    get shown() {
        const data = this.state.data;
        return Boolean(data && (data.figures.length || data.lists.length));
    }

    toneOf(figure) {
        return figure.values.length && figure.tone ? `is_${figure.tone}` : "";
    }

    open(action) {
        if (action) {
            this.action.doAction(action);
        }
    }

    /** A line of a list or the link of its title: an action it brought
     *  along, or a method of the item asked for one only now. */
    async run(entry) {
        if (entry.action) {
            return this.open(entry.action);
        }
        if (!entry.method || this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            const record = this.props.record;
            this.open(
                await this.orm.call(record.resModel, entry.method, [
                    [record.resId],
                    ...(entry.args || []),
                ])
            );
        } finally {
            this.state.busy = false;
        }
    }
}

registry.category("view_widgets").add("ksw_item_overview", { component: ItemOverview });
