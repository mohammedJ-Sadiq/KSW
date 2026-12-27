"""Machine-to-machine API (``x-api-key``, endpoints under ``/external``).

Verified against Eagle's live API, Dec 2026:

* ``GET /external/asset/read``: every vehicle with ``asset_id`` (a string,
  "227") and ``enabled`` (bool), plus reference, plate, plate type, sticker,
  serial (Eagle added asset_id/enabled on 2026-12-17; before that it listed
  only the enabled vehicles, without ids, and ``?enabled=`` filters).
* ``POST /external/tracking/geo`` (empty body): every vehicle, active or
  not, as GeoJSON with rich properties (asset_id, status flags, speed,
  ignition, driver, site, category, odometer, address...). **Coordinates
  are [lat, lng]**, the reverse of the GeoJSON standard (217 of 217 checked).
* ``POST /external/asset/details`` ``{asset_id | reference | plate_num}``:
  same shape as the old ``/assets/details/{id}``.
* ``POST /external/tracking/history`` ``{from, to, asset_id|reference|plate_num}``:
  ``from``/``to`` are epoch-ms numbers, at most 7 days for one vehicle; a
  point's time is its ``last_log``. Without a vehicle filter it returns the
  whole fleet (77 MB for 6 h), so a vehicle is always sent.
* ``GET /external/driver/read``: name, driver_code, mobile, iqama.
* ``GET /external/reports/history``: same shape as ``/v2/reports/history``.
"""
import math
import zlib
from datetime import datetime, timezone

from odoo import _, api, models

from .eagle_asset import ms_to_dt
from .eagle_engine import has_engine_data
from .eagle_sync import _float, _int, _sensor

MAX_EXTERNAL_DAYS = 7


def named_id(kind, name):
    """A stable negative id for records Eagle only gives by name (site,
    category, driver code), so they fit the integer ``eagle_id`` key without
    clashing with the positive ids of the user-login API."""
    return -(zlib.crc32(('%s:%s' % (kind, (name or '').strip().upper())).encode()) % 2_000_000_000 + 1)


def geo_latlng(geometry):
    """(lat, lng) from Eagle's Point, whatever order it uses.

    Eagle sends [lat, lng]. If it ever moves to the standard [lng, lat], this
    still works for Saudi Arabia, where the longitude (34-56) is always the
    larger of the two numbers (latitude 16-33).
    """
    coords = (geometry or {}).get('coordinates') or []
    if len(coords) < 2 or coords[0] in (None, '') or coords[1] in (None, ''):
        return None, None
    a, b = float(coords[0]), float(coords[1])
    if not a and not b:
        return None, None
    return (a, b) if a <= b else (b, a)


def clean_driver(name):
    """Eagle writes "NO DRIVER" where no driver is assigned: that is not a name."""
    name = (name or '').strip()
    return '' if name.upper() == 'NO DRIVER' else name


def status_since(status, motion, last_contact_ms):
    """When the current state began. Eagle's ``motion_status`` holds, per
    state, the epoch ms it last started (lastMoving / lastIdle / lastStop)."""
    key = {'moving': 'lastMoving', 'idle': 'lastIdle', 'stopped': 'lastStop'}.get(status)
    if key:
        return ms_to_dt((motion or {}).get(key)) or False
    if status == 'offline':
        return ms_to_dt(last_contact_ms) or False
    return False


def haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


