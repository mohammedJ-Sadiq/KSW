# -*- coding: utf-8 -*-
"""A check-out downloaded after the day's excuse was approved.

KSWCO attendance 384882, 27 Dec 2026: late arrival excused at noon, on a single
punch; the check-out came with the next download. The raw early-leave minutes
dropped to 0 but the net ones kept the placeholder of the open day (388 min),
and payroll charged 209 SAR to somebody who had left on time.
"""
from datetime import datetime as dt, time

import pytz

from odoo.tests import tagged

from .test_night_shift_leave import NightShiftLeaveCommon


@tagged('post_install', '-at_install')
class TestPunchAfterExcuse(NightShiftLeaveCommon):

    def setUp(self):
        super().setUp()
        self.tz = pytz.timezone('Asia/Riyadh')
        self.day_employee.main_calendar_id = self.day_calendar
        if 'wage' in self.day_employee._fields:
            self.day_employee.wage = 4800
        self.arrival = self._utc(9, 30)
        self._download(self.arrival)
        self.row = self.env['hr.attendance'].search([('employee_id', '=', self.day_employee.id)])
        self.assertEqual(self.row.x_day_status, 'missing')
        self.assertGreater(self.row.x_net_early_leave_minutes, 300, 'the open day counts as early leave')

        # Approved while the day is still open: only the late minutes.
        leave = self._excuse(self.day_employee, self.row)
        leave.x_attendance_line_ids.filtered(lambda l: l.issue_type == 'early_leave').unlink()
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_leave SET state = 'validate' WHERE id = %s", (leave.id,))
        self.env.invalidate_all()
        self.row._recompute_deductions()
        self.env.flush_all()
        self.assertEqual(self.row.x_net_late_minutes, 0)
        self.assertGreater(self.row.x_net_early_leave_minutes, 300)

    def _utc(self, hour, minute=0):
        local = self.tz.localize(dt.combine(self.shift_day, time(hour, minute)))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def _download(self, check_out):
        self.env['biometric.attendance.sync']._sync_attendance_record(
            self.env.cr, self.env, self.day_employee.id, self.shift_day,
            {'check_in': self.arrival, 'check_out': check_out}, self.tz)
        self.env.flush_all()
        self.env.invalidate_all()

    def test_left_on_time(self):
        self._download(self._utc(16, 30))
        self.assertEqual(self.row.x_early_leave_minutes, 0)
        self.assertEqual(self.row.x_net_early_leave_minutes, 0)
        self.assertEqual(self.row.x_net_late_minutes, 0, 'the excuse still holds')
        self.assertEqual(self.row.x_day_status, 'excused')
        self.assertGreater(self.row.x_net_worked_hours, self.row.worked_hours)
        if 'x_deduction_amount' in self.row._fields:
            self.assertEqual(self.row.x_deduction_amount, 0)

    def test_really_left_early(self):
        """Only the late arrival was excused: the real early leave counts."""
        self._download(self._utc(15, 0))
        self.assertGreater(self.row.x_early_leave_minutes, 0)
        self.assertLess(self.row.x_early_leave_minutes, 120)
        self.assertEqual(self.row.x_net_early_leave_minutes, self.row.x_early_leave_minutes)
        self.assertEqual(self.row.x_net_late_minutes, 0)
        self.assertEqual(self.row.x_day_status, 'early')
        if 'x_deduction_amount' in self.row._fields:
            self.assertGreater(self.row.x_deduction_amount, 0)

    def test_excused_time_worked_after_all(self):
        """Early leave excused, then the employee came back and stayed: the
        excused time he worked is not added to his hours a second time."""
        leave = self.row.x_leave_ids
        self.env['hr.leave.attendance.line'].create({
            'leave_id': leave.id, 'attendance_id': self.row.id, 'date': self.shift_day,
            'issue_type': 'early_leave', 'hour_from': 14.5, 'hour_to': 16.5, 'accepted_minutes': 120})
        self._download(self._utc(16, 30))
        self.assertEqual(self.row.x_day_status, 'excused')
        self.assertAlmostEqual(
            self.row.x_net_worked_hours, self.row.worked_hours + self.row.x_late_minutes / 60.0, places=2)
