# -*- coding: utf-8 -*-
"""A day of approved paid leave is paid even before it has an attendance row.

KSWCO leave 5408 (marriage, 15-19 Dec 2026) was approved before annual
vacation 5409 (20 Dec - 2 Jan).  The provisional vacation payslip SLIP/16293
was computed on 14 Dec for the whole of December: every day after today had no
attendance row, so 15-19 Dec were charged as unpresented days next to the
vacation's own, and the marriage leave was deducted in full (5 x 145 SAR).

A paid leave only covers a day through its absence row (x_is_covered), and the
absence cron writes that row after the day.  `hr.payslip._paid_leave_dates`
answers the question without the row.  Annual vacation stays deducted: its
days are paid by VACATION_BAL.

    wage=6000  travel=500  →  deductible base 6500
    4 unpresented August days → round(6500 x 4 / 31) = 839
"""
from datetime import date

from odoo.tests.common import TransactionCase


class TestPaidLeaveFutureDays(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Paid Leave Future Days Calendar',
            'tz': 'Asia/Riyadh',
        })
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Paid Leave Future Days Employee',
            'resource_calendar_id': cls.calendar.id,
            'tz': 'Asia/Riyadh',
        })
        cls.version = cls.employee.current_version_id
        cls.version.write({
            'name': 'Paid Leave Future Days Version',
            'date_version': date(2025, 1, 1),
            'contract_date_start': date(2025, 1, 1),
            'resource_calendar_id': cls.calendar.id,
            'wage': 6000.0,
            'da': 0.0,
            'travel_allowance': 500.0,
            'mobile_allowance': 0.0,
            'other_allowance': 0.0,
            'hra': 1500.0,
            'struct_id': cls.env.ref('om_hr_payroll.structure_base').id,
        })
        cls.employee._compute_current_version_id()

        def leave_type(name, **flags):
            return cls.env['hr.leave.type'].create(dict({
                'name': name,
                'requires_allocation': False,
                'leave_validation_type': 'no_validation',
                'request_unit': 'day',
            }, **flags))

        cls.marriage_type = leave_type('Test Marriage Leave (future days)')
        cls.unpaid_type = leave_type(
            'Test Unpaid Leave (future days)', is_unpaid_leave=True)

        # 4 days of August with no attendance row at all, as every day after
        # today is on a payslip computed in advance.
        cls.day_from = date(2026, 8, 3)
        cls.day_to = date(2026, 8, 6)
        cls.days = 4
        # Unpresented days are rounded once, over the whole run of days.
        cls.deducted = round(6500.0 * cls.days / 31.0)  # 839

    def _validated_leave(self, leave_type):
        leave = self.env['hr.leave'].with_context(
            tracking_disable=True, mail_create_nosubscribe=True,
        ).create({
            'employee_id': self.employee.id,
            'holiday_status_id': leave_type.id,
            'request_date_from': self.day_from,
            'request_date_to': self.day_to,
        })
        leave.with_context(leave_skip_state_check=True).write(
            {'state': 'validate'})
        return leave

    def _worked_days(self):
        return {
            w['code']: w
            for w in self.env['hr.payslip'].get_worked_day_lines(
                self.version, self.day_from, self.day_to)
        }

    def test_days_without_rows_are_unpresented(self):
        """The control: no leave, nothing recorded, every day deducted."""
        wd = self._worked_days()
        self.assertEqual(wd['ATT_ABS']['number_of_days'], self.days)
        self.assertEqual(wd['ATT_DED']['amount'], self.deducted)

    def test_paid_leave_days_without_rows_are_paid(self):
        self._validated_leave(self.marriage_type)
        wd = self._worked_days()
        self.assertEqual(wd['WORK100']['number_of_days'], self.days)
        self.assertNotIn('ATT_ABS', wd)
        self.assertNotIn('ATT_DED', wd)

    def test_unpaid_leave_days_without_rows_stay_deducted(self):
        self._validated_leave(self.unpaid_type)
        wd = self._worked_days()
        self.assertEqual(wd['ATT_ABS']['number_of_days'], self.days)
        self.assertEqual(wd['ATT_DED']['amount'], self.deducted)

    def test_leave_not_yet_approved_is_deducted(self):
        leave = self._validated_leave(self.marriage_type)
        leave.with_context(leave_skip_state_check=True).write(
            {'state': 'confirm'})
        wd = self._worked_days()
        self.assertEqual(wd['ATT_ABS']['number_of_days'], self.days)

    def test_annual_vacation_days_stay_deducted(self):
        """VACATION_BAL pays these days; the salary must not pay them too."""
        leave = self._validated_leave(self.marriage_type)
        annual = self.env['hr.leave.type'].create({
            'name': 'Test Annual Vacation (future days)',
            'requires_allocation': False,
            'leave_validation_type': 'no_validation',
            'request_unit': 'day',
        })
        # Flag it after the leave exists, so the annual chain's create()
        # does not run; the payroll only reads the type's flag.
        leave.holiday_status_id = annual
        annual.is_annual_leave = True
        self.assertEqual(leave.state, 'validate')
        wd = self._worked_days()
        self.assertEqual(wd['ATT_ABS']['number_of_days'], self.days)
        self.assertEqual(wd['ATT_DED']['amount'], self.deducted)

    def test_breakdown_matches_worked_days(self):
        self._validated_leave(self.marriage_type)
        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id,
            'version_id': self.version.id,
            'struct_id': self.version.struct_id.id,
            'date_from': date(2026, 8, 1),
            'date_to': date(2026, 8, 31),
        })
        rows = slip.get_deduction_breakdown()
        charged = {r['date'] for r in rows if r['type'] == 'unpresented'}
        for day in range(3, 7):
            self.assertNotIn('2026-08-%02d' % day, charged)
        self.assertIn('2026-08-07', charged)
