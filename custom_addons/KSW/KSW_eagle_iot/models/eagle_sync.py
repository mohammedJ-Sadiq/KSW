import json
import logging
import time

from odoo import _, api, fields, models

from .eagle_api import EagleApiError
from .eagle_asset import last_comm_ms, last_log_ms, ms_to_dt

_logger = logging.getLogger(__name__)

# Postgres advisory lock taken by every Eagle sync (cron, Sync Now, Refresh
# from Eagle): two syncs upserting at once both create the same new eagle_id
# and one dies on the unique constraint.
SYNC_LOCK = 0x4541474C   # "EAGL"


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _date(value):
    """'2026-11-24 00:00:00' / '2025-01-28' / epoch ms -> 'YYYY-MM-DD' or False."""
    if not value:
        return False
    text = str(value)
    if text.isdigit():
        dt = ms_to_dt(text)
        return dt.date() if dt else False
    return text[:10] if len(text) >= 10 and text[4] == '-' else False


def _sensor(value):
    """Eagle sensor objects look like {dl, dv, val, ts, unit}."""
    return value if isinstance(value, dict) else {}


class KswEagleSync(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    # Order matters: assets resolve sites, categories and drivers; devices
    # and geofences resolve assets.
    _SYNC_STEPS = [
        ('sites', '_sync_sites'),
        ('categories', '_sync_categories'),
        ('drivers', '_sync_drivers'),
        ('assets', '_sync_assets'),
        ('engine readings', '_sync_engine'),
        ('devices', '_sync_devices'),
        ('geofences', '_sync_geofences'),
        ('trailers', '_sync_trailers'),
        ('fuel types', '_sync_fuel_types'),
        ('reports', '_sync_reports'),
        ('report schedules', '_sync_report_schedules'),
    ]

    # The API key reaches only these; the rest exist only with a user login.
    _SYNC_STEPS_KEY = [
        ('drivers', '_ext_sync_drivers'),
        ('assets', '_ext_sync_assets'),
        ('engine readings', '_sync_engine'),
        ('reports', '_ext_sync_reports'),
    ]

    @api.model
    def _sync_steps(self):
        return self._SYNC_STEPS_KEY if self._key_mode() else self._SYNC_STEPS

    # ------------------------------------------------------------------
    # Entry points
    # ------------------------------------------------------------------
    @api.model
    def action_sync_all(self):
        self._check_manager()
        result = self.sudo()._sync_all()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Eagle-IoT sync'),
                'message': result['message'],
                'type': 'warning' if result['errors'] else 'success',
                'sticky': bool(result['errors']),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @api.model
    def _cron_sync(self):
        if not self._is_configured():
            _logger.info('Eagle-IoT sync skipped: not configured.')
            return
        self.sudo()._sync_all()

    @api.model
    def _try_sync_lock(self):
        """True when this transaction may sync; held until it commits or rolls back."""
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock(%s)', [SYNC_LOCK])
        return self.env.cr.fetchone()[0]

    @api.model
    def _sync_all(self):
        if not self._try_sync_lock():
            _logger.info('Eagle-IoT sync skipped: another sync is running.')
            message = _('Another Eagle sync is running. Its data appears when it finishes.')
            return {'counts': {}, 'errors': [message], 'message': message, 'skipped': True}
        started, clock = fields.Datetime.now(), time.monotonic()
        counts, errors = {}, []
        for label, method in self._sync_steps():
            try:
                with self.env.cr.savepoint():
                    counts[label] = getattr(self, method)()
            except EagleApiError as e:
                errors.append('%s: %s' % (label, e.args[0]))
                _logger.warning('Eagle-IoT sync of %s failed: %s', label, e)
                if 'not configured' in str(e) or 'login failed' in str(e).lower():
                    break
            except Exception as e:  # noqa: BLE001 - an unexpected answer shape must not stop the other steps
                errors.append('%s: %s' % (label, e))
                _logger.exception('Eagle-IoT sync of %s failed unexpectedly', label)
        message = ', '.join('%s %s' % (n, label) for label, n in counts.items())
        if errors:
            message = '%s. %s' % (message or _('Nothing synced'), _('Failed: %s', '; '.join(errors)))
        log = self.env['ksw.eagle.sync.log']._record(
            'sync', started, time.monotonic() - clock, message, bool(errors))
        return {'counts': counts, 'errors': errors, 'message': message, 'log': log}

    # ------------------------------------------------------------------
    # Generic upsert
    # ------------------------------------------------------------------
    @api.model
    def _upsert(self, model, rows, archive_missing=True):
        """Create or update ``model`` rows keyed by ``eagle_id``.

        Rows Eagle no longer returns are archived, not deleted, so links from
        other records survive and a re-appearing record comes back as-is.
        """
        Model = self.env[model].sudo().with_context(active_test=False, tracking_disable=True)
        now = fields.Datetime.now()
        existing = {r.eagle_id: r for r in Model.search([])}
        seen = set()
        to_create = []
        for vals in rows:
            eid = vals.get('eagle_id')
            if not eid or eid in seen:
                continue
            seen.add(eid)
            vals = dict(vals, active=True, last_sync=now)
            rec = existing.get(eid)
            if rec:
                rec.write(vals)
            else:
                to_create.append(vals)
        if to_create:
            Model.create(to_create)
        if archive_missing:
            gone = [r.id for eid, r in existing.items() if eid not in seen and r.active]
            if gone:
                Model.browse(gone).write({'active': False})
        return len(seen)

    @api.model
    def _id_map(self, model):
        return {r.eagle_id: r.id for r in self.env[model].sudo().with_context(active_test=False).search([])}

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------
    @api.model
    def _sync_sites(self):
        return self._upsert('ksw.eagle.site', [{
            'eagle_id': _int(r.get('id')),
            'name': r.get('name') or _('Site %s', r.get('id')),
            'country_name': r.get('country_name'),
            'contact_phone': r.get('contact_phone'),
            'email': r.get('email'),
            'enabled': bool(r.get('enabled')),
            'color': r.get('group_color'),
        } for r in self._fetch_all('/sites/read')])

    @api.model
    def _sync_categories(self):
        rows = []
        for r in self._fetch_all('/categories/read'):
            util = r.get('utilization') or {}
            rows.append({
                'eagle_id': _int(r.get('id')),
                'name': r.get('name') or _('Category %s', r.get('id')),
                'site_name': r.get('site'),
                'email': r.get('email'),
                'enabled': bool(r.get('enabled')),
                'max_assets': _int(r.get('max_assets')),
                'mileage_alert_km': _float(r.get('mileage_alert_meters')) / 1000.0,
                'continuous_driving_minutes': _int(r.get('continuous_driving_minutes')),
                'utilization': '\n'.join(
                    '%s: %s to %s' % (day, (v or {}).get('start_time', ''), (v or {}).get('end_time', ''))
                    for day, v in util.items()) if isinstance(util, dict) else False,
            })
        return self._upsert('ksw.eagle.category', rows)

    @api.model
    def _sync_drivers(self):
        # /employees/read has every employee (drivers flagged is_driver);
        # /employees/drivers is the driver subset.
        return self._upsert('ksw.eagle.driver', [{
            'eagle_id': _int(r.get('id')),
            'name': r.get('name') or _('Employee %s', r.get('id')),
            'is_driver': bool(r.get('is_driver')),
            'phone': r.get('phone_number'),
            'email': r.get('email'),
            'rfid': r.get('rfid'),
            'id_number': r.get('id_number'),
            'site_name': r.get('stie_name') or r.get('site_name'),  # sic: Eagle spells it "stie_name"
            'category_name': r.get('category_name'),
            'hire_date': _date(r.get('hire_date')),
            'register_with_wasl': bool(r.get('register_with_wasl')),
            'image_url': r.get('image_url'),
        } for r in self._fetch_all('/employees/read')])

    @api.model
    def _collect_asset_sources(self):
        """The four views Eagle gives of an asset, keyed by asset id.

        * summary  ``/v2/Assets/GetAssetSummaryList/-1/-1``: the inventory
          (enabled and disabled), last communication, speed, battery.
        * read     ``/assets/read``: identity, plate, VIN, SIM, tracker.
        * track    ``/tracking/list``: motion flags, address, distance, geofence.
        * coords   ``/tracking/assets/coordinates``: last position. It also
          lists assets removed from the inventory; those are ignored.
        """
        summary = {_int(r.get('assetId')): r for r in self._records(
            self._get('/v2/Assets/GetAssetSummaryList/-1/-1'))}
        read = {_int(r.get('id')): r for r in self._fetch_all('/assets/read')}
        track = {_int(r.get('asset_id')): r for r in self._fetch_all('/tracking/list')}
        coords = {_int(r.get('asset_id')): r for r in self._records(
            self._get('/tracking/assets/coordinates'))}
        return summary, read, track, coords

    @api.model
    def _asset_vals(self, aid, s, a, t, c, maps):
        sites, cats, drivers, drivers_by_name = maps
        spd = _sensor(a.get('spd'))
        ign = _sensor(a.get('ign')) or _sensor(t.get('ign'))
        dvr = _sensor(a.get('dvr'))
        # ``driver`` is the driver *assigned* to the asset; ``dvr`` is the last
        # driver *identified* by iButton/RFID, which can be months old and a
        # different person (asset 7378 DAA: assigned VASEEM, dvr Ahmad 2024).
        # Link the employee record only when it is the assigned driver.
        driver_name = (a.get('driver') or s.get('currentDriver') or t.get('driver_name') or c.get('driver_name') or '').strip()
        if driver_name.upper() == 'NO DRIVER':
            driver_name = ''
        key = (driver_name or '').strip().lower()
        driver_id = drivers_by_name.get(key)
        if not driver_id and key and (dvr.get('name') or '').strip().lower() == key:
            driver_id = drivers.get(_int(dvr.get('id')))
        last_comm = last_comm_ms(s, a)
        last_log = last_log_ms(s, a)
        lat = s.get('latitude') if s.get('latitude') is not None else c.get('lat')
        lng = s.get('longitude') if s.get('longitude') is not None else c.get('lng')
        if lat is None:
            lat, lng = a.get('latitude'), a.get('longitude')
        ignition = ign.get('val') == 1 if ign else (s.get('ignition') == 1)
        status = self.env['ksw.eagle.asset']._derive_status(t.get('asset_status'), last_log)
        return {
            'eagle_id': aid,
            'name': s.get('reference') or a.get('reference') or c.get('asset_name') or _('Asset %s', aid),
            'image_url': a.get('image_url') or t.get('asset_image') or c.get('asset_image'),
            'asset_class': s.get('assetClass') or a.get('asset_class') or c.get('asset_class'),
            'enabled': bool(s.get('isEnabled', a.get('enabled', True))),
            'status': status,
            'communicated_3h': status in ('moving', 'idle', 'stopped'),
            'plate_num': a.get('plate_num'),
            'vin': a.get('vin'),
            'make': a.get('make'),
            'model': a.get('model'),
            'year': a.get('year'),
            'color': a.get('color'),
            'register_with_wasl': bool(a.get('register_with_wasl')),
            'description': a.get('description'),
            'site_id': sites.get(_int(s.get('siteId') or a.get('site_id') or t.get('site_id'))) or False,
            'category_id': cats.get(_int(s.get('categoryId') or a.get('category_id') or t.get('category_id'))) or False,
            'driver_id': driver_id or False,
            'driver_name': driver_name,
            'driver_phone': a.get('phone_number') or s.get('driverContactNumber') or t.get('phone_number') or c.get('phone_number'),
            'imei': s.get('imei') or a.get('imei') or t.get('imei'),
            'gsm_num': s.get('gsmNumber') or a.get('gsm_num'),
            'gsm_provider': a.get('gsm_provider'),
            'device_type': a.get('device_type'),
            'firmware_version': a.get('firmware_version'),
            'installation_date': _date(a.get('installation_date') or s.get('installationDate')),
            'expiry_date': _date(a.get('expiry_date')),
            'last_communication': ms_to_dt(last_comm),
            'latitude': _float(lat),
            'longitude': _float(lng),
            'location_name': t.get('location_name') or s.get('currentAddress') or False,
            'speed': _float(spd.get('val') if spd else s.get('currentSpeed')),
            'direction': s.get('currentDirection'),
            'ignition': ignition,
            'battery_voltage': _float(s.get('batteryVoltage')),
            'satellite_count': _int(s.get('satelliteCount')),
            'odometer_km': _float(t.get('distance_covered') or a.get('total_odometer')),
            'current_geofence': t.get('curr_geo') or a.get('curr_geo') or s.get('geofenceNames'),
        }

    @api.model
    def _sync_assets(self):
        if self._key_mode():
            return self._ext_sync_assets()
        summary, read, track, coords = self._collect_asset_sources()
        drivers = self._id_map('ksw.eagle.driver')
        drivers_by_name = {d.name.strip().lower(): d.id for d in self.env['ksw.eagle.driver'].sudo().search([])}
        maps = (self._id_map('ksw.eagle.site'), self._id_map('ksw.eagle.category'), drivers, drivers_by_name)
        # Inventory = summary list, plus anything /assets/read knows that the
        # summary somehow missed. Coordinates-only ids are removed assets.
        ids = list(summary) + [i for i in read if i not in summary]
        rows = [self._asset_vals(i, summary.get(i, {}), read.get(i, {}), track.get(i, {}), coords.get(i, {}), maps)
                for i in ids if i]
        return self._upsert('ksw.eagle.asset', rows)

    @api.model
    def _sync_devices(self):
        assets_by_imei = {a.imei: a.id for a in self.env['ksw.eagle.asset'].sudo().search([('imei', '!=', False)])}
        return self._upsert('ksw.eagle.device', [{
            'eagle_id': _int(r.get('id')),
            'name': r.get('reference') or r.get('imei') or _('Device %s', r.get('id')),
            'imei': r.get('imei'),
            'device_type': r.get('type'),
            'msisdn': r.get('msisdn'),
            'iccid': r.get('iccid'),
            'asset_id': assets_by_imei.get(r.get('imei')) or False,
        } for r in self._fetch_all('/devices/read')])

    @api.model
    def _sync_geofences(self):
        Geofence = self.env['ksw.eagle.geofence']
        assets = self._id_map('ksw.eagle.asset')
        rows = []
        for r in self._fetch_all('/geofences/read'):
            shape = Geofence._normalise_shape(r.get('shape_type'), r.get('shape'))
            created = (r.get('dtc') or '')[:19].replace('T', ' ') or False
            rows.append({
                'eagle_id': _int(r.get('id')),
                'name': r.get('title') or _('Geofence %s', r.get('id')),
                'shape_type': r.get('shape_type') if r.get('shape_type') in ('circle', 'polygon', 'rectangle', 'polyline') else False,
                'shape_json': json.dumps(shape) if shape else False,
                'color': r.get('color_code'),
                'speed_limit': _int(r.get('speed_limit')),
                'geofence_type': r.get('geofence_type'),
                'severity': r.get('severity'),
                'enabled': bool(r.get('active')),
                'created_by': (r.get('created_by') or '').strip(),
                'tag_names': ', '.join(t.get('name', '') for t in r.get('tags') or []),
                'remote_create_date': created,
                'asset_count': _int(r.get('assets_count')),
                'asset_ids': [(6, 0, [assets[i] for i in r.get('asset_ids') or [] if i in assets])],
            })
        return self._upsert('ksw.eagle.geofence', rows)

    @api.model
    def _sync_trailers(self):
        return self._upsert('ksw.eagle.trailer', [{
            'eagle_id': _int(r.get('id')),
            'name': r.get('reference') or _('Trailer %s', r.get('id')),
            'trailer_type': r.get('type'),
            'beacon': r.get('beacon'),
            'category_name': r.get('category'),
            'site_name': r.get('site'),
        } for r in self._fetch_all('/trailers/read')])

    @api.model
    def _sync_fuel_types(self):
        return self._upsert('ksw.eagle.fuel.type', [{
            'eagle_id': _int(r.get('id')),
            'name': r.get('name') or _('Fuel %s', r.get('id')),
            'description': r.get('description'),
            'fuel_price': _float(r.get('fuel_price')),
        } for r in self._fetch_all('/fueltypes/read')])

    @api.model
    def _sync_reports(self, path='/v2/reports/history'):
        return self._upsert('ksw.eagle.report', [{
            'eagle_id': _int(r.get('id')),
            'report_type': r.get('report_name') or 'report',
            'date_from': ms_to_dt(r.get('from')),
            'date_to': ms_to_dt(r.get('to')),
            'requested_on': (r.get('dtc') or '')[:19].replace('T', ' ') or False,
            'ready': bool(r.get('uploaded')),
            'download_url': r.get('report_download_url'),
            'summary_url': r.get('report_summary_download_url'),
        } for r in self._fetch_all(path)])

    @api.model
    def _sync_report_schedules(self):
        rows = []
        for r in self._fetch_all('/schedule/report/read'):
            data = r.get('report_data') or {}
            job = r.get('job_status') or {}
            rows.append({
                'eagle_id': _int(r.get('id')),
                'name': r.get('report_schedule_name') or _('Schedule %s', r.get('id')),
                'description': r.get('description'),
                'report_type': data.get('report_type'),
                'condition': data.get('condition'),
                'periodical': data.get('periodical'),
                'download_format': (data.get('download_format') or '').upper(),
                'schedule_type': r.get('schedule_type'),
                'run_time': r.get('time'),
                'emails': ', '.join(r.get('email') or []),
                'enabled': bool(r.get('enabled')),
                'asset_count': len(data.get('ids') or data.get('sensors_info') or []),
                'next_run': ms_to_dt(job.get('next')),
                'date_start': ms_to_dt(r.get('start_date')),
                'date_end': ms_to_dt(r.get('end_date')),
            })
        return self._upsert('ksw.eagle.report.schedule', rows)
