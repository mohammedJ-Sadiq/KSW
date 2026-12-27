"""Diesel level and engine data of trackers wired to the truck's CANBUS.

Verified against the live API on the first such vehicle (T147, 2026-12-26):

* ``/external/asset/details`` carries ``fllvlp`` (diesel level, %), ``egr``
  (engine RPM), ``egntmp`` (engine temperature) and ``drs`` (doors, 0 = all
  closed). No other tracker of the fleet sends any of them.
* ``/external/tracking/geo`` (one call for the whole fleet) carries ``egntmp``
  and ``drs`` only: enough to notice a new installation, without the diesel.
* ``/external/tracking/history`` never carries the diesel level. Eagle keeps
  no history of it that we can read, so every reading is stored here.
"""
import logging

from odoo import _, api, fields, models

from .eagle_api import EagleApiError
from .eagle_asset import ms_to_dt
from .eagle_sync import _float, _int, _sensor

_logger = logging.getLogger(__name__)

FUEL_KEY = 'fllvlp'
ENGINE_KEYS = (FUEL_KEY, 'egr', 'egntmp', 'drs')


def has_engine_data(sensors):
    return any(_sensor(sensors.get(k)).get('val') not in (None, '') for k in ENGINE_KEYS)


def engine_vals(sensors):
    """Eagle's sensors -> values of one reading, or None without engine data."""
    sensors = sensors or {}
    if not has_engine_data(sensors):
        return None
    reading_time = ms_to_dt(max(_int(_sensor(sensors.get(k)).get('ts')) for k in ENGINE_KEYS))
    if not reading_time:
        return None
    fuel = _sensor(sensors.get(FUEL_KEY)).get('val')
    return {
        'reading_time': reading_time,
        # 0 % is a real level (empty tank): "not measured" needs its own flag.
        'fuel_measured': fuel not in (None, ''),
        'fuel_level': _float(fuel),
        'engine_rpm': _int(_float(_sensor(sensors.get('egr')).get('val'))),
        'engine_temp': _float(_sensor(sensors.get('egntmp')).get('val')),
        'doors_open': bool(_int(_sensor(sensors.get('drs')).get('val'))),
        'ignition': _sensor(sensors.get('ign')).get('val') == 1,
    }


class KswEagleEngineReading(models.Model):
    _name = 'ksw.eagle.engine.reading'
    _description = 'Diesel and Engine Reading (Eagle-IoT)'
    _order = 'reading_time desc, id desc'

    asset_id = fields.Many2one('ksw.eagle.asset', 'Tracker', required=True, index=True, ondelete='cascade',
                               readonly=True)
    reading_time = fields.Datetime('Read At', required=True, index=True, readonly=True)
    fuel_measured = fields.Boolean('Diesel Measured', readonly=True)
    fuel_level = fields.Float('Diesel Level (%)', digits=(16, 0), readonly=True, aggregator='avg')
    fuel_change = fields.Float('Diesel Change (%)', digits=(16, 0), readonly=True, aggregator='sum',
                               help='Difference from the previous reading, in points of the tank: '
                                    'a refill is positive, consumption is negative.')
    engine_rpm = fields.Integer('Engine RPM', readonly=True, aggregator='avg')
    engine_temp = fields.Float('Engine Temperature (°C)', digits=(16, 0), readonly=True, aggregator='max')
    doors_open = fields.Boolean('Door Open', readonly=True)
    ignition = fields.Boolean('Ignition On', readonly=True)
    odometer_km = fields.Float('Tracker Odometer (km)', digits=(16, 1), readonly=True, aggregator=None)
    location_name = fields.Char('Location', readonly=True)

    _asset_time_uniq = models.Constraint('unique(asset_id, reading_time)', 'This reading is already stored.')

    @api.depends('asset_id', 'reading_time')
    def _compute_display_name(self):
        for rec in self:
            when = fields.Datetime.context_timestamp(rec, rec.reading_time) if rec.reading_time else None
            rec.display_name = '%s · %s' % (rec.asset_id.name or '', when.strftime('%Y-%m-%d %H:%M') if when else '')


