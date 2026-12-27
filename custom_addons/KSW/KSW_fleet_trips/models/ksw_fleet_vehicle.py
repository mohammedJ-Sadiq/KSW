from odoo import _, api, fields, models


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    x_fuel_tank_l = fields.Integer('Diesel Tank (L)', copy=False,
                                   help='Size of the diesel tank. Turns the tank level the tracker reads (%) into litres.')
    x_trip_ids = fields.One2many('ksw.water.trip', 'vehicle_id', 'Water Trips')

    x_fuel_event_count = fields.Integer('Diesel Events to Check', compute='_compute_fuel_event_count')
    x_diesel_since = fields.Datetime('Diesel Recorded Since', compute='_compute_diesel_since')

    def _compute_fuel_event_count(self):
        counts = dict(self.env['ksw.fuel.event'].sudo()._read_group(
            [('vehicle_id', 'in', self.ids), ('state', '=', 'to_check')], ['vehicle_id'], ['__count']))
        for vehicle in self:
            vehicle.x_fuel_event_count = counts.get(vehicle, 0)

    def action_open_fuel_events(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_fleet_trips.ksw_fuel_event_action')
        return dict(action, name=_('Diesel Events: %s', self.name), domain=[('vehicle_id', '=', self.id)], context={})

    @api.depends('x_eagle_asset_id')
    def _compute_diesel_since(self):
        Reading = self.env['ksw.eagle.engine.reading'].sudo()
        for vehicle in self:
            asset = vehicle.sudo().x_eagle_asset_id
            vehicle.x_diesel_since = asset and Reading.search([
                ('asset_id', '=', asset.id), ('fuel_measured', '=', True)], order='reading_time', limit=1).reading_time

    def action_open_water_trips(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_fleet_trips.ksw_water_trip_action')
        return dict(action, name=_('Water Trips: %s', self.name), domain=[('vehicle_id', '=', self.id)],
                    context={'search_default_group_client': 1})
