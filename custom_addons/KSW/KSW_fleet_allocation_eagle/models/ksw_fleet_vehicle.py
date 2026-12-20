import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError

LINK_GROUPS = ('KSW_fleet_allocation.group_fleet_allocation_gm', 'base.group_system')


def match_key(value):
    """Plate / VIN / name -> comparable key, or '' when too short to trust.

    Eagle writes the same plate as '1357 KAA', 'KAA1357' or 'kaa-1357':
    digits first then letters, case and separators dropped, makes them equal.
    """
    text = re.sub(r'[^0-9A-Za-z]', '', (value or '')).upper()
    key = ''.join(c for c in text if c.isdigit()) + ''.join(c for c in text if c.isalpha())
    return key if len(key) >= 5 else ''


FLEET_NO = re.compile(r'(?<![A-Z0-9])(IS|T|H)0*(\d{1,4})(?![A-Z0-9])')


def fleet_keys(value):
    """Fleet numbers inside a name, zero-padding ignored: 'T048' and 'T48'
    both give 'FLEET:T48'; 'IS344 - 3938 JXA' gives 'FLEET:IS344'."""
    return {'FLEET:%s%d' % (p, int(n)) for p, n in FLEET_NO.findall((value or '').upper())}


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    x_eagle_asset_id = fields.Many2one(
        'ksw.eagle.asset', string='Eagle Tracker', index=True, copy=False, ondelete='set null',
        help='The Eagle-IoT asset that tracks this vehicle. Matched by plate or VIN at every '
             'Eagle sync; the GM or an administrator can set it by hand.')
    # Mirrors of the tracker, read from the data KSW Eagle IoT stores.
    # Related fields compute as superuser, so they show even to people who
    # cannot open the Eagle app.
    x_eagle_status = fields.Selection(related='x_eagle_asset_id.status', string='Tracking Status', store=True)
    x_eagle_last_contact = fields.Datetime(related='x_eagle_asset_id.last_communication', string='Last Contact')
    x_eagle_reported_3h = fields.Boolean(related='x_eagle_asset_id.communicated_3h', string='Reported in Last 3 h')
    x_eagle_location = fields.Char(related='x_eagle_asset_id.location_name', string='Location')
    x_eagle_latitude = fields.Float(related='x_eagle_asset_id.latitude', string='Latitude')
    x_eagle_longitude = fields.Float(related='x_eagle_asset_id.longitude', string='Longitude')
    x_eagle_speed = fields.Float(related='x_eagle_asset_id.speed', string='Speed (km/h)')
    x_eagle_direction = fields.Char(related='x_eagle_asset_id.direction', string='Direction')
    x_eagle_ignition = fields.Boolean(related='x_eagle_asset_id.ignition', string='Ignition On')
    x_eagle_driver = fields.Char(related='x_eagle_asset_id.driver_name', string='Tracker Driver')
    x_eagle_odometer = fields.Float(related='x_eagle_asset_id.odometer_km', string='Odometer (km)')
    x_eagle_battery = fields.Float(related='x_eagle_asset_id.battery_voltage', string='Battery (V)')
    x_eagle_geofence = fields.Char(related='x_eagle_asset_id.current_geofence', string='Current Geofence')
    x_eagle_imei = fields.Char(related='x_eagle_asset_id.imei', string='Tracker IMEI')
    x_eagle_device_type = fields.Char(related='x_eagle_asset_id.device_type', string='Tracker Model')
    x_eagle_image_url = fields.Char(related='x_eagle_asset_id.image_url', string='Tracker Photo')
    x_eagle_plate = fields.Char(related='x_eagle_asset_id.plate_num', string='Plate on Eagle')
    x_eagle_synced = fields.Datetime(related='x_eagle_asset_id.last_sync', string='Synced from Eagle')

    x_eagle_can_link = fields.Boolean(compute='_compute_eagle_can_link')

    _eagle_asset_uniq = models.Constraint(
        'unique(x_eagle_asset_id)', 'This Eagle tracker is already linked to another vehicle.')

    @api.depends_context('uid')
    def _compute_eagle_can_link(self):
        can = any(self.env.user.has_group(g) for g in LINK_GROUPS)
        for vehicle in self:
            vehicle.x_eagle_can_link = can

    # ------------------------------------------------------------------
    def write(self, vals):
        if 'x_eagle_asset_id' in vals and not self.env.su and not any(
                self.env.user.has_group(g) for g in LINK_GROUPS):
            raise UserError(_('Only the GM or an administrator can link a vehicle to an Eagle tracker.'))
        return super().write(vals)

    @api.model
    def _eagle_auto_link(self):
        """Link unlinked vehicles to unlinked trackers when exactly one key matches.

        Keys: plate (English and Arabic field), VIN and fleet number against
        Eagle's plate, VIN and reference. Ambiguous keys (two trackers, or two
        vehicles) are skipped rather than guessed.
        """
        Vehicle = self.sudo().with_context(active_test=False)
        Asset = self.env['ksw.eagle.asset'].sudo()
        # A tracker Eagle disabled (device removed or replaced) no longer
        # tracks the vehicle: release it, so the vehicle can take its new one.
        Vehicle.search([('x_eagle_asset_id.enabled', '=', False)]).write({'x_eagle_asset_id': False})
        taken = set(Vehicle.search([('x_eagle_asset_id', '!=', False)]).x_eagle_asset_id.ids)
        assets_by_key = {}
        for asset in Asset.search([('id', 'not in', list(taken)), ('enabled', '=', True)]):
            keys = {match_key(asset.plate_num), match_key(asset.vin), match_key(asset.name)} | fleet_keys(asset.name)
            for key in keys - {''}:
                assets_by_key.setdefault(key, set()).add(asset.id)
        candidates = {}
        for vehicle in Vehicle.search([('x_eagle_asset_id', '=', False)]):
            keys = {match_key(vehicle.x_plate_en), match_key(vehicle.plate_number),
                    match_key(vehicle.x_vin), match_key(vehicle.name)} | fleet_keys(vehicle.name)
            keys -= {''}
            found = set()
            for key in keys:
                if len(assets_by_key.get(key, ())) == 1:
                    found |= assets_by_key[key]
            if len(found) == 1:
                candidates.setdefault(found.pop(), []).append(vehicle)
        linked = 0
        for asset_id, vehicles in candidates.items():
            if len(vehicles) == 1:
                vehicles[0].x_eagle_asset_id = asset_id
                linked += 1
        return linked

    @api.model
    def _eagle_import_vehicles(self, only_with_position=True):
        """Create a vehicle for every Eagle asset no vehicle is linked to yet.

        The vehicle takes the tracker's reference as fleet number (Eagle's
        leading "_" for spare units dropped), its plate, VIN, make, model,
        year, colour and driver name, belongs to the company (so it is own
        fleet in Vehicle Allocation, Unassigned until the GM places it) and is
        linked to the tracker. Safe to run again: linked assets are skipped.
        """
        Vehicle = self.sudo().with_context(active_test=False)
        linked = set(Vehicle.search([('x_eagle_asset_id', '!=', False)]).x_eagle_asset_id.ids)
        domain = [('id', 'not in', list(linked)), ('enabled', '=', True)]
        if only_with_position:
            domain += ['|', ('latitude', '!=', 0), ('longitude', '!=', 0)]
        company_partner = self.env.company.partner_id
        taken = set(Vehicle.search([('client_id', '=', company_partner.id)]).mapped('name'))
        created = self.browse()
        for asset in self.env['ksw.eagle.asset'].sudo().search(domain, order='name'):
            name = (asset.name or '').strip().lstrip('_').strip() or 'EAGLE-%s' % asset.eagle_id
            if name in taken:
                name = '%s (Eagle %s)' % (name, asset.eagle_id)
            taken.add(name)
            year = int(asset.year) if (asset.year or '').strip().isdigit() else 0
            created |= Vehicle.create({
                'name': name,
                'client_id': company_partner.id,
                'vehicle_type': 'other',
                'x_plate_en': (asset.plate_num or '').strip() or False,
                'x_vin': (asset.vin or '').strip() or False,
                'x_color': asset.color or False,
                'brand': asset.make or False,
                'model': asset.model or asset.asset_class or False,
                'year': year,
                'driver_name': asset.driver_name or False,
                'x_eagle_asset_id': asset.id,
            })
        return created

    def action_eagle_import_vehicles(self):
        if not any(self.env.user.has_group(g) for g in LINK_GROUPS):
            raise UserError(_('Only the GM or an administrator can import vehicles from Eagle.'))
        created = self.env['ksw.fleet.vehicle']._eagle_import_vehicles()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Vehicles from Eagle'),
                'message': _('%s vehicle(s) created and linked to their tracker.', len(created))
                if created else _('Every tracked Eagle asset already has a vehicle.'),
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_eagle_refresh(self):
        """Read the trackers' current state from Eagle now (instead of waiting for the sync)."""
        if not (self.env.user.has_group('KSW_fleet_allocation.group_fleet_allocation_user')
                or self.env.user.has_group('KSW_eagle_iot.group_eagle_user')):
            raise UserError(_('You cannot refresh tracking data.'))
        self.env['ksw.eagle.api'].sudo()._sync_assets()
        return True

    def action_eagle_link(self):
        self.ensure_one()
        if not any(self.env.user.has_group(g) for g in LINK_GROUPS):
            raise UserError(_('Only the GM or an administrator can link a vehicle to an Eagle tracker.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Link Eagle Tracker'),
            'res_model': 'ksw.fleet.vehicle.eagle.link',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_vehicle_id': self.id, 'default_asset_id': self.x_eagle_asset_id.id},
        }

    def action_eagle_open_live(self):
        self.ensure_one()
        if not self.x_eagle_asset_id:
            raise UserError(_('This vehicle is not linked to an Eagle tracker.'))
        return self.x_eagle_asset_id.sudo().action_open_trip_history()
