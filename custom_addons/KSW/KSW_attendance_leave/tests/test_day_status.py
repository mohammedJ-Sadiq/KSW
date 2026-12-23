# -*- coding: utf-8 -*-
"""One status per employee-day, the way a timecard shows it; a single punch
is a missing punch, not hours of lateness (Dec 2026 UI revision)."""
from datetime import datetime, timedelta

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestDayStatus(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = cls.env['hr.employee'].create({
            'name': 'DS Employee', 'resource_calendar_id': cls.env.ref('resource.resource_calendar_std').id})
        day = datetime.now().date() - timedelta(days=10)
        cls.day = datetime.combine(day, datetime.min.time())

    def _row(self, offset, **vals):
        start = self.day + timedelta(days=offset)
        base = {'employee_id': self.employee.id, 'check_in': start + timedelta(hours=5),
                'check_out': start + timedelta(hours=13)}
        base.update(vals)
        return self.env['hr.attendance'].create(base)

    def test_statuses(self):
        present = self._row(0)
        late = self._row(1, x_late_minutes=25.0)
        missing = self._row(2, check_out=self.day + timedelta(days=2, hours=5))
        absent = self._row(3, check_in=self.day + timedelta(days=3), check_out=self.day + timedelta(days=3),
                           x_is_absent=True)
        rest = self._row(4, x_is_weekend=True, x_weekend_granted=True)
        self.env.flush_all()
        self.assertEqual(present.x_day_status, 'present')
        self.assertEqual(late.x_day_status, 'late')
        self.assertEqual(missing.x_day_status, 'missing')
        self.assertEqual(absent.x_day_status, 'absent')
        self.assertEqual(rest.x_day_status, 'rest')
        self.assertTrue(missing.x_is_exception and absent.x_is_exception and late.x_is_exception)
        self.assertFalse(present.x_is_exception or rest.x_is_exception)
        self.assertFalse(missing.x_out_label, 'a missing punch shows no check-out')
        self.assertIn('Missing Punch', missing.display_name,
                      'the row opened from "Missing punches to decide" names the problem')
        self.assertNotIn('No Issue', missing.display_name)
        self.assertTrue(present.x_in_label and present.x_day_label)
