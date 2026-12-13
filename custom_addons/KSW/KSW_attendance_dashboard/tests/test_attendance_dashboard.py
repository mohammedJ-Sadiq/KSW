from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestAttendanceDashboard(TransactionCase):

    def test_overview_answers_for_hr_and_refuses_others(self):
        hr = new_test_user(self.env, 'ad_hr', groups='base.group_user,hr.group_hr_user')
        data = self.env['ksw.attendance.dashboard'].with_user(hr).get_attendance_data(0)
        for key in ('tiles', 'sheets', 'trend', 'by_department', 'by_employee'):
            self.assertIn(key, data)
        self.assertIn('absent', data['tiles'])
        self.env['ksw.attendance.dashboard'].with_user(hr).get_attendance_data(-1)   # last month
        plain = new_test_user(self.env, 'ad_plain', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.env['ksw.attendance.dashboard'].with_user(plain).get_attendance_data(0)
