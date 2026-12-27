# -*- coding: utf-8 -*-
"""Time off follows the approval steps of the employee's business unit (Dec
2026): a switched-off step is skipped on every route, is not waiting on
anybody, and is not on the status bar or the step track."""
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase
from odoo.addons.KSW_annual_leave.models.hr_leave import LEAVE_STEP


@tagged('post_install', '-at_install')
class TestTimeOffUnitSteps(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sup = 'base.group_user,KSW_annual_leave.group_leave_supervisor'
        cls.dm = new_test_user(cls.env, 'tus_dm', groups=sup, password='Test-pass-2026')
        cls.hr = new_test_user(cls.env, 'tus_hr', groups=sup + ',KSW_annual_leave.group_annual_leave_hr', password='Test-pass-2026')
        Emp = cls.env['hr.employee']
        dm_emp = Emp.create({'name': 'TUS DM', 'user_id': cls.dm.id})
        Emp.create({'name': 'TUS HR', 'user_id': cls.hr.id})
        cls.unit = cls.env['ksw.business.unit'].create({'name': 'TUS Unit'})
        dept = cls.env['hr.department'].create({'name': 'TUS Dept', 'x_business_unit_id': cls.unit.id})
        cls.employee = Emp.create({'name': 'TUS Employee', 'parent_id': dm_emp.id, 'leave_manager_id': cls.dm.id,
                                   'department_id': dept.id})
        cls.env.company.x_hr_leave_manager_id = cls.hr
        cls.two_step = cls.env['hr.leave.type'].create({'name': 'TUS Two-step', 'requires_allocation': False,
                                                        'request_unit': 'day', 'leave_validation_type': 'both'})
        cls.annual = cls.env['hr.leave.type'].create({'name': 'TUS Annual', 'requires_allocation': False,
                                                      'leave_validation_type': 'annual_multi',
                                                      'is_annual_leave': True})
        cls.n = 0

    def _off(self, process, step):
        line = self.unit.step_ids.filtered(lambda s: s.process == process and s.step == step)
        self.assertTrue(line, (process, step))
        line.is_active = False
        self.env.invalidate_all()

    def _leave(self, ltype):
        TestTimeOffUnitSteps.n += 1
        day = fields.Date.today() + timedelta(days=60 + 10 * self.n)
        return self.env['hr.leave'].sudo().create({
            'employee_id': self.employee.id, 'holiday_status_id': ltype.id,
            'request_date_from': day, 'request_date_to': day + timedelta(days=1 if ltype == self.annual else 0)})

    def _waiting(self, user):
        return self.env['hr.leave'].with_user(user).search([('x_is_pending_my_action', '=', True)])

    # -- two-step types (sick, business trip, late / early excuses) --------
    def test_without_the_manager_hr_approves_from_the_start(self):
        self._off('time_off', 'manager')
        leave = self._leave(self.two_step)
        self.assertEqual(leave.x_stage, 'hr')
        self.assertEqual(leave.x_skipped_steps, 'validate1', 'no second approval on the status bar')
        self.assertNotIn(leave, self._waiting(self.dm))
        self.assertIn(leave, self._waiting(self.hr))
        self.assertNotIn('Manager', leave.x_steps_html)
        with self.assertRaises(UserError):
            leave.with_user(self.dm).action_approve()
        leave.with_user(self.hr).action_approve()
        self.assertEqual(leave.state, 'validate')

    def test_without_hr_the_manager_approval_is_final(self):
        self._off('time_off', 'hr')
        leave = self._leave(self.two_step)
        self.assertIn(leave, self._waiting(self.dm))
        with self.assertRaises(UserError):
            leave.with_user(self.hr).action_approve()   # not the manager
        leave.with_user(self.dm).action_approve()
        self.assertEqual(leave.state, 'validate')
        self.assertFalse(leave.second_approver_id, 'no HR approval was given')

    def test_both_steps_on_by_default(self):
        leave = self._leave(self.two_step)
        self.assertFalse(leave.x_skipped_steps)
        leave.with_user(self.dm).action_approve()
        self.assertEqual(leave.state, 'validate1')

    def test_a_process_keeps_one_step(self):
        self._off('time_off', 'manager')
        with self.assertRaises(ValidationError):
            self._off('time_off', 'hr')

    # -- the vacation chain -----------------------------------------------
    def test_vacation_skips_switched_off_steps_on_every_route(self):
        self._off('annual_leave', 'manager')
        self._off('annual_leave', 'gm')
        leave = self._leave(self.annual)
        self.assertEqual(leave.x_annual_approval_state, 'pending_hr', 'create lands past the manager')
        self.assertEqual(set(leave.x_skipped_steps.split(',')), {'pending_dm', 'pending_gm_initial'})
        self.assertNotIn('Manager', leave.x_steps_html)
        leave.with_context(ksw_leave_step=LEAVE_STEP).write({'x_annual_approval_state': 'pending_gm_initial'})
        self.assertEqual(leave.x_annual_approval_state, 'pending_acc', 'any route past the GM first step')
        targets = self.env['ksw.gm.return.approver.wizard'].sudo()._allowed_targets(leave)
        self.assertEqual(targets, ['pending_hr'], 'never returned to a switched-off step')

    def test_required_vacation_steps_cannot_be_switched_off(self):
        for step in ('hr', 'acc', 'gm_final', 'file'):
            with self.assertRaises(ValidationError):
                self._off('annual_leave', step)

    def test_steps_screen_groups_by_category(self):
        action = self.unit.action_open_steps()
        self.assertEqual(action['context']['group_by'], ['category', 'process_label'])
        lines = self.unit.step_ids
        self.assertEqual(set(lines.filtered(lambda s: s.process in ('annual_leave', 'time_off')).mapped('category')),
                         {'Time Off'})
        self.assertIn('Loans and Deductions', lines.mapped('category'))
        self.assertIn('Vehicles', lines.mapped('category'))
