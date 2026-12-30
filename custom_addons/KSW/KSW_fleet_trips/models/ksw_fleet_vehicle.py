from datetime import timedelta

from odoo import _, api, fields, models


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    x_fuel_tank_l = fields.Integer('Diesel Tank (L)', copy=False,
                                   help='Size of the diesel tank. Turns the tank level the tracker reads (%) into litres.')
    x_trip_ids = fields.One2many('ksw.water.trip', 'vehicle_id', 'Water Trips')

    x_fuel_event_count = fields.Integer('Diesel Events to Check', compute='_compute_fuel_event_count')
    x_diesel_rate_text = fields.Char('Average Diesel', compute='_compute_diesel_rate_text')
    x_receipt_rate_text = fields.Char('Consumption by Receipts', compute='_compute_receipt_rate_text')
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

    def _compute_diesel_rate_text(self):
        """All the diesel of the last 30 days' trips over all their distance: one trip alone is too rough."""
        since = fields.Date.context_today(self) - timedelta(days=30)
        rows = {vehicle: values for vehicle, *values in self.env['ksw.water.trip'].sudo()._read_group(
            [('vehicle_id', 'in', self.ids), ('state', '=', 'done'), ('fuel_measured', '=', True),
             ('fuel_unclear', '=', False), ('km', '>', 0), ('date', '>=', since)],
            ['vehicle_id'], ['fuel_per_100km:avg', 'litres_per_100km:avg', 'km:sum', '__count'])}
        for vehicle in self:
            rate, litres, km, count = rows.get(vehicle) or (0, 0, 0, 0)
            values = {'rate': '%.1f' % rate, 'litres': '%.0f' % litres, 'km': '%.0f' % km, 'count': count}
            vehicle.x_diesel_rate_text = not count and False or (
                _('%(rate)s%% of the tank per 100 km (%(litres)s L), over %(count)s trips and %(km)s km.', **values) if litres
                else _('%(rate)s%% of the tank per 100 km, over %(count)s trips and %(km)s km.', **values))

    def _compute_receipt_rate_text(self):
        """Full tank to full tank over the last 90 days: litres paid for over the distance, no gauge involved."""
        since = fields.Datetime.now() - timedelta(days=90)
        for vehicle in self:
            spans = [e._since_full() for e in self.env['ksw.fuel.event'].sudo().search([
                ('vehicle_id', '=', vehicle.id), ('receipt_full', '=', True), ('receipt_litres', '>', 0), ('start_time', '>=', since)])]
            spans = [s for s in spans if s and s['km'] and not s['missing']]
            km, litres = sum(s['km'] for s in spans), sum(s['litres'] for s in spans)
            vehicle.x_receipt_rate_text = _(
                '%(rate)s L per 100 km, full tank to full tank, over %(km)s km.',
                rate='%.0f' % (litres / km * 100), km='%.0f' % km) if km else False

    def action_open_water_trips(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_fleet_trips.ksw_water_trip_action')
        return dict(action, name=_('Water Trips: %s', self.name), domain=[('vehicle_id', '=', self.id)],
                    context={'search_default_group_client': 1})
