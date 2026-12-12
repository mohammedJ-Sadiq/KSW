"""Saudi Labour Law Art. 92 position of a deduction (UI unification, Dec 2026).

A loan is recovered from the wage without written consent up to 10% of it;
all deductions together may not exceed half of it. The status is shown on the
loan and in the request dialog so the consent comes with the request.
"""
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import DeductionCommon


@tagged('post_install', '-at_install')
class TestArt92(DeductionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        version = cls.employee.current_version_id
        version.write({'wage': 5000.0})
        # Allowances count: the law's wage is the actual wage.
        if 'hra' in version._fields:
            version.write({'hra': 1000.0})
        cls.gross = cls.env['ksw.deduction']._ksw_gross_of(cls.employee)

    def test_gross_is_basic_plus_allowances(self):
        self.assertGreaterEqual(self.gross, 5000.0)

    def test_loan_within_ten_percent(self):
        ded = self._make_deduction(ded_type=self.type_loan, amount=self.gross * 0.4, installments=4)
        self.assertEqual(ded.x_art92_status, 'within')
        self.assertAlmostEqual(ded.x_installment_pct, 10.0, places=1)

    def test_loan_over_ten_percent_needs_consent(self):
        ded = self._make_deduction(ded_type=self.type_loan, amount=self.gross * 0.6, installments=2)
        self.assertEqual(ded.x_art92_status, 'consent')
        self.assertAlmostEqual(ded.x_installment_pct, 30.0, places=1)

    def test_over_half_the_salary(self):
        ded = self._make_deduction(ded_type=self.type_loan, amount=self.gross * 0.6, installments=1)
        self.assertEqual(ded.x_art92_status, 'over_half')

    def test_penalty_needs_no_consent_but_counts_toward_half(self):
        pen = self._make_deduction(ded_type=self.type_gov_pen, amount=self.gross * 0.3, installments=1)
        self.assertEqual(pen.x_art92_status, 'within')
        pen2 = self._make_deduction(ded_type=self.type_gov_pen, amount=self.gross * 0.7, installments=1)
        self.assertEqual(pen2.x_art92_status, 'over_half')

    def test_running_deduction_is_not_counted_twice(self):
        ded = self._make_deduction(ded_type=self.type_advance, amount=self.gross * 0.2, installments=1)
        self._activate(ded)
        self.env.invalidate_all()
        # Counted once, whether or not its line falls in the payroll month in progress.
        self.assertAlmostEqual(ded.x_month_total_pct, 20.0, places=1)

    def test_no_salary_no_status(self):
        self.employee_b.current_version_id.write({'wage': 0.0})
        ded = self._make_deduction(ded_type=self.type_loan, employee=self.employee_b)
        self.assertFalse(ded.x_art92_status)


@tagged('post_install', '-at_install')
class TestConsentAndWorklist(DeductionCommon):
    """The signed consent comes with the request; one status, who, how long."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee.current_version_id.write({'wage': 5000.0})
        cls.gross = cls.env['ksw.deduction']._ksw_gross_of(cls.employee)

    def _consent_file(self):
        import base64
        return self.env['ir.attachment'].create({
            'name': 'consent.pdf', 'datas': base64.b64encode(b'signed'),
            'res_model': 'ksw.deduction'})

    def test_submit_refused_without_consent_over_ten_percent(self):
        loan = self._make_deduction(ded_type=self.type_loan, amount=self.gross * 0.6, installments=2)
        self.assertEqual(loan.x_art92_status, 'consent')
        # Not exempt for superuser: the loan request dialog submits as one.
        with self.assertRaises(UserError):
            loan.sudo().action_submit()
        loan.x_consent_attachment_ids = [(4, self._consent_file().id)]
        loan.sudo().action_submit()
        self.assertEqual(loan.approval_state, 'pending_dm')
        self.assertEqual(loan.x_stage, 'pending_dm')

    def test_submit_needs_no_consent_within_ten_percent(self):
        loan = self._make_deduction(ded_type=self.type_loan, amount=self.gross * 0.4, installments=4)
        loan.sudo().action_submit()
        self.assertEqual(loan.x_stage, 'pending_dm')

    def test_status_and_clock_follow_the_step(self):
        loan = self._make_deduction(ded_type=self.type_loan, amount=self.gross * 0.4, installments=4)
        self.assertEqual(loan.x_stage, 'draft')
        loan.x_step_since = '2026-01-01 00:00:00'
        self.assertGreater(loan.x_step_days, 30)
        loan.sudo().action_submit()
        self.assertEqual(loan.x_step_days, 0, 'moving to the next step restarts the clock')
        self.assertTrue(loan.x_waiting_on)

    def test_refused_and_cancelled_have_their_own_status(self):
        ded = self._make_deduction()
        ded.write({'approval_state': 'refused'})
        self.assertEqual(ded.x_stage, 'refused')
        ded.write({'state': 'cancelled'})
        self.assertEqual(ded.x_stage, 'cancelled')
