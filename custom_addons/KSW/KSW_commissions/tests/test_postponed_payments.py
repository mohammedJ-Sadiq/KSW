"""Postponed payments: an approved commission left out of a bank transfer.

The accountant may hold some employees back when he exports the bank file,
whatever the reason (a bank card not issued yet, a dispute, the GM's word).
Nothing about the right changes: the register line stays, unpaid, and the
month stays Approved (partly paid) until he is paid too. Bank files and
Mark Paid both leave him out until he is taken off the list, and the next
file then carries only those not paid yet.
"""
import base64
import io

from odoo.exceptions import UserError

from .test_commission_settlement import BANK_CODE, SettlementCommon

try:
    import openpyxl
except ImportError:
    openpyxl = None


class TestPostponedPayments(SettlementCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref('base.user_admin')
        cls.bank.x_file_type = 'wps'
        cls.emp_c = cls.env['hr.employee'].create({
            'name': 'Postponed Payment Colleague',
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
        # Read as superuser: the assertions are about the month, not about
        # what the supervisor who typed it may see. Every act below names
        # its user.
        return self._approve(batch).sudo()

    def _line(self, run, employee):
        return run.line_ids.filtered(lambda l: l.employee_id == employee)

    def _wizard(self, run, postponed=None, reason='Bank card not issued yet',
                mode='all_excel', **vals):
        """The Export Bank File dialog. ``postponed`` is the list as the
        accountant leaves it; None keeps the list the dialog opened with."""
        vals.update(run_id=run.id, export_mode=mode)
        if postponed is not None:
            vals.update(postponed_line_ids=[(6, 0, postponed.ids)],
                        postpone_reason=reason)
        return self.env['ksw.commission.bank.export.wizard'].with_user(
            self.admin).create(vals)

    def _export(self, run, postponed=None, **kwargs):
        before = run.x_bank_file_ids
        action = self._wizard(run, postponed, **kwargs).action_export()
        run.invalidate_recordset()
        return action, (run.x_bank_file_ids - before)

    def _book_month(self, run):
        """Export > Journal entries: the month's right in BAS, as the
        accountant does before paying."""
        return run.with_user(self.admin)._bas_export_month(
            journal_number='26009001')

    def _paid_months(self, employee, run):
        return self.env['ksw.pay.run']._months_paid_to(employee, {run.period})

    # ------------------------------------------------------------------
    def test_01_postponed_is_left_out_and_keeps_his_right(self):
        run = self._two_man_run()
        line_c = self._line(run, self.emp_c)
        _action, bank_file = self._export(run, line_c)
        self.assertEqual(bank_file.line_ids.employee_id, self.emp_a)
        self.assertEqual(bank_file.total_amount, 1200.0)
        self.assertTrue(line_c.x_payment_postponed)
        self.assertEqual(line_c.x_payment_status, 'postponed')
        self.assertEqual(line_c.x_postpone_reason, 'Bank card not issued yet')
        self.assertEqual(line_c.x_postponed_by, self.admin)
        self.assertTrue(line_c.x_postponed_date)
        # The right is exactly what it was.
        self.assertFalse(line_c.x_paid)
        self.assertEqual(line_c.net_payable, 800.0)
        self.assertEqual(self._paid_months(self.emp_c, run), set())
        self.assertEqual(run.state, 'approved')
        self.assertEqual(run.x_postponed_count, 1)
        self.assertEqual(
            set(run.sudo()._all_entries().mapped('state')), {'approved'})

    def test_02_mark_paid_skips_him_and_the_month_is_partly_paid(self):
        run = self._two_man_run()
        self._export(run, self._line(run, self.emp_c))
        # BAS holds the right of both: postponing is about the transfer.
        month = self._book_month(run)
        self.assertEqual(sum(
            credit for code, _debit, credit in self._codes(month._bas_rows())
            if code == '2107010001'), 2000.0)
        action = run.with_user(self.admin).action_open_mark_paid_wizard()
        dialog = self.env[action['res_model']].browse(action['res_id'])
        self.assertEqual(sum(dialog.line_ids.mapped('line_count')), 1)
        self.assertEqual(sum(dialog.line_ids.mapped('total_payable')), 1200.0)
        self.assertEqual(dialog.postponed_count, 1)

        # Even handed every line of the month, Mark Paid pays only those
        # the bank file carried.
        voucher = self._pay(run)
        self.assertTrue(self._line(run, self.emp_a).x_paid)
        self.assertFalse(self._line(run, self.emp_c).x_paid)
        self.assertEqual(run.state, 'approved',
                         'A month with a postponed payment is not paid.')
        run.invalidate_recordset()
        self.assertEqual(run.x_payment_progress, 'partly')
        self.assertEqual(self._paid_months(self.emp_a, run), {run.period})
        self.assertEqual(self._paid_months(self.emp_c, run), set())
        self.assertEqual(self._codes(voucher._bas_rows()), [
            ('2107010001', 1200.0, 0.0),
            (BANK_CODE, 0.0, 1200.0),
        ])

    def test_03_taken_off_the_list_he_is_the_next_file(self):
        run = self._two_man_run()
        line_c = self._line(run, self.emp_c)
        self._export(run, line_c)
        self._book_month(run)
        self._pay(run)
        # The accountant removes him from the list and exports again.
        _action, second = self._export(run, line_c.browse())
        self.assertEqual(second.line_ids.employee_id, self.emp_c)
        self.assertEqual(second.total_amount, 800.0)
        self.assertFalse(line_c.x_payment_postponed)
        self.assertFalse(line_c.x_postpone_reason)
        self.assertEqual(line_c.x_payment_status, 'in_bank_file')
        voucher = self._pay(run, number='26009600')
        self.assertEqual(run.state, 'paid')
        self.assertEqual(self._paid_months(self.emp_c, run), {run.period})
        self.assertEqual(self._codes(voucher._bas_rows()), [
            ('2107010001', 800.0, 0.0),
            (BANK_CODE, 0.0, 800.0),
        ])

    def test_04_the_list_opens_with_who_is_postponed(self):
        """A dialog that says nothing about the list keeps it: only
        removing a name lifts a postponement."""
        run = self._two_man_run()
        line_c = self._line(run, self.emp_c)
        self._export(run, line_c)
        wizard = self._wizard(run)
        self.assertEqual(wizard.postponed_line_ids, line_c)
        self.assertEqual(wizard.unpaid_line_ids, run.line_ids)
        self.assertFalse(wizard.has_new_postponement)
        wizard.action_export()
        self.assertTrue(line_c.x_payment_postponed)
        self.assertEqual(
            run.x_bank_file_ids.sorted('id')[-1:].line_ids.employee_id,
            self.emp_a)

    def test_05_a_reason_the_accountant_and_an_unpaid_line(self):
        run = self._two_man_run()
        line_a, line_c = self._line(run, self.emp_a), self._line(run, self.emp_c)
        with self.assertRaises(UserError):
            self._export(run, line_c, reason='  ')
        self.assertFalse(line_c.x_payment_postponed,
                         'A refused export changes nothing.')
        with self.assertRaises(UserError):
            run.with_user(self.gm)._postpone_lines(line_c, 'Dispute')
        self.assertFalse(line_c.x_payment_postponed)

        as_accountant = run.with_user(self.admin)
        as_accountant._mark_lines_paid(line_a, journal_number='26009100')
        with self.assertRaises(UserError):
            as_accountant._postpone_lines(line_a, 'Too late')
        as_accountant._postpone_lines(line_c, 'Dispute')
        with self.assertRaises(UserError):
            run.with_user(self.gm)._resume_lines(line_c)
        self.assertTrue(line_c.x_payment_postponed)

    def test_06_a_missing_bank_account_no_longer_blocks_the_others(self):
        self.emp_c.sudo().x_salary_bank_account_id = False
        run = self._two_man_run()
        line_c = self._line(run, self.emp_c)
        self.assertFalse(line_c.bank_account_id)
        with self.assertRaises(UserError):
            self._export(run)
        _action, bank_file = self._export(
            run, line_c, reason='No bank account yet')
        self.assertEqual(bank_file.line_ids.employee_id, self.emp_a)

    def test_07_everyone_left_postponed_is_saved_without_a_file(self):
        run = self._two_man_run()
        action, bank_file = self._export(run, run.line_ids)
        self.assertEqual(action.get('tag'), 'display_notification')
        self.assertFalse(bank_file)
        self.assertEqual(run.x_postponed_count, 2)
        self.assertEqual(run.x_payment_progress, 'unpaid')
        # Nothing to export and nothing to mark paid, and both say why.
        with self.assertRaises(UserError):
            self._export(run)
        with self.assertRaises(UserError):
            run.with_user(self.admin).action_open_mark_paid_wizard()
        self.assertEqual(run.state, 'approved')

    def test_08_postponed_after_a_file_was_made(self):
        run = self._two_man_run()
        _action, first = self._export(run)
        self.assertEqual(first.line_count, 2)
        _action, second = self._export(run, self._line(run, self.emp_c))
        self.assertEqual(second.line_ids.employee_id, self.emp_a)
        states = {l.employee_id: l.state for l in first.line_ids}
        self.assertEqual(states[self.emp_a], 'replaced')
        self.assertEqual(states[self.emp_c], 'postponed')
        self.assertEqual(first.follow_state, 'replaced',
                         'The first file is no longer waiting for payment.')
        notes = ' '.join(run.message_ids.mapped('body'))
        self.assertIn(first.name, notes)
        self._pay(run)
        self.assertEqual(second.follow_state, 'paid')
        self.assertEqual(
            first.line_ids.filtered(
                lambda l: l.employee_id == self.emp_c).state, 'postponed')

    def test_09_the_bas_journal_leaves_the_list_alone(self):
        run = self._two_man_run()
        line_c = self._line(run, self.emp_c)
        self._export(run, line_c)
        self._wizard(run, line_c.browse(), mode='journal_entry',
                     journal_number='26009300').action_export()
        self.assertTrue(line_c.x_payment_postponed)

    def test_10_still_waiting_for_the_accountant_and_on_the_totals(self):
        run = self._two_man_run()
        self._export(run, self._line(run, self.emp_c))
        self._pay(run)
        Run = self.env['ksw.pay.run'].with_user(self.admin)
        self.assertIn(run, Run.search([('x_is_pending_my_action', '=', True)]))
        run.invalidate_recordset()
        html = str(run.with_user(self.admin).x_bank_totals_html)
        self.assertIn('Of Which Postponed', html)
        self.assertIn('2,000.00', html)   # to pay
        self.assertIn('1,200.00', html)   # paid
        self.assertIn('800.00', html)     # still to pay, all of it postponed

    def test_11_a_month_with_nothing_left_can_be_closed(self):
        """A vacation settlement takes the postponed employee's entries and
        his line off the register: Mark Paid then closes the month instead
        of refusing because nobody is left."""
        run = self._two_man_run()
        self._export(run, self._line(run, self.emp_c))
        self._pay(run)
        self._line(run, self.emp_c).sudo().unlink()   # as _resync_vacation_line
        run.invalidate_recordset()
        self.assertEqual(run.state, 'approved')
        run.with_user(self.admin).action_open_mark_paid_wizard()
        self.assertEqual(run.state, 'paid')

    def test_12_the_summary_sheet_lists_him_as_still_owed(self):
        if not openpyxl:
            self.skipTest('openpyxl is not installed')
        run = self._two_man_run()
        _action, bank_file = self._export(run, self._line(run, self.emp_c))
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(
            bank_file.sudo().attachment_id.datas)))
        summary = book['Commission Summary']
        headers = [cell.value for cell in summary[1]]
        rows = {row[0]: row for row in summary.iter_rows(
            min_row=2, values_only=True)}
        transfer = headers.index('Bank Transfer Amount')
        status = headers.index('Status')
        self.assertEqual(rows[self.emp_a.name][transfer], 1200)
        self.assertEqual(rows[self.emp_a.name][status], 'Bank transfer')
        mine = rows[self.emp_c.name]
        self.assertEqual(mine[headers.index('Total Earnings')], 800)
        self.assertEqual(mine[transfer], 0)
        self.assertTrue(mine[status].startswith('Postponed'))
        # And the sheet the bank reads does not carry him at all.
        bank_sheet = [ws for ws in book.worksheets if ws.title != summary.title]
        names = [row[2] for ws in bank_sheet
                 for row in ws.iter_rows(min_row=7, values_only=True)]
        self.assertIn(self.emp_a.name, names)
        self.assertNotIn(self.emp_c.name, names)
