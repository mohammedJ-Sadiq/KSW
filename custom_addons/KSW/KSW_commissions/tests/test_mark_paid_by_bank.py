"""Mark Paid one paying bank account at a time.

Each account is its own transfer. The wizard marks the register lines of
the ticked accounts paid; the run turns Paid with the last one. A paid
line is as final as a paid run: ``_months_paid_to`` reads either, so a
vacation never pays that month again, and the month cannot be reopened.
"""
from unittest.mock import patch

from odoo.exceptions import UserError

from .test_vacation_commission_settlement import _SettlementCommon, JUL


class TestMarkPaidByBank(_SettlementCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # These register lines are built by hand, with no pay entries and so
        # no accrual: posting the payment to BAS is not what is under test
        # (test_commission_settlement.py covers it).
        cls.startClassPatcher(patch.object(
            type(cls.env['ksw.pay.settlement']), '_post_payment',
            lambda self, *a, **k: self.browse()))
        partner = cls.env.company.partner_id
        Bank = cls.env['res.partner.bank']
        cls.bank_a = Bank.create({'acc_number': 'MPB-WPS-A', 'partner_id': partner.id})
        cls.bank_b = Bank.create({'acc_number': 'MPB-CARD-B', 'partner_id': partner.id})
        cls.employee.sudo().x_salary_bank_account_id = cls.bank_a
        cls.colleague.sudo().x_salary_bank_account_id = cls.bank_b

    def _two_account_run(self):
        run = self._run(JUL)
        Line = self.env['ksw.pay.run.line'].sudo()
        Line.create({'run_id': run.id, 'employee_id': self.employee.id,
                     'earnings': 700.0})
        Line.create({'run_id': run.id, 'employee_id': self.colleague.id,
                     'earnings': 400.0})
        run.write({'state': 'approved'})
        return run

    def _wizard(self, run):
        action = run.action_open_mark_paid_wizard()
        self.assertEqual(action['res_model'], 'ksw.pay.run.paid.wizard')
        wizard = self.env['ksw.pay.run.paid.wizard'].browse(action['res_id'])
        wizard.journal_number = '26009300'
        return wizard

    def _tick_only(self, wizard, bank):
        for line in wizard.line_ids:
            line.selected = line.bank_account_id == bank

    def _line(self, run, employee):
        return run.line_ids.filtered(lambda l: l.employee_id == employee)

    def test_wizard_lists_each_account(self):
        wizard = self._wizard(self._two_account_run())
        self.assertEqual(set(wizard.line_ids.bank_account_id.ids),
                         {self.bank_a.id, self.bank_b.id})
        self.assertTrue(all(wizard.line_ids.mapped('selected')))

    def test_one_account_paid_keeps_the_run_open(self):
        run = self._two_account_run()
        wizard = self._wizard(run)
        self._tick_only(wizard, self.bank_a)
        wizard.action_confirm()
        self.assertEqual(run.state, 'approved')
        self.assertTrue(self._line(run, self.employee).x_paid)
        self.assertFalse(self._line(run, self.colleague).x_paid)
        Run = self.env['ksw.pay.run']
        self.assertEqual(Run._months_paid_to(self.employee, {JUL}), {JUL})
        self.assertEqual(Run._months_paid_to(self.colleague, {JUL}), set())
        self.assertNotIn(self.jul, self._leave()._commission_entries_to_settle(),
                         'A vacation must not pay a month his account already paid.')

    def test_last_account_turns_the_run_paid(self):
        run = self._two_account_run()
        wizard = self._wizard(run)
        self._tick_only(wizard, self.bank_a)
        wizard.action_confirm()
        # One account left: the dialog still opens (it asks for the BAS
        # voucher of the payment), listing just that account.
        last = self._wizard(run)
        self.assertEqual(last.line_ids.bank_account_id, self.bank_b)
        last.action_confirm()
        self.assertEqual(run.state, 'paid')
        self.assertTrue(all(run.line_ids.mapped('x_paid')))

    def test_partly_paid_month_cannot_be_reopened(self):
        run = self._two_account_run()
        wizard = self._wizard(run)
        self._tick_only(wizard, self.bank_b)
        wizard.action_confirm()
        self.assertFalse(run.x_can_reopen)
        with self.assertRaises(UserError):
            run.action_reopen()

    def test_nothing_ticked_is_refused(self):
        wizard = self._wizard(self._two_account_run())
        wizard.line_ids.write({'selected': False})
        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_paid_entry_cannot_be_reopened(self):
        run = self._two_account_run()
        wizard = self._wizard(run)
        self._tick_only(wizard, self.bank_a)
        wizard.action_confirm()
        self.assertIn(self.jul, self.jul._paid_entries())

    def test_a_paid_man_in_an_open_month_reads_paid(self):
        """KSWCO PB000219, Dec 2026: one man's line was paid, the month still
        open for the others, and every screen called his row Approved."""
        run = self._two_account_run()
        other = self._entry(JUL, 400.0, employee=self.colleague)
        self.assertEqual(self.jul.x_pay_status, 'approved')
        self._line(run, self.employee).sudo().x_paid = True
        run.sudo().write({'state': 'open'})
        self.env.invalidate_all()
        self.assertEqual(self.jul.x_pay_status, 'paid')
        self.assertEqual(self.jul.state, 'approved')
        # The same row as the form holds it while the list is edited.
        Entry = self.env['ksw.pay.entry']
        self.assertEqual(Entry.new(origin=self.jul).x_pay_status, 'paid')
        self.assertEqual(Entry.new({'state': 'draft'}).x_pay_status, 'draft')
        self.assertEqual(other.x_pay_status, 'approved')
        pipe = self.env['ksw.pay.pipeline']._ksw_pipeline(self.jul | other)
        self.assertEqual(pipe['paid'], [1, 700.0])
        self.assertEqual(pipe['approved'], [1, 400.0])