class KswEagleAsset(models.Model):
    _inherit = 'ksw.eagle.asset'

    engine_data = fields.Boolean('CANBUS Data', readonly=True, index=True,
                                 help="The tracker is wired to the truck's CANBUS or a diesel sensor and sends "
                                      'engine data. Noticed by itself at the sync after the installation.')
    # Latest reading, so lists and forms need no search in the history.
    engine_read_on = fields.Datetime('Engine Data Read At', readonly=True)
    fuel_measured = fields.Boolean('Diesel Measured', readonly=True)
    fuel_level = fields.Float('Diesel Level (%)', digits=(16, 0), readonly=True, aggregator=None)
    engine_rpm = fields.Integer('Engine RPM', readonly=True, aggregator=None)
    engine_temp = fields.Float('Engine Temperature (°C)', digits=(16, 0), readonly=True, aggregator=None)
    doors_open = fields.Boolean('Door Open', readonly=True)

    def action_open_engine_readings(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Diesel and Engine: %s', self.name),
            'res_model': 'ksw.eagle.engine.reading',
            'view_mode': 'graph,list',
            'domain': [('asset_id', '=', self.id)],
        }


class KswEagleEngine(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    @api.model
    def _record_engine(self, asset, reply):
        """Store the engine data of one ``details`` answer. True when it is a
        new reading: a parked truck repeats its last one until it moves."""
        vals = engine_vals(reply.get('sensors'))
        asset = asset.sudo()
        if vals is None:
            if asset.engine_data:
                asset.engine_data = False    # sensor removed: stop asking, keep its history
            return False
        if asset.engine_read_on and vals['reading_time'] <= asset.engine_read_on:
            if not asset.engine_data:
                asset.engine_data = True
            return False
        Reading = self.env['ksw.eagle.engine.reading'].sudo()
        change = 0.0
        if vals['fuel_measured']:
            previous = Reading.search([('asset_id', '=', asset.id), ('fuel_measured', '=', True)], limit=1)
            change = vals['fuel_level'] - previous.fuel_level if previous else 0.0
        # Readings can be loaded from elsewhere (a log, a repair): then only the latest values are due.
        if not Reading.search_count([('asset_id', '=', asset.id), ('reading_time', '=', vals['reading_time'])], limit=1):
            Reading.create(dict(
                vals, asset_id=asset.id, fuel_change=change,
                odometer_km=_float(reply.get('odometerReading')),
                location_name=(reply.get('vehicle') or {}).get('lastLocation') or False))
        asset.write({
            'engine_data': True,
            'engine_read_on': vals['reading_time'],
            **{k: vals[k] for k in ('fuel_measured', 'fuel_level', 'engine_rpm', 'engine_temp', 'doors_open')},
        })
        return True

    @api.model
    def _cron_engine(self):
        """Every 3 minutes: Eagle keeps no diesel history, and what a trip used is
        read from the minutes the truck stands at the filling site."""
        if not self._is_configured() or not self._try_sync_lock():
            return      # a running sync reads them itself
        try:
            self.sudo()._sync_engine()
        except EagleApiError as e:
            _logger.info('Eagle-IoT engine data not read: %s', e)

    @api.model
    def _sync_engine(self):
        """Read every tracker known to send engine data; returns how many answered."""
        assets = self.env['ksw.eagle.asset'].sudo().search([('engine_data', '=', True), ('enabled', '=', True)])
        read, errors = 0, []
        for asset in assets:
            try:
                self._record_engine(asset, self._read_detail(asset.eagle_id))
                read += 1
            except EagleApiError as e:
                errors.append('%s: %s' % (asset.name, e.args[0]))
                _logger.warning('Eagle-IoT engine data of %s failed: %s', asset.name, e)
        if errors and not read:
            raise EagleApiError('; '.join(errors[:5]))
        return read
