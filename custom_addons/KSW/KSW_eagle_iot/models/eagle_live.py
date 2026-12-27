"""Live (not synced) calls used by the Eagle Live client action.

Every public method here is reachable over RPC and starts with
``_check_user()``. The browser never sees the Eagle credentials or token.
"""
import time
from datetime import datetime, timedelta, timezone

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .eagle_api import EagleApiError
from .eagle_asset import last_comm_ms, last_log_ms
from .eagle_report import report_label
from .eagle_external import MAX_EXTERNAL_DAYS
from .eagle_sync import _float, _int, _sensor

MOVING_KMH = 3          # below this a GPS fix is treated as standing still (GPS drift)
STOP_GAP_S = 180        # standing still this long ends a trip
MIN_TRIP_KM = 0.2       # shorter "trips" are parking manoeuvres
MAX_RANGE_DAYS = 31
LIVE_CACHE_S = 20         # one Eagle read of the live fleet is shared this long
_LIVE_CACHE = {}          # dbname -> (monotonic time, payload)

# Endpoint catalogue shown on the API Capabilities tab. ``check`` entries are
# safe read-only GETs the tab can call live; ``module`` says where the data
# is used in Odoo.
CAPABILITIES = [
    ('auth', 'Authentication', 'POST', '/v2/user/login', False,
     'E-mail, password and tenant short name give a JWT (about 12 h) used as a Bearer token.', 'Settings'),
    ('coords', 'Live positions', 'GET', '/tracking/assets/coordinates', True,
     'Last GPS position of every asset with class, driver and phone.', 'Live Map'),
    ('tracking', 'Live fleet state', 'GET', '/tracking/list', True,
     'Moving / idle / stopped flags, ignition, address, distance and current geofence.', 'Live Map, Assets'),
    ('summary', 'Asset summary', 'GET', '/v2/Assets/GetAssetSummaryList/-1/-1', True,
     'Full inventory incl. disabled assets: last report, speed, battery, satellites, driver.', 'Assets'),
    ('assets', 'Asset inventory', 'GET', '/assets/read', True,
     'Plate, VIN, make/model, SIM, tracker model, firmware, subscription expiry.', 'Assets'),
    ('details', 'Asset sensors', 'GET', '/assets/details/{id}', False,
     'Every sensor of one asset: ignition, battery, RPM, engine load, odometer, towing...', 'Asset form, Live Map'),
    ('stats', 'Fleet statistics', 'GET', '/assets/read/stats', True,
     'Totals, enabled, reported in 3 h / 24 h, never reported, with trends.', 'Live Map header'),
    ('motion', 'Motion graph', 'GET', '/assets/stats/motion', True,
     'Moving / idle / stopped counts over the last 24 h, every 30 minutes.', 'Live Map header'),
    ('history', 'Route history', 'GET', '/v2/Tracking/GetAssetHistory/{id}?startDate&endDate', False,
     'Every GPS point of one asset for a period: speed, ignition, address, geofences, battery.', 'Route History'),
    ('geofences', 'Geofences', 'GET', '/geofences/read', True,
     'Zones (circle, polygon, rectangle, route) with speed limit, severity and assets.', 'Geofences, Live Map'),
    ('drivers', 'Drivers', 'GET', '/employees/drivers', True,
     'Driver records with site, category and WASL registration.', 'Drivers'),
    ('employees', 'Employees', 'GET', '/employees/read', True,
     'All employees, RFID / iButton, hire date.', 'Drivers'),
    ('devices', 'GPS devices', 'GET', '/devices/read', True,
     'Tracker inventory: IMEI, model, SIM number, ICCID.', 'Devices'),
    ('manufacturers', 'Device manufacturers', 'GET', '/devices/manufacturers', True,
     'Supported tracker makers (Teltonika, Meitrack...) and their ports.', 'API tab'),
    ('dashcams', 'Video / dashcam status', 'GET', '/meitrack/device/status', True,
     'Online status of connected Meitrack / VSS dashcams.', 'API tab'),
    ('sites', 'Sites', 'GET', '/sites/read', True, 'Sites (branches / projects).', 'Sites'),
    ('categories', 'Categories', 'GET', '/categories/read', True,
     'Asset groups with working hours, mileage and driving-time alerts.', 'Categories'),
    ('trailers', 'Trailers', 'GET', '/trailers/read', True, 'Trailers and their BLE beacons.', 'Trailers'),
    ('fueltypes', 'Fuel types', 'GET', '/fueltypes/read', True, 'Fuel types and price per litre.', 'Fuel'),
    ('fuel', 'Fuel analytics', 'POST', '/fuelmanagement/overview', False,
     'Litres used, cost, CO2, average and cost per km for a period.', 'Fuel'),
    ('reports', 'Report history', 'GET', '/v2/reports/history', True,
     'Generated reports (journey, mileage, ignition, activity, stopped, idle...) with CSV/PDF links.', 'Reports'),
    ('schedules', 'Scheduled reports', 'GET', '/schedule/report/read', True,
     'Reports Eagle e-mails on a schedule.', 'Report Schedules'),
]

