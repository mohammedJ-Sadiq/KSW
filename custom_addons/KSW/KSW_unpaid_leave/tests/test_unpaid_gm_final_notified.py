# -*- coding: utf-8 -*-
"""Accounting's approval of an unpaid leave tells the GM his final step waits.

KSWCO leave 5396 (Dec 2026): the unpaid override of ``action_acc_approve``
forked the annual one and dropped its ``_notify_pending_approvers`` call, so
the GM was never told; leaves 5075 and 5129 had sat at GM Final since Aug/Sep.
"""
from datetime import date
from unittest import mock

from odoo.tests.common import TransactionCase

from odoo.addons.KSW_annual_leave.models.hr_leave import HrLeave as AnnualLeave


class TestUnpaidGmFinalNotified(TransactionCase):

    def test_accounting_approval_notifies_gm_final(self):
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Test Unpaid Leave (GM final notify)',
            'requires_allocation': False,
            'leave_validation_type': 'manager',
            'request_unit': 'day',
            'is_unpaid_leave': True,
        })
        employee = self.env['hr.employee'].create({'name': 'Unpaid GM Notify'})
        leave = self.env['hr.leave'].with_context(tracking_disable=True).create({
            'employee_id': employee.id,
            'holiday_status_id': leave_type.id,
            'request_date_from': date(2029, 4, 1),
            'request_date_to': date(2029, 4, 5),
        })
        leave.sudo().write({'x_annual_approval_state': 'pending_acc'})
        with mock.patch.object(
                AnnualLeave, '_notify_pending_approvers',
                autospec=True) as notify:
            leave.sudo().action_acc_approve()
        self.assertEqual(leave.x_annual_approval_state, 'pending_gm_final')
        self.assertIn('pending_gm_final',
                      [c.args[2] for c in notify.call_args_list])
