# -*- coding: utf-8 -*-
"""Postponed Payments in the Export Bank File dialog, driven in Chrome.

The list is a many2many whose picker is limited to the batch's unpaid
payslips, and the reason is asked only when a payslip is added. Both are
computed in the client from fields the dialog must carry (``unpaid_slip_ids``,
``has_new_postponement``): a shell probe passes them by hand and so cannot
show them missing (Odoo 19 Pitfalls #40, #406). The dialog stays open after an
export (the Excel, then the text file), so it must also reload to what was
saved: the second half removes the payslip again from the same dialog.

Needs the project venv (``websocket-client``):

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_payroll:TestPostponedPaymentsUI -u KSW_payroll \\
      --stop-after-init
"""
from odoo.tests import HttpCase, tagged

from .test_postponed_payments import PostponedCommon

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
async function waitGone(selector, label) {
    for (let i = 0; i < 150 && document.querySelector(selector); i++) {
        await sleep(100);
    }
    if (document.querySelector(selector)) {
        throw new Error("still there: " + (label || selector));
    }
}
const typeIn = (input, value) => {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
};
const LIST = ".modal div[name='postponed_slip_ids']";
const REASON = ".modal div[name='postpone_reason']";
(async () => {
    try {
        (await waitFor("button[name='action_open_export_wizard']")).click();
        await waitFor(LIST, null, "the Postponed Payments list");
        if (document.querySelector(LIST + " .o_data_row")) {
            throw new Error("the list opened with somebody on it");
        }
        if (document.querySelector(REASON)) {
            throw new Error("a reason is asked before anyone is added");
        }

        // Add a payslip: the picker offers the batch's unpaid payslips only.
        (await waitFor(LIST + " .o_field_x2many_list_row_add a")).click();
        // The picker is a full list view; the list in the dialog is not.
        const pick = ".modal .o_list_view .o_data_row";
        await waitFor(pick, null, "the payslip picker");
        await sleep(300);
        const rows = [...document.querySelectorAll(pick)];
        if (rows.length !== 2) {
            throw new Error("the picker offers " + rows.length + " rows, not 2");
        }
        const row = rows.find((r) => r.textContent.includes("POSTPONE BASIM"));
        if (!row) { throw new Error("the unpaid payslip is not offered"); }
        row.querySelector("td.o_data_cell").click();

        await waitFor(LIST + " .o_data_row",
            (el) => el.textContent.includes("POSTPONE BASIM"), "the added line");
        typeIn(await waitFor(REASON + " input", null, "the reason"),
            "Account being changed");
        (await waitFor(".modal button[name='action_export']")).click();

        // The dialog stays, reloaded to what was saved: the reason is now on
        // the payslip, and no longer asked.
        await waitFor(LIST + " .o_data_row",
            (el) => el.textContent.includes("Account being changed"),
            "the saved postponement");
        await waitGone(REASON, "the reason of a postponement already saved");

        // Taken off the list again, from the same dialog.
        (await waitFor(LIST + " .o_data_row .o_list_record_remove")).click();
        await waitGone(LIST + " .o_data_row", "the removed line");
        (await waitFor(".modal button[name='action_export']")).click();
        await sleep(1500);
        if (!document.querySelector(".modal")) {
            throw new Error("the dialog closed after an export");
        }
        if (document.querySelector(LIST + " .o_data_row")) {
            throw new Error("the removed payslip came back");
        }
        console.log("test successful");
    } catch (e) {
        console.error("postponed payments UI: " + e.message);
    }
})();
"""


@tagged('post_install', '-at_install')
class TestPostponedPaymentsUI(HttpCase, PostponedCommon):

    def test_postpone_and_resume_from_the_export_dialog(self):
        # One payslip is already paid: the picker must not offer it.
        self.slip_c.action_payslip_done()
        # The Home tour starts 1.5 s after load for a user who has not seen
        # it and navigates to Home, racing this test (KSW_backend_theme).
        if 'ksw_tour_done' in self.manager._fields:
            self.manager.sudo().ksw_tour_done = True
        before = self.run.message_ids.ids
        self.browser_js(
            '/odoo/action-om_hr_payroll.action_hr_payslip_run_tree/%s'
            % self.run.id, JS, login=self.manager.login, timeout=180)

        self.env.invalidate_all()
        self.assertFalse(self.slip_b.x_payment_postponed,
                         'Removed from the list, he is payable again.')
        self.assertEqual(self.slip_b.state, 'draft')
        notes = ' '.join(self.run.message_ids.filtered(
            lambda m: m.id not in before).mapped('body'))
        self.assertIn('payment(s) postponed', notes)
        self.assertIn('Account being changed', notes)
        self.assertIn('postponed payment(s) resumed', notes)
