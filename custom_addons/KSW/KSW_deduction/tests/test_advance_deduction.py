"""Days paid in advance and not worked: the difference as a deduction."""
from datetime import date

from odoo.addons.KSW_payroll.tests.test_paid_in_advance import LAST, PaidInAdvanceCommon
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestAdvanceDeduction(PaidInAdvanceCommon):

    def _settled(self):
        self._work_until(self.puncher, date(2026, 8, 30))   # the 31st missed: 200
        slip, review = self._pay(self.puncher)
        review.with_user(self.hr_user).action_settle()
        return slip, review

    def test_hr_settles_and_the_deduction_waits_for_the_next_payslip(self):
        _slip, review = self._settled()
        deduction = review.line_ids.x_deduction_id
        self.assertEqual((deduction.amount, deduction.state, deduction.installments), (200, 'active', 1))
        self.assertEqual(deduction.type_id, self.env.ref('KSW_deduction.type_advance_days'))
        self.assertEqual(deduction.line_ids.period_date.strftime('%Y-%m'), '2026-09')
        self.assertIn('31 Aug', deduction.reason)

    def test_the_next_payslip_takes_it(self):
        _slip, review = self._settled()
        for day in range(1, 31):
            self._punch(self.puncher, date(2026, 9, day))
        run = self._run(advance=False, first=date(2026, 9, 1), last=date(2026, 9, 30))
        september = self._slip(self.puncher, run)
        self.assertEqual(self._net(september), 6000)
        september.action_payslip_done()
        self.assertEqual(review.line_ids.x_deduction_id.state, 'completed')

    def test_no_difference_no_deduction(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        _slip, review = self._pay(self.puncher)
        for day in range(26, 32):
            self._punch(self.puncher, date(2026, 8, day))
        review.action_settle()
        self.assertFalse(review.line_ids.x_deduction_id)

    def test_a_revision_before_the_review_leaves_the_days_to_it(self):
        self._work_until(self.puncher, date(2026, 8, 30))
        slip, _review = self._pay(self.puncher)
        revision = slip._create_revision_payslip()
        self.assertEqual(self._net(revision), 0)

    def test_a_revision_after_the_review_does_not_take_them_twice(self):
        slip, _review = self._settled()
        revision = slip._create_revision_payslip()
        self.assertEqual(self._net(revision), 0, 'deserved 6,000; paid 6,200 less 200 recovered')

    def test_cancelling_the_deduction_leaves_the_day_to_a_revision(self):
        slip, review = self._settled()
        review.line_ids.x_deduction_id.sudo().write({'state': 'cancelled'})
        self.assertEqual(self._net(slip._create_revision_payslip()), -200)

    def test_sheet_staff_from_the_absence_to_the_deduction(self):
        self._sheet()
        _slip, review = self._pay(self.clerk)
        line = review.line_ids.with_user(self.sup_user)
        line.absent_day_ids = review.line_ids.day_ids.filtered(lambda d: d.date == LAST)
        line.action_confirm()
        review.with_user(self.hr_user).action_settle()
        self.assertEqual(review.line_ids.x_deduction_id.amount, 200)
