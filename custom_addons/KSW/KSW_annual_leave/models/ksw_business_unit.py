# -*- coding: utf-8 -*-
from odoo import api, models


class KswBusinessUnit(models.Model):
    _inherit = 'ksw.business.unit'

    @api.model
    def _ksw_annual_chain_steps(self):
        """The vacation chain's steps (shared by the unpaid chain). A unit may
        skip the manager and the GM's first approval; HR's review (balance and
        figures), Accounting's settlement, the GM's final approval and the
        filed form are what the vacation and its payslip rest on."""
        return [
            ('manager', self.env._('Direct manager approves'), True),
            ('hr', self.env._('HR reviews the balance and figures'), False),
            ('gm', self.env._("GM's first approval"), True),
            ('acc', self.env._('Accounting enters the settlement'), False),
            ('gm_final', self.env._("GM's final approval"), False),
            ('file', self.env._('HR files the signed form'), False),
        ]

    @api.model
    def _ksw_unit_processes(self):
        processes = super()._ksw_unit_processes()
        processes['annual_leave'] = (self.env._('Annual vacation'), self._ksw_annual_chain_steps(),
                                     self.env._('Time Off'))
        return processes
