# -*- coding: utf-8 -*-
from odoo import api, models


class KswBusinessUnit(models.Model):
    _inherit = 'ksw.business.unit'

    @api.model
    def _ksw_unit_processes(self):
        processes = super()._ksw_unit_processes()
        processes['payslip_revision'] = (self.env._('Payslip revision'), [
            ('manager', self.env._('Direct manager approves'), True),
            ('hr', self.env._('HR reviews and issues the revision'), False),
            ('gm', self.env._('GM approves the payment'), False),
            ('acc', self.env._('Accounting pays'), False),
        ], self.env._('Payroll'))
        # Shown so the screen maps every chain; one decision each, nothing to skip.
        processes['attendance'] = (self.env._('Attendance month'), [
            ('supervisor', self.env._('Supervisor confirms the month (sent to payroll)'), False),
            ('missing_punch', self.env._('Attendance administrator decides missing punches'), False),
        ], self.env._('Attendance'))
        return processes
