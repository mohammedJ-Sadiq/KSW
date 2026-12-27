"""Loans follow the approval steps switched on for the employee's business
unit (Dec 2026): a unit may switch off the manager, HR or GM step; the
Accounting step (budget check) always runs."""
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestLoanUnitSteps(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        user = new_test_user(cls.env, 'loan_unit_steps_emp', groups='base.group_user')
        cls.unit = cls.env['ksw.business.unit'].create({'name': 'LUS Unit'})
        cls.dept = cls.env['hr.department'].create({'name': 'LUS Dept', 'x_business_unit_id': cls.unit.id})
        cls.employee = cls.env['hr.employee'].create({'name': 'LUS Employee', 'user_id': user.id,
                                                      'department_id': cls.dept.id})

    @property
    def loan(self):
        return self.env['ksw.deduction'].new({'employee_id': self.employee.id})

    def _off(self, step):
        line = self.unit.step_ids.filtered(lambda s: s.process == 'loan' and s.step == step)
        self.assertTrue(line, step)
        line.is_active = False
        self.env.invalidate_all()

    def test_all_steps_by_default(self):
        self.assertEqual(self.loan._ksw_next_loan_state(), 'pending_dm')
        self.assertEqual(self.loan._ksw_next_loan_state('pending_dm'), 'pending_hr')

    def test_switched_off_steps_are_skipped(self):
        self._off('manager')
        self._off('hr')
        self.assertEqual(self.loan._ksw_next_loan_state(), 'pending_acc')
        self._off('gm')
        self.assertEqual(self.loan._ksw_next_loan_state('pending_acc'), 'pending_disbursement')

    def test_accounting_cannot_be_switched_off(self):
        acc = self.unit.step_ids.filtered(lambda s: s.process == 'loan' and s.step == 'acc')
        self.assertTrue(acc and not acc.can_skip)

    def test_status_bar_leaves_out_switched_off_steps(self):
        loan = self.env['ksw.deduction'].new({'employee_id': self.employee.id, 'type_id': self.env.ref('KSW_deduction.type_loan').id})
        self.assertFalse(loan.x_skipped_steps)
        self._off('hr')
        loan = self.env['ksw.deduction'].new({'employee_id': self.employee.id, 'type_id': self.env.ref('KSW_deduction.type_loan').id})
        self.assertEqual(loan.x_skipped_steps, 'pending_hr')

