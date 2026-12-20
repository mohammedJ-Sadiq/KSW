from odoo import api, fields, models


class KswEagleAssetDay(models.Model):
    _inherit = 'ksw.eagle.asset.day'

    # Stamped when the row is built, never recomputed: a vehicle that moves to
    # another department keeps its past days with the department that used it.
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', 'Vehicle', index=True, readonly=True)
    department_id = fields.Many2one('hr.department', 'Department', index=True, readonly=True)


class KswEagleApi(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    @api.model
    def _day_vals(self, asset, day, stats):
        vals = super()._day_vals(asset, day, stats)
        vehicle = self.env['ksw.fleet.vehicle'].sudo().with_context(active_test=False).search(
            [('x_eagle_asset_id', '=', asset.id)], limit=1)
        vals.update(vehicle_id=vehicle.id or False, department_id=vehicle.x_department_id.id or False)
        return vals
