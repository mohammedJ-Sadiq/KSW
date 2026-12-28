# -*- coding: utf-8 -*-
"""The supervisor's Waiting for Me and the sheet's object page (Dec 2026)."""
from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestSheetWorklist(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cal = cls.env.ref('resource.resource_calendar_std')
        cls.sup_user = new_test_user(cls.env, 'sw_sup', password='own-sheet-test-1', groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor')
        cls.mgr_user = new_test_user(cls.env, 'sw_mgr', password='own-sheet-test-1', groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_manager')
        cls.sup = cls.env['hr.employee'].create({'name': 'SW Supervisor', 'user_id': cls.sup_user.id, 'resource_calendar_id': cal.id})
        cls.emp = cls.env['hr.employee'].create({'name': 'SW Employee', 'parent_id': cls.sup.id, 'resource_calendar_id': cal.id,
                                                 'x_is_attendance_sheet': True})
        cls.today = fields.Date.context_today(cls.env['ksw.attendance.sheet'])

    def _sheet(self, emp, when):
        return self.env['ksw.attendance.sheet'].create({'employee_id': emp.id, 'month': str(when.month), 'year': when.year})

    def test_current_month_waits_for_the_supervisor(self):
        sheet = self._sheet(self.emp, self.today)
        Sheet = self.env['ksw.attendance.sheet']
        self.assertIn(sheet, Sheet.with_user(self.sup_user).search([('x_is_pending_my_action', '=', True)]))
        self.assertNotIn(sheet, Sheet.with_user(self.mgr_user).search([('x_is_pending_my_action', '=', True)]))
        self.assertEqual(sheet.x_stage, 'to_confirm')
        self.assertTrue(sheet.x_deadline_label)

    def test_a_closed_month_waits_for_the_sheet_manager(self):
        sheet = self._sheet(self.emp, self.today - relativedelta(months=2))
        # Not blocked: a blocked sheet rightly also waits on whoever must clear it.
        sheet.sudo().write({'x_is_blocked': False, 'x_action_owner_id': False})
        Sheet = self.env['ksw.attendance.sheet']
        self.assertNotIn(sheet, Sheet.with_user(self.sup_user).search([('x_is_pending_my_action', '=', True)]))
        self.assertIn(sheet, Sheet.with_user(self.mgr_user).search([('x_is_pending_my_action', '=', True)]))

    def test_the_month_as_a_calendar(self):
        sheet = self._sheet(self.emp, self.today)
        if not sheet.line_ids:
            sheet.action_generate_lines()
        html = str(sheet.x_calendar_html)
        self.assertIn('o_ksw_cal', html)
        self.assertIn('<b>1</b>', html)
