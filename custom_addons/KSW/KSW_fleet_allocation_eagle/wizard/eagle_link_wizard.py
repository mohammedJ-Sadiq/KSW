from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.ksw_fleet_vehicle import LINK_GROUPS


class KswFleetVehicleEagleLink(models.TransientModel):
    """Link (or unlink) a vehicle and its Eagle tracker.

    A wizard, not an editable field: vehicle writes are confined to HR by
    other modules (KSW_water_delivery allows dispatchers a short field list),
    while linking a tracker is the GM's call. The rights are checked here,
    then the link is written as superuser.
    """
    _name = 'ksw.fleet.vehicle.eagle.link'
    _description = 'Link a vehicle to its Eagle tracker'

    vehicle_id = fields.Many2one('ksw.fleet.vehicle', required=True, readonly=True)
    asset_id = fields.Many2one('ksw.eagle.asset', string='Eagle Tracker',
                               help='Leave empty to unlink the tracker.')
    linked_vehicle_id = fields.Many2one('ksw.fleet.vehicle', compute='_compute_linked_vehicle_id',
                                        string='Already Linked To')

    @api.depends('asset_id', 'vehicle_id')
    def _compute_linked_vehicle_id(self):
        Vehicle = self.env['ksw.fleet.vehicle'].sudo().with_context(active_test=False)
        for wiz in self:
            other = Vehicle.search([('x_eagle_asset_id', '=', wiz.asset_id.id),
                                    ('id', '!=', wiz.vehicle_id.id)], limit=1) if wiz.asset_id else Vehicle
            wiz.linked_vehicle_id = other

    def action_confirm(self):
        self.ensure_one()
        if not self.env.su and not any(self.env.user.has_group(g) for g in LINK_GROUPS):
            raise UserError(_('Only the GM or an administrator can link a vehicle to an Eagle tracker.'))
        if self.linked_vehicle_id:
            raise UserError(_('This tracker is already linked to %s. Unlink it there first.',
                              self.linked_vehicle_id.display_name))
        self.vehicle_id.sudo().write({'x_eagle_asset_id': self.asset_id.id or False})
        return {'type': 'ir.actions.act_window_close'}
