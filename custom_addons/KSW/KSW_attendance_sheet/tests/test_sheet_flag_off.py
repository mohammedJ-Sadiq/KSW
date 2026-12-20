# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta
from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, new_test_user, tagged


class TestSheetFlagOff(TransactionCase):
    """Turning "Uses Attendance Sheet" off removes this month's sheet."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(
            cls.env, login='sheet_flag_off_hr', groups='hr.group_hr_user')
        calendar = cls.env['resource.calendar'].create({
            'name': 'Flag Off Schedule'})
        manager = cls.env['hr.employee'].create({'name': 'Flag Off Manager'})
        # Superuser: exempt from the prerequisite guard (struct_id etc.).
        cls.emp = cls.env['hr.employee'].create({
            'name': 'Flag Off Employee', 'parent_id': manager.id,
            'main_calendar_id': calendar.id,
        })
        cls.emp.write({'x_is_attendance_sheet': True})
        cls.Sheet = cls.env['ksw.attendance.sheet']
        cls.today = fields.Date.context_today(cls.Sheet)

    def _current(self):
        return self.Sheet.search([
            ('employee_id', '=', self.emp.id),
            ('month', '=', str(self.today.month)),
            ('year', '=', self.today.year)])

    def _auto_atts(self):
        return self.env['hr.attendance'].search([
            ('employee_id', '=', self.emp.id),
            ('x_is_auto_generated', '=', True)])

    def _turn_off(self):
        self.emp.with_user(self.hr_user).write(
            {'x_is_attendance_sheet': False})

    def test_flag_off_removes_current_sheet_and_attendance(self):
        sheet = self._current()
        self.assertTrue(sheet)
        self.assertTrue(self._auto_atts(), 'fixture: sheet made no attendance')
        self._turn_off()
        self.assertFalse(sheet.exists())
        self.assertFalse(self._auto_atts())

    def test_past_month_sheet_kept(self):
        past = self.today - relativedelta(months=1)
        old = self.Sheet.create({
            'employee_id': self.emp.id, 'month': str(past.month),
            'year': past.year})
        self._turn_off()
        self.assertTrue(old.exists())
        self.assertFalse(self._current())

    def test_confirmed_current_sheet_refuses_flag_off(self):
        self._current().write({'state': 'confirmed'})
        with self.assertRaises(ValidationError):
            self._turn_off()
        self.assertTrue(self.emp.x_is_attendance_sheet)

    def test_superuser_keeps_confirmed_sheet(self):
        sheet = self._current()
        sheet.write({'state': 'confirmed'})
        self.emp.write({'x_is_attendance_sheet': False})
        self.assertTrue(sheet.exists())

    def test_deleting_a_sheet_removes_its_attendance(self):
        self.assertTrue(self._auto_atts(), 'fixture: sheet made no attendance')
        self._current().unlink()
        self.assertFalse(self._auto_atts())


# post_install: the last test reads the type order KSW_leave_types sets.
@tagged('post_install', '-at_install')
class TestSheetFlagOffMidMonth(TransactionCase):
    """Switching to the fingerprint mid-month keeps the days already gone.

    KSWCO, MISHAL J ALSHAKHS: switched on 18 Nov 2026. The sheet went with
    its rows, 1 to 17 Nov had no attendance at all, and the time off filed
    for them that morning had nothing to cover, so it never applied.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(
            cls.env, login='sheet_midmonth_hr', groups='hr.group_hr_user')
        # No calendar groups: every day is a workday to the absence pass,
        # so the expected count is plain arithmetic.
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Mid-Month Schedule'})
        cls.manager = cls.env['hr.employee'].create({'name': 'Mid-Month Mgr'})

    def _employee(self):
        emp = self.env['hr.employee'].create({
            'name': 'Mid-Month Employee', 'parent_id': self.manager.id,
            'main_calendar_id': self.calendar.id,
        })
        emp.write({'x_is_attendance_sheet': True})
        return emp

    def _rows(self, emp):
        return self.env['hr.attendance'].search(
            [('employee_id', '=', emp.id)], order='check_in')

    def test_past_days_become_absences_and_today_is_left_to_the_cron(self):
        with freeze_time('2026-11-18 09:00:00'):
            emp = self._employee()
            emp.with_user(self.hr_user).write({'x_is_attendance_sheet': False})
            rows = self._rows(emp)
        self.assertTrue(all(rows.mapped('x_is_absent')))
        self.assertFalse(any(rows.mapped('x_is_auto_generated')))
        self.assertEqual(
            sorted(r.check_in.date().day for r in rows), list(range(1, 18)))

    def test_correction_leave_covers_the_absences(self):
        with freeze_time('2026-11-18 09:00:00'):
            emp = self._employee()
            emp.with_user(self.hr_user).write({'x_is_attendance_sheet': False})
            leave = self.env['hr.leave'].create({
                'employee_id': emp.id,
                'holiday_status_id': self.env.ref(
                    'KSW_attendance_sheet.leave_type_fingerprint_correction').id,
                'request_date_from': '2026-11-01',
                'request_date_to': '2026-11-17',
            })
            leave.with_context(leave_skip_state_check=True).write(
                {'state': 'validate'})
            leave._auto_link_absence_attendance()
            rows = self._rows(emp)
        self.assertEqual(len(rows), 17)
        self.assertEqual(leave.x_attendance_ids, rows)
        self.assertTrue(all(rows.mapped('x_is_covered')))

    def test_first_of_the_month_has_nothing_to_record(self):
        with freeze_time('2026-11-01 09:00:00'):
            emp = self._employee()
            emp.with_user(self.hr_user).write({'x_is_attendance_sheet': False})
            self.assertFalse(self._rows(emp))

    def test_days_before_joining_are_not_absences(self):
        with freeze_time('2026-11-18 09:00:00'):
            emp = self._employee()
            emp.version_id.sudo().write({'contract_date_start': '2026-11-10'})
            emp.with_user(self.hr_user).write({'x_is_attendance_sheet': False})
            days = sorted(r.check_in.date().day for r in self._rows(emp))
        self.assertEqual(days, list(range(10, 18)))

    def test_correction_type_lists_last(self):
        correction = self.env.ref(
            'KSW_attendance_sheet.leave_type_fingerprint_correction')
        self.assertEqual(self.env['hr.leave.type'].search([])[-1:], correction)
