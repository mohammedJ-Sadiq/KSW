"""Postponed Payments in the Export Bank File dialog, driven in Chrome.

The list is a many2many whose picker is limited to the month's unpaid
employees, and the reason is asked only when a name is added. Both are
computed in the client from fields the dialog must carry (``unpaid_line_ids``,
``has_new_postponement``): a shell probe passes them by hand and so cannot
show them missing (Odoo 19 Pitfalls #40, #406). Export must also close the
dialog, so the month behind it shows who was left out.

Needs the project venv (``websocket-client``):

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_commissions:TestPostponedPaymentsUI -u KSW_commissions \\
      --stop-after-init
"""
from odoo.tests import HttpCase, tagged

from .test_commission_settlement import SettlementCommon

JS = r"""
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(selector, test, label) {
    for (let i = 0; i < 150; i++) {
        const el = document.querySelector(selector);
        if (el && (!test || test(el))) { return el; }
        await sleep(100);
    }
    const el = document.querySelector(selector);
    throw new Error("timeout: " + (label || selector) + " | saw: " +
        (el ? (el.value || el.textContent).trim().slice(0, 200) : "nothing"));
}
const typeIn = (input, value) => {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
};
const LIST = ".modal div[name='postponed_line_ids']";
(async () => {
    try {
        (await waitFor("button[name='action_open_export_wizard']")).click();
        await waitFor(LIST, null, "the Postponed Payments list");
        if (document.querySelector(LIST + " .o_data_row")) {
            throw new Error("the list opened with somebody on it");
        }
        if (document.querySelector(".modal div[name='postpone_reason']")) {
            throw new Error("a reason is asked before anyone is added");
        }

        // Add a line: the picker offers the month's unpaid employees only.
        (await waitFor(LIST + " .o_field_x2many_list_row_add a")).click();
        // The picker is a full list view; the list in the dialog is not.
        const pick = ".modal .o_list_view .o_data_row";
        await waitFor(pick, null, "the employee picker");
        await sleep(300);
        const rows = [...document.querySelectorAll(pick)];
        if (rows.length !== 2) {
            throw new Error("the picker offers " + rows.length + " rows, not 2");
        }
        const row = rows.find((r) => r.textContent.includes("%(colleague)s"));
        if (!row) { throw new Error("the colleague is not offered"); }
        row.querySelector("td.o_data_cell").click();

        await waitFor(LIST + " .o_data_row",
            (el) => el.textContent.includes("%(colleague)s"), "the added line");
        const reason = await waitFor(
            ".modal div[name='postpone_reason'] input", null, "the reason");
        typeIn(reason, "Bank card not issued yet");

        (await waitFor(".modal button[name='action_export']")).click();
        for (let i = 0; i < 150 && document.querySelector(".modal"); i++) {
            await sleep(100);
        }
        if (document.querySelector(".modal")) {
            throw new Error("Export left the dialog open: " +
                document.querySelector(".modal").textContent.trim().slice(0, 300));
        }
        // The month behind the dialog reloaded and says so.
        await waitFor(".o_form_view .alert-warning",
            (el) => el.textContent.includes("postponed"), "the postponed notice");
        console.log("test successful");
    } catch (e) {
        console.error("postponed payments UI: " + e.message);
    }
})();
"""


@tagged('post_install', '-at_install')
class TestPostponedPaymentsUI(HttpCase, SettlementCommon):

    def test_postpone_from_the_export_dialog(self):
        admin = self.env.ref('base.user_admin')
        self.bank.x_file_type = 'wps'
        colleague = self.env['hr.employee'].create({
            'name': 'Postponed UI Colleague',
            'department_id': self.emp_a.department_id.id,
            'parent_id': self.emp_a.parent_id.id,
        })
        colleague.sudo().x_salary_bank_account_id = self.bank
        batch = self._batch(self.sup_a, self.emp_a.department_id,
                            component=self.meals)
        self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=1200.0)
        self._entry(batch, colleague, user=self.sup_a, quantity=1.0,
                    amount_override=800.0)
        run = self._approve(batch).sudo()
        # The Home tour starts 1.5 s after load for a user who has not seen
        # it and navigates to Home, racing this test (KSW_backend_theme).
        if 'ksw_tour_done' in admin._fields:
            admin.sudo().ksw_tour_done = True
        self.browser_js(
            '/odoo/action-KSW_commissions.action_ksw_pay_run/%s' % run.id,
            JS % {'colleague': colleague.name}, login=admin.login, timeout=120)

        run.invalidate_recordset()
        line = run.line_ids.filtered(lambda l: l.employee_id == colleague)
        self.assertTrue(line.x_payment_postponed)
        self.assertEqual(line.x_postpone_reason, 'Bank card not issued yet')
        bank_file = run.x_bank_file_ids
        self.assertEqual(len(bank_file), 1)
        self.assertEqual(bank_file.line_ids.employee_id, self.emp_a)
