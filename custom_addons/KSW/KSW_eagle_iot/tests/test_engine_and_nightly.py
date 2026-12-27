from datetime import datetime
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.KSW_eagle_iot.models import eagle_day
from odoo.addons.KSW_eagle_iot.models.eagle_api import EagleApiError
from odoo.addons.KSW_eagle_iot.models.eagle_engine import engine_vals, has_engine_data

T0 = 1798347903000   # T147, 27 Dec 2026 05:05:03 UTC


def detail(ts=T0, **over):
    """The answer Eagle gave for T147 (sensors cut to the ones that matter)."""
    sensors = {
        'ign': {'dl': 'Ignition', 'dv': 'Ignition Off', 'val': 0, 'ts': ts},
        'fllvlp': {'dl': 'Fuel level Percentage', 'dv': '85 %', 'val': 85, 'unit': '%', 'ts': ts},
        'egr': {'dl': 'Engine RPM', 'dv': '0 rpm', 'val': 0, 'unit': 'rpm', 'ts': ts},
        'egntmp': {'dl': 'Engine Temperature', 'dv': '84.00 °C', 'val': '84.00', 'unit': '°C', 'ts': ts},
        'drs': {'dl': 'Door Status', 'dv': 'all doors closed', 'val': 0, 'ts': ts},
    }
    for key, val in over.items():
        if val is None:
            sensors.pop(key)
        else:
            sensors[key] = dict(sensors[key], val=val)
    return {'id': 181, 'vehicle': {'lastLocation': 'An Nabiah'}, 'odometerReading': 932437.99, 'sensors': sensors}


class EngineCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ICP = cls.env['ir.config_parameter'].sudo()
        ICP.set_param('KSW_eagle_iot.auth_mode', 'api_key')
        ICP.set_param('KSW_eagle_iot.api_key', 'test-key')
        cls.env['ksw.eagle.asset'].with_context(active_test=False).search([]).unlink()
        cls.Api = cls.env['ksw.eagle.api']
        cls.ApiClass = type(cls.Api)
        cls.truck = cls.env['ksw.eagle.asset'].create({'eagle_id': 181, 'name': '147 CANBUS', 'enabled': True})
        cls.Reading = cls.env['ksw.eagle.engine.reading']


@tagged('post_install', '-at_install')
class TestEngineReadings(EngineCase):

    def test_values_from_eagle(self):
        vals = engine_vals(detail()['sensors'])
        self.assertEqual(vals['reading_time'], datetime(2026, 12, 27, 5, 5, 3))
        self.assertEqual((vals['fuel_level'], vals['engine_temp'], vals['engine_rpm']), (85.0, 84.0, 0))
        self.assertFalse(vals['doors_open'])
        self.assertTrue(engine_vals(detail(drs=256)['sensors'])['doors_open'])

    def test_other_trackers_have_no_engine_data(self):
        self.assertIsNone(engine_vals({'ign': {'val': 1, 'ts': T0}, 'exbtv': {'val': '27.9', 'ts': T0}}))
        self.assertIsNone(engine_vals(None))
        # The fleet feed marks a new installation although it has no diesel level.
        self.assertTrue(has_engine_data({'drs': {'val': 0}, 'egntmp': {'val': '84.00'}}))
        self.assertFalse(has_engine_data({'exbtv': {'val': '27.9'}, 'drs': None}))

    def test_empty_tank_is_not_the_same_as_not_measured(self):
        empty = engine_vals(detail(fllvlp=0)['sensors'])
        self.assertTrue(empty['fuel_measured'])
        self.assertEqual(empty['fuel_level'], 0)
        self.assertFalse(engine_vals(detail(fllvlp=None)['sensors'])['fuel_measured'])

    def test_history_and_latest_values(self):
        self.assertTrue(self.Api._record_engine(self.truck, detail()))
        self.assertFalse(self.Api._record_engine(self.truck, detail()), 'A parked truck repeats its last reading.')
        self.assertTrue(self.Api._record_engine(self.truck, detail(ts=T0 + 1800000, fllvlp=80, egr=1200)))
        self.assertTrue(self.Api._record_engine(self.truck, detail(ts=T0 + 3600000, fllvlp=100)))
        rows = self.Reading.search([('asset_id', '=', self.truck.id)], order='reading_time')
        self.assertEqual(rows.mapped('fuel_level'), [85, 80, 100])
        self.assertEqual(rows.mapped('fuel_change'), [0, -5, 20])
        self.assertEqual(rows[0].location_name, 'An Nabiah')
        self.assertTrue(self.truck.engine_data)
        self.assertEqual(self.truck.fuel_level, 100)
        self.assertNotIn(',', rows[0].display_name, 'a title, not model,id')

    def test_reading_loaded_from_elsewhere_does_not_stop_the_job(self):
        self.truck.engine_data = True
        self.Reading.create({'asset_id': self.truck.id, 'reading_time': datetime(2026, 12, 27, 5, 5, 3),
                             'fuel_measured': True, 'fuel_level': 85})
        with patch.object(self.ApiClass, '_read_detail', autospec=True, return_value=detail()):
            self.Api._cron_engine()
        self.assertEqual(self.Reading.search_count([('asset_id', '=', self.truck.id)]), 1)
        self.assertEqual((self.truck.fuel_level, self.truck.engine_read_on), (85, datetime(2026, 12, 27, 5, 5, 3)))

    def test_position_without_a_fix_is_not_a_trip(self):
        """T147, 26 Dec 2026: one 0,0 position during the installation made 12,366 km."""
        def point(minute, lat, lng, odo):
            return {'lat': {'val': lat}, 'lng': {'val': lng}, 'spd': {'val': 0}, 'ign': {'val': 1},
                    'tlodm': {'val': odo}, 'last_log': str(T0 + minute * 60000)}
        reply = [{'assetInfo': {'asset_id': 181}, 'geoLocations': [
            point(0, 26.4627, 50.0115, '761511.13'), point(1, 0, 0, '0.00'), point(2, 26.4628, 50.0116, '932217.17')]}]
        with patch.object(self.ApiClass, '_post', autospec=True, return_value=reply):
            points, _info = self.Api._ext_history_points(181, datetime(2026, 12, 26), datetime(2026, 12, 27))
        self.assertEqual(len(points), 2)
        self.assertLess(eagle_day.day_stats(points, [])['distance_km'], 1)

    def test_sync_reads_only_known_trackers(self):
        other = self.env['ksw.eagle.asset'].create({'eagle_id': 5, 'name': 'Plain', 'enabled': True})
        self.truck.engine_data = True
        with patch.object(self.ApiClass, '_read_detail', autospec=True, return_value=detail()) as read:
            self.assertEqual(self.Api._sync_engine(), 1)
        self.assertEqual([c.args[1] for c in read.call_args_list], [181])
        self.assertFalse(other.engine_data)

    def test_removed_sensor_keeps_its_history(self):
        self.Api._record_engine(self.truck, detail())
        self.Api._record_engine(self.truck, {'sensors': {'ign': {'val': 1, 'ts': T0}}})
        self.assertFalse(self.truck.engine_data)
        self.assertEqual(self.Reading.search_count([('asset_id', '=', self.truck.id)]), 1)

    def test_one_tracker_failing_does_not_stop_the_others(self):
        self.truck.engine_data = True
        self.env['ksw.eagle.asset'].create({'eagle_id': 5, 'name': 'Broken', 'enabled': True, 'engine_data': True})

        def read(api, eagle_id):
            if eagle_id == 5:
                raise EagleApiError('down')
            return detail()
        with patch.object(self.ApiClass, '_read_detail', autospec=True, side_effect=read):
            self.assertEqual(self.Api._sync_engine(), 1)

    def test_button_reads_and_stores(self):
        user = new_test_user(self.env, login='eagle_engine_user', groups='KSW_eagle_iot.group_eagle_user')
        with patch.object(self.ApiClass, '_read_detail', autospec=True, return_value=detail()):
            self.truck.with_user(user).action_refresh_sensors()
        self.assertEqual(self.truck.fuel_level, 85)
        self.assertIn('fllvlp', self.truck.sensor_ids.mapped('code'))
        row = self.Reading.with_user(user).search([('asset_id', '=', self.truck.id)])
        self.assertEqual(len(row), 1)
        with self.assertRaises(AccessError):
            row.write({'fuel_level': 10})


