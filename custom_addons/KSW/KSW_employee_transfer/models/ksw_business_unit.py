from odoo import api, models


class KswBusinessUnit(models.Model):
    _inherit = 'ksw.business.unit'

    @api.model
    def _ksw_unit_processes(self):
        processes = super()._ksw_unit_processes()
        processes['employee'] = (self.env._('Employees Between Departments'), [
            ('gm', self.env._("The unit's GM decides its releases and requests"), False),
            ('unit_gm', self.env._("A move to or from another unit needs this unit's GM"), True),
            ('hr', self.env._('HR carries out the move'), False),
        ], self.env._('Employees'))
        return processes


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    def _ksw_gm_capability_groups(self):
        # The unit's GM and whoever signs for him decide employee moves.
        return super()._ksw_gm_capability_groups() + ['KSW_employee_transfer.group_transfer_gm']
