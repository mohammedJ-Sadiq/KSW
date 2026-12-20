"""Browser test: the Vehicles map panel and the vehicle's day view.

The Eagle read is replaced by a fixed day, so the test needs no connection.
Needs the project venv (browser_js requires websocket-client, only in .venv):

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_fleet_allocation_eagle:TestVehicleTrackingUI -u KSW_fleet_allocation_eagle \\
      --stop-after-init
"""
from unittest.mock import patch

from odoo.tests import HttpCase, new_test_user, tagged

DAY = {
    'date': '2026-12-19', 'today': False,
    'stats': {'distance_km': 42.0, 'driving_hours': 1.5, 'idle_hours': 0.25, 'stopped_hours': 6.0,
              'trip_count': 1, 'max_speed': 88.0, 'overspeed_count': 0, 'first_move': '2026-12-19T05:00:00Z',
              'last_move': '2026-12-19T06:30:00Z', 'point_count': 3, 'drivers': 'Hassam'},
    'points': [{'t': '2026-12-19T05:00:00Z', 'lat': 26.40, 'lng': 50.00, 'addr': 'Road A'},
               {'t': '2026-12-19T05:45:00Z', 'lat': 26.45, 'lng': 50.10, 'addr': 'Middle'},
               {'t': '2026-12-19T06:30:00Z', 'lat': 26.50, 'lng': 50.20, 'addr': 'Road B'}],
    'trips': [{'start_index': 0, 'end_index': 2, 'start': '2026-12-19T05:00:00Z', 'end': '2026-12-19T06:30:00Z',
               'from': 'Road A', 'to': 'Road B', 'distance_km': 42.0, 'duration_s': 5400, 'max_speed': 88.0,
               'avg_speed': 28.0, 'driver': 'Hassam'}],
    'stops': [],
    'asset': {},
    'segments': [
        {'state': 'silent', 'start': '2026-12-18T21:00:00Z', 'end': '2026-12-19T05:00:00Z', 'i0': None, 'i1': None,
         'km': 0.0, 'duration_s': 28800},
        {'state': 'moving', 'start': '2026-12-19T05:00:00Z', 'end': '2026-12-19T06:30:00Z', 'i0': 0, 'i1': 2,
         'km': 42.0, 'duration_s': 5400},
        {'state': 'stopped', 'start': '2026-12-19T06:30:00Z', 'end': '2026-12-19T21:00:00Z', 'i0': 2, 'i1': 2,
         'km': 0.0, 'duration_s': 52200},
    ],
    'day_start': '2026-12-18T21:00:00Z', 'day_end': '2026-12-19T21:00:00Z', 'now': '2026-12-19T21:00:00Z',
}


@tagged('post_install', '-at_install')
class TestVehicleTrackingUI(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        asset = cls.env['ksw.eagle.asset'].create({
            'eagle_id': 990001, 'name': 'UI Truck', 'status': 'moving', 'latitude': 26.5, 'longitude': 50.2,
            'speed': 60, 'location_name': 'Dammam'})
        cls.vehicle = cls.env['ksw.fleet.vehicle'].create({'name': 'UI-TRACK-1', 'vehicle_type': 'isuzu'})
        cls.vehicle.sudo().x_eagle_asset_id = asset
        cls.action = cls.env.ref('KSW_fleet_allocation.action_ksw_fleet_allocation_vehicles')
        cls.user = new_test_user(cls.env, login='ksw_vday_tester', password='ksw_vday_testerPw1!',
                                 groups='base.group_user,base.group_system,'
                                        'KSW_fleet_allocation.group_fleet_allocation_gm')
        cls.user.ksw_tour_done = True

    def test_map_panel(self):
        self.start_tour('/odoo/action-%s' % self.action.id, 'ksw_vehicle_map_panel', login='ksw_vday_tester')

    def test_vehicle_day(self):
        Api = type(self.env['ksw.eagle.api'])
        with patch.object(Api, '_day_screen', return_value=DAY):
            self.start_tour('/odoo/action-%s/%s' % (self.action.id, self.vehicle.id),
                            'ksw_vehicle_tracking_day', login='ksw_vday_tester')
