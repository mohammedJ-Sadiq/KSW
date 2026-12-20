# -*- coding: utf-8 -*-
"""Nobody confirms or marks their own month (Dec 2026: five KSWCO months
confirmed by the employee they cover, through "own manager")."""
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestOwnSheet(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cal = cls.env.ref('resource.resource_calendar_std')
        sup_groups = 'base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor'
        cls.top_user = new_test_user(cls.env, 'os_top', groups=sup_groups)
        cls.sup_user = new_test_user(cls.env, 'os_sup', groups=sup_groups)
        cls.mgr_user = new_test_user(cls.env, 'os_mgr', groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_manager')
        cls.top = cls.env['hr.employee'].create({'name': 'OS Top', 'user_id': cls.top_user.id, 'resource_calendar_id': cal.id})
        cls.top.parent_id = cls.top
        cls.sup = cls.env['hr.employee'].create({'name': 'OS Supervisor', 'user_id': cls.sup_user.id,
                                                 'parent_id': cls.top.id, 'resource_calendar_id': cal.id})
        cls.emp = cls.env['hr.employee'].create({'name': 'OS Employee', 'parent_id': cls.sup.id, 'resource_calendar_id': cal.id})
        cls.mgr_emp = cls.env['hr.employee'].create({'name': 'OS Manager emp', 'user_id': cls.mgr_user.id,
                                                     'parent_id': cls.sup.id, 'resource_calendar_id': cal.id})

    def _sheet(self, emp):
        today = fields.Date.context_today(self.env['ksw.attendance.sheet'])
        emp.x_is_attendance_sheet = True
        sheet = self.env['ksw.attendance.sheet'].search([
            ('employee_id', '=', emp.id), ('month', '=', str(today.month)), ('year', '=', today.year)], limit=1)
        sheet = sheet or self.env['ksw.attendance.sheet'].create({
            'employee_id': emp.id, 'month': str(today.month), 'year': today.year})
        if not sheet.line_ids:
            sheet.action_generate_lines()
        return sheet

    def test_own_manager_cannot_confirm_or_mark_their_own_month(self):
        sheet = self._sheet(self.top)
        with self.assertRaises(UserError):
            sheet.with_user(self.top_user).action_supervisor_confirm()
        with self.assertRaises(UserError):
            sheet.line_ids.filtered('is_workday')[:1].with_user(self.top_user).write({'is_attended': True})
        self.assertFalse(sheet.with_user(self.top_user).x_can_confirm)

    def test_the_sheet_manager_confirms_a_sheet_with_no_manager_above(self):
        sheet = self._sheet(self.top)
        self.assertTrue(sheet.with_user(self.mgr_user).x_can_confirm)

    def test_the_sheet_manager_does_not_confirm_their_own(self):
        with self.assertRaises(UserError):
            self._sheet(self.mgr_emp).with_user(self.mgr_user).action_supervisor_confirm()

    def test_status_moves_only_through_the_buttons(self):
        sheet = self._sheet(self.emp)
        for vals in ({'state': 'confirmed'}, {'x_confirmed_by': self.top_user.id}):
            with self.assertRaises(UserError):
                sheet.with_user(self.sup_user).write(vals)
        self.assertTrue(sheet.with_user(self.sup_user).x_can_confirm)
