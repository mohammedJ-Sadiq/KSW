# -*- coding: utf-8 -*-
"""The Monthly Attendance Report on the print kit (Dec 2026): a missing punch
shows as one, HR prints anyone, a supervisor their own team only."""
from datetime import datetime, timedelta

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestMonthlyReport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cal = cls.env.ref('resource.resource_calendar_std')
        cls.sup_user = new_test_user(cls.env, 'mr_sup', groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor')
        cls.sup = cls.env['hr.employee'].create({'name': 'MR Supervisor', 'user_id': cls.sup_user.id, 'resource_calendar_id': cal.id})
        cls.emp = cls.env['hr.employee'].create({'name': 'MR Employee', 'parent_id': cls.sup.id, 'resource_calendar_id': cal.id})
        cls.other = cls.env['hr.employee'].create({'name': 'MR Other', 'resource_calendar_id': cal.id})
        day = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=20)
        cls.month, cls.year = str(day.month), day.year
        cls.env['hr.attendance'].create({'employee_id': cls.emp.id, 'check_in': day + timedelta(hours=10),
                                         'check_out': day + timedelta(hours=10)})

    def _wizard(self, user=None, **vals):
        Wizard = self.env['attendance.report.wizard'].with_user(user) if user else self.env['attendance.report.wizard']
        return Wizard.create(dict({'scope': 'employee', 'employee_id': self.emp.id,
                                   'month': self.month, 'year': self.year}, **vals))

    def test_missing_punch_is_shown_as_one(self):
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_attendance_report.action_report_monthly_attendance', self._wizard().ids)[0].decode()
        self.assertIn('Missing punch', html)
        self.assertIn(self.emp.name, html)

    def test_department_summary(self):
        self.emp.department_id = self.env['hr.department'].create({'name': 'MR Dept'})
        wiz = self._wizard(scope='department', employee_id=False, department_id=self.emp.department_id.id)
        data = wiz.get_report_data()
        self.assertEqual([m['employee'] for m in data['sheets']], [self.emp])

    def test_supervisor_prints_their_team_only(self):
        self._wizard(self.sup_user).get_report_data()
        with self.assertRaises(AccessError):
            self._wizard(self.sup_user, employee_id=self.other.id).get_report_data()
