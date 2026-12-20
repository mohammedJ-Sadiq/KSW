# -*- coding: utf-8 -*-
"""Two-step leaves (sick, business trip, excuses) on Waiting for you, and the
HR step never by the person who signed the manager step (Dec 2026)."""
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
        cls.dm = new_test_user(cls.env, 'tsw_dm', groups=sup)
        cls.hr = new_test_user(cls.env, 'tsw_hr', groups=sup + ',KSW_annual_leave.group_annual_leave_hr')
        cls.hr2 = new_test_user(cls.env, 'tsw_hr2', groups='base.group_user,KSW_annual_leave.group_annual_leave_hr')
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

    def test_hr_manager_who_is_the_manager_hands_the_hr_step_on(self):
        leave = self._leave(self.hr_team)
        leave.with_user(self.hr).action_approve()
        self.assertEqual(leave.state, 'validate1')
        with self.assertRaises(UserError):
            leave.with_user(self.hr).action_approve()
        self.assertIn(leave, self._waiting(self.hr2))
        leave.with_user(self.hr2).action_approve()
        self.assertEqual(leave.state, 'validate')
