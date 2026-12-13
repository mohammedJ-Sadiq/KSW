# -*- coding: utf-8 -*-
"""A month whose payslip is paid is closed to attendance corrections; a real
error goes through a Payslip Revision (Dec 2026: 12 KSWCO rows changed after
their payslip was paid)."""
from datetime import datetime, timedelta

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestAttendancePaidMonthLock(TransactionCase):

    def test_paid_month_cannot_be_corrected(self):
        admin = new_test_user(self.env, 'pml_admin', groups='base.group_user,hr_attendance.group_hr_attendance_manager')
        emp = self.env['hr.employee'].create({'name': 'PML Employee',
                                              'resource_calendar_id': self.env.ref('resource.resource_calendar_std').id})
        day = datetime.now().date().replace(day=1) - timedelta(days=20)
        while day.weekday() >= 4:
            day -= timedelta(days=1)
        start = datetime.combine(day, datetime.min.time())
        att = self.env['hr.attendance'].create({'employee_id': emp.id, 'check_in': start + timedelta(hours=8),
                                                'check_out': start + timedelta(hours=16)})
        self.assertFalse(att._ksw_locked_reason())
        self.env['hr.payslip'].create({'employee_id': emp.id, 'name': 'PML paid', 'state': 'done',
                                       'date_from': day.replace(day=1), 'date_to': day + timedelta(days=1)})
        self.assertTrue(att._ksw_locked_reason())
        with self.assertRaises(UserError):
            self.env['ksw.attendance.correction'].with_user(admin).create({
                'mode': 'correct', 'attendance_id': att.id, 'employee_id': emp.id,
                'check_in': start + timedelta(hours=5), 'check_out': att.check_out, 'reason': 'x'}).action_confirm()
