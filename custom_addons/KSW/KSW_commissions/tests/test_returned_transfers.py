"""Bank files, the payment follow-up, and transfers the bank sends back.

Every bank-file export is kept with the transfers it carried. A transfer
the bank returns is a reversal, not a note: his register line is unpaid
again (the month back to Approved, a vacation may pay it), his BAS
transfer is reversed on a voucher of its own, and the next bank file
carries only the unpaid employees — after a return, just the ones sent
back.
"""
from odoo.exceptions import UserError

from .test_commission_settlement import BANK_CODE, SettlementCommon


class TestReturnedTransfers(SettlementCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref('base.user_admin')
        cls.bank.x_file_type = 'wps'
        cls.emp_c = cls.env['hr.employee'].create({
            'name': 'Returned Transfer Colleague',
            'department_id': cls.emp_a.department_id.id,
            'parent_id': cls.emp_a.parent_id.id,
        })
        cls.emp_c.sudo().x_salary_bank_account_id = cls.bank

    def _two_man_run(self):
        batch = self._batch(self.sup_a, self.emp_a.department_id,
                            component=self.meals)
        self._entry(batch, self.emp_a, user=self.sup_a, quantity=1.0,
                    amount_override=1200.0)
        self._entry(batch, self.emp_c, user=self.sup_a, quantity=1.0,
                    amount_override=800.0)
        return self._approve(batch)

    def _line(self, run, employee):
        return run.line_ids.filtered(lambda l: l.employee_id == employee)

    def _export(self, run, mode='all_excel'):
        wizard = self.env['ksw.commission.bank.export.wizard'].with_user(
            self.admin).create({'run_id': run.id, 'export_mode': mode})
        wizard.action_export()
        return run.x_bank_file_ids.sorted('id')[-1:]

    def _return(self, run, employees, number='26009500'):
        run = run.with_user(self.admin)
        return run._return_lines(
            run.line_ids.filtered(lambda l: l.employee_id in employees),
            'Account closed', journal_number=number)

    # ------------------------------------------------------------------
    def test_01_a_return_unpays_and_reverses_the_bas_transfer(self):
        run = self._two_man_run()
        self._pay(run)
        self.assertEqual(run.state, 'paid')
        voucher = self._return(run, self.emp_c)
        line = self._line(run, self.emp_c)
        self.assertFalse(line.x_paid)
        self.assertTrue(line.x_awaiting_reissue)
        self.assertEqual(line.x_payment_status, 'returned')
        self.assertEqual(line.x_return_count, 1)
        self.assertEqual(run.state, 'approved',
                         'A month with an unpaid transfer is not paid.')
        self.assertTrue(self._line(run, self.emp_a).x_paid)
        Run = self.env['ksw.pay.run']
        self.assertEqual(Run._months_paid_to(self.emp_c, {run.period}), set())
        self.assertEqual(voucher.origin, 'return')
        self.assertEqual(voucher.journal_number, '26009500')
        rows = voucher._bas_rows()
        self.assertEqual(self._codes(rows), [
            ('2107010001', 0.0, 800.0),
            (BANK_CODE, 800.0, 0.0),
        ])
        self.assertIn(self.emp_c.name, rows[0]['ref'])
        self.assertEqual(self._unsettled(run), 0)

    def test_02_the_next_file_carries_only_the_returned(self):
        run = self._two_man_run()
        first = self._export(run)
        self.assertEqual(first.line_count, 2)
        self.assertEqual(first.follow_state, 'sent')
        self._pay(run)
        self.assertEqual(first.follow_state, 'paid')
        self._return(run, self.emp_c)
        self.assertEqual(first.follow_state, 'returned')
        self.assertEqual(first.returned_count, 1)
        self.assertEqual(first.returned_amount, 800.0)

        reissue = self._export(run)
        self.assertNotEqual(reissue, first)
        self.assertEqual(reissue.line_ids.employee_id, self.emp_c)
        self.assertEqual(reissue.total_amount, 800.0)
        self.assertTrue(reissue.is_reissue)
        line = self._line(run, self.emp_c)
        self.assertFalse(line.x_awaiting_reissue)
        self.assertEqual(line.x_payment_status, 'in_bank_file')

        # Mark Paid again: the transfer is back in BAS, the month paid.
        voucher = self._pay(run, number='26009600')
        self.assertEqual(run.state, 'paid')
        self.assertEqual(reissue.follow_state, 'paid')
        self.assertEqual(first.follow_state, 'returned',
                         'The first file keeps the history of the return.')
        self.assertEqual(self._codes(voucher._bas_rows()), [
            ('2107010001', 800.0, 0.0),
            (BANK_CODE, 0.0, 800.0),
        ])

    def test_03_a_re_export_replaces_the_unpaid_file(self):
        run = self._two_man_run()
        first = self._export(run)
        second = self._export(run)
        self.assertEqual(first.follow_state, 'replaced')
        self.assertEqual(second.follow_state, 'sent')

    def test_04_nothing_unpaid_means_no_bank_file(self):
        run = self._two_man_run()
        self._pay(run)
        with self.assertRaises(UserError):
            self._export(run)

    def test_05_only_a_paid_transfer_can_be_returned(self):
        run = self._two_man_run()
        with self.assertRaises(UserError):
            self._return(run, self.emp_c)

    def test_06_only_the_accountant(self):
        run = self._two_man_run()
        self._pay(run)
        with self.assertRaises(UserError):
            run.with_user(self.gm)._return_lines(
                run.line_ids, 'x', journal_number='1')
        with self.assertRaises(UserError):
            run.with_user(self.gm).action_open_return_wizard()

    def test_07_a_reason_and_a_bas_number_are_required(self):
        run = self._two_man_run()
        self._pay(run)
        with self.assertRaises(UserError):
            run.with_user(self.admin)._return_lines(
                run.line_ids, '  ', journal_number='1')
        with self.assertRaises(UserError):
            run.with_user(self.admin)._return_lines(
                run.line_ids, 'Closed', journal_number='')
        self.assertTrue(all(run.line_ids.mapped('x_paid')),
                        'A refused return changes nothing.')

    def test_08_the_wizard_lists_only_paid_transfers(self):
        run = self._two_man_run()
        self._pay(run)
        self._return(run, self.emp_c)
        action = run.with_user(self.admin).action_open_return_wizard()
        wizard = self.env[action['res_model']].with_user(self.admin).with_context(
            action['context']).create({'journal_number': '26009700'})
        self.assertEqual(wizard.paid_line_ids, self._line(run, self.emp_a))
        wizard.line_ids = self._line(run, self.emp_a)
        self.assertEqual(wizard.total, 1200.0)
        wizard.action_confirm()
        self.assertFalse(run.line_ids.filtered('x_paid'))

    def test_09_waiting_for_the_accountant_on_home(self):
        run = self._two_man_run()
        Run = self.env['ksw.pay.run']
        mine = Run.with_user(self.admin).search(
            [('x_is_pending_my_action', '=', True)])
        self.assertIn(run, mine)
        self.assertNotIn(run, Run.with_user(self.gm).search(
            [('x_is_pending_my_action', '=', True)]))
        self._pay(run)
        self.assertNotIn(run, Run.with_user(self.admin).search(
            [('x_is_pending_my_action', '=', True)]))
        self._return(run, self.emp_c)
        self.assertIn(run, Run.with_user(self.admin).search(
            [('x_is_pending_my_action', '=', True)]))
        self.assertNotIn(run, Run.with_user(self.admin).search(
            [('x_is_pending_my_action', '!=', True)]))

    def test_10_totals_by_bank_account_on_the_month(self):
        run = self._two_man_run()
        self._pay(run)
        self._return(run, self.emp_c)
        run.invalidate_recordset()
        html = str(run.with_user(self.admin).x_bank_totals_html)
        self.assertIn('CST-KAWTHAR-WPS', html)
        self.assertIn('2,000.00', html)   # to pay
        self.assertIn('1,200.00', html)   # paid
        self.assertIn('800.00', html)     # still to pay
