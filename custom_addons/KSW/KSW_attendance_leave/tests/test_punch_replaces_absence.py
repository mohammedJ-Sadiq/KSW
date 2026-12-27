# -*- coding: utf-8 -*-
"""Punches that arrive after the automatic absence replace it.

KSWCO, 21 to 24 Dec 2026: the Workshop device was unreachable, the nightly job
marked its staff absent, and the later download merged each day's punches into
the absence row. Its 00:00 UTC placeholder won as the earliest check-in, so
every arrival read 03:00 and a late arrival would have cost nothing.
"""
from datetime import datetime as dt, time, timedelta

import pytz

from odoo.tests import tagged

from .test_night_shift_leave import NightShiftLeaveCommon


@tagged('post_install', '-at_install')
class TestPunchReplacesAbsence(NightShiftLeaveCommon):

    def setUp(self):
        super().setUp()
        self.sync = self.env['biometric.attendance.sync']
        self.tz = pytz.timezone('Asia/Riyadh')
        # Without a main calendar the sync marks any day absent by design.
        self.day_employee.main_calendar_id = self.day_calendar
        self.night_employee.main_calendar_id = self.night_calendar

    def _utc(self, day, hour, minute=0):
        local = self.tz.localize(dt.combine(day, time(hour, minute)))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def _rows(self, employee):
        self.env.invalidate_all()
        return self.env['hr.attendance'].search([
            ('employee_id', '=', employee.id)])

    def _download(self, employee, check_in, check_out):
        self.sync._sync_attendance_record(
            self.env.cr, self.env, employee.id, self.shift_day,
            {'check_in': check_in, 'check_out': check_out}, self.tz)

    def test_day_shift_arrival_is_the_punch(self):
        employee = self.day_employee
        self.sync._create_absence_record(employee, self.shift_day)
        absence = self._rows(employee)
        self.assertTrue(absence.x_is_absent)

        arrival = self._utc(self.shift_day, 11)
        leaving = self._utc(self.shift_day, 16, 30)
        self._download(employee, arrival, leaving)

        row = self._rows(employee)
        self.assertEqual(row, absence, "the absence row becomes the day")
        self.assertEqual((row.check_in, row.check_out), (arrival, leaving))
        self.assertFalse(row.x_is_absent)
        self.assertFalse(row.x_net_is_absent)
        self.assertGreater(
            row.x_late_minutes, 0, "a late arrival must not be hidden")

    def test_night_shift_arrival_is_the_punch(self):
        employee = self.night_employee
        self.sync._create_absence_record(employee, self.shift_day)
        arrival = self._utc(self.shift_day, 20, 45)
        leaving = self._utc(self.shift_day + timedelta(days=1), 4, 54)
        self._download(employee, arrival, leaving)

        row = self._rows(employee)
        self.assertEqual(len(row), 1)
        self.assertEqual((row.check_in, row.check_out), (arrival, leaving))
        self.assertFalse(row.x_is_absent)

    def test_later_download_still_extends_real_punches(self):
        employee = self.day_employee
        arrival = self._utc(self.shift_day, 8)
        noon = self._utc(self.shift_day, 12)
        leaving = self._utc(self.shift_day, 16, 30)
        self._download(employee, arrival, noon)
        self._download(employee, noon, leaving)
        row = self._rows(employee)
        self.assertEqual((row.check_in, row.check_out), (arrival, leaving))
