from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.KSW_fleet_trips.models import trip_builder as tb

T0 = datetime(2026, 12, 20, 21, 0)
SITE = (26.46, 50.01)
CLIENT_A = (26.33, 50.09)       # 16 km
CLIENT_B = (26.75, 49.99)       # 32 km


def route(legs, start=T0):
    """GPS points from [(place, minutes standing)], one a minute; 20 minutes of driving between places."""
    points, t, here = [], start, None

    def add(lat, lng):
        prev = points[-1] if points else None
        points.append({'t': t.strftime('%Y-%m-%dT%H:%M:%SZ'), 'lat': lat, 'lng': lng,
                       'km': tb.haversine_km(prev['lat'], prev['lng'], lat, lng) if prev else 0.0})
    for place, minutes in legs:
        if here:
            for step in range(1, 20):
                add(here[0] + (place[0] - here[0]) * step / 20, here[1] + (place[1] - here[1]) * step / 20)
                t += timedelta(minutes=1)
        for _m in range(minutes + 1):
            add(*place)
            t += timedelta(minutes=1)
        here = place
    return points


def note(minutes, client, key='1'):
    return {'key': key, 'number': key, 'time': T0 + timedelta(minutes=minutes), 'client': client,
            'client_name': 'Client %s' % client, 'driver': 'SOMEONE 99871'}


SITES = [(SITE[0], SITE[1], 0.35)]


@tagged('post_install', '-at_install')
class TestTripBuilder(TransactionCase):

    def test_one_run_is_fill_client_back(self):
        runs = tb.find_runs(route([(SITE, 15), (CLIENT_A, 40), (SITE, 15)]), SITES)
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertAlmostEqual(run['km'], 33, delta=2)
        self.assertEqual(len(run['stops']), 1)
        self.assertGreaterEqual(run['stops'][0]['end'] - run['stops'][0]['start'], timedelta(minutes=40))
        self.assertTrue(run['back'])
        self.assertFalse(run['fill_from'], 'the points start in the middle of the fill')

    def test_driving_past_the_site_does_not_end_a_run(self):
        runs = tb.find_runs(route([(SITE, 15), (CLIENT_A, 10), (SITE, 0), (CLIENT_B, 30), (SITE, 15)]), SITES)
        self.assertEqual(len(runs), 1)
        self.assertEqual(len(runs[0]['stops']), 2)

    def test_still_out(self):
        runs = tb.find_runs(route([(SITE, 15), (CLIENT_A, 30)]), SITES)
        self.assertFalse(runs[0]['back'])

    def test_two_notes_issued_together_are_two_runs(self):
        """The driver issues both notes at the first fill; each still gets its own run."""
        runs = tb.find_runs(route([(SITE, 15), (CLIENT_A, 30), (SITE, 15), (CLIENT_A, 30), (SITE, 15), (CLIENT_B, 40),
                                   (SITE, 15)]), SITES)
        notes = [note(5, 'A', 'n1'), note(6, 'A', 'n2'), note(200, 'B', 'n3')]
        pairs = tb.match(notes, runs, {'A': CLIENT_A, 'B': CLIENT_B})
        self.assertEqual([(n['key'], r['out']) for n, r in pairs],
                         [('n1', runs[0]['out']), ('n2', runs[1]['out']), ('n3', runs[2]['out'])])

    def test_run_without_note_and_note_without_run(self):
        runs = tb.find_runs(route([(SITE, 15), (CLIENT_B, 40), (SITE, 15), (CLIENT_A, 30), (SITE, 15)]), SITES)
        pairs = tb.match([note(95, 'A', 'n1')], runs, {'A': CLIENT_A})
        self.assertEqual([(n and n['key'], bool(r)) for n, r in pairs], [(None, True), ('n1', True)],
                         'the note goes to the run that stopped at its client, not to the nearest in time')
        self.assertEqual(tb.match([note(2000, 'A')], runs, {'A': CLIENT_A})[-1][1], None)

    def test_diesel_is_read_at_the_filling_site(self):
        run = {'fill_from': T0, 'out': T0 + timedelta(minutes=15), 'back': T0 + timedelta(minutes=95), 'stops': []}

        def at(*pairs):
            return [(T0 + timedelta(minutes=m), v) for m, v in pairs]
        fuel = tb.diesel(at((3, 85), (6, 84), (9, 85), (30, 79), (60, 86), (98, 81), (101, 82), (104, 82)), run)
        self.assertEqual((fuel['start'], fuel['end'], fuel['used']), (85, 82, 3), 'fuel moving on the road is ignored')
        self.assertFalse(fuel['refilled'])
        filled = {'kind': 'refill', 'start': T0 + timedelta(minutes=50), 'end': T0 + timedelta(minutes=55), 'change': 52}
        refill = tb.diesel(at((9, 40), (50, 38), (55, 90), (98, 88)), run, events=[filled])
        self.assertEqual((refill['start'], refill['refilled'], refill['end'], refill['used']), (40, 52, 88, 4),
                         'used = start + refilled - end')
        self.assertEqual(tb.diesel(at((9, 85)), run), {}, 'one end only says nothing')
        out = dict(run, back=False)
        self.assertEqual(tb.diesel(at((9, 85)), out), {})
        so_far = tb.diesel(at((9, 85), (40, 82), (60, 80), (70, 80)), out)
        self.assertEqual((so_far['start'], so_far['end'], so_far['used']), (85, 80, 5), 'still on the way: used so far')


