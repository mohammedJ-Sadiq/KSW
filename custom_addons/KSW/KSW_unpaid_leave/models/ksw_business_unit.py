# -*- coding: utf-8 -*-
from odoo import api, models


class KswBusinessUnit(models.Model):
    _inherit = 'ksw.business.unit'

    @api.model
    def _ksw_unit_processes(self):
        processes = super()._ksw_unit_processes()
        processes['unpaid_leave'] = (self.env._('Unpaid leave'), self._ksw_annual_chain_steps(),
                                     self.env._('Time Off'))
        return processes
