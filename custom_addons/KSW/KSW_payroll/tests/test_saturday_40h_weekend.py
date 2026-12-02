# -*- coding: utf-8 -*-
"""A 40h week (Sun-Thu, no Saturday on the schedule) has a two-day weekend:
Saturday is granted exactly like Friday, by the adjacent-workday rule.

It used to be a required workday (``x_saturday_required``): the missing
Saturday was deducted and the same amount credited back as SAT_OT inside
the Other allowance.  Retired Dec 2026, the same decision as the short
Saturday (see test_saturday_short_overtime).

Week = Sun 1 .. Sat 7 Mar 2026; weekend block Fri 6 + Sat 7, adjacent
workdays Thu 5 and Sun 8.  Wage 6200 → March daily rate 200.
"""
from datetime import datetime as dt, date

from odoo.tests.common import TransactionCase


class TestSaturday40hWeekend(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Line = cls.env['resource.calendar.group.line']
        grp = cls.env['resource.calendar.group'].create({'name': 'g40'})
        for day in ['0', '1', '2', '3', '6']:              # Mon-Thu + Sun
            Line.create({
                'name': f'W{day}', 'calendar_group_id': grp.id,
                'dayofweek': day, 'day_period': 'full_day',
                'hour_from': 8.0, 'hour_to': 17.0,
            })
            Line.create({
                'name': f'B{day}', 'calendar_group_id': grp.id,
                'dayofweek': day, 'day_period': 'break',
                'hour_from': 12.0, 'hour_to': 13.0,
            })
        cls.cal_40 = cls.env['resource.calendar'].create({
            'name': 'TEST Std 40', 'tz': 'Asia/Riyadh',
            'calendar_group_ids': [(4, grp.id)],
        })

    def _employee(self):
        emp = self.env['hr.employee'].create({
            'name': 'Sat40 Emp', 'resource_calendar_id': self.cal_40.id,
            'main_calendar_id': self.cal_40.id,
            'x_is_attendance_sheet': False,
        })
        ver = emp.current_version_id
        ver.write({
            'date_version': date(2025, 1, 1),
            'contract_date_start': date(2025, 1, 1),
            'resource_calendar_id': self.cal_40.id,
            'wage': 6200.0,
            'travel_allowance': 0.0, 'mobile_allowance': 0.0,
            'other_allowance': 0.0, 'hra': 0.0,
            'struct_id': self.env.ref('om_hr_payroll.structure_base').id,
        })
        emp._compute_current_version_id()
        return emp, ver

    def _punch(self, emp, d):
        # 08:00-17:00 Riyadh = 05:00-14:00 UTC
        self.env['hr.attendance'].create({
            'employee_id': emp.id,
            'check_in': dt(2026, 3, d, 5, 0),
            'check_out': dt(2026, 3, d, 14, 0),
        })

    def _grant_weekend(self, emp):
        self.env['biometric.attendance.sync']._generate_weekend_records(
            emp, date(2026, 3, 1), date(2026, 3, 7), commit=False)

    def _weekend_days(self, emp):
        return {
            a.check_in.date() for a in self.env['hr.attendance'].search([
                ('employee_id', '=', emp.id), ('x_is_weekend', '=', True)])
        }

    def _wd(self, ver):
        vals = self.env['hr.payslip'].get_worked_day_lines(
            ver, date(2026, 3, 1), date(2026, 3, 7))
        return {w['code']: w for w in vals}

    def test_saturday_granted_like_friday(self):
        emp, ver = self._employee()
        for d in (1, 2, 3, 4, 5):
            self._punch(emp, d)
        self._grant_weekend(emp)
        self.assertEqual(
            self._weekend_days(emp), {date(2026, 3, 6), date(2026, 3, 7)})

        wd = self._wd(ver)
        self.assertNotIn('SAT_OT', wd)
        self.assertNotIn('ATT_ABS', wd)
        self.assertNotIn('ATT_DED', wd)
        self.assertEqual(wd['WORK100']['number_of_days'], 7)

    def test_saturday_granted_on_sunday_after(self):
        """Thursday absent but Sunday after attended: still granted."""
        emp, ver = self._employee()
        for d in (1, 2, 3, 4, 8):
            self._punch(emp, d)
        self._grant_weekend(emp)
        self.assertIn(date(2026, 3, 7), self._weekend_days(emp))

    def test_whole_block_lost_when_thursday_and_sunday_missed(self):
        """Same rule as Friday: no adjacent workday, no grant, no credit."""
        emp, ver = self._employee()
        for d in (1, 2, 3, 4):
            self._punch(emp, d)
        self._grant_weekend(emp)
        self.assertFalse(self._weekend_days(emp))

        wd = self._wd(ver)
        self.assertNotIn('SAT_OT', wd)
        # Thu 5, Fri 6, Sat 7 unpresented: 3 × 200.
        self.assertEqual(wd['ATT_DED']['amount'], 600)

    def test_other_allowance_is_only_the_contract_figure(self):
        rule = self.env.ref('KSW_payroll.hr_rule_other')
        self.assertNotIn('SAT_OT', rule.condition_python)
        self.assertNotIn('SAT_OT', rule.amount_python_compute)
