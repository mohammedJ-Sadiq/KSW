# -*- coding: utf-8 -*-
"""Two-step leaves (sick, business trip, excuses) on Waiting for you, and the
HR Manager giving the HR step also as the employee's direct manager."""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestTwoStepWaiting(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sup = 'base.group_user,KSW_annual_leave.group_leave_supervisor'
        cls.dm = new_test_user(cls.env, 'tsw_dm', groups=sup, password='Test-pass-2026')
        cls.hr = new_test_user(cls.env, 'tsw_hr', groups=sup + ',KSW_annual_leave.group_annual_leave_hr', password='Test-pass-2026')
        cls.hr2 = new_test_user(cls.env, 'tsw_hr2', groups='base.group_user,KSW_annual_leave.group_annual_leave_hr', password='Test-pass-2026')
        Emp = cls.env['hr.employee']
        hr_emp = Emp.create({'name': 'TSW HR', 'user_id': cls.hr.id})
        dm_emp = Emp.create({'name': 'TSW DM', 'user_id': cls.dm.id})
        # As on production: the manager is both the parent and the leave manager.
        cls.employee = Emp.create({'name': 'TSW Employee', 'parent_id': dm_emp.id, 'leave_manager_id': cls.dm.id})
        cls.hr_team = Emp.create({'name': 'TSW HR Team member', 'parent_id': hr_emp.id, 'leave_manager_id': cls.hr.id})
        cls.env.company.x_hr_leave_manager_id = cls.hr
        cls.ltype = cls.env['hr.leave.type'].create({'name': 'TSW Two-step', 'requires_allocation': False,
                                                     'request_unit': 'day', 'leave_validation_type': 'both'})
        cls.n = 0

    def _leave(self, employee):
        TestTwoStepWaiting.n += 1
        day = fields.Date.today() + timedelta(days=40 + 3 * self.n)
        return self.env['hr.leave'].create({'employee_id': employee.id, 'holiday_status_id': self.ltype.id,
                                            'request_date_from': day, 'request_date_to': day})

    def _waiting(self, user):
        return self.env['hr.leave'].with_user(user).search([('x_is_pending_my_action', '=', True)])

    def test_manager_then_hr_see_it_waiting(self):
        leave = self._leave(self.employee)
        self.assertIn(leave, self._waiting(self.dm))
        leave.with_user(self.dm).action_approve()
        self.assertIn(leave, self._waiting(self.hr))

    def test_hr_manager_who_is_the_manager_gives_both_steps(self):
        """User decision, 27 Dec 2026 (KSWCO 5458)."""
        leave = self._leave(self.hr_team)
        leave.with_user(self.hr).action_approve()
        self.assertEqual(leave.state, 'validate1')
        self.assertTrue(leave.with_user(self.hr).can_validate)
        self.assertIn(leave, self._waiting(self.hr))
        second = self.env.ref('hr_holidays.mail_act_leave_second_approval')
        self.assertEqual(leave.activity_ids.filtered(lambda a: a.activity_type_id == second).user_id, self.hr)
        # Another HR approver is neither offered it nor able to give it.
        self.assertFalse(leave.with_user(self.hr2).can_validate)
        self.assertNotIn(leave, self._waiting(self.hr2))
        with self.assertRaises(UserError) as refused:
            leave.with_user(self.hr2).action_approve()
        self.assertIn(self.hr.name, str(refused.exception))
        leave.with_user(self.hr).action_approve()
        self.assertEqual(leave.state, 'validate')

    def _vacation(self, manager):
        """A vacation whose manager step `manager` has signed."""
        manager_emp = manager.employee_id or self.env['hr.employee'].create(
            {'name': manager.name, 'user_id': manager.id})
        employee = self.env['hr.employee'].create({
            'name': 'TSW Vacation', 'parent_id': manager_emp.id, 'leave_manager_id': manager.id})
        annual = self.env['hr.leave.type'].create({
            'name': 'TSW Annual', 'requires_allocation': False, 'leave_validation_type': 'annual_multi',
            'is_annual_leave': True})
        day = fields.Date.today() + timedelta(days=90)
        leave = self.env['hr.leave'].sudo().create({
            'employee_id': employee.id, 'holiday_status_id': annual.id,
            'request_date_from': day, 'request_date_to': day + timedelta(days=1)})
        leave.with_user(manager).action_dm_approve()
        self.assertEqual(leave.x_annual_approval_state, 'pending_hr')
        return leave

    def test_hr_manager_gives_the_vacation_hr_step_after_the_manager_step(self):
        leave = self._vacation(self.hr)
        self.assertTrue(leave.with_user(self.hr).x_can_hr_approve)
        self.assertIn(leave, self._waiting(self.hr))
        self.assertIn(self.hr, leave._ksw_waiting_users())
        leave.with_user(self.hr).action_hr_approve()
        self.assertNotEqual(leave.x_annual_approval_state, 'pending_hr')

    def test_other_hr_approvers_still_sign_one_vacation_step(self):
        leave = self._vacation(self.hr2)
        self.assertFalse(leave.with_user(self.hr2).x_can_hr_approve)
        with self.assertRaises(UserError):
            leave.with_user(self.hr2).action_hr_approve()
