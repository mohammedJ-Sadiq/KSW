from odoo import api, fields, models


class KswEagleAssetDay(models.Model):
    _inherit = 'ksw.eagle.asset.day'

    # Stamped when the row is built, never recomputed: a vehicle that moves to
    # another department keeps its past days with the department that used it.
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', 'Vehicle', index=True, readonly=True)
    department_id = fields.Many2one('hr.department', 'Department', index=True, readonly=True)
    employee_id = fields.Many2one('hr.employee', 'Driver', index=True, readonly=True,
                                  help='Who held the vehicle that day (its custody record).')


class KswEagleApi(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    @api.model
    def _day_vals(self, asset, day, stats):
        vals = super()._day_vals(asset, day, stats)
        vehicle = self.env['ksw.fleet.vehicle'].sudo().with_context(active_test=False).search(
            [('x_eagle_asset_id', '=', asset.id)], limit=1)
        vals.update(vehicle_id=vehicle.id or False, department_id=vehicle.x_department_id.id or False,
                    employee_id=self._day_custodian(vehicle, day).id or False)
        return vals

    @api.model
    def _day_custodian(self, vehicle, day):
        """The custodian on that day: the vehicle's dated custody record, the
        company's record of who answers for it. Eagle names the driver for a
        quarter of the trackers only; custody covers almost all of them."""
        if not vehicle:
            return self.env['hr.employee']
        custody = self.env['ksw.fleet.vehicle.custody'].sudo().search([
            ('vehicle_id', '=', vehicle.id), ('date_from', '<=', day),
            '|', ('date_to', '=', False), ('date_to', '>=', day),
        ], order='date_from desc', limit=1)
        return custody.employee_id
