# -*- coding: utf-8 -*-
from odoo import api, models


class HrDepartment(models.Model):
    """Naming a GM on the department also qualifies him on the loan chain.

    See KSW_base_security/models/hr_department.py for why the group list is
    collected through an override rather than declared centrally.
    """
    _inherit = 'hr.department'

    def _ksw_gm_capability_groups(self):
        return super()._ksw_gm_capability_groups() + [
            'KSW_deduction.group_loan_gm',
        ]


class KswBusinessUnit(models.Model):
    _inherit = 'ksw.business.unit'

    @api.model
    def _ksw_unit_processes(self):
        processes = super()._ksw_unit_processes()
        processes['loan'] = (self.env._('Loans'), [
            ('manager', self.env._('Direct manager approves'), True),
            ('hr', self.env._('HR approves'), True),
            ('acc', self.env._('Accounting checks the budget'), False),
            ('gm', self.env._('GM approves'), True),
        ], self.env._('Loans and Deductions'))
        return processes

