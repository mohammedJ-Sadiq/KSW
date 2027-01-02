/** The Monthly Attendance Report: the report kit's list (KSW_report_kit) with
 *  one thing of its own, what a group holds.
 *
 *  Grouped by employee and closed, the list is the summary sheet: a line an
 *  employee. The sums are in the columns; what cannot be a column is said
 *  after the name: the days that count as absent, the unpaid time off, the
 *  punches that are missing, and whether the confirmed payslip took another
 *  amount than the month comes to. Each is the sum of a 1 the rows carry.
 */
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { ReportListRenderer, reportListView } from "@KSW_report_kit/kit/report_list";

export class AttendanceListRenderer extends ReportListRenderer {
    kswGroupChips(group) {
        const chain = this.kswGroupChain(group);
        const sums = group.aggregates;
        const chips = [];
        // A group that is a status already says which days it holds.
        if (chain[chain.length - 1] !== "status") {
            if (sums.day_absent) {
                chips.push({ key: "absent", tone: "bad", text: _t("Absent %s", sums.day_absent) });
            }
            if (sums.day_unpaid) {
                chips.push({
                    key: "unpaid",
                    tone: "bad",
                    text: _t("Unpaid time off %s", sums.day_unpaid),
                });
            }
            if (sums.day_missing) {
                chips.push({
                    key: "missing",
                    tone: "warn",
                    text: _t("Missing punch %s", sums.day_missing),
                });
            }
        }
        // Of one employee only: a department has no payslip.
        if (sums.payslip_differs && chain.includes("employee_id")) {
            chips.push({
                key: "differs",
                tone: "warn",
                text: _t("Payslip differs"),
                title: _t("The confirmed payslip took another amount for attendance than this month comes to."),
            });
        }
        return chips;
    }
}

export const attendanceListView = {
    ...reportListView,
    Renderer: AttendanceListRenderer,
};

registry.category("views").add("ksw_attendance_list", attendanceListView);