class KswEagleExternal(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    # ------------------------------------------------------------------
    # Raw reads
    # ------------------------------------------------------------------
    @api.model
    def _ext_inventory(self):
        """/external/asset/read keyed by asset id, and by reference for rows
        that carry no id (the endpoint's shape before 2026-12-17)."""
        rows = self._fetch_all('/external/asset/read')
        by_id, by_ref = {}, {}
        for r in rows:
            if _int(r.get('asset_id')):
                by_id[_int(r['asset_id'])] = r
            if r.get('reference'):
                by_ref[(r['reference'] or '').strip().upper()] = r
        return by_id, by_ref

    @api.model
    def _ext_vehicles(self):
        """Every vehicle from the live-position feed, flattened, with lat/lng
        and an ``active`` flag (listed by /external/asset/read)."""
        reply = self._post('/external/tracking/geo', {})
        by_id, by_ref = self._ext_inventory()
        out = []
        for feature in (reply or {}).get('features') or []:
            p = dict(feature.get('properties') or {})
            if not p.get('asset_id'):
                continue
            p['lat'], p['lng'] = geo_latlng(feature.get('geometry'))
            row = by_id.get(_int(p['asset_id']))
            if row is None:
                row = by_ref.get((p.get('asset_name') or '').strip().upper())
            # Eagle's own flag when it sends one; otherwise "listed" means
            # enabled (the list held only enabled vehicles before 2026-12-17).
            p['active'] = bool(row.get('enabled', True)) if row is not None else False
            p['read'] = row or {}
            out.append(p)
        return out

    # ------------------------------------------------------------------
    # Sync
    # ------------------------------------------------------------------
    @api.model
    def _ext_sync_drivers(self):
        return self._upsert('ksw.eagle.driver', [{
            'eagle_id': named_id('driver', r.get('driver_code') or r.get('driver_name')),
            'name': (r.get('driver_name') or '').strip() or _('Driver %s', r.get('driver_code')),
            'driver_code': r.get('driver_code'),
            'is_driver': True,
            'phone': r.get('driver_mobile'),
            'id_number': r.get('iqama_number') or False,
        } for r in self._fetch_all('/external/driver/read')])

    @api.model
    def _ext_sync_assets(self, vehicles=None):
        vehicles = vehicles if vehicles is not None else self._ext_vehicles()
        # Sites and categories only come as names here.
        sites = {n.strip() for n in (v.get('site_name') for v in vehicles) if n and n.strip()}
        cats = {n.strip() for n in (v.get('category_name') for v in vehicles) if n and n.strip()}
        self._upsert('ksw.eagle.site', [{'eagle_id': named_id('site', n), 'name': n, 'enabled': True}
                                         for n in sites])
        self._upsert('ksw.eagle.category', [{'eagle_id': named_id('category', n), 'name': n, 'enabled': True}
                                             for n in cats])
        site_ids, cat_ids = self._id_map('ksw.eagle.site'), self._id_map('ksw.eagle.category')
        drivers_by_name = {d.name.strip().lower(): d.id for d in self.env['ksw.eagle.driver'].sudo().search([])}
        Asset = self.env['ksw.eagle.asset']
        rows = []
        for v in vehicles:
            last_log = _int(v.get('last_log')) or None
            last_contact = max(_int(v.get('last_communication')), _int(v.get('last_log'))) or None
            status = Asset._derive_status(v.get('asset_status'), last_log)
            driver = clean_driver(v.get('driver_name'))
            plate_type = (v.get('read') or {}).get('plate_type')
            rows.append({
                'eagle_id': _int(v['asset_id']),
                'name': (v.get('asset_name') or '').strip() or _('Asset %s', v['asset_id']),
                'image_url': v.get('asset_image') or False,
                'asset_class': v.get('asset_class') or False,
                'enabled': v['active'],
                'status': status,
                'communicated_3h': status in ('moving', 'idle', 'stopped'),
                'plate_num': (v.get('plate_num') or (v.get('read') or {}).get('plate_num') or '').strip() or False,
                'model': v.get('model') or False,
                'year': v.get('year') or False,
                'description': _('Plate type: %s', plate_type) if plate_type else False,
                'site_id': site_ids.get(named_id('site', v.get('site_name'))) if v.get('site_name') else False,
                'category_id': cat_ids.get(named_id('category', v.get('category_name'))) if v.get('category_name') else False,
                'driver_name': driver or False,
                'driver_id': drivers_by_name.get(driver.lower()) or False,
                'device_type': v.get('device_type') or False,
                'last_communication': ms_to_dt(last_contact),
                'latitude': v['lat'] or 0.0,
                'longitude': v['lng'] or 0.0,
                'location_name': v.get('location_name') or False,
                'speed': _float(_sensor(v.get('spd')).get('val')),
                'direction': _sensor(v.get('agl')).get('dv') or False,
                'ignition': _sensor(v.get('ign')).get('val') == 1,
                'battery_voltage': _float(_sensor(v.get('exbtv')).get('val')),
                'odometer_km': _float(v.get('odometer_reading')),
                'status_since': status_since(status, v.get('motion_status'), last_contact),
            })
            # Only ever switched on here: this feed has no diesel level, so a
            # tracker with a diesel sensor alone must not be switched off by it.
            if has_engine_data(v):
                rows[-1]['engine_data'] = True
        return self._upsert('ksw.eagle.asset', rows)

    @api.model
    def _ext_sync_reports(self):
        return self._sync_reports(path='/external/reports/history')

    # ------------------------------------------------------------------
    # Live
    # ------------------------------------------------------------------
    @api.model
    def _ext_live_fleet(self):
        vehicles = [v for v in self._ext_vehicles() if v['active']]
        Asset = self.env['ksw.eagle.asset']
        odoo_ids = {a.eagle_id: a.id for a in Asset.search([])}
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        fleet = []
        for v in vehicles:
            last_log = _int(v.get('last_log')) or None
            last_contact = max(_int(v.get('last_communication')), _int(v.get('last_log'))) or None
            ign = _sensor(v.get('ign'))
            fleet.append({
                'id': _int(v['asset_id']),
                'odoo_id': odoo_ids.get(_int(v['asset_id']), False),
                'name': (v.get('asset_name') or '').strip(),
                'cls': v.get('asset_class') or '',
                'driver': v.get('driver_name') or '',
                'phone': '',
                'lat': v['lat'],
                'lng': v['lng'],
                'status': Asset._derive_status(v.get('asset_status'), last_log, now_ms),
                'last_motion': next((k for k in ('moving', 'idle', 'stopped') if (v.get('asset_status') or {}).get(k)), ''),
                'ignition': ign.get('dv') or '',
                'speed': _float(_sensor(v.get('spd')).get('val')),
                'direction': _sensor(v.get('agl')).get('dv') or '',
                'address': v.get('location_name') or '',
                'distance_km': _float(v.get('odometer_reading')),
                'geofence': '',
                'site': v.get('site_name') or '',
                'category': v.get('category_name') or '',
                'imei': '',
                'battery': _float(_sensor(v.get('exbtv')).get('val')),
                'satellites': 0,
                'enabled': True,
                'last_comm': last_contact,
                'updated_ago': '',
                'image': v.get('asset_image') or '',
            })
        counts = {}
        for f in fleet:
            counts[f['status']] = counts.get(f['status'], 0) + 1
        stats = {
            'totalRecords': len(fleet),
            'totalEnabled': len(fleet),
            'last3hCommunicated': sum(1 for v in vehicles if (v.get('asset_status') or {}).get('communicated_3_hours')),
            'neverCommunicated': counts.get('never', 0),
        }
        return {'fleet': fleet, 'counts': counts, 'stats': stats, 'motion': {}, 'generated_at': now_ms}

    @api.model
    def _ext_history_points(self, eagle_id, start, end):
        """GPS points of one vehicle in the shape the Trip History tab uses."""
        to_ms = lambda d: int(d.replace(tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
        reply = self._post('/external/tracking/history',
                           {'from': to_ms(start), 'to': to_ms(end), 'asset_id': int(eagle_id)}, timeout=120)
        block = next((b for b in reply or [] if _int((b.get('assetInfo') or {}).get('asset_id')) == int(eagle_id)),
                     (reply or [{}])[0] if reply else {})
        info = block.get('assetInfo') or {}
        points, prev = [], None
        for g in block.get('geoLocations') or []:
            lat, lng = _sensor(g.get('lat')).get('val'), _sensor(g.get('lng')).get('val')
            if lat in (None, '') or lng in (None, ''):
                continue
            lat, lng = float(lat), float(lng)
            if not lat and not lng:
                continue    # no fix (tracker restarted): not a trip to 0,0 and back (12,000 km on T147)
            ts = ms_to_dt(g.get('last_log'))
            if not ts:
                continue
            km = haversine_km(prev[0], prev[1], lat, lng) if prev else 0.0
            prev = (lat, lng)
            points.append({
                't': ts.strftime('%Y-%m-%dT%H:%M:%SZ'),
                'lat': lat,
                'lng': lng,
                'spd': _float(_sensor(g.get('spd')).get('val')),
                'dir': _sensor(g.get('agl')).get('dv') or '',
                'ign': _sensor(g.get('ign')).get('val') == 1,
                'info': (g.get('information') or '').strip('"'),
                'km': round(km, 4),
                'addr': g.get('location_name') or '',
                'drv': g.get('driver_name') or '',
                'bat': _sensor(g.get('exbtv')).get('val'),
                'geo': '',
                'odo': _float(_sensor(g.get('tlodm')).get('val')) or None,   # the tracker's total odometer
                # Teltonika Green Driving: 1 harsh acceleration, 2 harsh braking, 3 harsh cornering.
                'harsh': _int(((g.get('events') or {}).get('grndrgtp') or {}).get('val')) or None,
                'crash': bool((g.get('events') or {}).get('crshdet')),
            })
        asset = self.env['ksw.eagle.asset'].search([('eagle_id', '=', int(eagle_id))], limit=1)
        return points, {
            'id': _int(info.get('asset_id')) or int(eagle_id),
            'name': info.get('asset_name') or asset.name or '',
            'class': info.get('asset_class') or '',
            'site': info.get('site_name') or '',
            'category': info.get('category_name') or '',
            'odometer': ('%.2f KM' % asset.odometer_km) if asset.odometer_km else '',
            'last_comm': '',
        }
