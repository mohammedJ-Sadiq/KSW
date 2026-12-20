# -*- coding: utf-8 -*-
"""Overlap is measured on the days a request really takes (Dec 2026).

* An attendance-issue leave's date range is only the window its issues were
  picked from; the issues decide its days.  Core read the window as booked, so
  every other request inside it was refused.
* Two full-day requests on the same day are still refused; any overlap that
  involves a partial request (excuse, half day) only warns.
* A full-day request cannot cover a day the employee checked in and out; if
  the punch arrives after the request, the employee is notified once, and the
  request waits on his Home until he fixes it.
"""
from datetime import date, datetime as dt

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from .test_night_shift_leave import NightShiftLeaveCommon


# post_install: res.users needs KSW_backend_theme's columns to create a user.
@tagged('post_install', '-at_install')
class TestOverlapAndWorkedDay(NightShiftLeaveCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login='ksw_worked_day_emp',
                                 groups='base.group_user')
        cls.day_employee.user_id = cls.user
        cls.other_user = new_test_user(cls.env, login='ksw_worked_day_other',
                                       groups='base.group_user')
        # Stays in "To Approve" so the employee still owns the next step.
        cls.pending_type = cls.env['hr.leave.type'].create({
            'name': 'Test Pending Sick',
            'requires_allocation': False,
            'leave_validation_type': 'hr',
            'request_unit': 'day',
        })
        cls.pending_excuse_type = cls.env['hr.leave.type'].create({
            'name': 'Test Pending Excuse',
            'requires_allocation': False,
            'leave_validation_type': 'hr',
            'request_unit': 'hour',
        })

    # Tue 28 Jul 2026 08:30 → 16:30 Riyadh (05:30 → 13:30 UTC), 30 min late.
    def _late_punch(self, day=28):
        return self._attendance(
            self.day_employee, dt(2026, 7, day, 5, 30), dt(2026, 7, day, 13, 30),
            late=30.0)

    def _excuse_over(self, attendance, date_from, date_to, leave_type=None):
        leave = self._leave(self.day_employee, leave_type or self.excuse_type,
                            date_from=date_from, date_to=date_to)
        leave.x_attendance_ids = [(6, 0, attendance.ids)]
        leave._generate_attendance_lines()
        return leave

    # ── 1. The picking window is not booked ──────────────────────────────
    def test_day_leave_inside_an_excuse_window_is_allowed(self):
        self._excuse_over(self._late_punch(28), date(2026, 7, 26), date(2026, 7, 31))
        leave = self._leave(self.day_employee, self.day_type, date_from=date(2026, 7, 30))
        self.assertFalse(leave.dashboard_warning_message)

    def test_excuse_books_only_its_issue_days(self):
        excuse = self._excuse_over(
            self._late_punch(28), date(2026, 7, 26), date(2026, 7, 31))
        self.assertEqual(excuse._ksw_footprint(), ({date(2026, 7, 28)}, False))

    # ── 2. Split rule ────────────────────────────────────────────────────
    def test_two_full_day_requests_on_one_day_are_refused(self):
        self._leave(self.day_employee, self.day_type, date_from=date(2026, 7, 29))
        with self.assertRaises(ValidationError):
            self._leave(self.day_employee, self.pending_type,
                        date_from=date(2026, 7, 27), date_to=date(2026, 7, 29))

    def test_excuse_on_a_day_leave_day_saves_with_a_warning(self):
        day_leave = self._leave(self.day_employee, self.pending_type,
                                date_from=date(2026, 7, 28))
        punch = self._late_punch(28)  # arrives after the request
        excuse = self._excuse_over(punch, date(2026, 7, 28), date(2026, 7, 28))
        self.assertTrue(excuse.dashboard_warning_message)
        self.assertIn(self.pending_type.name, excuse.dashboard_warning_message)
        self.assertTrue(day_leave.exists())

    def test_half_day_next_to_a_full_day_only_warns(self):
        self._leave(self.day_employee, self.day_type, date_from=date(2026, 7, 29))
        half = self._leave(self.day_employee, self.half_day_type,
                           date_from=date(2026, 7, 29))
        self.assertTrue(half.dashboard_warning_message)

    # ── 3. A full day cannot cover a worked day ──────────────────────────
    def test_day_leave_on_a_worked_day_is_refused(self):
        self._late_punch(28)
        with self.assertRaisesRegex(ValidationError, 'Early/Late'):
            self._leave(self.day_employee, self.day_type,
                        date_from=date(2026, 7, 27), date_to=date(2026, 7, 29))

    def test_moving_a_request_onto_a_worked_day_is_refused(self):
        self._late_punch(28)
        leave = self._leave(self.day_employee, self.pending_type,
                            date_from=date(2026, 7, 27))
        with self.assertRaises(ValidationError):
            leave.write({'request_date_from': date(2026, 7, 28),
                         'request_date_to': date(2026, 7, 28)})

    def test_half_day_on_a_worked_day_is_allowed(self):
        self._late_punch(28)
        self._leave(self.day_employee, self.half_day_type, date_from=date(2026, 7, 28))

    def test_markers_and_grants_are_not_worked_days(self):
        midnight = dt(2026, 7, 28, 0, 0)
        self.env['hr.attendance'].create({
            'employee_id': self.day_employee.id, 'check_in': midnight,
            'check_out': midnight, 'x_is_absent': True,
        })
        self.env['hr.attendance'].create({
            'employee_id': self.day_employee.id, 'check_in': dt(2026, 7, 29, 5, 0),
            'check_out': dt(2026, 7, 29, 13, 30), 'x_is_weekend': True,
        })
        self._leave(self.day_employee, self.day_type,
                    date_from=date(2026, 7, 28), date_to=date(2026, 7, 29))

    def test_punch_after_the_request_notifies_the_employee_once(self):
        leave = self._leave(self.day_employee, self.pending_type,
                            date_from=date(2026, 7, 28))
        before = leave.message_ids.ids
        punch = self._late_punch(28)
        partner = self.user.partner_id
        new = leave.message_ids.filtered(lambda m: m.id not in before)
        self.assertEqual(len(new.filtered(lambda m: partner in m.partner_ids)), 1)
        self.assertIn(punch, leave.x_worked_day_notified_att_ids)

        before = leave.message_ids.ids
        punch.write({'check_out': dt(2026, 7, 28, 13, 45)})
        self.assertFalse(leave.message_ids.filtered(lambda m: m.id not in before))

    def test_worked_day_waits_on_the_employees_home_until_fixed(self):
        leave = self._leave(self.day_employee, self.pending_type,
                            date_from=date(2026, 7, 28))
        Leave = self.env['hr.leave']
        domain = [('x_is_worked_day_fix_mine', '=', True)]
        self.assertFalse(Leave.with_user(self.user).search(domain))

        self._late_punch(28)
        self.assertEqual(Leave.with_user(self.user).search(domain), leave)
        self.assertTrue(leave.with_user(self.user).x_is_worked_day_fix_mine)
        self.assertFalse(Leave.with_user(self.other_user).search(domain))
        self.assertNotIn(leave, Leave.with_user(self.user).search(
            [('x_is_worked_day_fix_mine', '=', False)]))

        leave.action_refuse()
        self.assertFalse(Leave.with_user(self.user).search(domain))

    # ── Calendar rows follow the issues, not the window ──────────────────
    def test_approved_excuse_blocks_only_its_excused_minutes(self):
        excuse = self._excuse_over(
            self._late_punch(28), date(2026, 7, 26), date(2026, 7, 31),
            leave_type=self.pending_excuse_type)
        excuse.action_approve()
        self.assertEqual(excuse.state, 'validate')
        rows = self.env['resource.calendar.leaves'].search(
            [('holiday_id', '=', excuse.id)])
        self.assertEqual(
            [(r.date_from, r.date_to) for r in rows],
            [(dt(2026, 7, 28, 5, 0), dt(2026, 7, 28, 5, 30))])