@tagged('post_install', '-at_install')
class TestWaterTrips(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ksw.water.site'].search([]).active = False
        cls.site = cls.env['ksw.water.site'].create({
            'name': 'Test Site', 'bas_branch': '999', 'latitude': SITE[0], 'longitude': SITE[1]})
        cls.dept = cls.env['hr.department'].create({'name': 'WT Dept', 'x_fleet_holder': True})
        cls.other = cls.env['hr.department'].create({'name': 'WT Other', 'x_fleet_holder': True})
        cls.asset = cls.env['ksw.eagle.asset'].create({'eagle_id': 970001, 'name': 'WT Truck', 'engine_data': True})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({
            'name': 'WT-1', 'vehicle_type': 'trailer', 'x_department_id': cls.dept.id})
        cls.truck.sudo().x_eagle_asset_id = cls.asset
        cls.client_a = cls.env['res.partner'].create({
            'name': 'WT Client A', 'ref': 'WT-A', 'partner_latitude': CLIENT_A[0], 'partner_longitude': CLIENT_A[1]})
        cls.Trip = cls.env['ksw.water.trip']

    def _build(self, legs, notes, start=T0 - timedelta(hours=13), readings=()):
        self.env['ksw.eagle.engine.reading'].create([{
            'asset_id': self.asset.id, 'reading_time': T0 + timedelta(minutes=m), 'fuel_measured': True, 'fuel_level': v,
            'odometer_km': odo[0] if odo else 0, 'ignition': True}
            for m, v, *odo in readings])
        with patch.object(type(self.env['ksw.eagle.api']), '_history_points', autospec=True, return_value=(route(legs), {})), \
                patch.object(type(self.Trip), '_bas_notes', autospec=True, return_value={self.truck.id: notes}):
            self.Trip._build(self.truck, start, T0 + timedelta(hours=20))
        return self.Trip.search([('vehicle_id', '=', self.truck.id)], order='start_time')

    def test_trip_with_diesel_and_litres(self):
        self.truck.x_fuel_tank_l = 600
        trip = self._build([(SITE, 15), (CLIENT_A, 40), (SITE, 20)], [note(5, 'WT-A', 'k1')],
                           readings=[(3, 85), (6, 85), (9, 85), (100, 82), (103, 82), (106, 82)])
        self.assertEqual(len(trip), 1)
        self.assertEqual((trip.state, trip.client_id, trip.site_id), ('done', self.client_a, self.site))
        self.assertEqual(trip.location_check, 'ok')
        self.assertAlmostEqual(trip.km, 33, delta=2)
        self.assertAlmostEqual(trip.km_out, 16.5, delta=1.5)
        self.assertEqual((trip.fuel_used, trip.fuel_litres), (3, 18))
        self.assertAlmostEqual(trip.litres_per_100km, 18 / trip.km * 100, delta=0.6)   # shown in whole litres
        self.assertEqual(trip.department_id, self.dept)
        self.assertIn('WT Client A', trip.display_name)

    # Leaves at 35 (first point away from the site), at the client 35-75, at the station 95-107, back at 126.
    STATION = (26.54, 49.95)
    WITH_STATION = [(SITE, 15), (CLIENT_A, 40), (STATION, 12), (SITE, 20)]

    def test_trip_that_stops_at_a_fuel_station(self):
        self.truck.x_fuel_tank_l = 400
        trip = self._build(self.WITH_STATION, [note(5, 'WT-A', 'k1')], readings=[
            (3, 80, 1000), (9, 80, 1000), (15, 80, 1000), (25, 79, 1009), (45, 78, 1017), (70, 77, 1017), (85, 76, 1030),
            # T147, 27 Dec: 76 at the pump, and already 700 m away when it next reads
            (97, 76, 1044), (109, 100, 1044.7), (120, 99, 1052), (128, 99, 1055), (134, 99, 1055), (140, 99, 1055)])
        self.assertEqual((trip.state, trip.refuelled, trip.fuel_start, trip.fuel_refilled, trip.fuel_end), ('done', True, 80, 23, 99))
        self.assertEqual((trip.fuel_used, trip.fuel_litres), (4, 16), 'the refill does not hide what the trip used')
        self.assertAlmostEqual(trip.fuel_per_100km, 4 / trip.km * 100, places=1)
        self.assertEqual(round(trip.fuel_out + trip.fuel_at_client + trip.fuel_back, 1), 4)
        self.assertFalse(trip.fuel_basis, 'not compared')
        self.assertIn('jumped', trip.fuel_text)
        event = trip.fuel_event_ids
        self.assertEqual((event.kind, event.change, event.state), ('refill', 23, 'info'))
        self.assertAlmostEqual(event.latitude, self.STATION[0], places=3)
        self.assertAlmostEqual(event.stop_minutes, 12, delta=2)
        self.assertIn('%.6f' % self.STATION[0], event.action_open_map()['url'])

    def test_two_stations_on_one_trip(self):
        """T147, 28 Dec: SASCO from 25 to 44, then ALDREES from 40 to 100, before it was back."""
        second = (26.48, 50.03)
        trip = self._build([(SITE, 15), (CLIENT_A, 40), (self.STATION, 12), (second, 12), (SITE, 20)], [note(5, 'WT-A', 'k1')], readings=[
            (3, 25, 1000), (9, 25, 1000), (15, 25, 1000), (45, 25, 1017), (70, 25, 1017), (97, 24, 1044), (106, 25, 1044), (109, 44, 1044.5),
            (113, 44, 1047), (117, 42, 1050), (127, 40, 1053), (131, 40, 1053), (141, 100, 1053.5), (150, 100, 1054), (160, 100, 1056), (166, 100, 1056)])
        self.assertEqual(trip.fuel_event_ids.sorted('start_time').mapped('change'), [19, 60])
        self.assertEqual((trip.fuel_refilled, trip.fuel_used, trip.fuel_end), (79, 4, 100), 'used = 25 + 79 - 100')

    def test_the_station_keeps_its_name(self):
        points = [{'t': (T0 + timedelta(minutes=m)).strftime('%Y-%m-%dT%H:%M:%SZ'), 'lat': 26.5, 'lng': 49.9, 'addr': a}
                  for m, a in ((0, 'ALDREES, Some Road'), (5, 'An Nabiah'), (12, 'An Nabiah'))]
        event = {'kind': 'refill', 'start': T0 + timedelta(minutes=2), 'end': T0 + timedelta(minutes=14)}
        place = tb.event_place(points, event)
        self.assertEqual((place['address'], place['named']), ('ALDREES, Some Road', True))
        plain = tb.event_place(points[1:], event)
        self.assertEqual((plain['address'], plain['named']), ('An Nabiah', False))
        Event = self.env['ksw.fuel.event']
        self.assertFalse(Event._station_name(plain))
        Event.create({'kind': 'refill', 'vehicle_id': self.truck.id, 'start_time': T0, 'latitude': 26.5003, 'longitude': 49.9002,
                      'location_name': 'ALDREES, Some Road', 'state': 'info'})
        self.assertEqual(Event._station_name(plain), 'ALDREES, Some Road')

    def test_station_is_not_taken_for_the_client(self):
        """A client nobody located: the longest stop is his, unless that stop was the pump."""
        legs = [(SITE, 15), (CLIENT_B, 10), (self.STATION, 25), (SITE, 20)]
        trip = self._build(legs, [note(5, 'WT-B', 'k1')], readings=[
            (9, 50, 1000), (40, 48, 1032), (70, 48, 1055), (95, 90, 1055), (100, 90, 1060), (120, 89, 1066), (126, 89, 1066)])
        self.assertTrue(trip.refuelled)
        self.assertAlmostEqual(trip.latitude, CLIENT_B[0], places=2)

    def test_a_loss_is_not_diesel_used(self):
        trip = self._build(self.WITH_STATION, [note(5, 'WT-A', 'k1')], readings=[
            (3, 97, 1000), (9, 97, 1000), (15, 97, 1000), (45, 95, 1017), (70, 95, 1017), (97, 94, 1044), (103, 50, 1044),
            (109, 50, 1044.2), (120, 49, 1052), (128, 49, 1055), (134, 49, 1055), (140, 49, 1055)])
        self.assertFalse(trip.refuelled)
        self.assertAlmostEqual(trip.fuel_lost, 44, delta=1.5)
        self.assertAlmostEqual(trip.fuel_used, 4, delta=1.5)
        self.assertEqual(trip.fuel_start - trip.fuel_lost - trip.fuel_used, trip.fuel_end)
        event = self.env['ksw.fuel.event'].search([('trip_id', '=', trip.id)])
        self.assertEqual((event.kind, event.state), ('drop', 'to_check'))
        self.assertAlmostEqual(event.latitude, self.STATION[0], places=3)
        self.assertGreaterEqual(event.stop_minutes, 12)

    def test_averages_weigh_by_distance(self):
        def trip(km, used, **vals):
            return dict({'vehicle_id': self.truck.id, 'state': 'done', 'start_time': T0, 'date': T0.date(), 'km': km,
                         'fuel_measured': True, 'fuel_used': used}, **vals)
        self.Trip.create([trip(10, 4), trip(90, 6), trip(500, 0, fuel_measured=False)])
        rows = self.Trip._read_group([('vehicle_id', '=', self.truck.id)], ['vehicle_id'], ['fuel_per_100km:avg', 'fuel_used:avg'])
        self.assertEqual([round(float(v), 2) for v in rows[0][1:]], [10, 5], '10 points over 100 km, not the average of 40 and 6.7')
        self.Trip.search([('vehicle_id', '=', self.truck.id)]).date = fields.Date.today()
        self.assertIn('10.0%', self.truck.x_diesel_rate_text)

    def test_diesel_of_a_trip_under_way(self):
        trip = self._build([(SITE, 15), (CLIENT_A, 60)], [note(5, 'WT-A', 'k1')], readings=[(9, 85), (60, 80)])
        self.assertEqual((trip.state, trip.fuel_measured, trip.fuel_used), ('running', True, 5))
        self.assertEqual(self.truck.x_diesel_since, T0 + timedelta(minutes=9))

    def test_rebuild_writes_over_its_own_rows(self):
        legs = [(SITE, 15), (CLIENT_A, 40), (SITE, 15), (CLIENT_B, 40), (SITE, 15)]
        trips = self._build(legs, [note(5, 'WT-A', 'k1')])
        self.assertEqual(trips.mapped('state'), ['done', 'no_note'])
        first = trips[0]
        trips = self._build(legs, [note(5, 'WT-A', 'k1'), note(100, 'WT-B', 'k2')])
        self.assertEqual(trips.mapped('state'), ['done', 'done'], 'the note came later')
        self.assertEqual(trips[0], first)
        self.assertEqual(trips[1].location_check, 'unknown')
        self.assertEqual(trips[1].client_name, 'Client WT-B')

    def test_yard_errand_is_not_a_trip(self):
        self.assertFalse(self._build([(SITE, 15), ((26.48, 50.02), 60), (SITE, 15)], [note(1500, 'WT-A')]).filtered(
            lambda t: t.state != 'no_run'))

    def test_one_failing_truck_and_trucks_without_notes(self):
        with patch.object(type(self.Trip), '_bas_notes', autospec=True, return_value={}):
            self.assertEqual(self.Trip._build(self.truck, T0, T0 + timedelta(days=1)), 0, 'Eagle is not even asked')

    def test_scope(self):
        self._build([(SITE, 15), (CLIENT_A, 40), (SITE, 15)], [note(5, 'WT-A', 'k1')])

        def user(login, group, dept):
            u = new_test_user(self.env, login=login, groups='KSW_fleet_allocation.%s' % group)
            u.x_fleet_department_ids = dept
            return self.Trip.with_user(u)
        domain = [('vehicle_id', '=', self.truck.id)]
        own = user('wt_own_user', 'group_fleet_allocation_user', self.dept)
        self.assertEqual(own.search_count(domain), 1)
        self.assertEqual(user('wt_other_user', 'group_fleet_allocation_user', self.other).search_count(domain), 0)
        self.assertEqual(user('wt_reviewer', 'group_fleet_allocation_reviewer', self.other).search_count(domain), 1)
        with self.assertRaises(AccessError):
            own.search(domain).write({'km': 1})
        with self.assertRaises(AccessError):
            self.Trip.with_user(new_test_user(self.env, login='wt_outsider', groups='base.group_user')).search_count(domain)

    def test_site_outside_the_country_is_refused(self):
        with self.assertRaises(ValidationError):
            self.site.latitude = 50.01
