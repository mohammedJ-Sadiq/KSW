from datetime import datetime, timedelta
from unittest.mock import patch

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
        self.assertFalse(fuel['refuelled'])
        refill = tb.diesel(at((9, 40), (50, 38), (55, 90), (98, 88)), run)
        self.assertTrue(refill['refuelled'])
        self.assertIsNone(refill['used'])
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
            'asset_id': self.asset.id, 'reading_time': T0 + timedelta(minutes=m), 'fuel_measured': True, 'fuel_level': v}
            for m, v in readings])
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
