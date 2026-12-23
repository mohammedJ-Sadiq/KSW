from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOutcomeSentences(TransactionCase):
    """KSW Mobile Blueprint (Dec 2026): a chain says what is being decided in
    words, and an annual leave's list figure is the days away."""

    def test_leave_says_type_days_and_dates(self):
        employee = self.env['hr.employee'].create({'name': 'Outcome Test'})
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Outcome Leave', 'requires_allocation': False, 'request_unit': 'day'})
        leave = self.env['hr.leave'].sudo().create({
            'employee_id': employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date(2027, 1, 3), 'request_date_to': date(2027, 1, 5)})
        self.assertTrue(leave._ksw_has_outcome())
        sentence = leave._ksw_outcome()
        self.assertIn('Outcome Leave', sentence)
        self.assertIn('3 Jan', sentence)
        row = leave._ksw_todo_row()
        self.assertEqual(row['title'], 'Outcome Test')
        self.assertEqual(row['subtitle'], sentence)

    def test_loan_in_its_chain_says_its_step(self):
        """A loan is `draft` until it is paid out: My requests and the waiting
        row say "Pending DM Approval" and "Loan", not "Draft" and the model's
        name (Dec 2026)."""
        loan_type = self.env['ksw.deduction.type'].search([('is_loan', '=', True)], limit=1)
        if not loan_type:
            self.skipTest('no loan type in this database')
        loan = self.env['ksw.deduction'].new({
            'type_id': loan_type.id, 'state': 'draft', 'approval_state': 'pending_dm'})
        labels = dict(loan._fields['approval_state']._description_selection(self.env))
        self.assertEqual(loan._ksw_todo_subtitle(), labels['pending_dm'])
        self.assertEqual(loan._ksw_request_kind(), 'Loan')

    def test_plain_model_has_no_outcome(self):
        partner = self.env['res.partner'].create({'name': 'No Outcome'})
        self.assertFalse(partner._ksw_has_outcome())
        self.assertEqual(partner._ksw_outcome(), 'No Outcome')
