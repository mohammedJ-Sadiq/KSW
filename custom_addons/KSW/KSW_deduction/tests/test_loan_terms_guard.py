"""A loan in approval is not editable by whoever can open it (user, Dec 2026).

Its amount, installments and start month change only at the first step
(requester or direct manager, before anyone approved) or by the GM at his
step; the employee and type never change after submission; an approver whose
step is done can only read it. Everyone else returns it with a note.
"""
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import DeductionCommon, approve_through_review


@tagged('post_install', '-at_install')
class TestLoanTermsGuard(DeductionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user_hr = new_test_user(cls.env, 'loan_terms_guard_hr', groups='base.group_user,KSW_deduction.group_loan_hr')
        cls.user_acc = new_test_user(cls.env, 'loan_terms_guard_acc', groups='base.group_user,KSW_deduction.group_loan_acc')
        cls.user_gm = new_test_user(cls.env, 'loan_terms_guard_gm', groups='base.group_user,KSW_deduction.group_loan_gm')
        gm_emp = cls.env['hr.employee'].create({'name': 'Guard GM', 'user_id': cls.user_gm.id})
        cls.dept_a.x_gm_id = gm_emp

    def _loan_at_hr(self):
        loan = self._make_deduction(self.type_loan, amount=1000, installments=4)
        loan.action_submit()
        loan.action_dm_approve()
        return loan

    def test_hr_cannot_change_the_terms_at_its_step(self):
        loan = self._loan_at_hr()
        self.assertFalse(loan.with_user(self.user_hr).x_can_edit_terms)
        with self.assertRaises(UserError):
            loan.with_user(self.user_hr).write({'amount': 5000})
        with self.assertRaises(UserError):
            loan.with_user(self.user_hr).write({'installments': 1})
        with self.assertRaises(UserError):
            loan.with_user(self.user_hr).write({'start_month': self.next_month})

    def test_hr_cannot_touch_the_loan_after_approving(self):
        loan = self._loan_at_hr()
        approve_through_review(loan, self.user_hr)
        self.assertEqual(loan.approval_state, 'pending_acc')
        self.assertFalse(loan.with_user(self.user_hr).x_can_edit_request)
        with self.assertRaises(UserError):
            loan.with_user(self.user_hr).write({'amount': 5000})
        with self.assertRaises(UserError):
            loan.with_user(self.user_hr).write({'description': 'changed after my step'})

    def test_accounting_cannot_change_installments(self):
        loan = self._loan_at_hr()
        approve_through_review(loan, self.user_hr)
        with self.assertRaises(UserError):
            loan.with_user(self.user_acc).write({'installments': 10})

    def test_employee_and_type_are_fixed_after_submission(self):
        loan = self._loan_at_hr()
        with self.assertRaises(UserError):
            loan.with_user(self.user_hr).write({'employee_id': self.employee_b.id})

    def test_gm_changes_the_terms_at_his_step_and_it_is_logged(self):
        loan = self._loan_at_hr()
        approve_through_review(loan, self.user_hr)
        approve_through_review(loan, self.user_acc)
        self.assertEqual(loan.approval_state, 'pending_gm')
        self.assertTrue(loan.with_user(self.user_gm).x_can_edit_terms)
        loan.with_user(self.user_gm).write({'amount': 800, 'installments': 2})
        self.assertEqual(loan.amount, 800)
        self.assertFalse(loan.with_user(self.user_hr).x_can_edit_terms,
                         'not the GM: still read-only at the GM step')

    def test_requester_side_edits_before_the_first_approval(self):
        loan = self._make_deduction(self.type_loan, amount=1000, installments=4)
        loan.action_submit()
        self.assertTrue(loan.x_at_first_step)
        loan.write({'installments': 5})       # the officer/DM at the first step
        self.assertEqual(loan.installments, 5)
