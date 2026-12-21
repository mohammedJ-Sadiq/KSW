import time
from datetime import datetime
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.KSW_eagle_iot.models.eagle_day import day_segments, day_stats, drive_stretches
from odoo.addons.KSW_eagle_iot.models.eagle_external import status_since
from odoo.addons.KSW_eagle_iot.models.eagle_live import _LIVE_CACHE
from odoo.addons.KSW_eagle_iot.models.eagle_sync import SYNC_LOCK

API = 'odoo.addons.KSW_eagle_iot.models.eagle_api.requests'
NOW_MS = int(time.time() * 1000)
HOUR = 3600 * 1000


def wrap(reply, code=200):
    return {'code': code, 'message': 'success', 'data': {'ok': True, 'reply': reply}}


class FakeResponse:
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeEagle:
    """Answers like api.eagle-iot.com, from a dict of path -> reply."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.logins = 0
        self.expire_next = False

    def post(self, url, json=None, timeout=None):
        self.logins += 1
        return FakeResponse(wrap({'token': 'tok%d' % self.logins, 'ttl': NOW_MS + 12 * HOUR}))

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        path = url.split('eagle-iot.com', 1)[-1]
        self.calls.append((method, path, dict(headers or {}), params))
        if self.expire_next:
            self.expire_next = False
            return FakeResponse({'statusCode': 401, 'message': 'expired'}, 401)
        route = self.routes.get(path)
        if callable(route):
            return route(method, path, headers or {}, params, json)
        if route is None:
            return FakeResponse({'statusCode': 404, 'message': 'Route not found'}, 404)
        return FakeResponse(wrap(route))


def routes(assets_summary=None):
    summary = assets_summary if assets_summary is not None else [
        {'assetId': 1, 'reference': 'Truck 1', 'imei': '111', 'assetClass': 'Truck', 'siteId': 10, 'categoryId': 20,
         'lastCommunication': str(NOW_MS - 10 * 60 * 1000), 'isEnabled': True, 'latitude': 26.4, 'longitude': 50.1,
         'currentSpeed': 55, 'currentDriver': 'Ahmad', 'batteryVoltage': 12.7, 'satelliteCount': 9},
        {'assetId': 2, 'reference': 'Car 2', 'imei': '222', 'assetClass': 'Car', 'siteId': 10, 'categoryId': 20,
         'currentDriver': 'Ahmad',
         'lastCommunication': str(NOW_MS - 7 * 24 * HOUR), 'isEnabled': True, 'latitude': 24.7, 'longitude': 46.7},
        {'assetId': 3, 'reference': 'Never', 'imei': '333', 'assetClass': 'Car', 'lastCommunication': None,
         'isEnabled': False, 'latitude': None, 'longitude': None},
    ]
    return {
        '/sites/read': {'records': [{'id': '10', 'name': 'HQ', 'enabled': True}], 'totalRecords': '1'},
        '/categories/read': {'records': [{'id': '20', 'name': 'Heavy', 'mileage_alert_meters': '5000000',
                                          'utilization': {'Monday': {'start_time': '08:00', 'end_time': '17:00'}}}]},
        '/employees/read': {'records': [{'id': '40', 'name': 'Ahmad', 'is_driver': True, 'stie_name': 'HQ'}]},
        '/v2/Assets/GetAssetSummaryList/-1/-1': summary,
        '/assets/read': {'records': [
            {'id': '1', 'reference': 'Truck 1', 'plate_num': '1234 ABC', 'vin': 'VIN1', 'driver': 'Ahmad',
             'device_type': 'FMC003', 'installation_date': '2025-01-02 00:00:00',
             'dvr': {'id': '40', 'name': 'Ahmad'}, 'ign': {'val': 1, 'dv': 'Ignition On'}},
            # Assigned driver is someone else; dvr is an old iButton read of Ahmad.
            {'id': '2', 'reference': 'Car 2', 'driver': 'Vaseem', 'dvr': {'id': '40', 'name': 'Ahmad'}},
        ]},
        '/tracking/list': {'count': '2', 'data': [
            {'asset_id': 1, 'location_name': 'Dammam', 'distance_covered': 1078.2, 'curr_geo': 'Yard',
             'asset_status': {'moving': True, 'idle': False, 'stopped': False, 'communicated_3_hours': True,
                              'never_communicated': False}},
            # Eagle keeps the last motion flag forever: stale "moving".
            {'asset_id': 2, 'asset_status': {'moving': True, 'idle': False, 'stopped': False,
                                             'communicated_3_hours': False, 'never_communicated': False}},
        ]},
        '/tracking/assets/coordinates': [
            {'asset_id': 1, 'lat': 26.4, 'lng': 50.1, 'asset_name': 'Truck 1'},
            {'asset_id': 99, 'lat': 25.0, 'lng': 45.0, 'asset_name': 'removed 1/1/2026'},
        ],
        '/devices/read': {'records': [{'id': '5', 'reference': 'Tracker A', 'imei': '111', 'type': 'FMC003'}]},
        '/geofences/read': {'records': [
            {'id': '7', 'title': 'Yard', 'shape_type': 'circle', 'shape': {'center': {'lat': 26.4, 'lng': 50.1}, 'radius': 150},
             'active': True, 'asset_ids': [1, 99], 'tags': [{'name': 'Dammam'}], 'color_code': '#C62828'},
            {'id': '8', 'title': 'Route', 'shape_type': 'polyline', 'active': True,
             'shape': {'coords': {'1': {'lat': 2, 'lng': 2}, '0': {'lat': 1, 'lng': 1}}}},
        ]},
        '/trailers/read': {'records': []},
        # The real envelope: records = [[rows...], {count}]
        '/fueltypes/read': {'records': [[{'id': '1', 'name': 'Diesel', 'fuel_price': 1.66}], {'count': '1'}]},
        '/v2/reports/history': lambda m, p, h, q, b: (
            FakeResponse({'code': 400, 'message': 'invalid input syntax for type bigint'}, 400)
            if h.get('x-page') == '-1' else FakeResponse(wrap({'count': '1', 'data': [
                {'id': '1880', 'report_name': 'mileage_report', 'from': '1793998800000', 'to': '1794085199000',
                 'uploaded': True, 'report_download_url': 'https://x/file', 'dtc': '2026-11-08T17:06:24.639Z'}]}))),
        '/schedule/report/read': {'records': [{'id': '71', 'report_schedule_name': 'Daily status', 'email': ['a@b.c'],
                                               'report_data': {'report_type': 'status/report', 'ids': [1, 2],
                                                               'download_format': 'csv'}}]},
    }


@tagged('post_install', '-at_install')
class TestEagleIot(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ICP = cls.env['ir.config_parameter'].sudo()
        ICP.set_param('KSW_eagle_iot.email', 'x@y.z')
        ICP.set_param('KSW_eagle_iot.password', 'secret')
        ICP.set_param('KSW_eagle_iot.short_name', 'demo')
        ICP.set_param('KSW_eagle_iot.token', '')
        ICP.set_param('KSW_eagle_iot.auth_mode', 'login')
        # Start from empty mirror tables whatever the database already synced
        # (rolled back with the test transaction).
        for model in ('ksw.eagle.asset.sensor', 'ksw.eagle.device', 'ksw.eagle.geofence', 'ksw.eagle.asset',
                      'ksw.eagle.driver', 'ksw.eagle.category', 'ksw.eagle.site', 'ksw.eagle.trailer',
                      'ksw.eagle.fuel.type', 'ksw.eagle.report', 'ksw.eagle.report.schedule'):
            cls.env[model].with_context(active_test=False).search([]).unlink()
        cls.Api = cls.env['ksw.eagle.api']
        cls.user = new_test_user(cls.env, login='eagle_user', groups='KSW_eagle_iot.group_eagle_user')
        cls.manager = new_test_user(cls.env, login='eagle_manager', groups='KSW_eagle_iot.group_eagle_manager')
        cls.outsider = new_test_user(cls.env, login='eagle_none', groups='base.group_user')

    def _fake(self, **kw):
        fake = FakeEagle(routes(**kw))
        _LIVE_CACHE.clear()   # the live fleet is cached per database for 20 s
        p = patch(API)
        mocked = p.start()
        self.addCleanup(p.stop)
        mocked.post.side_effect = fake.post
        mocked.request.side_effect = fake.request
        import requests
        mocked.RequestException = requests.RequestException
        return fake

    # -- status ---------------------------------------------------------
    def test_status_stale_moving_is_offline(self):
        Asset = self.env['ksw.eagle.asset']
        fresh = {'moving': True, 'communicated_3_hours': True}
        stale = {'moving': True, 'communicated_3_hours': False}
        self.assertEqual(Asset._derive_status(fresh, NOW_MS, NOW_MS), 'moving')
        self.assertEqual(Asset._derive_status(stale, NOW_MS - 7 * 24 * HOUR, NOW_MS), 'offline')
        self.assertEqual(Asset._derive_status({'never_communicated': True}, None, NOW_MS), 'never')
        self.assertEqual(Asset._derive_status({}, None, NOW_MS), 'never')
        self.assertEqual(Asset._derive_status({}, NOW_MS - 5 * HOUR, NOW_MS), 'offline')
        self.assertEqual(Asset._derive_status({}, NOW_MS - 1 * HOUR, NOW_MS), 'unknown')

    def test_never_means_no_position_ever(self):
        from odoo.addons.KSW_eagle_iot.models.eagle_asset import last_comm_ms, last_log_ms
        Asset = self.env['ksw.eagle.asset']
        # Talked to the server in 2024 but never sent a position: Eagle counts it as never.
        handshake_only = ({'lastCommunication': None}, {'last_communication_utc': '2024-09-16 12:43:00'})
        self.assertIsNone(last_log_ms(*handshake_only))
        self.assertEqual(last_comm_ms(*handshake_only), 1726490580000, 'The contact time is still shown.')
        self.assertEqual(Asset._derive_status({}, last_log_ms(*handshake_only), NOW_MS), 'never')
        # A position log only in the inventory list still counts.
        logged = ({}, {'last_log_utc': '2024-09-16 12:43:00'})
        self.assertEqual(Asset._derive_status({}, last_log_ms(*logged), NOW_MS), 'offline')
        self.assertEqual(last_log_ms({'lastCommunication': '1000'}, {}), 1000)

    # -- client -----------------------------------------------------------
    def test_token_cached_and_renewed_on_401(self):
        fake = self._fake()
        self.Api._fetch_all('/sites/read')
        self.Api._fetch_all('/sites/read')
        self.assertEqual(fake.logins, 1, 'The token must be reused until it nears expiry.')
        fake.expire_next = True
        self.Api._fetch_all('/sites/read')
        self.assertEqual(fake.logins, 2, 'A 401 must trigger one fresh login and a retry.')

    def test_paging_uses_headers_and_falls_back(self):
        fake = self._fake()
        self.Api._fetch_all('/sites/read')
        _m, _p, headers, _q = fake.calls[-1]
        self.assertEqual((headers.get('x-page'), headers.get('x-size')), ('-1', '-1'))
        rows = self.Api._fetch_all('/v2/reports/history')
        self.assertEqual(len(rows), 1)
        self.assertEqual(fake.calls[-1][2].get('x-page'), '1', 'Rejected -1 must fall back to numbered pages.')

    def test_not_configured(self):
        self.env['ir.config_parameter'].sudo().set_param('KSW_eagle_iot.password', '')
        self._fake()
        with self.assertRaises(UserError):
            self.Api._get('/sites/read')

    # -- sync -------------------------------------------------------------
    def test_full_sync(self):
        self._fake()
        result = self.Api._sync_all()
        self.assertFalse(result['errors'], result['message'])
        Asset = self.env['ksw.eagle.asset'].with_context(active_test=False)
        self.assertEqual(Asset.search_count([]), 3, 'Coordinates-only ids are removed assets and must be ignored.')
        truck = Asset.search([('eagle_id', '=', 1)])
        self.assertEqual(truck.status, 'moving')
        self.assertEqual(truck.plate_num, '1234 ABC')
        self.assertEqual(truck.site_id.name, 'HQ')
        self.assertEqual(truck.category_id.name, 'Heavy')
        self.assertEqual(truck.driver_id.name, 'Ahmad')
        self.assertTrue(truck.ignition)
        self.assertEqual(truck.location_name, 'Dammam')
        self.assertEqual(str(truck.installation_date), '2025-01-02')
        car = Asset.search([('eagle_id', '=', 2)])
        self.assertEqual(car.status, 'offline')
        self.assertEqual(car.driver_name, 'Vaseem')
        self.assertFalse(car.driver_id, 'An old iButton read must not link another employee as the driver.')
        self.assertEqual(Asset.search([('eagle_id', '=', 3)]).status, 'never')
        self.assertEqual(self.env['ksw.eagle.device'].search([]).asset_id, truck)
        self.assertEqual(self.env['ksw.eagle.category'].search([]).mileage_alert_km, 5000)
        yard = self.env['ksw.eagle.geofence'].search([('eagle_id', '=', 7)])
        self.assertEqual(yard.asset_ids, truck)
        self.assertEqual(yard._map_shape(), {'type': 'circle', 'center': [26.4, 50.1], 'radius': 150.0})
        route = self.env['ksw.eagle.geofence'].search([('eagle_id', '=', 8)])
        self.assertEqual(route._map_shape()['points'], [[1.0, 1.0], [2.0, 2.0]], 'Index-keyed points must be ordered.')
        report = self.env['ksw.eagle.report'].search([])
        self.assertEqual(report.report_label, 'Mileage')
        self.assertTrue(report.ready)
        self.assertEqual(self.env['ksw.eagle.report.schedule'].search([]).asset_count, 2)
        self.assertEqual(self.env['ksw.eagle.fuel.type'].search([]).fuel_price, 1.66)

    def test_resync_updates_and_archives(self):
        self._fake()
        self.Api._sync_all()
        fake = self._fake(assets_summary=[{'assetId': 1, 'reference': 'Truck 1 renamed', 'lastCommunication': str(NOW_MS)}])
        read = fake.routes['/assets/read']['records']
        fake.routes['/assets/read']['records'] = [r for r in read if r['id'] == '1']
        self.Api._sync_all()
        Asset = self.env['ksw.eagle.asset'].with_context(active_test=False)
        self.assertEqual(Asset.search_count([]), 3, 'Re-sync must update, never duplicate.')
        self.assertEqual(Asset.search([('eagle_id', '=', 1)]).name, 'Truck 1 renamed')
        self.assertFalse(Asset.search([('eagle_id', '=', 2)]).active, 'An asset gone from Eagle is archived.')

    def test_one_failing_step_does_not_stop_the_rest(self):
        fake = self._fake()
        del fake.routes['/geofences/read']
        result = self.Api._sync_all()
        self.assertTrue(any('geofences' in e for e in result['errors']))
        self.assertTrue(self.env['ksw.eagle.report'].search_count([]))

    # -- trips ------------------------------------------------------------
    def test_trip_segmentation(self):
        def pt(minute, spd, km=0.0):
            return {'t': '2026-11-20T08:%02d:00Z' % minute, 'lat': 26.0, 'lng': 50.0, 'spd': spd, 'km': km,
                    'addr': 'A%d' % minute, 'drv': 'Ahmad'}
        points = (
            [pt(0, 0)] + [pt(m, 40, 0.6) for m in range(1, 6)]       # trip 1: 3 km
            + [pt(m, 0) for m in range(6, 12)]                          # 6 min standing: ends trip 1
            + [pt(12, 5, 0.05), pt(13, 0)]                              # 50 m manoeuvre: not a trip
            + [pt(m, 0) for m in range(14, 20)]
            + [pt(m, 60, 1.0) for m in range(20, 24)]                   # trip 2: 3 km after first point
        )
        trips, stops = self.Api._segment_trips(points)
        self.assertEqual(len(trips), 2)
        self.assertAlmostEqual(trips[0]['distance_km'], 2.4)   # first moving point carries no distance
        self.assertEqual(trips[0]['max_speed'], 40)
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]['duration_s'], 15 * 60)

    # -- access -----------------------------------------------------------
    def test_rpc_methods_need_the_group(self):
        self._fake()
        with self.assertRaises(AccessError):
            self.Api.with_user(self.outsider).get_capabilities()
        with self.assertRaises(AccessError):
            self.Api.with_user(self.user).get_capabilities()   # integration tooling: managers only
        self.assertTrue(self.Api.with_user(self.manager).get_capabilities()['items'])
        with self.assertRaises(AccessError):
            self.Api.with_user(self.user).action_sync_all()
        res = self.Api.with_user(self.manager).action_sync_all()
        self.assertEqual(res['params']['type'], 'success')

    def test_users_cannot_edit_mirrored_records(self):
        self._fake()
        self.Api._sync_all()
        asset = self.env['ksw.eagle.asset'].with_user(self.manager).search([], limit=1)
        self.assertTrue(asset)
        with self.assertRaises(AccessError):
            asset.write({'name': 'hacked'})

    def test_admin_is_eagle_manager(self):
        self.assertTrue(self.env.ref('base.user_admin').has_group('KSW_eagle_iot.group_eagle_manager'))

    def test_settings_change_drops_token(self):
        self.env['ir.config_parameter'].sudo().set_param('KSW_eagle_iot.token', 'old')
        settings = self.env['res.config.settings'].create({'eagle_short_name': 'other'})
        settings.set_values()
        self.assertFalse(self.env['ir.config_parameter'].sudo().get_param('KSW_eagle_iot.token'))


def ext_routes():
    def feat(aid, name, lat, lng, status, last_log, **props):
        p = {'asset_id': aid, 'asset_name': name, 'plate_num': props.pop('plate', ''), 'asset_class': 'Truck',
             'driver_name': props.pop('driver', 'NO DRIVER'), 'site_name': 'Dammam', 'category_name': 'Isuzu',
             'odometer_reading': 367416.65, 'last_communication': str(last_log), 'last_log': str(last_log),
             'location_name': 'Al Khobar', 'asset_status': status,
             'spd': {'val': 42}, 'ign': {'val': 1, 'dv': 'Ignition On'}, 'agl': {'dv': 'NNW'},
             'exbtv': {'val': '28.22'}}
        p.update(props)
        # Eagle sends [lat, lng], not the GeoJSON [lng, lat].
        return {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [lat, lng]}, 'properties': p}

    fresh = {'moving': True, 'idle': False, 'stopped': False, 'communicated_3_hours': True, 'never_communicated': False}
    stale = {'moving': True, 'idle': False, 'stopped': False, 'communicated_3_hours': False, 'never_communicated': False}

    def history(method, path, headers, params, body):
        if 'asset_id' not in (body or {}):
            return FakeResponse({'code': 400, 'message': 'a vehicle filter is expected in tests'}, 400)
        t0 = body['from']
        pts = [{'lat': {'val': 26.0}, 'lng': {'val': 50.0 + i * 0.01}, 'spd': {'val': 40}, 'ign': {'val': 1},
                'agl': {'dv': 'E'}, 'information': '"Periodic"', 'location_name': 'Road',
                'driver_name': 'Hassam', 'last_log': str(t0 + i * 60000)} for i in range(6)]
        return FakeResponse(wrap([{'assetInfo': {'asset_id': body['asset_id'], 'asset_name': 'IS308',
                                                 'asset_class': 'Truck', 'site_name': 'Dammam'},
                                   'geoLocations': pts}]))

    return {
        # Since 2026-12-17: every vehicle, asset_id as a string, an enabled flag.
        '/external/asset/read': {'records': [
            {'asset_id': '66', 'enabled': True, 'reference': 'IS308', 'plate_type': 'Public Transport',
             'plate_num': '3809HRA'},
            {'asset_id': '77', 'enabled': True, 'reference': 'T197 renamed on Eagle', 'plate_num': '8823 RXA'},
            {'asset_id': '88', 'enabled': False, 'reference': 'IS257 - (DISABLED 20-OCT-25)'},
        ], 'totalRecords': '3'},
        '/external/tracking/geo': {'type': 'FeatureCollection', 'features': [
            feat(66, 'IS308', 26.27559, 50.1960666, fresh, NOW_MS - 60000, plate='3809HRA', driver='Hassam Uddin Hamdi'),
            feat(77, 'T197', 24.7, 46.7, stale, NOW_MS - 9 * 24 * HOUR),
            feat(88, 'IS257 - (DISABLED 20-OCT-25)', 25.0, 45.0, stale, NOW_MS - 90 * 24 * HOUR),
        ]},
        '/external/driver/read': {'records': [{'driver_name': 'Hassam Uddin Hamdi', 'driver_code': '2248132108',
                                               'driver_mobile': '966544227037', 'iqama_number': ''}],
                                  'totalRecords': '1'},
        '/external/reports/history': lambda m, p, h, q, b: (
            FakeResponse({'code': 400, 'message': 'invalid input syntax for type bigint'}, 400)
            if h.get('x-page') == '-1' else FakeResponse(wrap({'count': '1', 'data': [
                {'id': '27', 'report_name': 'activity_report', 'from': '1796677200000', 'to': '1796740889000',
                 'uploaded': True, 'report_download_url': 'https://x/f', 'dtc': '2026-12-08T14:43:36.709Z'}]}))),
        '/external/asset/details': {'id': 66, 'name': 'IS308', 'vehicle': {'plateNum': '3809HRA'}, 'driver': {},
                                    'sensors': {'ign': {'dl': 'Ignition', 'dv': 'Ignition On', 'ts': NOW_MS}}},
        '/external/tracking/history': history,
        # The user-login endpoints answer 403 to the key.
        '/assets/read': lambda m, p, h, q, b: FakeResponse({'statusCode': 403, 'message': 'Authorization header is missing.'}, 403),
    }


@tagged('post_install', '-at_install')
class TestEagleApiKey(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ICP = cls.env['ir.config_parameter'].sudo()
        ICP.set_param('KSW_eagle_iot.auth_mode', 'api_key')
        ICP.set_param('KSW_eagle_iot.api_key', 'test-key')
        for model in ('ksw.eagle.asset.sensor', 'ksw.eagle.device', 'ksw.eagle.geofence', 'ksw.eagle.asset',
                      'ksw.eagle.driver', 'ksw.eagle.category', 'ksw.eagle.site', 'ksw.eagle.report'):
            cls.env[model].with_context(active_test=False).search([]).unlink()
        cls.Api = cls.env['ksw.eagle.api']
        cls.user = new_test_user(cls.env, login='eagle_key_user', groups='KSW_eagle_iot.group_eagle_user')

    def _fake(self):
        fake = FakeEagle(ext_routes())
        _LIVE_CACHE.clear()   # the live fleet is cached per database for 20 s
        p = patch(API)
        mocked = p.start()
        self.addCleanup(p.stop)
        mocked.post.side_effect = fake.post
        mocked.request.side_effect = fake.request
        import requests
        mocked.RequestException = requests.RequestException
        return fake

    def test_second_sync_skips_while_one_runs(self):
        """Cron, Sync Now and Refresh from Eagle never upsert at the same time
        (both would create the same new eagle_id and one dies on the constraint)."""
        self._fake()
        Asset = self.env['ksw.eagle.asset'].with_context(active_test=False)
        with self.env.registry.cursor() as other:
            other.execute('SELECT pg_try_advisory_xact_lock(%s)', [SYNC_LOCK])
            result = self.Api._sync_all()
        self.assertTrue(result.get('skipped'))
        self.assertFalse(Asset.search_count([]), 'Nothing upserted while the other sync held the lock.')
        self.assertFalse(self.Api._sync_all().get('skipped'), 'The lock ends with the other transaction.')
        self.assertTrue(Asset.search_count([]))

    def test_key_header_and_no_login(self):
        fake = self._fake()
        self.Api._sync_all()
        self.assertEqual(fake.logins, 0, 'The API key never logs in.')
        self.assertTrue(fake.calls)
        for _m, path, headers, _q in fake.calls:
            self.assertEqual(headers.get('x-api-key'), 'test-key')
            self.assertNotIn('Authorization', headers)
            self.assertTrue(path.startswith('/external/'), path)

    def test_sync(self):
        self._fake()
        result = self.Api._sync_all()
        self.assertFalse(result['errors'], result['message'])
        Asset = self.env['ksw.eagle.asset'].with_context(active_test=False)
        truck = Asset.search([('eagle_id', '=', 66)])
        self.assertAlmostEqual(truck.latitude, 26.27559, msg='[lat, lng] order honoured')
        self.assertAlmostEqual(truck.longitude, 50.1960666)
        self.assertEqual(truck.status, 'moving')
        self.assertTrue(truck.enabled)
        self.assertEqual(truck.plate_num, '3809HRA')
        self.assertEqual(truck.site_id.name, 'Dammam')
        self.assertEqual(truck.category_id.name, 'Isuzu')
        self.assertEqual(truck.driver_id.driver_code, '2248132108')
        self.assertEqual(truck.odometer_km, 367416.65)
        self.assertIn('Public Transport', truck.description)
        self.assertEqual(Asset.search([('eagle_id', '=', 77)]).status, 'offline')
        self.assertFalse(Asset.search([('eagle_id', '=', 88)]).enabled, 'enabled=false on Eagle: disabled.')
        self.assertTrue(Asset.search([('eagle_id', '=', 77)]).enabled, 'Joined on asset_id, not on the name.')
        self.assertEqual(self.env['ksw.eagle.report'].search([]).report_label, 'Activity')

    def test_coordinates_either_order(self):
        from odoo.addons.KSW_eagle_iot.models.eagle_external import geo_latlng
        self.assertEqual(geo_latlng({'coordinates': [26.4, 50.1]}), (26.4, 50.1))
        self.assertEqual(geo_latlng({'coordinates': [50.1, 26.4]}), (26.4, 50.1), 'Standard GeoJSON too.')
        self.assertEqual(geo_latlng({'coordinates': [0, 0]}), (None, None))
        self.assertEqual(geo_latlng(None), (None, None))

    def test_live_fleet_and_detail(self):
        self._fake()
        self.Api._sync_all()
        Api = self.Api.with_user(self.user)
        live = Api.get_live_fleet()
        self.assertEqual({f['id'] for f in live['fleet']}, {66, 77}, 'Disabled trackers stay off the map.')
        self.assertEqual(live['stats']['last3hCommunicated'], 1)
        self.assertEqual(live['counts'], {'moving': 1, 'offline': 1})
        detail = Api.get_asset_detail(66)
        self.assertEqual(detail['sensors'][0]['label'], 'Ignition')
        meta = Api.get_dashboard_meta()
        self.assertTrue(meta['key_mode'])
        self.assertEqual({a['eagle_id'] for a in meta['assets']}, {66, 77})

    def test_trip_history(self):
        self._fake()
        Api = self.Api.with_user(self.user)
        h = Api.get_trip_history(66, '2026-12-15T05:00:00.000Z', '2026-12-15T06:00:00.000Z')
        self.assertEqual(h['totals']['points'], 6)
        self.assertEqual(h['points'][0]['t'], '2026-12-15T05:00:00Z')
        self.assertAlmostEqual(h['totals']['distance_km'], 5.0, delta=0.1, msg='Computed from the points.')
        self.assertEqual(h['asset']['name'], 'IS308')
        self.assertEqual(h['points'][0]['info'], 'Periodic')
        with self.assertRaises(UserError):
            Api.get_trip_history(66, '2026-12-01T00:00:00.000Z', '2026-12-15T00:00:00.000Z')   # over 7 days

    def test_login_only_features(self):
        self._fake()
        with self.assertRaises(UserError):
            self.Api.with_user(self.user).get_fuel_overview('2026-12-01T00:00:00Z', '2026-12-15T00:00:00Z')
        caps = self.Api.get_capabilities()
        self.assertTrue(all(c['path'].startswith('/external') for c in caps['items']))
        self.assertTrue(self.Api.check_capability('k_geo')['ok'])
        hidden = self.env.ref('KSW_eagle_iot.menu_ksw_eagle_geofences')
        self.assertIn(hidden.id, self.env['ir.ui.menu']._load_menus_blacklist())

    def test_inventory_without_ids_falls_back_to_names(self):
        """The shape before 2026-12-17: only enabled vehicles, no asset_id."""
        fake = self._fake()
        fake.routes['/external/asset/read'] = {'records': [{'reference': 'IS308'}, {'reference': 'T197'}]}
        self.Api._sync_all()
        Asset = self.env['ksw.eagle.asset'].with_context(active_test=False)
        self.assertTrue(Asset.search([('eagle_id', '=', 66)]).enabled)
        self.assertFalse(Asset.search([('eagle_id', '=', 88)]).enabled)

    # -- daily vehicle records, sync log, shared live read ----------------------

    def test_day_stats_split_driving_idle_stopped(self):
        def pt(minute, spd, ign, odo=None, drv='Hassam'):
            return {'t': '2026-12-19T%02d:%02d:00Z' % (6 + minute // 60, minute % 60), 'spd': spd, 'ign': ign,
                    'km': 0.5 if spd else 0.0, 'odo': odo, 'drv': drv}
        points = [pt(0, 0, False, 1000.0), pt(10, 50, True, 1000.0), pt(40, 0, True, 1025.0),
                  pt(50, 0, False, 1025.0), pt(140, 0, False, 1025.0, 'NO DRIVER')]   # 90 min silent gap
        trips = [{'max_speed': 130.0, 'start': '2026-12-19T06:10:00Z', 'end': '2026-12-19T06:20:00Z'}]
        stats = day_stats(points, trips)
        self.assertEqual(stats['distance_km'], 25.0, 'odometer delta, not the GPS hops')
        self.assertAlmostEqual(stats['driving_hours'], 0.5, places=3)
        self.assertAlmostEqual(stats['idle_hours'], 10 / 60, places=3)
        self.assertAlmostEqual(stats['stopped_hours'], 10 / 60, places=3, msg='the silent 90 min count nowhere')
        self.assertEqual(stats['overspeed_count'], 1)
        self.assertEqual(stats['drivers'], 'Hassam')
        self.assertEqual(stats['first_move'], datetime(2026, 12, 19, 6, 10))

    def test_odometer_reset_falls_back_to_gps(self):
        points = [{'t': '2026-12-19T06:00:00Z', 'spd': 40, 'ign': True, 'km': 0.0, 'odo': 999990.0},
                  {'t': '2026-12-19T06:05:00Z', 'spd': 40, 'ign': True, 'km': 3.0, 'odo': 4.0}]
        self.assertEqual(day_stats(points, [])['distance_km'], 3.0)

    def test_nightly_build_once_per_day(self):
        self._fake()
        self.Api._sync_all()
        Day = self.env['ksw.eagle.asset.day']
        built = self.Api._build_missing_days(back=2)
        enabled = self.env['ksw.eagle.asset'].search_count([('enabled', '=', True)])
        self.assertEqual(built, 2 * enabled)
        truck = Day.search([('asset_id.eagle_id', '=', 66)], limit=1)
        self.assertEqual(truck.trip_count, 1)
        self.assertGreater(truck.distance_km, 4)
        self.assertTrue(truck.used)
        self.assertIn(str(built), self.env['ksw.eagle.sync.log']._last('days').message)
        self.assertEqual(self.Api._build_missing_days(back=2), 0, 'built days are not read again')
        self.assertEqual(Day.search_count([]), 2 * enabled)

    def test_day_screen_for_a_user(self):
        self._fake()
        self.Api._sync_all()
        day = self.Api.with_user(self.user).get_day(66, False)
        self.assertTrue(day['today'])
        self.assertEqual(day['stats']['trip_count'], len(day['trips']))
        self.assertTrue(day['points'])
        with self.assertRaises(UserError):
            self.Api.with_user(self.user).get_day(66, '2099-01-01')

    def test_sync_writes_the_log_not_parameters(self):
        self._fake()
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('KSW_eagle_iot.last_sync', False)
        result = self.Api._sync_all()
        self.assertEqual(result['log'], self.env['ksw.eagle.sync.log']._last())
        self.assertFalse(ICP.get_param('KSW_eagle_iot.last_sync'))
        self.assertTrue(self.Api.with_user(self.user).get_dashboard_meta()['last_sync'])

    def test_live_fleet_read_is_shared(self):
        fake = self._fake()
        self.Api.with_user(self.user).get_live_fleet()
        self.Api.get_live_fleet()
        geo_calls = [c for c in fake.calls if c[1] == '/external/tracking/geo']
        self.assertEqual(len(geo_calls), 1, 'a second map within 20 s reuses the first read')

    def test_day_segments_cover_the_day(self):
        def pt(minute, spd, ign, km=0.0):
            return {'t': '2026-12-19T%02d:%02d:00Z' % (6 + minute // 60, minute % 60), 'spd': spd, 'ign': ign, 'km': km}
        points = [pt(0, 50, True), pt(10, 50, True, 8.0), pt(20, 0, True, 1.0), pt(30, 0, False), pt(50, 0, False),
                  pt(120, 0, False)]   # 50 -> 120: silent for 70 min
        segs = day_segments(points, datetime(2026, 12, 19, 0, 0), datetime(2026, 12, 20, 0, 0))
        self.assertEqual([s['state'] for s in segs], ['silent', 'moving', 'idle', 'stopped', 'silent'])
        self.assertEqual(segs[1]['start'], '2026-12-19T06:00:00Z')
        self.assertEqual(segs[1]['km'], 9.0, 'merged moving intervals add their km')
        self.assertEqual(segs[-1]['end'], '2026-12-20T00:00:00Z')
        self.assertEqual(sum(s['duration_s'] for s in segs), 24 * 3600, 'the strip covers the whole day')
        self.assertEqual(day_segments([], datetime(2026, 12, 19), datetime(2026, 12, 20))[0]['state'], 'silent')

    def test_status_since_from_eagle_motion_times(self):
        motion = {'lastMoving': '1797737657000', 'lastStop': '1797700000000', 'lastIdle': None}
        self.assertEqual(status_since('stopped', motion, None), datetime(2026, 12, 19, 17, 6, 40))
        self.assertFalse(status_since('idle', motion, None))
        self.assertEqual(status_since('offline', motion, 1797737657000), datetime(2026, 12, 20, 3, 34, 17))

    # -- driving behaviour on the daily record ------------------------------------
    def test_day_stats_measure_behaviour(self):
        def pt(minute, spd, km=0.0, harsh=None):
            return {'t': '2026-12-19T%02d:%02d:00Z' % (6 + minute // 60, minute % 60), 'spd': spd, 'ign': True,
                    'km': km, 'odo': None, 'harsh': harsh}
        points = [pt(0, 95), pt(10, 125, 16.0, harsh=2), pt(20, 60, 20.0, harsh=1), pt(30, 60, 10.0, harsh=3),
                  pt(40, 0, 10.0)]
        stats = day_stats(points, [])
        self.assertEqual(stats['over_limit_km'], 36.0, 'hops after a fix over 90 km/h')
        self.assertEqual(stats['over_severe_km'], 20.0, 'hop after the fix over 120 km/h')
        self.assertEqual((stats['harsh_accel_count'], stats['harsh_brake_count'], stats['harsh_corner_count']),
                         (1, 1, 1))
        self.assertFalse(stats['harsh_unreliable'])
        noisy = [pt(i, 50, 0.1, harsh=1) for i in range(0, 300, 1)]
        self.assertTrue(day_stats(noisy, [])['harsh_unreliable'], 'hundreds per 100 km is a tracker set wrong')

    def test_drive_stretches_need_a_real_rest(self):
        def trip(h0, m0, h1, m1):
            return {'start': '2026-12-19T%02d:%02d:00Z' % (h0, m0), 'end': '2026-12-19T%02d:%02d:00Z' % (h1, m1)}
        # 02:00-04:00, 10 min stop, 04:10-06:50: one stretch of 4 h 40 driving (the stop is not driving);
        # then a 40 min rest and 07:30-09:00.
        trips = [trip(2, 0, 4, 0), trip(4, 10, 6, 50), trip(7, 30, 9, 0)]
        count, longest = drive_stretches(trips)
        self.assertEqual(count, 1)
        self.assertEqual(longest, (4 * 60 + 40) * 60)
        # 4 h 20 driving with a 10 min stop in it: 4 h 30 on the clock, under the limit.
        self.assertEqual(drive_stretches([trip(2, 0, 4, 0), trip(4, 10, 6, 30)])[0], 0)

    def test_harsh_counts_only_on_trackers_that_report_them(self):
        self._fake()
        self.Api._sync_all()
        asset = self.env['ksw.eagle.asset'].search([('eagle_id', '=', 66)])
        quiet = dict(day_stats([], []))
        self.assertFalse(self.Api._day_vals(asset, datetime(2026, 12, 18).date(), quiet)['harsh_measured'],
                         'no harsh event ever seen: not measured, not "perfect"')
        loud = dict(quiet, harsh_brake_count=3)
        self.assertTrue(self.Api._day_vals(asset, datetime(2026, 12, 19).date(), loud)['harsh_measured'])
        self.env['ksw.eagle.asset.day'].create(self.Api._day_vals(asset, datetime(2026, 12, 19).date(), loud))
        self.assertTrue(self.Api._day_vals(asset, datetime(2026, 12, 20).date(), quiet)['harsh_measured'],
                        'once the tracker reports them, a day without any is careful driving')
        self.assertFalse(self.Api._day_vals(asset, datetime(2026, 12, 18).date(), quiet)['harsh_measured'],
                         'a day before the tracker first reported them stays unmeasured')
        noisy = dict(quiet, harsh_brake_count=900, harsh_unreliable=True)
        self.assertFalse(self.Api._day_vals(asset, datetime(2026, 12, 21).date(), noisy)['harsh_measured'])
