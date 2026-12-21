# -*- coding: utf-8 -*-
"""Request Time Off from an attendance day (Dec 2026): late or early opens the
excuse type with that day picked and its minutes filled; an absence opens the
day and leaves the type to the employee. Offered only to whoever may request
time off for the employee, and never twice for the same day."""
from datetime import datetime as dt

from odoo.tests import Form, HttpCase, new_test_user, tagged

from .test_night_shift_leave import NightShiftLeaveCommon


@tagged('post_install', '-at_install')
class TestRequestTimeOffFromDay(NightShiftLeaveCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The excuse type is found by its flags: make the fixture's the only one.
        cls.env['hr.leave.type'].search([('is_attendance_issue', '=', True)]).active = False
        cls.excuse_type.is_attendance_issue = True
        day = cls.shift_day
        cls.late = cls._attendance_cls(dt(day.year, day.month, day.day, 5, 30),
                                       dt(day.year, day.month, day.day, 13, 30), late=30.0)
        cls.absent = cls.env['hr.attendance'].create({
            'employee_id': cls.day_employee.id, 'x_is_absent': True,
            'check_in': dt(day.year, day.month, day.day + 1), 'check_out': dt(day.year, day.month, day.day + 1)})
        cls.employee_user = new_test_user(cls.env, 'rto_employee_user', groups='base.group_user')
        cls.day_employee.user_id = cls.employee_user
        cls.outsider = new_test_user(cls.env, 'rto_outsider_user', groups='base.group_user')

    @classmethod
    def _attendance_cls(cls, check_in, check_out, late=0.0):
        return cls.env['hr.attendance'].create({
            'employee_id': cls.day_employee.id, 'check_in': check_in, 'check_out': check_out,
            'x_late_minutes': late})

    def _defaults(self, att):
        action = att.action_request_time_off()
        self.assertEqual(action['res_model'], 'hr.leave')
        self.assertIn('calendar', [mode for _view, mode in action['views']], 'the Time Off dashboard')
        return action['context']['ksw_new_time_off']['defaults']

    def _open(self, att):
        # The dashboard's New Time Off dialog form, as its calendar opens it.
        return Form(self.env['hr.leave'].with_context(**self._defaults(att)),
                    view='hr_holidays.hr_leave_view_form_dashboard_new_time_off')

    def test_late_day_opens_the_excuse_filled_in(self):
        self.assertEqual(self.late.x_day_status, 'late')
        self.assertTrue(self.late.x_can_request_time_off)
        form = self._open(self.late)
        self.assertEqual(form.holiday_status_id, self.excuse_type)
        self.assertEqual(form.employee_id, self.day_employee)
        self.assertEqual(form.request_date_from, self.shift_day)
        self.assertEqual(form.x_attendance_ids[:], self.late, 'the first onchange keeps the picked day')
        self.assertEqual(len(form.x_attendance_line_ids), 1)
        self.assertEqual(form.x_attendance_line_ids.edit(0).issue_type, 'late')
        leave = form.save()
        self.assertEqual(leave.x_attendance_ids, self.late)
        self.late.invalidate_recordset(['x_can_request_time_off'])
        self.assertFalse(self.late.x_can_request_time_off, 'a live request already covers the day')

    def test_absent_day_leaves_the_type_to_the_employee(self):
        self.assertEqual(self.absent.x_day_status, 'absent')
        defaults = self._defaults(self.absent)
        self.assertNotIn('default_holiday_status_id', defaults)
        self.assertNotIn('default_x_attendance_ids', defaults)
        self.assertEqual(defaults['default_request_date_from'], str(self.absent.date or self.absent.check_in.date()))

    def test_own_dashboard_for_the_employee_employee_dashboard_for_others(self):
        own = self.late.with_user(self.employee_user).action_request_time_off()
        self.assertEqual(own.get('xml_id'), 'hr_holidays.hr_leave_action_new_request')
        other = self.late.action_request_time_off()
        self.assertEqual(other['context'].get('employee_id'), self.day_employee.ids)

    def test_changing_type_drops_days_that_do_not_fit(self):
        form = self._open(self.late)
        form.holiday_status_id = self.day_type
        self.assertFalse(form.x_attendance_ids[:])

    def test_offered_to_the_employee_not_to_an_outsider(self):
        self.assertTrue(self.late.with_user(self.employee_user).x_can_request_time_off)
        self.assertFalse(self.late.with_user(self.outsider).x_can_request_time_off)

    def test_not_offered_on_a_present_day(self):
        day = self.shift_day.replace(day=self.shift_day.day - 1)   # the day before, a working day
        present = self._attendance_cls(dt(day.year, day.month, day.day, 5, 0), dt(day.year, day.month, day.day, 13, 30))
        self.assertEqual(present.x_day_status, 'present')
        self.assertFalse(present.x_can_request_time_off)


@tagged('post_install', '-at_install')
class TestRequestTimeOffTour(HttpCase):
    """Drive the real browser: the button must open the Time Off dashboard's
    New Time Off dialog with the type, the day and its minutes filled in."""

    def test_dialog_opens_filled_in(self):
        self.env['hr.leave.type'].search([('is_attendance_issue', '=', True)]).active = False
        self.env['hr.leave.type'].create({
            'name': 'RTO Excuse', 'requires_allocation': False, 'request_unit': 'hour',
            'leave_validation_type': 'no_validation', 'is_attendance_issue': True})
        employee = self.env['hr.employee'].create({
            'name': 'RTO Tour Employee', 'tz': 'Asia/Riyadh',
            'resource_calendar_id': self.env.ref('resource.resource_calendar_std').id})
        att = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': dt(2026, 7, 29, 6, 0), 'check_out': dt(2026, 7, 29, 14, 0),
            'x_late_minutes': 40.0})
        self.assertTrue(att.x_can_request_time_off)
        self.start_tour('/odoo/action-KSW_attendance_leave.action_ksw_attendance_daily/%s' % att.id,
                        'ksw_request_time_off_from_day', login='admin')
