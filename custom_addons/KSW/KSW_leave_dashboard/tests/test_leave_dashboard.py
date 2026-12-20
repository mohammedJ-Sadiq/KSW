from odoo import fields
from odoo.exceptions import AccessError
from odoo.fields import Domain
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestLeaveDashboard(TransactionCase):

    def test_overview_answers_for_hr_and_refuses_others(self):
        hr = new_test_user(self.env, 'ld_hr', groups='base.group_user,hr.group_hr_user')
        data = self.env['ksw.leave.dashboard'].with_user(hr).get_leave_data()
        for key in ('tiles', 'steps', 'by_department', 'trend'):
            self.assertIn(key, data)
        self.assertEqual(len(data['steps']), 6)
        plain = new_test_user(self.env, 'ld_plain', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.env['ksw.leave.dashboard'].with_user(plain).get_leave_data()

    def test_away_counts_approved_time_off_and_vacations(self):
        """Regression: the OR once joined only the first two terms, so approved
        time off that was not a vacation never counted as away."""
        data = self.env['ksw.leave.dashboard'].get_leave_data()
        today = fields.Date.context_today(self.env.user)
        expected = Domain('state', '=', 'validate') & Domain('request_date_from', '<=', today) \
            & Domain('request_date_to', '>=', today) & Domain('holiday_status_id.request_unit', '!=', 'hour')
        expected |= Domain('x_return_state', '=', 'on_vacation') & Domain('request_date_from', '<=', today) \
            & Domain('request_date_to', '>=', today)
        Leave = self.env['hr.leave']
        self.assertEqual(data['tiles']['away']['count'], Leave.search_count(expected))
        self.assertEqual(Leave.search(data['tiles']['away']['domain']), Leave.search(expected))
