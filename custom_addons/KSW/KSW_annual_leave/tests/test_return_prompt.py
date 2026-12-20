"""The return dialog: asked of the leave manager each time he opens a vacation
whose return is due, until he confirms it (Dec 2026)."""
from datetime import date, timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestReturnPrompt(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        group_user = cls.env.ref('base.group_user')
        # The time-off group real supervisors hold (it gives them their team's requests).
        cls.manager = cls.env['res.users'].create({
            'name': 'Return Prompt Supervisor', 'login': 'return_prompt_supervisor',
            'group_ids': [(6, 0, [group_user.id, cls.env.ref(
                'KSW_annual_leave.group_leave_supervisor_cascading').id])]})
        cls.other = cls.env['res.users'].create({
            'name': 'Return Prompt Colleague', 'login': 'return_prompt_colleague',
            'group_ids': [(6, 0, [group_user.id])]})
        boss = cls.env['hr.employee'].create({
            'name': 'Return Prompt Supervisor', 'user_id': cls.manager.id})
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Return Prompt Driver', 'parent_id': boss.id,
            'leave_manager_id': cls.manager.id})
        cls.employee.current_version_id.write({
            'date_version': date(2025, 1, 1), 'contract_date_start': date(2025, 1, 1),
            'wage': 2700.0})
        cls.employee._compute_current_version_id()
        cls.annual = cls.env['hr.leave.type'].search([('is_annual_leave', '=', True)], limit=1)
        cls.env['ksw.annual.leave'].sudo().create({'employee_id': cls.employee.id})._refresh_accrual()

    def _vacation(self, first, last):
        leave = self.env['hr.leave'].sudo().create({
            'employee_id': self.employee.id, 'holiday_status_id': self.annual.id,
            'request_date_from': first, 'request_date_to': last})
        leave.write({'state': 'validate', 'x_return_state': 'on_vacation',
                     'x_return_date': last + timedelta(days=1)})
        return leave

    def test_asked_of_the_manager_once_the_return_is_due(self):
        today = fields.Date.today()
        leave = self._vacation(today - timedelta(days=10), today - timedelta(days=3))
        self.assertTrue(leave.with_user(self.manager).x_prompt_return)
        self.assertFalse(leave.with_user(self.other).x_prompt_return,
                         'Only the leave manager is asked.')
        away = self._vacation(today + timedelta(days=30), today + timedelta(days=35))
        self.assertFalse(away.with_user(self.manager).x_prompt_return,
                         'Not while the employee is still away.')

    def test_confirming_in_the_dialog_stops_the_question(self):
        today = fields.Date.today()
        leave = self._vacation(today - timedelta(days=10), today - timedelta(days=3))
        prompt = self.env['ksw.leave.return.prompt'].with_user(self.manager).create(
            {'leave_id': leave.id})
        self.assertEqual(prompt.return_date, leave.x_return_date,
                         'Starts from the expected day.')
        came_back = today - timedelta(days=4)
        prompt.return_date = came_back
        prompt.sudo().with_user(self.manager).action_confirm_return()
        self.assertEqual(leave.x_return_state, 'hr_confirmed')
        self.assertEqual(leave.x_return_date, came_back)
        leave.invalidate_recordset()
        self.assertFalse(leave.with_user(self.manager).x_prompt_return)
