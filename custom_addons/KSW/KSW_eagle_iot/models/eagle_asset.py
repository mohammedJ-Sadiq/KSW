from datetime import datetime, timezone

from odoo import _, api, fields, models

STATUS = [
    ('moving', 'Moving'),
    ('idle', 'Idle'),
    ('stopped', 'Stopped'),
    ('offline', 'Offline'),
    ('never', 'Never Sent a Position'),
    ('unknown', 'Unknown'),
]
STALE_MS = 3 * 3600 * 1000


def _utc_text_ms(text):
    try:
        dt = datetime.strptime(str(text)[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return int(dt.timestamp() * 1000)


def _pos_ms(value):
    try:
        return int(value) if value not in (None, '', False) and int(value) > 0 else None
    except (TypeError, ValueError):
        return None


def last_log_ms(summary, read):
    """Time of the last *position log* (epoch ms), or None if it never sent one.

    This is what Eagle means by "never communicated": nine demo assets had
    talked to the server (``last_communication_utc`` set) without ever
    sending a GPS position, and Eagle's own stats count them as never.
    """
    return _pos_ms((summary or {}).get('lastCommunication')) or _utc_text_ms((read or {}).get('last_log_utc'))


def last_comm_ms(summary, read):
    """Last contact of any kind (position log or device handshake), for display."""
    candidates = [last_log_ms(summary, read), _utc_text_ms((read or {}).get('last_communication_utc'))]
    candidates = [c for c in candidates if c]
    return max(candidates) if candidates else None


def ms_to_dt(value):
    """Eagle epoch milliseconds (int or numeric string) -> naive UTC datetime."""
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return False
    if ms <= 0:
        return False
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).replace(tzinfo=None)


class KswEagleAsset(models.Model):
    _name = 'ksw.eagle.asset'
    _inherit = 'ksw.eagle.mixin'
    _description = 'Eagle-IoT Asset / Vehicle'
    _order = 'name'

    name = fields.Char('Reference', required=True)
    image_url = fields.Char('Image URL')
    asset_class = fields.Char('Class', help='Car, Truck, Crane, Showel, Trailer...')
    enabled = fields.Boolean('Enabled on Eagle', default=True)
    status = fields.Selection(STATUS, default='unknown', index=True, group_expand=True,
                              help='Moving, idle and stopped only when the tracker reported in the last 3 hours; '
                                   'otherwise Offline. No position yet: it never sent a GPS position.')
    # Identity
    plate_num = fields.Char('Plate')
    vin = fields.Char('VIN')
    make = fields.Char()
    model = fields.Char()
    year = fields.Char()
    color = fields.Char()
    register_with_wasl = fields.Boolean('Registered with WASL')
    description = fields.Text()
    # Organisation
    site_id = fields.Many2one('ksw.eagle.site', 'Site', index=True)
    category_id = fields.Many2one('ksw.eagle.category', 'Category', index=True)
    driver_id = fields.Many2one('ksw.eagle.driver', 'Driver')
    driver_name = fields.Char('Driver Name')
    driver_phone = fields.Char('Driver Phone')
    # Tracker
    imei = fields.Char('IMEI', index=True)
    gsm_num = fields.Char('SIM Number')
    gsm_provider = fields.Char('SIM Provider')
    device_type = fields.Char('Device Model')
    firmware_version = fields.Char('Firmware')
    installation_date = fields.Date()
    expiry_date = fields.Date('Subscription Expiry')
    # Last known state
    last_communication = fields.Datetime('Last Contact', index=True,
                                         help='Last time the tracker contacted Eagle, with or without a position.')
    latitude = fields.Float(digits=(10, 7))
    longitude = fields.Float(digits=(10, 7))
    location_name = fields.Char('Location')
    speed = fields.Float('Speed (km/h)')
    direction = fields.Char()
    ignition = fields.Boolean()
    battery_voltage = fields.Float('Battery (V)')
    satellite_count = fields.Integer('Satellites')
    odometer_km = fields.Float('Odometer / Distance (km)')
    current_geofence = fields.Char('Current Geofence')
    communicated_3h = fields.Boolean('Reported in Last 3 h')
    status_since = fields.Datetime('In This State Since',
                                   help='When the vehicle started moving, idling or stopping (Eagle motion '
                                        'times); for an offline tracker, its last contact.')
    # Relations
    geofence_ids = fields.Many2many('ksw.eagle.geofence', string='Geofences')
    device_ids = fields.One2many('ksw.eagle.device', 'asset_id', 'GPS Devices')
    sensor_ids = fields.One2many('ksw.eagle.asset.sensor', 'asset_id', 'Sensors')
    sensors_read_on = fields.Datetime('Sensors Read On', readonly=True)

    _eagle_id_uniq = models.Constraint('unique(eagle_id)', 'This Eagle asset is already synced.')

    # ------------------------------------------------------------------
    @api.model
    def _derive_status(self, track_status, last_comm_ms, now_ms=None):
        """The single place that decides an asset's state.

        Eagle's ``/tracking/list`` keeps the *last* motion flag forever: a
        truck that stopped reporting a week ago while driving still says
        ``moving``. Eagle's own headline stats only count assets heard from
        in the last 3 hours as moving/idle/stopped, so this does the same,
        and everything older is ``offline``.
        """
        if now_ms is None:
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        track_status = track_status or {}
        try:
            last = int(last_comm_ms) if last_comm_ms not in (None, '', False) else None
        except (TypeError, ValueError):
            last = None
        if track_status.get('never_communicated') or (not track_status and last is None):
            return 'never'
        fresh = track_status.get('communicated_3_hours')
        if fresh is None:
            fresh = last is not None and now_ms - last <= STALE_MS
        if not fresh:
            return 'offline' if (track_status or last is not None) else 'unknown'
        for key in ('moving', 'idle', 'stopped'):
            if track_status.get(key):
                return key
        return 'unknown'

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------
    def _live_action(self, tab):
        self.ensure_one()
        return {
            'type': 'ir.actions.client',
            'tag': 'ksw_eagle_iot.live',
            'name': _('Eagle Live: %s', self.name),
            'params': {'tab': tab, 'asset_eagle_id': self.eagle_id},
        }

    def action_open_live_map(self):
        return self._live_action('map')

    def action_open_trip_history(self):
        return self._live_action('history')

    def action_refresh_sensors(self):
        """Read the asset's full sensor set from Eagle now."""
        Api = self.env['ksw.eagle.api']
        Api._check_user()
        Sensor = self.env['ksw.eagle.asset.sensor'].sudo()
        for asset in self:
            reply = Api._read_detail(asset.eagle_id)
            detail = Api._format_detail(asset.eagle_id, reply)
            asset.sudo().sensor_ids.unlink()
            Sensor.create([{
                'asset_id': asset.id,
                'code': s['code'],
                'name': s['label'],
                'value': s['value'],
                'unit': s['unit'],
                'reading_time': ms_to_dt(s['ts']),
            } for s in detail['sensors']])
            asset.sudo().sensors_read_on = fields.Datetime.now()
            # A running sync stores the same reading itself.
            if Api._try_sync_lock():
                Api.sudo()._record_engine(asset, reply)
        return True


class KswEagleAssetSensor(models.Model):
    _name = 'ksw.eagle.asset.sensor'
    _description = 'Eagle-IoT Asset Sensor Reading'
    _order = 'name'

    asset_id = fields.Many2one('ksw.eagle.asset', required=True, ondelete='cascade', index=True)
    code = fields.Char(required=True)
    name = fields.Char('Sensor')
    value = fields.Char()
    unit = fields.Char()
    reading_time = fields.Datetime('Read At')
