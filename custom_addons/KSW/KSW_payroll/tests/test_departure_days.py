# -*- coding: utf-8 -*-
"""Days worked before departure, in a month after the settlement payslip's.

The settlement payslip covers one month, chosen from the approval date (the
previous month while it is still unpaid).  A departure in a later month left
the days before it on no payslip at all (KSWCO leave 5395: November payslip,
departure 7 Dec, 1-6 Dec worked and never paid).  DEPARTURE_DAYS pays them:
past days as recorded, days still ahead in advance.
"""
from datetime import date

from freezegun import freeze_time

from odoo.tests.common import TransactionCase

WAGE = 6000.0
TRAVEL = 500.0
BASE = WAGE + TRAVEL


class TestDepartureDays(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.struct = cls.env.ref('om_hr_payroll.structure_base')
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Departure Days Calendar', 'tz': 'Asia/Riyadh',
        })
        cls.unpaid_type = cls.env['hr.leave.type'].create({
            'name': 'Test Unpaid Leave (departure days)',
            'requires_allocation': False,
            'leave_validation_type': 'no_validation',
            'request_unit': 'day',
            'is_unpaid_leave': True,
        })

    def _employee(self, sheet=True):
        emp = self.env['hr.employee'].create({
            'name': 'Departure Days Employee',
            'resource_calendar_id': self.calendar.id,
            'tz': 'Asia/Riyadh',
            'x_is_attendance_sheet': sheet,
        })
        version = emp.current_version_id
        version.write({
            'date_version': date(2025, 1, 1),
            'contract_date_start': date(2025, 1, 1),
            'resource_calendar_id': self.calendar.id,
            'wage': WAGE, 'travel_allowance': TRAVEL,
            'mobile_allowance': 0.0, 'other_allowance': 0.0,
            'struct_id': self.struct.id,
        })
        emp._compute_current_version_id()
        return emp, version

    def _leave(self, emp, departure, back=date(2027, 1, 31)):
        return self.env['hr.leave'].with_context(
            tracking_disable=True, mail_create_nosubscribe=True,
        ).create({
            'employee_id': emp.id,
            'holiday_status_id': self.unpaid_type.id,
            'request_date_from': departure,
            'request_date_to': back,
        })

    def _payslip(self, emp, version, leave, month):
        last = {10: 31, 11: 30, 12: 31}[month]
        return self.env['hr.payslip'].create({
            'employee_id': emp.id,
            'date_from': date(2026, month, 1),
            'date_to': date(2026, month, last),
            'version_id': version.id,
            'struct_id': self.struct.id,
            'x_leave_id': leave.id,
        })

    def _input(self, emp, version, leave, month=11):
        payslip = self._payslip(emp, version, leave, month)
        return self.env['hr.leave']._departure_days_input(
            leave, emp, payslip)

    def _december_sheet(self, emp, absent=(), settled_by=None):
        sheet = self.env['ksw.attendance.sheet'].sudo().create({
            'employee_id': emp.id, 'month': '12', 'year': 2026,
        })
        lines = sheet.line_ids.filtered(lambda l: l.date.day in absent)
        lines.with_context(ksw_system_write=True).write(
            {'is_attended': False})
        if settled_by:
            lines.write({'x_settled_leave_id': settled_by.id})
        return sheet

    # ------------------------------------------------------------------

    @freeze_time('2026-12-10')
    def test_days_already_worked_are_paid(self):
        """Nanhay: November payslip, departure 7 Dec, 1-6 Dec worked."""
        emp, version = self._employee()
        self._december_sheet(emp)
        leave = self._leave(emp, date(2026, 12, 7))
        vals = self._input(emp, version, leave)
        self.assertEqual(vals['code'], 'DEPARTURE_DAYS')
        self.assertEqual(vals['amount'], round(BASE / 31 * 6))
        self.assertIn('1–6/12/2026: 6 day(s)', vals['name'])

    @freeze_time('2026-12-10')
    def test_recorded_absences_are_deducted(self):
        emp, version = self._employee()
        self._december_sheet(emp, absent=(2, 3))
        leave = self._leave(emp, date(2026, 12, 7))
        vals = self._input(emp, version, leave)
        daily = BASE / 31
        self.assertEqual(vals['amount'], round(daily * 6) - round(daily * 2))
        self.assertIn('less', vals['name'])

    @freeze_time('2026-12-10')
    def test_days_this_settlement_marked_absent_still_count(self):
        """The whole-month sheet settlement flips 1-6 Dec to absent at GM
        final; a recompute afterwards must still pay them."""
        emp, version = self._employee()
        leave = self._leave(emp, date(2026, 12, 7))
        self._december_sheet(emp, absent=(1, 2, 3, 4, 5, 6),
                             settled_by=leave)
        vals = self._input(emp, version, leave)
        self.assertEqual(vals['amount'], round(BASE / 31 * 6))

    @freeze_time('2026-11-25')
    def test_days_still_ahead_are_paid_in_advance(self):
        """Approved before the departure month started: no sheet exists."""
        emp, version = self._employee()
        leave = self._leave(emp, date(2026, 12, 7))
        vals = self._input(emp, version, leave)
        self.assertEqual(vals['amount'], round(BASE / 31 * 6))

    @freeze_time('2026-12-04')
    def test_absence_ahead_of_today_is_not_yet_a_fact(self):
        """Only days before today are read from the record."""
        emp, version = self._employee()
        self._december_sheet(emp, absent=(2, 5))
        leave = self._leave(emp, date(2026, 12, 7))
        vals = self._input(emp, version, leave)
        daily = BASE / 31
        self.assertEqual(vals['amount'], round(daily * 6) - round(daily))

    @freeze_time('2026-12-10')
    def test_month_in_between_is_paid_whole(self):
        """October payslip, departure 7 Dec: all November + 1-6 Dec."""
        emp, version = self._employee()
        self._december_sheet(emp)
        leave = self._leave(emp, date(2026, 12, 7))
        vals = self._input(emp, version, leave, month=10)
        self.assertEqual(
            vals['amount'], round(BASE / 30 * 30) + round(BASE / 31 * 6))
        self.assertIn('1–30/11/2026', vals['name'])

    @freeze_time('2026-12-10')
    def test_departure_on_the_first_of_next_month_adds_nothing(self):
        emp, version = self._employee()
        leave = self._leave(emp, date(2026, 12, 1))
        self.assertIsNone(self._input(emp, version, leave))

    @freeze_time('2026-12-10')
    def test_departure_inside_the_payslip_month_adds_nothing(self):
        """The usual case: the payslip's own attendance cap handles it."""
        emp, version = self._employee()
        leave = self._leave(emp, date(2026, 12, 7))
        self.assertIsNone(self._input(emp, version, leave, month=12))

    @freeze_time('2026-12-10')
    def test_fingerprint_day_without_a_punch_is_deducted(self):
        emp, version = self._employee(sheet=False)
        leave = self._leave(emp, date(2026, 12, 7))
        vals = self._input(emp, version, leave)
        # No punches at all for 1-6 Dec: the engine docks every day.
        self.assertLess(vals['amount'] if vals else 0.0,
                        round(BASE / 31 * 6))

    @freeze_time('2026-11-25')
    def test_fingerprint_days_ahead_are_paid_in_advance(self):
        emp, version = self._employee(sheet=False)
        leave = self._leave(emp, date(2026, 12, 7))
        vals = self._input(emp, version, leave)
        self.assertEqual(vals['amount'], round(BASE / 31 * 6))

    @freeze_time('2026-12-10')
    def test_payslip_pays_the_line(self):
        emp, version = self._employee()
        self._december_sheet(emp)
        leave = self._leave(emp, date(2026, 12, 7))
        payslip = self._payslip(emp, version, leave, 11)
        vals = self.env['hr.leave']._build_vacation_input_lines(
            leave, emp, payslip)
        self.env['hr.payslip.input'].sudo().create(vals)
        payslip.compute_sheet()
        line = payslip.line_ids.filtered(lambda l: l.code == 'DEPARTURE_DAYS')
        self.assertEqual(line.total, round(BASE / 31 * 6))