@tagged('post_install', '-at_install')
class TestNightlyJob(EngineCase):
    """The nightly job must tell Odoo what is left, or Odoo stops it after one 10-second call."""

    def setUp(self):
        super().setUp()
        self.env['ksw.eagle.asset'].create([
            {'eagle_id': 1000 + i, 'name': 'Truck %s' % i, 'enabled': True} for i in range(3)])
        self.progress = []
        self.time_left = 0.0     # as in production: the budget is gone after the first record

        def commit_progress(cron, processed=0, *, remaining=None, deactivate=False):
            before = self.progress[-1] if self.progress else 0
            self.progress.append(max(before - processed, 0) if remaining is None else remaining)
            return self.time_left
        self.startPatcher(patch.object(eagle_day, 'BATCH_SECONDS', 0))
        self.startPatcher(patch.object(type(self.env['ir.cron']), '_commit_progress', commit_progress))

    def _run(self, history, back=2):
        api = self.Api.with_context(ir_cron_progress_id=1)
        with patch.object(self.ApiClass, '_history_points', autospec=True, side_effect=history):
            return api._build_missing_days(back=back)

    def test_reports_the_work_left_until_done(self):
        empty = lambda *a: ([], {})  # noqa: E731
        self.assertEqual(self._run(empty), 1, 'out of time after one record')
        self.assertEqual(self.progress[0], 8, '4 trackers x 2 days')
        self.assertEqual(self.progress[-1], 7, 'Odoo calls the job again only while this is above 0')
        self.assertIn('7', self.env['ksw.eagle.sync.log']._last('days').message)
        calls = 1
        while self.progress[-1]:
            self._run(empty)
            calls += 1
            self.assertLess(calls, 20)
        self.assertEqual(self.env['ksw.eagle.asset.day'].search_count([]), 8)

    def test_a_call_works_its_own_time_slice(self):
        """From the second call of a pass on, Odoo's own budget is already used up."""
        with patch.object(eagle_day, 'BATCH_SECONDS', 60):
            self.assertEqual(self._run(lambda *a: ([], {})), 8)
        self.assertEqual(self.progress[-1], 0)

    def test_stops_when_eagle_is_down(self):
        self.time_left = 100.0

        def down(*a):
            raise EagleApiError('Cannot reach the Eagle-IoT API')
        self.assertEqual(self._run(down), 0)
        self.assertEqual(self.progress[-1], 0, 'finished for tonight, not called again and again')
        self.assertEqual(len(self.progress), 1 + eagle_day.OUTAGE_FAILURES)
        self.assertTrue(self.env['ksw.eagle.sync.log']._last('days').failed)
