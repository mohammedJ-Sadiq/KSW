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
        cls.top_user = new_test_user(cls.env, 'os_top', password='own-sheet-test-1', groups=sup_groups)
        cls.sup_user = new_test_user(cls.env, 'os_sup', password='own-sheet-test-1', groups=sup_groups)
        cls.mgr_user = new_test_user(cls.env, 'os_mgr', password='own-sheet-test-1', groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_manager')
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

    # "Confirms Own Attendance" on the employee (Dec 2026)

    def _allow(self, emp):
        emp.with_user(self.mgr_user).x_confirms_own_sheet = True

    def _hr(self, user):
        user.sudo().group_ids += self.env.ref('hr.group_hr_user')

    def test_allowed_employee_marks_sends_and_withdraws_their_own_month(self):
        sheet = self._sheet(self.top)
        self._hr(self.mgr_user)
        self._allow(self.top)
        Sheet = self.env['ksw.attendance.sheet']
        waiting = [('x_is_pending_my_action', '=', True)]
        self.assertIn(sheet, Sheet.with_user(self.top_user).search(waiting))
        self.assertNotIn(sheet, Sheet.with_user(self.mgr_user).search(waiting), 'one home per decision')
        mine = sheet.with_user(self.top_user)
        self.assertTrue(mine.x_can_confirm)
        day = mine.line_ids.filtered('is_workday')[:1]
        day.write({'is_attended': False})
        self.assertFalse(day.is_attended)
        mine.action_supervisor_confirm()
        self.assertEqual((sheet.state, sheet.x_confirmed_by), ('confirmed', self.top_user))
        self.assertIn('their own attendance', sheet.message_ids[0].body)
        self.assertNotIn(sheet, Sheet.with_user(self.top_user).search(waiting))
        mine.action_reset_to_draft()
        self.assertEqual(sheet.state, 'draft')

    def test_switching_it_off_gives_the_sheet_back_to_the_sheet_manager(self):
        sheet = self._sheet(self.top)
        self._hr(self.mgr_user)
        self._allow(self.top)
        self.top.with_user(self.mgr_user).x_confirms_own_sheet = False
        self.assertFalse(sheet.with_user(self.top_user).x_can_confirm)
        self.assertTrue(sheet.with_user(self.mgr_user).x_is_pending_my_action)

    def test_no_effect_while_someone_is_above_them(self):
        sheet = self._sheet(self.sup)
        self.sup.x_confirms_own_sheet = True
        self.assertFalse(sheet.with_user(self.sup_user).x_can_confirm)
        self.assertTrue(sheet.with_user(self.top_user).x_can_confirm)
        # and it stops the day HR gives the allowed employee a manager
        top_sheet = self._sheet(self.top)
        self.top.x_confirms_own_sheet = True
        self.assertTrue(top_sheet.with_user(self.top_user).x_can_confirm)
        self.top.parent_id = self.emp
        self.assertFalse(top_sheet.with_user(self.top_user).x_can_confirm)

    def test_a_closed_month_of_their_own_is_the_sheet_managers(self):
        self.top.x_is_attendance_sheet = self.top.x_confirms_own_sheet = True
        today = fields.Date.context_today(self.top)
        sheet = self.env['ksw.attendance.sheet'].create({
            'employee_id': self.top.id, 'month': str(today.month), 'year': today.year - 1})
        if not sheet.line_ids:
            sheet.action_generate_lines()
        self.assertFalse(sheet.with_user(self.top_user).x_can_confirm)
        self.assertFalse(sheet.with_user(self.top_user).x_is_pending_my_action)
        self.assertTrue(sheet.with_user(self.mgr_user).x_is_pending_my_action)
        # a Sheet Manager allowed to confirm their own month: the open one only
        self.top_user.group_ids += self.env.ref('KSW_attendance_sheet.group_attendance_sheet_manager')
        self.assertFalse(sheet.with_user(self.top_user).x_can_confirm)

    def test_only_another_sheet_manager_grants_it(self):
        self._hr(self.top_user)
        self._hr(self.mgr_user)
        with self.assertRaises(UserError):
            self.top.with_user(self.top_user).x_confirms_own_sheet = True
        with self.assertRaises(UserError):
            self.mgr_emp.with_user(self.mgr_user).x_confirms_own_sheet = True
        with self.assertRaises(UserError):
            self.env['hr.employee'].with_user(self.top_user).create({'name': 'OS New', 'x_confirms_own_sheet': True})
        self.assertFalse(self.top.x_confirms_own_sheet or self.mgr_emp.x_confirms_own_sheet)

    def test_the_switch_sits_with_the_attendance_sheet_on_the_employee_form(self):
        self._hr(self.mgr_user)
        from lxml import etree
        arch = etree.fromstring(self.env['hr.employee'].with_user(self.mgr_user).get_view(
            self.env.ref('hr.view_employee_form').id, 'form')['arch'])
        self.assertTrue(arch.xpath("//group[@name='ksw_attendance_sheet']//field[@name='x_confirms_own_sheet']"))