# Write endpoints that exist on the platform (seen in Eagle's own web app)
# but that this module deliberately never calls.
NOT_USED = [
    ('Assets', '/assets/add, /assets/update, /assets/delete, /assets/change/driver, /assets/change/device'),
    ('Devices', '/devices/add, /devices/update, /devices/sendsms, /devices/sendgprscommand'),
    ('Drivers', '/employees/upsert, /employees/delete'),
    ('Geofences / sites', '/sites/upsert, /categories/upsert, /trailers/upsert'),
    ('Report schedules', '/schedule/report/upsert, /schedule/report/delete'),
    ('WASL (Saudi TGA)', '/alwasl/register/vehicle, /alwasl/register/driver, /alwasl/inquire/vehicle ...'),
]


# Machine-to-machine API (x-api-key). (key, title, method, path, checkable, description, used in)
CAPABILITIES_KEY = [
    ('k_assets', 'Vehicles', 'GET', '/external/asset/read', True,
     'Active vehicles: reference, plate, plate type, sticker and serial.', 'Assets'),
    ('k_geo', 'Live positions', 'POST', '/external/tracking/geo', True,
     'Every vehicle at once: position, status, speed, ignition, driver, site, odometer, address.', 'Live Map, Assets'),
    ('k_details', 'Vehicle detail', 'POST', '/external/asset/details', False,
     'All sensors of one vehicle, by asset id, reference or plate.', 'Asset form, Live Map'),
    ('k_history', 'Route history', 'POST', '/external/tracking/history', False,
     'Every GPS point of a vehicle, up to 7 days per call.', 'Route History'),
    ('k_drivers', 'Drivers', 'GET', '/external/driver/read', True,
     'Driver name, driver code, mobile and iqama.', 'Drivers'),
    ('k_reports', 'Report history', 'GET', '/external/reports/history', True,
     'Generated reports with their download links.', 'Reports'),
    ('k_fuel', 'Fuel purchase logs', 'POST', '/external/assets/fuel/logs', False,
     'Fuel purchases per vehicle and period (none recorded on the account yet).', 'Not shown yet'),
    ('k_locations', 'Stations (JMS)', 'GET', '/external/location/read', True,
     'Stations used by journey management routes.', 'Not shown yet'),
    ('k_routes', 'Routes (JMS)', 'GET', '/external/rms/routes/read', True,
     'Journey management routes and their stops.', 'Not shown yet'),
    ('k_ss', 'Smart-Sense', 'GET', '/external/ss/summary/communication', True,
     'Latest reading of every Smart-Sense sensor.', 'Not shown yet'),
]
NOT_USED_KEY = [
    ('Vehicles', 'PUT /external/vehicle/update, PUT /external/assign/assets/driver'),
    ('Drivers', 'POST /external/driver/upsert, DELETE /external/driver/delete/:driver_code'),
    ('Stations and routes', 'POST /external/location/upsert, DELETE /external/location/delete/:number, '
                            'POST /external/rms/routes/create, DELETE /external/rms/routes/delete/:id'),
    ('Reports', 'POST /external/reports, POST /external/smartsense/reports (each queues a new report on Eagle)'),
]


