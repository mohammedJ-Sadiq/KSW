# -*- coding: utf-8 -*-
"""Attendance is written by the system; a person corrects it only through
Correct Attendance (Dec 2026 exploit probe: Administrators edited their own
days, deleted absences and made paid days, with nothing recorded)."""
from datetime import datetime, timedelta

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestAttendanceCorrection(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cal = cls.env.ref('resource.resource_calendar_std')
        cls.admin = new_test_user(cls.env, 'ac_admin', groups='base.group_user,hr_attendance.group_hr_attendance_manager')
        cls.officer = new_test_user(cls.env, 'ac_officer', groups='base.group_user,hr_attendance.group_hr_attendance_officer')
        cls.employee = cls.env['hr.employee'].create({'name': 'AC Employee', 'resource_calendar_id': cal.id})
        cls.admin_emp = cls.env['hr.employee'].create({'name': 'AC Admin emp', 'user_id': cls.admin.id,
                                                       'resource_calendar_id': cal.id})
        day = datetime.now().date() - timedelta(days=1)
        while day.weekday() >= 4:
            day -= timedelta(days=1)
        cls.day = datetime.combine(day, datetime.min.time())

    def _punch(self, emp):
        return self.env['hr.attendance'].create({
            'employee_id': emp.id, 'check_in': self.day + timedelta(hours=8),
            'check_out': self.day + timedelta(hours=16)})

    def _correct(self, user, att, reason='Missed punch, confirmed by the supervisor'):
        return self.env['ksw.attendance.correction'].with_user(user).create({
            'mode': 'correct', 'attendance_id': att.id, 'employee_id': att.employee_id.id,
            'check_in': self.day + timedelta(hours=5), 'check_out': att.check_out, 'reason': reason}).action_confirm()

    def test_a_person_cannot_write_attendance_directly(self):
        att = self._punch(self.employee)
        for vals in ({'check_in': self.day + timedelta(hours=5)}, {'x_is_absent': True},
                     {'x_late_minutes': 0.0}, {'x_weekend_granted': True}):
            with self.assertRaises(UserError):
                att.with_user(self.admin).write(vals)
        with self.assertRaises(UserError):
            att.with_user(self.admin).unlink()
        with self.assertRaises(UserError):
            self.env['hr.attendance'].with_user(self.admin).create({
                'employee_id': self.employee.id, 'check_in': self.day, 'check_out': self.day + timedelta(hours=1)})

    def test_correction_needs_a_reason_and_is_recorded(self):
        att = self._punch(self.employee)
        with self.assertRaises(UserError):
            self._correct(self.admin, att, reason='  ')
        self._correct(self.admin, att)
        self.assertEqual(att.check_in, self.day + timedelta(hours=5))
        self.assertTrue(any('Attendance corrected' in (m.body or '') for m in att.message_ids))

    def test_nobody_corrects_their_own_attendance(self):
        att = self._punch(self.admin_emp)
        self.assertFalse(att.with_user(self.admin).x_can_correct)
        with self.assertRaises(UserError):
            self._correct(self.admin, att)

    def test_overtime_on_your_own_day_is_not_yours_to_approve(self):
        att = self._punch(self.admin_emp)
        with self.assertRaises(UserError):
            att.with_user(self.admin).write({'overtime_status': 'approved'})

    def test_only_an_administrator_corrects(self):
        att = self._punch(self.employee)
        with self.assertRaises(UserError):   # AccessError is a UserError
            self._correct(self.officer, att)
