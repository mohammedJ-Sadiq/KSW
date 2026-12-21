# -*- coding: utf-8 -*-
"""A single punch is held, not deducted, until an Attendance Administrator
corrects it or deducts it as recorded; a payslip confirmed with it still
undecided closes it as paid without deduction (Dec 2026: ~380 single-punch
days a month were charged as hours of lateness)."""
from datetime import datetime, timedelta

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestMissingPunchHold(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(cls.env, 'mph_admin_user',
                                  groups='base.group_user,hr_attendance.group_hr_attendance_manager')
        cls.emp = cls.env['hr.employee'].create({
            'name': 'MPH Employee', 'wage': 3000,
            'resource_calendar_id': cls.env.ref('resource.resource_calendar_std').id})
        day = datetime.now().date() - timedelta(days=3)
        cls.day = day
        punch = datetime.combine(day, datetime.min.time()) + timedelta(hours=13)
        cls.att = cls.env['hr.attendance'].with_context(ksw_attendance_system=True).create({
            'employee_id': cls.emp.id, 'check_in': punch, 'check_out': punch,
            'x_late_minutes': 240})

    def test_single_punch_is_held(self):
        self.assertEqual(self.att.x_day_status, 'missing')
        self.assertTrue(self.att.x_is_missing_held)
        self.assertEqual(self.att.x_deduction_amount, 0.0)
        waiting = self.env['hr.attendance'].with_user(self.admin).search([('x_is_pending_my_action', '=', True)])
        self.assertIn(self.att, waiting)

    def test_deduct_as_recorded(self):
        self.att.with_user(self.admin).action_missing_deduct()
        self.assertEqual(self.att.x_missing_decision, 'deduct')
        self.assertFalse(self.att.x_is_missing_held)
        self.assertGreater(self.att.x_deduction_amount, 0.0)
        waiting = self.env['hr.attendance'].with_user(self.admin).search([('x_is_pending_my_action', '=', True)])
        self.assertNotIn(self.att, waiting)

    def test_not_on_your_own_attendance(self):
        self.emp.user_id = self.admin
        with self.assertRaises(UserError):
            self.att.with_user(self.admin).action_missing_deduct()
        self.assertFalse(self.att.with_user(self.admin).x_is_pending_my_action)

    def test_payslip_closes_the_undecided(self):
        slip = self.env['hr.payslip'].create({
            'employee_id': self.emp.id, 'name': 'MPH slip',
            'date_from': self.day.replace(day=1), 'date_to': self.day + timedelta(days=1)})
        slip.write({'state': 'done'})
        self.assertEqual(self.att.x_missing_decision, 'lapsed')
        self.assertFalse(self.att.x_is_missing_held)
        self.assertEqual(self.att.x_deduction_amount, 0.0)

    def test_check_in_only_single_punch_is_a_day(self):
        """A check-in-only employee punches once by design (KSWCO, Dec 2026:
        17 such employees showed a missing punch every day): no hold, nothing
        on the administrators' Home, lateness deducted as for anyone."""
        self.emp.x_check_in_only = True
        self.env.flush_all()
        self.assertEqual(self.att.x_day_status, 'late')
        self.assertFalse(self.att.x_is_missing_held)
        self.assertFalse(self.att.x_out_label)
        self.assertGreater(self.att.x_deduction_amount, 0.0)
        waiting = self.env['hr.attendance'].with_user(self.admin).search([('x_is_pending_my_action', '=', True)])
        self.assertNotIn(self.att, waiting)

    def test_lapsed_stays_without_deduction(self):
        """Paid without deduction is final, even once the day stops being a
        missing punch (its month's payslip did not charge it)."""
        self.att.with_context(ksw_attendance_system=True).sudo().write({'x_missing_decision': 'lapsed'})
        self.emp.x_check_in_only = True
        self.env.flush_all()
        self.assertEqual(self.att.x_day_status, 'late')
        self.assertEqual(self.att.x_deduction_amount, 0.0)
