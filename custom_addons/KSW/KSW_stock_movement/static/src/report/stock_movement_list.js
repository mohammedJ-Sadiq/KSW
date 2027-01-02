/** The Stock Movement report: the report kit's list (KSW_report_kit) with one
 *  thing of its own, the balance of a group.
 *
 *  A row states what was left of its item in its stock after the movement. A
 *  group cannot add those up; what it can state is what was left at the end
 *  of the period, and only where that is one quantity: inside one item, and
 *  only while the groups are about the stock itself (item, category, stock,
 *  warehouse). Under a month or a customer there is no such figure, and the
 *  cell stays empty rather than show a number that means something else.
 */
import { registry } from "@web/core/registry";
import { formatFloat } from "@web/core/utils/numbers";
import { ReportListRenderer, reportListView } from "@KSW_report_kit/kit/report_list";

const STOCK_GROUPS = ["product_id", "categ_id", "uom_id", "warehouse_id", "location_id"];

export class StockMovementRenderer extends ReportListRenderer {
    formatGroupAggregate(group, column) {
        if (column.name !== "balance") {
            return super.formatGroupAggregate(group, column);
        }
        const chain = this.kswGroupChain(group);
        const aggregates = group.aggregates;
        if (
            !aggregates.balance_rows ||
            !chain.includes("product_id") ||
            !chain.every((name) => STOCK_GROUPS.includes(name))
        ) {
            return { value: "" };
        }
        // The same figure on every row of the group, so its maximum is it.
        const source = chain.includes("location_id")
            ? "balance_location"
            : chain.includes("warehouse_id")
              ? "balance_warehouse"
              : "balance_item";
        const digits = this.props.list.fields.balance.digits;
        return { value: formatFloat(aggregates[source] || 0, { digits }) };
    }
}

export const stockMovementListView = {
    ...reportListView,
    Renderer: StockMovementRenderer,
};

registry.category("views").add("ksw_stock_movement_list", stockMovementListView);
