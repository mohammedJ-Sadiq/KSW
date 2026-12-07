# -*- coding: utf-8 -*-
"""A contract schedule that drifted from the main schedule (Dec 2026).

KSWCO leave 5406: the employee's Main Work Schedule was 44 h (Saturday
10:00-14:00) but his contract kept the form's default 40 h (no Saturday).
Attendance charged his Saturday; a Business Trip for it counted 0 days, and
core refused to validate it ("not supposed to work during that period").
"""
import unittest
from datetime import date

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


# post_install: the repair recounts hr.leave, which this module does not load.
@tagged('post_install', '-at_install')
class TestContractScheduleRepair(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'hr.leave' not in cls.env:
            raise unittest.SkipTest('hr_holidays is not installed')
        weekdays = ['6', '0', '1', '2', '3']  # Sun-Thu

        def calendar(name, saturday):
            group = cls.env['resource.calendar.group'].create({'name': name})
            for day in weekdays:
                cls.env['resource.calendar.group.line'].create({
                    'name': f'{name} {day}', 'calendar_group_id': group.id,
                    'dayofweek': day, 'day_period': 'full_day',
                    'hour_from': 8.0, 'hour_to': 16.5,
                })
            attendances = [(0, 0, {
                'name': f'{day} {period}', 'dayofweek': day, 'day_period': period,
                'hour_from': hf, 'hour_to': ht,
            }) for day in weekdays
                for period, hf, ht in (('morning', 8.0, 12.0), ('afternoon', 12.5, 16.5))]
            if saturday:
                cls.env['resource.calendar.group.line'].create({
                    'name': f'{name} Sat', 'calendar_group_id': group.id,
                    'dayofweek': '5', 'day_period': 'full_day',
                    'hour_from': 10.0, 'hour_to': 14.0,
                })
                attendances.append((0, 0, {
                    'name': 'Sat', 'dayofweek': '5', 'day_period': 'morning',
                    'hour_from': 10.0, 'hour_to': 14.0,
                }))
            return cls.env['resource.calendar'].create({
                'name': name, 'tz': 'Asia/Riyadh',
                'calendar_group_ids': [(4, group.id)],
                'attendance_ids': [(5, 0, 0)] + attendances,
            })

        cls.cal44 = calendar('Test 44h', saturday=True)
        cls.cal40 = calendar('Test 40h', saturday=False)
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Test Drifted Employee', 'tz': 'Asia/Riyadh',
            'main_calendar_id': cls.cal44.id,
        })
        # The drift as it exists on KSWCO: the contract kept another schedule.
        cls.employee.version_id.write({'resource_calendar_id': cls.cal40.id})
        cls.trip_type = cls.env['hr.leave.type'].create({
            'name': 'Test Trip (pending)', 'requires_allocation': False,
            'leave_validation_type': 'hr', 'request_unit': 'day',
        })

    def test_repair_puts_main_schedule_on_the_contract_and_recounts(self):
        saturday = date(2026, 11, 28)
        leave = self.env['hr.leave'].create({
            'employee_id': self.employee.id, 'holiday_status_id': self.trip_type.id,
            'request_date_from': saturday, 'request_date_to': saturday,
        })
        self.assertEqual(leave.number_of_days, 0, 'the drift: Saturday counts nothing')

        employees, leaves = self.env['hr.employee']._ksw_repair_contract_schedules()

        self.assertIn(self.employee, employees)
        self.assertIn(leave, leaves)
        self.assertEqual(self.employee.resource_calendar_id, self.cal44)
        self.assertEqual(leave.resource_calendar_id, self.cal44)
        self.assertEqual(leave.number_of_days, 1)

    def test_repair_is_idempotent(self):
        self.env['hr.employee']._ksw_repair_contract_schedules()
        employees, _leaves = self.env['hr.employee']._ksw_repair_contract_schedules()
        self.assertNotIn(self.employee, employees)
