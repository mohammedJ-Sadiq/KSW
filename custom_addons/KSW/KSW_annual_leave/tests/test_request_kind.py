"""Vacations apart from other time off (Dec 2026): the HR Manager approved
vacations at their HR review from the same list as sick leave and excuses."""
from datetime import date

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestRequestKind(TransactionCase):

    def test_vacation_and_other_time_off_are_told_apart(self):
        employee = self.env['hr.employee'].create({'name': 'Request Kind Driver'})
        annual = self.env['hr.leave.type'].search([('is_annual_leave', '=', True)], limit=1)
        sick = self.env['hr.leave.type'].create({
            'name': 'Request Kind Sick', 'requires_allocation': False,
            'leave_validation_type': 'both', 'request_unit': 'day'})
        Leave = self.env['hr.leave'].sudo()
        vacation = Leave.new({'employee_id': employee.id, 'holiday_status_id': annual.id,
                              'request_date_from': date(2031, 3, 1), 'request_date_to': date(2031, 3, 5)})
        other = Leave.create({'employee_id': employee.id, 'holiday_status_id': sick.id,
                              'request_date_from': date(2031, 4, 1), 'request_date_to': date(2031, 4, 2)})
        self.assertEqual(vacation.x_request_kind, 'vacation')
        self.assertEqual(other.x_request_kind, 'time_off')

    def test_home_has_one_item_per_kind(self):
        vacations = self.env.ref('KSW_backend_theme.inbox_leave_vacations', raise_if_not_found=False)
        others = self.env.ref('KSW_backend_theme.inbox_leave_approvals', raise_if_not_found=False)
        if not (vacations and others):
            self.skipTest('KSW_backend_theme not installed')
        self.assertIn("('x_request_kind', '=', 'vacation')", vacations.domain)
        self.assertIn("('x_request_kind', '!=', 'vacation')", others.domain)
