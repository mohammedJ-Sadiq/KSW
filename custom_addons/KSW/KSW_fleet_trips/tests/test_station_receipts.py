from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.KSW_fleet_trips.models import fuel_analysis as fa

from .test_water_trips import CLIENT_A, SITE, T0, note, route

PUMP = (26.4676, 50.05)         # 4 km from the site
OTHER = (26.60, 50.05)


@tagged('post_install', '-at_install')
class TestStationReceipts(TransactionCase):
    """A fill the gauge cannot show (T147, 28 Dec 2026: 22.63 litres into a full tank) and what receipts tell."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ksw.water.site'].search([]).active = False
        cls.env['ksw.water.site'].create({'name': 'SR Site', 'bas_branch': '998', 'latitude': SITE[0], 'longitude': SITE[1]})
        cls.dept = cls.env['hr.department'].create({'name': 'SR Dept', 'x_fleet_holder': True})
        cls.asset = cls.env['ksw.eagle.asset'].create({'eagle_id': 980002, 'name': 'SR Truck', 'engine_data': True})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({'name': 'SR-1', 'vehicle_type': 'trailer', 'x_department_id': cls.dept.id})
        cls.truck.sudo().write({'x_eagle_asset_id': cls.asset.id, 'x_fuel_tank_l': 660})
        cls.Event = cls.env['ksw.fuel.event']
        cls.Trip = cls.env['ksw.water.trip']
        cls.supervisor = new_test_user(cls.env, login='sr_supervisor', groups='KSW_fleet_allocation.group_fleet_allocation_user')
        cls.supervisor.x_fleet_department_ids = cls.dept
        cls.outsider = new_test_user(cls.env, login='sr_outsider', groups='KSW_fleet_allocation.group_fleet_allocation_user')
        cls.first = cls._fill(-20, 'refill', 60, latitude=PUMP[0], longitude=PUMP[1], location_name='ALDREES, Some Road')

    @classmethod
    def _fill(cls, hours, kind, change=0, **vals):
        start = T0 + timedelta(hours=hours)
        return cls.Event.create(dict({
            'vehicle_id': cls.truck.id, 'department_id': cls.dept.id, 'kind': kind, 'start_time': start, 'change': change,
            'end_time': start + timedelta(minutes=10), 'state': 'info' if kind == 'refill' else 'to_check'}, **vals))

    def _gauge(self, level, minutes, km_per_reading=1.0):
        self.env['ksw.eagle.engine.reading'].create([{
            'asset_id': self.asset.id, 'reading_time': T0 + timedelta(minutes=m), 'fuel_measured': True, 'fuel_level': level,
            'odometer_km': 1000 + i * km_per_reading, 'ignition': True} for i, m in enumerate(range(0, minutes, 5))])

    def _run(self, legs, notes=1):
        points = route(legs)
        with patch.object(type(self.env['ksw.eagle.api']), '_history_points', autospec=True, return_value=(points, {})), \
                patch.object(type(self.Trip), '_bas_notes', autospec=True,
                             return_value={self.truck.id: [note(5, 'WT-A', 'sr1')][:notes]}):
            self.Trip._build(self.truck, T0 - timedelta(hours=13), T0 + timedelta(hours=20))
        return self.Event.search([('vehicle_id', '=', self.truck.id), ('id', '!=', self.first.id)]), self.Trip.search([('note_key', '=', 'sr1')])

    LEGS = [(SITE, 15), (CLIENT_A, 40), (PUMP, 12), (SITE, 40)]

    def test_stop_at_known_pumps_waits_for_the_receipt(self):
        self._gauge(100, 200)
        event, trip = self._run(self.LEGS)
        self.assertEqual((event.kind, event.state, event.level_after, event.change), ('station', 'to_check', 100, 0))
        self.assertGreater(event.odometer_km, 1000)
        self.assertGreaterEqual(event.stop_minutes, 12)
        self.assertEqual(event.location_name, 'ALDREES, Some Road')
        self.assertEqual(trip.fuel_event_ids, event)
        self.assertLess(abs(trip.latitude - CLIENT_A[0]), 0.01, 'the pumps are not taken for the client')
        self.assertTrue(trip.fuel_unclear)
        mine = self.Event.with_user(self.supervisor)
        self.assertEqual(mine.search([('x_is_pending_my_action', '=', True), ('vehicle_id', '=', self.truck.id)]), event)
        with self.assertRaises(UserError) as refused:
            event.with_user(self.supervisor).action_receipt()
        self.assertEqual(refused.exception.context['ksw_field']['field'], 'receipt_litres')
        with self.assertRaises(UserError):
            event.with_user(self.supervisor).action_explained()
        event.with_user(self.supervisor).write({'receipt_litres': 22.63, 'receipt_odometer': round(event.odometer_km), 'receipt_full': True})
        event.with_user(self.supervisor).action_receipt()
        self.assertEqual((event.state, event.reviewed_by_id), ('explained', self.supervisor))
        self.assertFalse(mine.search([('x_is_pending_my_action', '=', True), ('vehicle_id', '=', self.truck.id)]))
        again, _trip = self._run(self.LEGS)
        self.assertEqual((again, again.state, again.receipt_litres), (event, 'explained', 22.63), 'a rebuild keeps the receipt')

    def test_notification_asks_for_the_receipt(self):
        self._gauge(100, 200)
        event, _trip = self._run(self.LEGS)
        self._run(self.LEGS)
        body = self.env['mail.message'].sudo().search([('model', '=', event._name), ('res_id', '=', event.id),
                                                       ('body', 'ilike', 'receipt')], limit=1).body
        self.assertIn('100%', body or '')

    def test_no_diesel_filled_clears_the_trip(self):
        self._gauge(60, 200)
        event, trip = self._run(self.LEGS)
        self.assertTrue(trip.fuel_unclear)
        event.with_user(self.supervisor).receipt_litres = 5
        with self.assertRaises(UserError):
            event.with_user(self.supervisor).action_no_fill()
        event.with_user(self.supervisor).receipt_litres = 0
        event.with_user(self.supervisor).action_no_fill()
        again, trip = self._run(self.LEGS)
        self.assertEqual((again, again.state), (event, 'explained'))
        self.assertFalse(trip.fuel_unclear, 'nothing went in, and the gauge is not near full')

    def test_what_is_not_a_station_stop(self):
        self._gauge(60, 200)
        self.assertFalse(self._run([(SITE, 15), (CLIENT_A, 40), (OTHER, 12), (SITE, 40)])[0], 'not at known pumps')
        self.assertFalse(self._run([(SITE, 15), (CLIENT_A, 40), (PUMP, 3), (SITE, 40)])[0], 'three minutes')
        self.first.location_name = 'Some Road'
        self.assertFalse(self._run(self.LEGS)[0], 'a refill somewhere without a station name makes no pump known')

    def test_visible_refill_is_not_asked_twice_and_takes_over_the_stop(self):
        self._gauge(60, 100)
        event = self._fill(1.7, 'station')
        self.env['ksw.eagle.engine.reading'].create([{
            'asset_id': self.asset.id, 'reading_time': T0 + timedelta(minutes=m), 'fuel_measured': True, 'fuel_level': 90,
            'odometer_km': 1019, 'ignition': True} for m in range(110, 200, 5)])
        found, _trip = self._run(self.LEGS)
        self.assertEqual((found, found.kind, found.state), (event, 'refill', 'info'))

    def test_two_refills_close_together_keep_their_receipts(self):
        def vals(event):
            return {'kind': event.kind, 'start_time': event.start_time, 'end_time': event.end_time}
        late, early = self._fill(2.4, 'refill', receipt_litres=353), self._fill(2, 'refill')
        for _round in range(2):
            self.assertEqual(self.Event._pair(late | early, [vals(early), vals(late)]), {0: early, 1: late})
        self.assertEqual(self.Event._pair(late, [vals(early), vals(late)]), {1: late}, 'an earlier one found later does not take its record')

    def test_who_enters_a_receipt_and_what_is_refused(self):
        refill = self._fill(2, 'refill', 60)
        refill.with_user(self.supervisor).receipt_litres = 353
        self.assertIn('396', refill.receipt_text)
        self.assertIn('353.00', refill.receipt_text)
        for bad in (-1, 900):
            with self.assertRaises(ValidationError):
                refill.with_user(self.supervisor).receipt_litres = bad
        drop = self._fill(4, 'drop', -10)
        with self.assertRaises(UserError):
            drop.with_user(self.supervisor).receipt_litres = 10
        self.assertFalse(refill.with_user(self.outsider).sudo(False).search([('id', '=', refill.id)]))
        refill.write({'odometer_km': 932796, 'receipt_odometer': 932900})
        self.assertIn('932900', refill.receipt_text)
        refill.receipt_odometer = 932797
        self.assertNotIn('932797', refill.receipt_text)

    def test_consumption_from_full_tank_to_full_tank(self):
        self.first.write({'receipt_litres': 353, 'receipt_full': True})
        middle = self._fill(-10, 'station', km_since_fill=100)
        last = self._fill(0, 'refill', 20, km_since_fill=100, receipt_litres=60, receipt_full=True)
        self.assertIn('not worked out', last.receipt_text)
        self.assertFalse(self.truck.x_receipt_rate_text)
        middle.write({'state': 'explained'})        # no diesel filled: its distance still counts
        last.invalidate_recordset(['receipt_text'])
        self.assertIn('30 litres per 100 km', last.receipt_text)
        self._fill(-5, 'drop', -10)
        last.invalidate_recordset(['receipt_text'])
        self.assertIn('66', last.receipt_text, 'the drop is named')
        with freeze_time(T0 + timedelta(days=1)):
            self.truck.invalidate_recordset(['x_receipt_rate_text'])
            self.assertIn('30 L per 100 km', self.truck.x_receipt_rate_text)

    def test_distance_since_the_previous_fill(self):
        self._gauge(100, 200)
        event, _trip = self._run(self.LEGS)
        self.assertGreater(event.km_since_fill, 15, 'asked from the GPS history, or read from the points')

    def test_near_full_gauge_is_left_out(self):
        def near(*levels):
            return fa.near_full([{'odo': 1000.0 + 10 * i, 'level': level} for i, level in enumerate(levels)])
        self.assertTrue(near(100, 99, 97, 94, 90))
        self.assertFalse(near(97, 96, 90, 88, 86, 84), 'most of the way was measured')
        self.assertFalse(near(100), 'one reading says nothing')
        self._gauge(99, 200)
        _event, trip = self._run([(SITE, 15), (CLIENT_A, 40), (SITE, 60)])
        self.assertTrue(trip.fuel_measured and trip.fuel_unclear)
        self.assertFalse(trip.fuel_basis or trip.fuel_per_100km or trip.fuel_split)
        other = self.Trip.create({'vehicle_id': self.truck.id, 'client_name': 'X', 'state': 'done', 'km': 50, 'start_time': T0,
                                  'fuel_measured': True, 'fuel_used': 5})
        [(rate, used)] = self.Trip._read_group([('id', 'in', (trip | other).ids)], [], ['fuel_per_100km:avg', 'fuel_used:avg'])
        self.assertEqual((rate, used), (10, 5), 'the unclear trip weighs nothing')
