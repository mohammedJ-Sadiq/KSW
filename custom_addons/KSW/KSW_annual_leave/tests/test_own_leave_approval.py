# -*- coding: utf-8 -*-
"""Nobody approves a step of their own leave (Dec 2026, KSWCO: leave 5383,
Step 6 done by the employee; leave 5391, both GM steps by the employee)."""
import base64
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestOwnLeaveApproval(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = new_test_user(cls.env, 'ola_hr', groups='base.group_user,KSW_annual_leave.group_annual_leave_hr')
        cls.hr_emp = cls.env['hr.employee'].create({'name': 'OLA HR emp', 'user_id': cls.hr_user.id})
        cls.employee = cls.env['hr.employee'].create({'name': 'OLA Employee'})
        cls.ltype = cls.env['hr.leave.type'].create({'name': 'OLA Annual', 'is_annual_leave': True,
                                                     'requires_allocation': False, 'request_unit': 'day'})

    def _leave(self, emp, step):
        day = fields.Date.today() + timedelta(days=40)
        leave = self.env['hr.leave'].create({'employee_id': emp.id, 'holiday_status_id': self.ltype.id,
                                             'request_date_from': day, 'request_date_to': day})
        att = self.env['ir.attachment'].create({'name': 'signed.pdf', 'datas': base64.b64encode(b'x'),
                                                'res_model': 'hr.leave', 'res_id': leave.id})
        leave.write({'x_annual_approval_state': step, 'x_attachment_ids': [(4, att.id)]})
        return leave

    def test_hr_cannot_confirm_their_own_leave(self):
        with self.assertRaises(UserError):
            self._leave(self.hr_emp, 'pending_employee_signature').with_user(self.hr_user).action_employee_confirm_signature()
        with self.assertRaises(UserError):
            self._leave(self.hr_emp, 'pending_hr').with_user(self.hr_user).action_hr_approve()

    def test_hr_confirms_an_employee_leave(self):
        leave = self._leave(self.employee, 'pending_employee_signature')
        leave.with_user(self.hr_user).action_employee_confirm_signature()
        self.assertEqual(leave.x_annual_approval_state, 'approved')
