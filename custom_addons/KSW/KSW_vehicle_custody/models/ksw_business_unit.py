# -*- coding: utf-8 -*-
from odoo import api, models


class KswBusinessUnit(models.Model):
    _inherit = 'ksw.business.unit'

    @api.model
    def _ksw_unit_processes(self):
        """Shown so the screen maps every vehicle chain. Their steps are acts,
        not approvals (a vehicle changes hands, a form is signed), so none
        can be switched off."""
        processes = super()._ksw_unit_processes()
        processes['vehicle_custody'] = (self.env._('Vehicle custody (handover)'), [
            ('supervisor', self.env._('Supervisor names the new driver'), False),
            ('workshop', self.env._('Workshop hands the vehicle over (signed inspection form)'), False),
            ('hr_gov', self.env._('HR updates logisti.sa and TAMM'), False),
        ], self.env._('Vehicles'))
        processes['vehicle_inspection'] = (self.env._('Vehicle inspection'), [
            ('workshop', self.env._('Workshop inspects the vehicle'), False),
            ('acc', self.env._('Accounting values the damage'), False),
        ], self.env._('Vehicles'))
        return processes
