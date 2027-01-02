/** Analytic Items on the report kit.
 *
 *  Odoo's own list (js_class="analytic_list") is a list with one thing of its
 *  own: a search that folds the levels of an analytic plan into one group-by
 *  entry. This one keeps it.
 *
 *  Use: js_class="ksw_analytic_list" on an account.analytic.line <list>.
 */
import { registry } from "@web/core/registry";
import { AnalyticSearchModel } from "@analytic/views/analytic_search_model";
import { reportListView } from "@KSW_report_kit/kit/report_list";

export const analyticReportListView = {
    ...reportListView,
    SearchModel: AnalyticSearchModel,
};

registry.category("views").add("ksw_analytic_list", analyticReportListView);