def _iso_to_dt(text):
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).astimezone(timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


class KswEagleLive(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    # ------------------------------------------------------------------
    @api.model
    def get_dashboard_meta(self):
        self._check_user()
        Asset = self.env['ksw.eagle.asset']
        last = self.env['ksw.eagle.sync.log']._last()
        return {
            'configured': self._is_configured(),
            'is_manager': self.env.user.has_group('KSW_eagle_iot.group_eagle_manager'),
            'last_sync': fields.Datetime.to_string(last.started_on) if last else False,
            'last_sync_message': last.message or '',
            'key_mode': self._key_mode(),
            'assets': [{'eagle_id': a.eagle_id, 'id': a.id, 'name': a.name}
                       for a in Asset.search([('enabled', '=', True)] if self._key_mode() else [], order='name')],
            'geofences': [{'id': g.eagle_id, 'name': g.name, 'color': g.color or '#3b82f6',
                           'shape': g._map_shape(), 'speed_limit': g.speed_limit}
                          for g in self.env['ksw.eagle.geofence'].search([('enabled', '=', True)])],
        }

    @api.model
    def get_live_fleet(self):
        """Current position and state of every asset in the inventory.

        Every open live map asks every 30 s, and the answer is the same for
        all of them (the group check is the only gate), so one Eagle read is
        shared for LIVE_CACHE_S per database instead of one per open tab.
        """
        self._check_user()
        key = self.env.cr.dbname
        hit = _LIVE_CACHE.get(key)
        if hit and time.monotonic() - hit[0] < LIVE_CACHE_S:
            return hit[1]
        payload = self._read_live_fleet()
        _LIVE_CACHE[key] = (time.monotonic(), payload)
        return payload

    @api.model
    def _read_live_fleet(self):
        if self._key_mode():
            return self._ext_live_fleet()
        summary, read, track, coords = self._collect_asset_sources()
        stats = self._get('/assets/read/stats')
        try:
            motion = self._get('/assets/stats/motion')
        except EagleApiError:
            motion = {}
        Asset = self.env['ksw.eagle.asset']
        odoo_ids = {a.eagle_id: a.id for a in Asset.search([])}
        now_ms = int(time.time() * 1000)
        fleet = []
        for aid in list(summary) + [i for i in read if i not in summary]:
            s, a, t, c = summary.get(aid, {}), read.get(aid, {}), track.get(aid, {}), coords.get(aid, {})
            lat = s.get('latitude') if s.get('latitude') is not None else c.get('lat')
            lng = s.get('longitude') if s.get('longitude') is not None else c.get('lng')
            ign = _sensor(a.get('ign')) or _sensor(t.get('ign'))
            spd = _sensor(a.get('spd'))
            last = last_comm_ms(s, a)
            fleet.append({
                'id': aid,
                'odoo_id': odoo_ids.get(aid, False),
                'name': s.get('reference') or a.get('reference') or c.get('asset_name') or str(aid),
                'cls': s.get('assetClass') or a.get('asset_class') or c.get('asset_class') or '',
                'driver': a.get('driver') or s.get('currentDriver') or t.get('driver_name') or c.get('driver_name') or '',
                'phone': c.get('phone_number') or t.get('phone_number') or '',
                'lat': _float(lat) if lat is not None else None,
                'lng': _float(lng) if lng is not None else None,
                'status': Asset._derive_status(t.get('asset_status'), last_log_ms(s, a), now_ms),
                'last_motion': next((k for k in ('moving', 'idle', 'stopped') if (t.get('asset_status') or {}).get(k)), ''),
                'ignition': ign.get('dv') or s.get('ignitionStatus') or '',
                'speed': _float(spd.get('val') if spd else s.get('currentSpeed')),
                'direction': s.get('currentDirection') or '',
                'address': t.get('location_name') or s.get('currentAddress') or '',
                'distance_km': _float(t.get('distance_covered')),
                'geofence': t.get('curr_geo') or s.get('geofenceNames') or '',
                'site': s.get('siteName') or a.get('site') or t.get('asset_site') or '',
                'category': s.get('categoryName') or a.get('category') or '',
                'imei': s.get('imei') or a.get('imei') or '',
                'battery': _float(s.get('batteryVoltage')),
                'satellites': _int(s.get('satelliteCount')),
                'enabled': bool(s.get('isEnabled', a.get('enabled', True))),
                'last_comm': last,
                'updated_ago': s.get('updatedSecondsAgoString') or '',
                'image': a.get('image_url') or t.get('asset_image') or c.get('asset_image') or '',
            })
        counts = {}
        for f in fleet:
            counts[f['status']] = counts.get(f['status'], 0) + 1
        return {
            'fleet': fleet,
            'counts': counts,
            'stats': stats if isinstance(stats, dict) else {},
            'motion': motion if isinstance(motion, dict) else {},
            'generated_at': now_ms,
        }

    @api.model
    def _read_detail(self, eagle_id):
        if self._key_mode():
            return self._post('/external/asset/details', {'asset_id': int(eagle_id)}) or {}
        return self._get('/assets/details/%d' % int(eagle_id)) or {}

    @api.model
    def get_asset_detail(self, eagle_id):
        self._check_user()
        return self._format_detail(eagle_id, self._read_detail(eagle_id))

    @api.model
    def _format_detail(self, eagle_id, reply):
        vehicle = reply.get('vehicle') or {}
        driver = reply.get('driver') or {}
        sensors = []
        for code, s in sorted((reply.get('sensors') or {}).items()):
            if not isinstance(s, dict):
                continue
            value = s.get('dv')
            sensors.append({
                'code': code,
                'label': s.get('dl') or code,
                'value': '' if value is None else str(value),
                'unit': s.get('unit') or '',
                'ts': s.get('ts'),
            })
        return {
            'id': reply.get('id') or int(eagle_id),
            'name': reply.get('name') or '',
            'image': vehicle.get('image') or '',
            'class': vehicle.get('assetClass') or '',
            'device_type': vehicle.get('device_type') or '',
            'imei': vehicle.get('imei') or '',
            'site': vehicle.get('siteName') or '',
            'category': vehicle.get('categoryName') or '',
            'location': vehicle.get('lastLocation') or '',
            'max_speed': vehicle.get('maxSpeed'),
            'fuel_capacity': vehicle.get('fuel_capacity'),
            'odometer': reply.get('odometerReading'),
            'driver': driver.get('name') or '',
            'driver_contact': driver.get('contact') or '',
            'last_update': reply.get('lastUpdatedEpochTime'),
            'sensors': sensors,
        }

    # ------------------------------------------------------------------
    # Trip history
    # ------------------------------------------------------------------
    @api.model
    def get_trip_history(self, eagle_id, start_iso, end_iso):
        self._check_user()
        start, end = _iso_to_dt(start_iso), _iso_to_dt(end_iso)
        if not start or not end:
            raise UserError(_('Pick a valid start and end time.'))
        if start >= end:
            raise UserError(_('The start must be before the end.'))
        max_days = MAX_EXTERNAL_DAYS if self._key_mode() else MAX_RANGE_DAYS
        if end - start > timedelta(days=max_days):
            raise UserError(_('Pick a period of %s days or less.', max_days))
        if self._key_mode():
            points, asset_info = self._ext_history_points(eagle_id, start, end)
        else:
            points, asset_info = self._login_history_points(eagle_id, start, end)
        points.sort(key=lambda p: p['t'])
        trips, stops = self._segment_trips(points)
        speeds = [p['spd'] for p in points]
        return {
            'asset': asset_info,
            'range': {'start': start_iso, 'end': end_iso},
            'points': points,
            'trips': trips,
            'stops': stops,
            'totals': {
                'points': len(points),
                'distance_km': round(sum(p['km'] for p in points), 2),
                'max_speed': max(speeds) if speeds else 0,
                'trips': len(trips),
                'driving_s': sum(t['duration_s'] for t in trips),
                'avg_speed': round(sum(t['distance_km'] for t in trips) / (sum(t['duration_s'] for t in trips) / 3600.0), 1)
                if sum(t['duration_s'] for t in trips) else 0,
                'overspeed': sum(1 for t in trips if t['max_speed'] > 120),
            },
        }

    @api.model
    def _login_history_points(self, eagle_id, start, end):
        fmt = '%Y-%m-%dT%H:%M:%S.000Z'
        reply = self._get('/v2/Tracking/GetAssetHistory/%d' % int(eagle_id), params={
            'startDate': start.strftime(fmt), 'endDate': end.strftime(fmt)}, timeout=120)
        info = reply.get('assetInfo') or {}
        points = []
        for p in reply.get('locationLogs') or []:
            if p.get('latitude') is None or p.get('longitude') is None:
                continue
            points.append({
                't': (p.get('logDateTimeUTC') or '') + 'Z',
                'lat': _float(p.get('latitude')),
                'lng': _float(p.get('longitude')),
                'spd': _float(p.get('speed')),
                'dir': p.get('direction') or '',
                'ign': p.get('ignitionStatusEnum') == 1,
                'info': p.get('information') or '',
                'km': _float(p.get('distanceCoveredFromPreviosPoint')),
                'addr': p.get('address') or '',
                'drv': p.get('driverName') or '',
                'bat': p.get('batteryVoltage'),
                'geo': ', '.join(g.get('name') or '' for g in p.get('geofenceIds') or [] if g.get('name')),
                'odo': None,
            })
        return points, {
            'id': info.get('assetId') or int(eagle_id),
            'name': info.get('reference') or '',
            'class': info.get('assetClass') or '',
            'site': info.get('siteName') or '',
            'category': info.get('categoryName') or '',
            'odometer': info.get('odoMeterReadingKm') or '',
            'last_comm': (info.get('lastCommunicatedUTC') or '') and info['lastCommunicatedUTC'] + 'Z',
        }

    @api.model
    def _segment_trips(self, points):
        """Split GPS points into trips and the stops between them.

        Movement is read from speed, not ignition: on these trackers the
        vehicle often reports speed (and towing) before the ignition event.
        A trip ends once the vehicle has stood still for ``STOP_GAP_S``.
        """
        def ts(p):
            return _iso_to_dt(p['t'])

        trips, cur, last_move = [], None, None
        for i, p in enumerate(points):
            moving = p['spd'] >= MOVING_KMH
            t = ts(p)
            if moving:
                if cur is None:
                    cur = {'start': i, 'end': i}
                cur['end'] = i
                last_move = t
            elif cur is not None and last_move and (t - last_move).total_seconds() >= STOP_GAP_S:
                trips.append(cur)
                cur = None
        if cur is not None:
            trips.append(cur)

        result = []
        for seg in trips:
            first, last = points[seg['start']], points[seg['end']]
            span = points[seg['start']:seg['end'] + 1]
            km = sum(p['km'] for p in span[1:])
            if km < MIN_TRIP_KM:
                continue
            dur = (ts(last) - ts(first)).total_seconds()
            result.append({
                'start_index': seg['start'], 'end_index': seg['end'],
                'start': first['t'], 'end': last['t'],
                'from': first['addr'], 'to': last['addr'],
                'distance_km': round(km, 2),
                'duration_s': int(dur),
                'max_speed': max(p['spd'] for p in span),
                'avg_speed': round(km / (dur / 3600.0), 1) if dur > 0 else 0,
                'driver': last['drv'] or first['drv'],
            })
        stops = []
        for a, b in zip(result, result[1:]):
            p = points[a['end_index']]
            stops.append({
                'index': a['end_index'], 'start': a['end'], 'end': b['start'],
                'duration_s': int((ts(points[b['start_index']]) - ts(p)).total_seconds()),
                'addr': p['addr'], 'lat': p['lat'], 'lng': p['lng'],
            })
        return result, stops

    # ------------------------------------------------------------------
    # Fuel and reports
    # ------------------------------------------------------------------
    @api.model
    def get_fuel_overview(self, start_iso, end_iso):
        self._check_user()
        if self._key_mode():
            raise UserError(_('Fuel analytics is not part of the Eagle API key; it needs the user login '
                              '(Settings > Eagle IoT). Fuel purchase logs are on the API key but the '
                              'account has none recorded yet.'))
        start, end = _iso_to_dt(start_iso), _iso_to_dt(end_iso)
        if not start or not end or start >= end:
            raise UserError(_('Pick a valid period.'))
        ms = lambda d: str(int(d.replace(tzinfo=timezone.utc).timestamp() * 1000))  # noqa: E731
        # Eagle validates these as *strings* of epoch milliseconds.
        reply = self._post('/fuelmanagement/overview', {'start_time': ms(start), 'end_time': ms(end)})
        return {
            'overview': {k: _float(v) for k, v in (reply or {}).items()},
            'fuel_types': [{'name': f.name, 'price': f.fuel_price}
                           for f in self.env['ksw.eagle.fuel.type'].search([])],
        }

    @api.model
    def get_reports_overview(self):
        self._check_user()
        Report = self.env['ksw.eagle.report']
        groups = Report._read_group([], ['report_type'], ['__count'])
        recent = Report.search([], limit=12)
        return {
            'by_type': sorted(([report_label(t), t, n] for t, n in groups), key=lambda r: -r[2]),
            'recent': [{
                'id': r.id, 'name': r.report_label, 'type': r.report_type,
                'from': fields.Datetime.to_string(r.date_from) if r.date_from else '',
                'to': fields.Datetime.to_string(r.date_to) if r.date_to else '',
                'created': fields.Datetime.to_string(r.requested_on) if r.requested_on else '',
                'ready': r.ready, 'url': r.download_url or '', 'summary_url': r.summary_url or '',
            } for r in recent],
            'total': Report.search_count([]),
            'schedules': self.env['ksw.eagle.report.schedule'].search_count([]),
        }

    # ------------------------------------------------------------------
    # Capabilities
    # ------------------------------------------------------------------
    @api.model
    def get_capabilities(self):
        self._check_manager()
        key = self._key_mode()
        return {
            'base_url': self._base_url(),
            'mode': _('API key (machine to machine)') if key else _('User login'),
            'items': [{'key': k, 'title': t, 'method': m, 'path': p, 'checkable': c,
                       'description': d, 'used_in': u}
                      for k, t, m, p, c, d, u in (CAPABILITIES_KEY if key else CAPABILITIES)],
            'not_used': [{'area': a, 'paths': p} for a, p in (NOT_USED_KEY if key else NOT_USED)],
        }

    @api.model
    def check_capability(self, key):
        """Call one read-only endpoint now and report how it answered."""
        self._check_manager()
        cap = next((c for c in CAPABILITIES + CAPABILITIES_KEY if c[0] == key and c[4]), None)
        if not cap:
            raise UserError(_('This capability cannot be checked live.'))
        started = time.monotonic()
        try:
            if cap[2] == 'POST':
                reply = self._post(cap[3], {})
                if isinstance(reply, dict) and 'features' in reply:
                    reply = {'count': len(reply['features'])}
            else:
                reply = self._get(cap[3], page=1, size=5)
        except EagleApiError as e:
            return {'ok': False, 'ms': int((time.monotonic() - started) * 1000), 'message': e.args[0]}
        total = None
        if isinstance(reply, dict):
            total = reply.get('totalRecords') or reply.get('count') or reply.get('totalEnabled')
        rows = self._records(reply)
        return {
            'ok': True,
            'ms': int((time.monotonic() - started) * 1000),
            'message': _('%(n)s record(s) on Eagle', n=total) if total not in (None, '')
            else (_('%s row(s) returned', len(rows)) if rows else _('Answered')),
        }
