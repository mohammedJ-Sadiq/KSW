"""A repayment plan set by the monthly amount, and the printed record (Dec 2026).

6,500 at 1,500 a month is 4 x 1,500 then 500 (the user's example), not
4 x 1,625: the installments follow from the monthly amount, at the request,
on the deduction form and in Reschedule.
"""
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import DeductionCommon


@tagged('post_install', '-at_install')
class TestMonthlyPlan(DeductionCommon):

    def _monthly(self, amount=6500.0, monthly=1500.0, ded_type=None):
        return self.env['ksw.deduction'].create({
            'employee_id': self.employee.id, 'type_id': (ded_type or self.type_advance).id,
            'amount': amount, 'x_plan_by': 'amount', 'x_monthly_amount': monthly,
            'start_month': self.this_month, 'reason': 'Test'})

    def _pending(self, ded):
        return ded.line_ids.filtered(lambda l: l.state == 'pending').sorted(lambda l: (l.period_date, l.sequence))

    def test_monthly_amount_sets_the_installments(self):
        ded = self._monthly()
        self.assertEqual(ded.installments, 5)
        self.assertEqual(ded.installment_amount, 1500.0)
        self._activate(ded)
        self.assertEqual(self._pending(ded).mapped('amount'), [1500.0, 1500.0, 1500.0, 1500.0, 500.0])
        self.assertIn('500', ded.x_plan_summary)

    def test_count_plan_is_unchanged(self):
        ded = self._make_deduction(self.type_advance, amount=6500.0, installments=4)
        self._activate(ded)
        self.assertEqual(self._pending(ded).mapped('amount'), [1625.0] * 4)

    def test_exact_multiple_has_no_short_month(self):
        ded = self._monthly(amount=6000.0)
        self.assertEqual(ded.installments, 4)

    def test_changing_the_monthly_amount_in_draft_recounts(self):
        ded = self._monthly()
        ded.write({'x_monthly_amount': 1000.0})
        self.assertEqual(ded.installments, 7)

    def test_single_installment_type_stays_one(self):
        self.type_gov_pen.sudo().x_single_installment = True
        ded = self._monthly(ded_type=self.type_gov_pen)
        self.assertEqual(ded.installments, 1)
        self._activate(ded)
        self.assertEqual(self._pending(ded).mapped('amount'), [6500.0])

    def test_loan_request_by_monthly_amount(self):
        user = new_test_user(self.env, 'monthly_plan_emp', groups='base.group_user')
        self.employee.user_id = user
        wiz = self.env['ksw.loan.request.wizard'].with_user(user).create({
            'type_id': self.type_loan.id, 'amount': 6500.0, 'plan_by': 'amount', 'monthly_amount': 1500.0,
            'reason': 'School fees'})
        self.assertEqual(wiz.installment_amount, 1500.0)
        action = wiz.action_submit()
        loan = self.env['ksw.deduction'].browse(action['res_id'])
        self.assertEqual((loan.x_plan_by, loan.installments, loan.x_monthly_amount), ('amount', 5, 1500.0))

    def test_hr_cannot_change_the_monthly_amount(self):
        user_hr = new_test_user(self.env, 'monthly_plan_hr', groups='base.group_user,KSW_deduction.group_loan_hr')
        loan = self._monthly(ded_type=self.type_loan)
        loan.action_submit()
        loan.action_dm_approve()
        with self.assertRaises(UserError):
            loan.with_user(user_hr).write({'x_monthly_amount': 3000.0})

    def test_reschedule_by_monthly_amount_puts_the_remainder_last(self):
        ded = self._make_deduction(self.type_advance, amount=6500.0, installments=2)
        self._activate(ded)
        self.env['ksw.deduction.reschedule.wizard'].create({
            'deduction_id': ded.id, 'sibling_ids': [(6, 0, [])], 'start_month': self.this_month,
            'plan_by': 'monthly', 'target_monthly': 1500.0, 'reason': 'Agreed'}).action_confirm()
        self.assertEqual(self._pending(ded).mapped('amount'), [1500.0, 1500.0, 1500.0, 1500.0, 500.0])
        self.assertIn('500', ded.x_plan_summary)

    def test_printed_record_carries_the_acknowledgement(self):
        ded = self._monthly()
        self._activate(ded)
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_deduction.action_report_deduction_record', ded.ids)[0].decode()
        self.assertIn(ded.name, html)
        self.assertIn('Acknowledgement', html)
        self.assertIn(self.employee.name, html)
