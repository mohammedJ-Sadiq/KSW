# -*- coding: utf-8 -*-
from odoo import api, models


class KswBusinessUnit(models.Model):
    _inherit = 'ksw.business.unit'

    @api.model
    def _ksw_unit_processes(self):
        """Two-step time off (sick, business trip, late / early excuses): a unit
        may drop either step, not both (someone must approve)."""
        processes = super()._ksw_unit_processes()
        processes['time_off'] = (self.env._('Other time off and excuses'), [
            ('manager', self.env._('Direct manager approves'), True),
            ('hr', self.env._('HR approves'), True),
        ], self.env._('Time Off'))
        return processes
