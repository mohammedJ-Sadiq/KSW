from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestAttendanceDashboard(TransactionCase):

    def test_overview_answers_for_hr_and_refuses_others(self):
        hr = new_test_user(self.env, 'ad_hr_officer', groups='base.group_user,hr.group_hr_user')
        data = self.env['ksw.attendance.dashboard'].with_user(hr).get_attendance_data(0)
        for key in ('tiles', 'sheets', 'trend', 'by_department', 'by_employee'):
            self.assertIn(key, data)
        self.assertIn('absent', data['tiles'])
        self.env['ksw.attendance.dashboard'].with_user(hr).get_attendance_data(-1)   # last month
        plain = new_test_user(self.env, 'ad_plain_user', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.env['ksw.attendance.dashboard'].with_user(plain).get_attendance_data(0)

    def test_overview_answers_for_an_attendance_role_without_employee_access(self):
        """An attendance officer who cannot read hr.employee is answered by
        hr.employee.public, which has no x_is_attendance_sheet: the overview
        crashed for him on the current month (Dec 2026)."""
        officer = new_test_user(self.env, 'ad_officer',
                                groups='base.group_user,hr_attendance.group_hr_attendance_officer')
        if self.env['hr.employee'].with_user(officer).browse().has_access('read'):
            self.skipTest('the attendance officer reads hr.employee in this database')
        data = self.env['ksw.attendance.dashboard'].with_user(officer).get_attendance_data(0)
        self.assertIn('tiles', data)

    def test_overview_answers_for_a_supervisor_who_reads_employees_but_not_the_hr_flag(self):
        """A supervisor reads his team on hr.employee but not the HR-only
        x_is_attendance_sheet: the overview answered him with an access error
        on that field (Dec 2026). His count is his own scope, never everyone."""
        supervisor = new_test_user(
            self.env, 'ad_supervisor',
            groups='base.group_user,KSW_base_security.group_hr_employee_subordinate,'
                   'KSW_base_security.group_hr_attendance_supervisor')
        Employee = self.env['hr.employee'].with_user(supervisor)
        flag = Employee._fields.get('x_is_attendance_sheet')
        if not Employee.browse().has_access('read') or not flag or Employee._has_field_access(flag, 'read'):
            self.skipTest('this role does not sit between the two cases in this database')
        data = self.env['ksw.attendance.dashboard'].with_user(supervisor).get_attendance_data(0)
        self.assertIn('tiles', data)
        self.assertLessEqual(data['today']['of'], len(Employee.search([])))
