import logging
import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.KSW_eagle_iot.models.eagle_api import EagleApiError

_logger = logging.getLogger(__name__)

LINK_GROUPS = ('KSW_fleet_allocation.group_fleet_allocation_gm', 'base.group_system')
VIEW_GROUPS = ('KSW_fleet_allocation.group_fleet_allocation_user', 'KSW_fleet_allocation.group_fleet_allocation_reviewer',
               'KSW_eagle_iot.group_eagle_user', 'base.group_system')
# Refresh from Eagle reads the whole fleet; a second press within this window reuses that read.
REFRESH_MIN_SECONDS = 60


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


def duration_text(env, seconds):
    """3 days 4 h / 2 h 10 min / 25 min: how long, read at a glance in a list."""
    minutes = max(int(seconds // 60), 0)
    days, hours, mins = minutes // 1440, minutes % 1440 // 60, minutes % 60
    if days:
        return env._('%(d)s d %(h)s h', d=days, h=hours)
    if hours:
        return env._('%(h)s h %(m)s min', h=hours, m=mins)
    return env._('%(m)s min', m=mins)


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
    x_eagle_status_since = fields.Datetime(related='x_eagle_asset_id.status_since', string='In This State Since')
    x_eagle_status_for = fields.Char('For', compute='_compute_eagle_status_for',
                                     help='How long the vehicle has been in its current state.')

    # Trackers wired to the truck's CANBUS (or a diesel sensor)
    x_eagle_engine_data = fields.Boolean(related='x_eagle_asset_id.engine_data', string='CANBUS Data')
    x_eagle_engine_read_on = fields.Datetime(related='x_eagle_asset_id.engine_read_on', string='Engine Data Read At')
    x_eagle_fuel_measured = fields.Boolean(related='x_eagle_asset_id.fuel_measured', string='Diesel Measured')
    x_eagle_fuel_level = fields.Float(related='x_eagle_asset_id.fuel_level', string='Diesel Level (%)')
    x_eagle_engine_rpm = fields.Integer(related='x_eagle_asset_id.engine_rpm', string='Engine RPM')
    x_eagle_engine_temp = fields.Float(related='x_eagle_asset_id.engine_temp', string='Engine Temperature (°C)')
    x_eagle_doors_open = fields.Boolean(related='x_eagle_asset_id.doors_open', string='Door Open')

    x_eagle_can_link = fields.Boolean(compute='_compute_eagle_can_link')
    x_eagle_day_ids = fields.One2many('ksw.eagle.asset.day', 'vehicle_id', string='Daily Records')

    # The tracker counts km from wherever it was installed, so its odometer is
    # not the dashboard's (95 KSWCO vehicles, Dec 2026: 3 within 2,000 km).
    # The dashboard reading a person last recorded is the anchor; the tracker
    # only adds the km driven since.
    x_odometer_anchor = fields.Integer('Last Recorded Odometer', readonly=True, copy=False,
                                       help='The last dashboard odometer a person recorded '
                                            '(workshop visit or vehicle receipt).')
    x_odometer_anchor_tracker = fields.Float('Tracker Odometer at That Reading', readonly=True, copy=False)
    x_odometer_anchor_date = fields.Datetime('Recorded On', readonly=True, copy=False)
    x_odometer_estimate = fields.Integer(
        'Odometer (estimated)', compute='_compute_odometer_estimate',
        help='The last recorded dashboard odometer plus the km the tracker counted since.')

    _eagle_asset_uniq = models.Constraint(
        'unique(x_eagle_asset_id)', 'This Eagle tracker is already linked to another vehicle.')

    @api.depends_context('uid')
    def _compute_eagle_can_link(self):
        can = any(self.env.user.has_group(g) for g in LINK_GROUPS)
        for vehicle in self:
            vehicle.x_eagle_can_link = can

    @api.depends('x_eagle_asset_id.status_since', 'x_eagle_asset_id.status')
    def _compute_eagle_status_for(self):
        now = fields.Datetime.now()
        for vehicle in self:
            since = vehicle.sudo().x_eagle_asset_id.status_since
            vehicle.x_eagle_status_for = duration_text(self.env, (now - since).total_seconds()) if since else False

    @api.depends('x_odometer_anchor', 'x_odometer_anchor_tracker', 'x_eagle_asset_id.odometer_km')
    def _compute_odometer_estimate(self):
        for vehicle in self:
            vehicle.x_odometer_estimate = vehicle._eagle_expected_odometer()

    def _eagle_expected_odometer(self):
        """Dashboard odometer now, or 0 when it cannot be told (no anchor, or
        the tracker's counter went backwards: replaced or reset)."""
        self.ensure_one()
        tracker = self.sudo().x_eagle_asset_id.odometer_km
        if not (self.x_odometer_anchor and self.x_odometer_anchor_tracker and tracker) \
                or tracker < self.x_odometer_anchor_tracker:
            return 0
        return round(self.x_odometer_anchor + tracker - self.x_odometer_anchor_tracker)

    def _eagle_anchor_odometer(self, reading):
        """A person read the dashboard: that reading becomes the anchor."""
        for vehicle in self.sudo():
            tracker = vehicle.x_eagle_asset_id.odometer_km
            if reading and tracker:
                vehicle.write({'x_odometer_anchor': reading, 'x_odometer_anchor_tracker': tracker,
                               'x_odometer_anchor_date': fields.Datetime.now()})

    def get_tracking_day(self, date_str=False):
        """The vehicle's day (figures, trips, stops, route) for its form.

        For Vehicle Allocation users, who do not have the Eagle app: the rights
        are checked here, the Eagle read runs as superuser.
        """
        self.ensure_one()
        if not any(self.env.user.has_group(g) for g in VIEW_GROUPS):
            raise UserError(_('You cannot see tracking data.'))
        asset = self.sudo().x_eagle_asset_id
        if not asset:
            raise UserError(_('This vehicle is not linked to an Eagle tracker.'))
        return self.env['ksw.eagle.api'].sudo()._day_screen(asset.eagle_id, date_str)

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
        if not any(self.env.user.has_group(g) for g in VIEW_GROUPS):
            raise UserError(_('You cannot refresh tracking data.'))
        Api = self.env['ksw.eagle.api'].sudo()
        last = self.env['ksw.eagle.asset'].sudo().search([], order='last_sync desc', limit=1).last_sync
        if last and fields.Datetime.now() - last < timedelta(seconds=REFRESH_MIN_SECONDS):
            return True     # read less than a minute ago: Eagle has nothing newer to say
        if Api._try_sync_lock():
            Api._sync_assets()
            try:
                with self.env.cr.savepoint():
                    Api._sync_engine()
            except EagleApiError as e:   # positions are read: do not lose them for the diesel level
                _logger.warning('Eagle-IoT engine data not refreshed: %s', e)
        # else: a sync is running now and brings the same data.
        return True

    def action_eagle_engine_readings(self):
        self.ensure_one()
        if not any(self.env.user.has_group(g) for g in VIEW_GROUPS):
            raise UserError(_('You cannot see tracking data.'))
        return self.sudo().x_eagle_asset_id.action_open_engine_readings()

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
