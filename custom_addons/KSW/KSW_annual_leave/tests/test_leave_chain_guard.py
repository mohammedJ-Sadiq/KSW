# -*- coding: utf-8 -*-
"""The vacation chain moves only through its buttons; approvers do not change
the request or their figures after their step; nobody signs both the manager
and the HR step (Dec 2026 exploit probe: 9 of 18 attacks; KSWCO: 19 requests
had both steps signed by one person)."""
import base64
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestLeaveChainGuard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sup = 'base.group_user,KSW_annual_leave.group_leave_supervisor'
        cls.dm = new_test_user(cls.env, 'lcg_dm', groups=sup, password='Test-pass-2026')
        cls.hr = new_test_user(cls.env, 'lcg_hr', groups='base.group_user,KSW_annual_leave.group_annual_leave_hr', password='Test-pass-2026')
        cls.hr2 = new_test_user(cls.env, 'lcg_hr2', groups='base.group_user,KSW_annual_leave.group_annual_leave_hr', password='Test-pass-2026')
        cls.dmhr = new_test_user(cls.env, 'lcg_dmhr', groups=sup + ',KSW_annual_leave.group_annual_leave_hr', password='Test-pass-2026')
        cls.acc = new_test_user(cls.env, 'lcg_acc', groups='base.group_user,KSW_annual_leave.group_annual_leave_acc', password='Test-pass-2026')
        cls.gm = new_test_user(cls.env, 'lcg_gm', groups='base.group_user,KSW_annual_leave.group_annual_leave_gm', password='Test-pass-2026')
        Emp = cls.env['hr.employee']
        gm_emp = Emp.create({'name': 'LCG GM', 'user_id': cls.gm.id})
        acc_emp = Emp.create({'name': 'LCG ACC', 'user_id': cls.acc.id})
        Emp.create({'name': 'LCG DM-HR', 'user_id': cls.dmhr.id})
        dept = cls.env['hr.department'].create({'name': 'LCG', 'x_gm_id': gm_emp.id,
                                                'x_accountant_ids': [(6, 0, acc_emp.ids)]})
        cls.employee = Emp.create({'name': 'LCG Employee', 'department_id': dept.id, 'leave_manager_id': cls.dm.id})
        cls.employee2 = Emp.create({'name': 'LCG Employee 2', 'department_id': dept.id, 'leave_manager_id': cls.dmhr.id})
        cls.ltype = cls.env['hr.leave.type'].create({'name': 'LCG Annual', 'is_annual_leave': True,
                                                     'requires_allocation': False, 'request_unit': 'day',
                                                     'leave_validation_type': 'annual_multi'})
        cls.n = 0

    def _leave(self, step=None, employee=None):
        TestLeaveChainGuard.n += 1
        day = fields.Date.today() + timedelta(days=40 + 3 * self.n)
        leave = self.env['hr.leave'].create({'employee_id': (employee or self.employee).id,
                                             'holiday_status_id': self.ltype.id,
                                             'request_date_from': day, 'request_date_to': day + timedelta(days=1)})
        if step:
            leave.write({'x_annual_approval_state': step})
        return leave

    def test_the_chain_moves_only_through_its_buttons(self):
        with self.assertRaises(UserError):
            self._leave('pending_hr').with_user(self.hr).write({'x_annual_approval_state': 'pending_gm_final'})
        with self.assertRaises(UserError):
            self._leave('pending_hr').with_user(self.hr).write({'x_gm_initial_approved_by': self.employee.id})
        # The flag the chain's methods set cannot be sent by a client: over RPC
        # the context arrives as sent (Dec 2026, commissions probe).
        with self.assertRaises(UserError):
            self._leave('pending_hr').with_user(self.hr).with_context(ksw_leave_step=True).write(
                {'x_annual_approval_state': 'pending_gm_final'})
        leave = self._leave('pending_hr')
        leave.with_user(self.hr).action_hr_approve()
        self.assertEqual(leave.x_annual_approval_state, 'pending_gm_initial')

    def test_hr_and_accounting_do_not_change_the_request(self):
        leave = self._leave('pending_hr')
        with self.assertRaises(UserError):
            leave.with_user(self.hr).write({'request_date_to': leave.request_date_to + timedelta(days=4)})
        leave = self._leave('pending_gm_final')
        leave.with_user(self.gm).write({'request_date_to': leave.request_date_to + timedelta(days=2)})

    def test_figures_change_only_at_their_step(self):
        leave = self._leave('pending_acc')
        leave.write({'x_penalty_amount': 500.0})
        with self.assertRaises(UserError):
            leave.with_user(self.hr).write({'x_penalty_amount': 0.0})

    def test_nobody_signs_the_manager_and_the_hr_step(self):
        leave = self._leave(employee=self.employee2)
        leave.with_user(self.dmhr).action_dm_approve()
        self.assertFalse(leave.with_user(self.dmhr).x_can_hr_approve)
        with self.assertRaises(UserError):
            leave.with_user(self.dmhr).action_hr_approve()
        Leave = self.env['hr.leave']
        self.assertNotIn(leave, Leave.with_user(self.dmhr).search([('x_is_pending_my_action', '=', True)]))
        self.assertIn(leave, Leave.with_user(self.hr2).search([('x_is_pending_my_action', '=', True)]))
        leave.with_user(self.hr2).action_hr_approve()

    def test_refusing_still_clears_the_figures(self):
        leave = self._leave('pending_acc')
        leave.write({'x_penalty_amount': 500.0})
        leave.with_user(self.gm).sudo().action_refuse()
        self.assertFalse(leave.x_penalty_amount)
