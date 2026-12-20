# -*- coding: utf-8 -*-
"""An absence marker must not collide with the previous night's shift.

Absence rows sit at 00:00 UTC of the missed day. A 21:00-05:00 Riyadh shift is
18:00-02:00 UTC, so the night before always covers that instant, and core's
overlap check refused the marker. On KSWCO this cost employee 9909 two sick
days (20 Oct, 28 Nov 2026): no absence row, so nothing for the sick leave to
cover, so payroll deducted them as unpresented days.
"""
from datetime import datetime as dt, timedelta

from odoo.exceptions import ValidationError

from .test_night_shift_leave import NightShiftLeaveCommon


class TestAbsenceAfterNightShift(NightShiftLeaveCommon):

    def setUp(self):
        super().setUp()
        self.sync = self.env['biometric.attendance.sync']
        # Wednesday night's shift: 29 Jul 21:00 -> 30 Jul 05:00 Riyadh.
        prev = self.shift_day - timedelta(days=1)
        self.previous_night = self._attendance(
            self.night_employee,
            dt.combine(prev, dt.min.time()).replace(hour=18),
            dt.combine(self.shift_day, dt.min.time()).replace(hour=2),
        )

    def _absences(self):
        return self.env['hr.attendance'].search([
            ('employee_id', '=', self.night_employee.id),
            ('x_is_absent', '=', True),
        ])

    def test_absence_created_after_night_shift(self):
        created = self.sync._check_absence_for_date(
            self.night_employee, self.shift_day)
        self.assertTrue(created)
        self.assertEqual(
            self._absences().check_in.date(), self.shift_day)

    def test_leave_covers_absence_after_night_shift(self):
        leave = self._leave(self.night_employee, self.day_type)
        self.assertEqual(leave.state, 'validate')
        self.sync._check_absence_for_date(self.night_employee, self.shift_day)
        absence = self._absences()
        self.assertEqual(len(absence), 1)
        self.assertIn(leave, absence.x_leave_ids)
        self.assertTrue(absence.x_is_covered)

    def test_real_punches_still_cannot_overlap(self):
        with self.assertRaises(ValidationError):
            self._attendance(
                self.night_employee,
                dt.combine(self.shift_day, dt.min.time()).replace(hour=1),
                dt.combine(self.shift_day, dt.min.time()).replace(hour=3),
            )
