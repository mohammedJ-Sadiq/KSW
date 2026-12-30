from datetime import timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.KSW_fleet_trips import _ensure_home_line
from odoo.addons.KSW_fleet_trips.models import fuel_analysis as fa

from .test_water_trips import CLIENT_A, SITE, T0, note, route


def stand(levels, odo=1000.0, start=0, every=10, ignition=False):
    return [{'time': T0 + timedelta(minutes=start + i * every), 'level': v, 'odo': odo, 'ignition': ignition}
            for i, v in enumerate(levels)]


@tagged('post_install', '-at_install')
class TestFuelAnalysis(TransactionCase):

    def _kinds(self, readings):
        return [(e['kind'], e['change']) for e in fa.find_level_events(readings)]

    def test_drop_while_parked(self):
        events = fa.find_level_events(stand([80, 80, 81, 80, 68, 68, 68]))
        self.assertEqual([(e['kind'], e['before'], e['after'], e['engine_off']) for e in events], [('drop', 80, 68, True)])
        self.assertEqual(events[0]['start'], T0 + timedelta(minutes=30))

    def test_what_is_not_a_drop(self):
        self.assertFalse(self._kinds(stand([80, 81, 79, 80, 78, 80])), 'noise')
        self.assertFalse(self._kinds(stand([80, 80, 70, 80, 80])), 'one odd reading')
        self.assertFalse(self._kinds(stand([80 - i / 2 for i in range(14)], every=30, ignition=True)), 'pump and idling for hours')
        slope = stand([80, 80, 74, 74]) + [
            {'time': T0 + timedelta(minutes=60 + i), 'level': 80, 'odo': 1010.0 + i, 'ignition': True} for i in range(5)]
        self.assertFalse(self._kinds(slope), 'the level came back once the truck drove on')

    def test_drop_and_refill_in_one_night(self):
        kinds = self._kinds(stand([60, 60, 60, 50, 50, 50, 95, 95, 95]))
        self.assertEqual(kinds, [('drop', -10), ('refill', 45)])

    def test_refill_read_after_driving_off_and_half_way(self):
        def at(*rows):
            return [{'time': T0 + timedelta(minutes=m), 'level': v, 'odo': 1000.0 + km, 'ignition': True} for m, v, km in rows]
        # T147 as read: 27 Dec 18:44 (gone 700 m when read again) and 28 Dec 10:23 (SASCO)
        self.assertEqual(self._kinds(at((0, 76, 0), (3, 76, 2.5), (4, 75, 2.6), (7, 76, 2.6), (15, 100, 3.3), (18, 100, 3.7), (28, 100, 3.7))),
                         [('refill', 24)])
        self.assertEqual(self._kinds(at((0, 24, 0), (1, 24, .6), (9, 25, .7), (15, 44, .9), (18, 44, 3.5), (21, 42, 6.9))), [('refill', 20)])
        self.assertEqual(self._kinds(at((0, 25, 0), (6, 25, 0), (9, 38, 0), (12, 60, 0), (15, 60, 1), (18, 60, 3))), [('refill', 35)])
        # Fuel moving in the tank, as read on 28 Dec 02:43 and 08:41
        self.assertFalse(self._kinds(at((0, 30, 0), (3, 30, 1), (6, 34, 2), (9, 30, 3), (12, 30, 4), (15, 31, 5))))
        self.assertFalse(self._kinds(at((0, 25, 0), (3, 26, 0), (6, 30, 2), (9, 30, 4), (12, 30, 6), (15, 28, 9))))
        self.assertFalse(self._kinds(at((0, 40, 0), (3, 40, 1), (6, 90, 2))), 'one high reading alone: wait for the next')

    def test_drop_hours_after_a_refill(self):
        parked = stand([100] * 8, odo=1003.7, start=20, every=20)
        road = [{'time': T0 + timedelta(minutes=m), 'level': v, 'odo': o, 'ignition': True} for m, v, o in (
            (0, 76, 1002.6), (10, 100, 1003.3), (190, 97, 1004.8), (193, 98, 1006.1), (197, 97, 1007.2), (205, 52, 1007.3),
            (208, 50, 1009.3), (211, 49, 1010.8), (215, 47, 1014.2))]
        found = fa.find_level_events(sorted(parked + road, key=lambda r: r['time']))
        self.assertEqual([e['kind'] for e in found], ['refill', 'drop'])
        self.assertAlmostEqual(found[1]['before'], 97, delta=1)
        self.assertAlmostEqual(found[1]['after'], 52, delta=1, msg='levels as the gauge showed them')

    def test_drop_read_half_way_is_measured_whole(self):
        """T147, 27 Dec 22:53 to 23:08, as read."""
        rows = [(0, 97, .6), (3, 97, .9), (8, 82, .9), (11, 52, 1.0), (12, 50, 1.6), (14, 50, 3.0), (15, 48, 3.7), (17, 49, 4.5)]
        events = fa.find_level_events([{'time': T0 + timedelta(minutes=m), 'level': v, 'odo': 1000 + o, 'ignition': True} for m, v, o in rows])
        self.assertEqual([(e['kind'], e['before'], e['after']) for e in events], [('drop', 97, 52)])
        self.assertEqual(events[0]['end'] - events[0]['start'], timedelta(minutes=8))

    def test_drop_while_the_tracker_was_silent(self):
        before, after = stand([60, 60, 60]), stand([48, 48, 48], odo=1008.0, start=90, ignition=True)
        self.assertEqual(self._kinds(before + after), [('drop', -12)])
        far = stand([48, 48, 48], odo=1100.0, start=150, ignition=True)
        self.assertFalse(self._kinds(before + far), 'a hundred kilometres explain it')

    def test_dead_sensor(self):
        moving = [{'time': T0 + timedelta(minutes=5 * i), 'level': 70, 'odo': 1000.0 + 5 * i, 'ignition': True} for i in range(40)]
        self.assertEqual(fa.find_dead_sensor(moving)['kind'], 'sensor')
        self.assertIsNone(fa.find_dead_sensor(moving[:20]))

    def test_usual_use(self):
        self.assertIsNone(fa.expected_use(80, [5, 5], [(5, 80)] * 3), 'too few trips to say anything')
        usual = fa.expected_use(80, [5, 4, 5, 6, 5], [])
        self.assertEqual((usual['basis'], usual['expected'], usual['limit']), ('client', 5, 8))
        by_distance = fa.expected_use(100, [], [(5, 100)] * 6)
        self.assertEqual((by_distance['basis'], by_distance['expected']), ('truck', 5))

    def test_split(self):
        def at(*pairs):
            return [(T0 + timedelta(minutes=m), v) for m, v in pairs]
        parts = fa.split_trip(at((30, 82), (40, 80), (60, 80), (80, 80)), 85, 80, T0 + timedelta(minutes=28), T0 + timedelta(minutes=61))
        self.assertEqual(sum(parts), 5, 'the parts add up to the trip')
        self.assertTrue(all(p >= 0 for p in parts))


@tagged('post_install', '-at_install')
class TestFuelEvents(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ksw.water.site'].search([]).active = False
        cls.env['ksw.water.site'].create({'name': 'FE Site', 'bas_branch': '999', 'latitude': SITE[0], 'longitude': SITE[1]})
        Dept = cls.env['hr.department']
        cls.dept = Dept.create({'name': 'FEV Dept', 'x_fleet_holder': True})
        cls.empty = Dept.create({'name': 'FEV Nobody', 'x_fleet_holder': True})
        cls.asset = cls.env['ksw.eagle.asset'].create({'eagle_id': 980001, 'name': 'FEV Truck', 'engine_data': True})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({'name': 'FEV-1', 'vehicle_type': 'trailer', 'x_department_id': cls.dept.id})
        cls.truck.sudo().write({'x_eagle_asset_id': cls.asset.id, 'x_fuel_tank_l': 600})
        cls.Event = cls.env['ksw.fuel.event']
        cls.Trip = cls.env['ksw.water.trip']

        def user(login, group, dept):
            u = new_test_user(cls.env, login=login, groups='KSW_fleet_allocation.%s' % group)
            u.x_fleet_department_ids = dept
            return u
        cls.supervisor = user('fev_supervisor', 'group_fleet_allocation_user', cls.dept)
        cls.gm = user('fev_gm_user', 'group_fleet_allocation_gm', cls.env['hr.department'])
        cls.reviewer = user('fev_reviewer', 'group_fleet_allocation_reviewer', cls.env['hr.department'])

    def _read(self, readings):
        self.env['ksw.eagle.engine.reading'].create([{
            'asset_id': self.asset.id, 'reading_time': r['time'], 'fuel_measured': True, 'fuel_level': r['level'],
            'odometer_km': r['odo'], 'ignition': r['ignition']} for r in readings])

    def _build(self):
        self.Event._build(self.truck, self.Trip, T0 - timedelta(days=1), T0 + timedelta(days=1))
        return self.Event.search([('vehicle_id', '=', self.truck.id)], order='start_time')

    def test_event_waits_for_the_supervisor_until_answered(self):
        self._read(stand([80, 80, 80, 68, 68, 68]))
        event = self._build()
        self.assertEqual((event.kind, event.state, event.change, event.litres), ('drop', 'to_check', -12, -72))
        pending = [('x_is_pending_my_action', '=', True), ('vehicle_id', '=', self.truck.id)]
        mine = self.Event.with_user(self.supervisor)
        self.assertEqual(mine.search(pending), event)
        self.assertTrue(event.with_user(self.supervisor).x_is_pending_my_action)
        self.assertFalse(self.Event.with_user(self.gm).search(pending), 'the department has a user: not on the GM\'s Home')
        with self.assertRaises(UserError):
            event.with_user(self.supervisor).action_explained()      # no answer written
        event.with_user(self.supervisor).note = 'Tank cleaned at the workshop'
        event.with_user(self.supervisor).action_explained()
        self.assertEqual((event.state, event.reviewed_by_id), ('explained', self.supervisor))
        self.assertFalse(mine.search(pending))
        self.assertEqual(self._build().state, 'explained', 'a rebuild never reopens an answered event')
        with self.assertRaises(UserError):
            event.with_user(self.supervisor).note = 'changed later'

    def test_supervisor_sees_it_on_home(self):
        _ensure_home_line(self.env)
        _ensure_home_line(self.env)     # an upgrade after the install adds nothing
        line = self.env.ref('KSW_backend_theme.inbox_fuel_events')
        self.assertEqual(self.env['ksw.home.inbox.source'].search_count([('model_name', '=', 'ksw.fuel.event')]), 1)

        def shown(user):
            return [c for c in self.env['ksw.home.inbox.source'].with_user(user).search([])._counters() if c['name'] == line.name]
        self.assertFalse(shown(self.supervisor))
        self._read(stand([80, 80, 80, 68, 68, 68]))
        event = self._build()
        self.assertEqual([c['count'] for c in shown(self.supervisor)], [1])
        event.with_user(self.supervisor).note = 'Gauge checked: the sensor was unplugged'
        event.with_user(self.supervisor).action_problem()
        self.assertFalse(shown(self.supervisor))

    def _manager(self, login, dept):
        user = new_test_user(self.env, login=login, groups='base.group_user')
        dept.manager_id = self.env['hr.employee'].create({'name': login, 'user_id': user.id})
        return user

    def _told(self, event):
        return self.env['mail.notification'].sudo().search([
            ('mail_message_id.model', '=', event._name), ('mail_message_id.res_id', '=', event.id)])

    def test_manager_and_assistant_are_told_once_and_either_answers(self):
        manager = self._manager('fev_manager', self.dept)
        assistant = new_test_user(self.env, login='fev_assistant',
                                  groups='base.group_user,KSW_base_security.group_manager_assistant')
        assistant.x_assisted_manager_ids = manager
        (manager | assistant).write({'notification_type': 'inbox'})
        self._read(stand([80, 80, 80, 68, 68, 68]))
        event = self._build()
        self.assertFalse(self._told(event), 'found once: it may still come back')
        self._build()
        self.assertEqual(self._told(event).res_partner_id, (manager | assistant | self.supervisor).partner_id)
        self.assertNotIn(self.gm.partner_id, self._told(event).res_partner_id)
        count = len(self._told(event))
        self._build()
        self.assertEqual(len(self._told(event)), count, 'told once')
        self.assertIn('72', self._told(event).mail_message_id[:1].body, 'the litres')
        self.env.cr.precommit.run()     # the job's own transaction ends here
        self.assertTrue(all(self._told(event).filtered(lambda n: n.res_partner_id == manager.partner_id).mapped('x_ksw_waiting')))
        for user in (manager, assistant):
            self.assertTrue(event.with_user(user).x_is_pending_my_action, user.login)
        event.with_user(assistant).note = 'Workshop drained the tank'
        event.with_user(assistant).action_explained()
        self.assertEqual(event.reviewed_by_id, assistant)
        self.env.cr.precommit.run()
        self.assertFalse(self._told(event).filtered(lambda n: n.notification_type == 'inbox' and not n.is_read
                                                    and n.res_partner_id in (manager | assistant).partner_id),
                         'answered by one, over for both')

    def test_manager_without_a_vehicle_role_sees_only_his_department(self):
        manager = self._manager('fev_no_role', self.empty)
        self._read(stand([80, 80, 80, 68, 68, 68]))
        event = self._build()
        self.assertFalse(self.Event.with_user(manager).search([('id', '=', event.id)]))
        event.sudo().department_id = self.empty
        self.assertEqual(self.Event.with_user(manager).search([('x_is_pending_my_action', '=', True)]), event)
        self.assertFalse(self.Event.with_user(self.gm).search([('x_is_pending_my_action', '=', True), ('id', '=', event.id)]),
                         'the department has a manager: not the GM\'s')

    def test_whoever_answers_reads_the_diesel_around_the_event(self):
        """"Diesel Around the Event" gave a manager with no vehicle role an access
        error: the readings were the vehicle roles' alone. He reads those of the
        trucks he answers for, as the list and the graph ask for them, and no others."""
        Reading = self.env['ksw.eagle.engine.reading']
        manager = self._manager('fev_reads_own', self.dept)
        elsewhere = self._manager('fev_reads_other', self.empty)
        self._read(stand([80, 80, 80, 68, 68, 68]))
        event = self._build()
        other = self.env['ksw.eagle.asset'].create({'eagle_id': 980009, 'name': 'FEV Other', 'engine_data': True})
        far = Reading.create({'asset_id': other.id, 'reading_time': T0, 'fuel_measured': True, 'fuel_level': 50})

        action = event.with_user(manager).action_open_readings()
        mine = Reading.with_user(manager)
        views = mine.get_views([(False, 'list'), (False, 'graph'), (action['search_view_id'][0], 'search')])
        self.assertIn('fuel_level', views['views']['list']['arch'])
        # He reads readings, not the tracker register: the search he gets does not offer it.
        self.assertNotIn('asset_id', views['views']['search']['arch'])
        with self.assertRaises(AccessError):
            mine.search([('asset_id', 'ilike', 'FEV')])
        self.assertEqual(len(mine.search(action['domain'] + [('fuel_measured', '=', True)])), 6)
        self.assertNotEqual(
            self.env['ksw.eagle.engine.reading'].get_view(view_type='search')['id'], action['search_view_id'][0],
            'the Eagle screen keeps its own search')
        rows = mine.web_search_read(action['domain'], specification={
            'reading_time': {}, 'asset_id': {'fields': {'display_name': {}}}, 'fuel_level': {}, 'location_name': {}})
        self.assertEqual(len(rows['records']), 6)
        self.assertEqual(rows['records'][0]['asset_id']['display_name'], 'FEV Truck')
        groups = mine.formatted_read_group(action['domain'], ['reading_time:hour', 'asset_id'], ['fuel_level:avg'])
        self.assertTrue(groups, 'the graph')
        self.assertEqual(mine.search([]).asset_id, self.asset, 'his trucks only')
        self.assertFalse(Reading.with_user(elsewhere).search(action['domain']), 'another department\'s manager')
        with self.assertRaises(AccessError):
            mine.search(action['domain'], limit=1).fuel_level = 1
        # The truck moves to the other department: its readings follow it at once.
        self.truck.sudo().x_department_id = self.empty
        self.assertFalse(mine.search(action['domain']))
        self.assertTrue(Reading.with_user(elsewhere).search(action['domain']))
        # Whoever read every reading before still does.
        eagle = new_test_user(self.env, login='fev_eagle_user', groups='KSW_eagle_iot.group_eagle_user')
        for user in (self.supervisor, self.reviewer, self.gm, eagle):
            self.assertIn(far, Reading.with_user(user).search([('id', '=', far.id)]), user.login)

    def test_refill_tells_nobody(self):
        self._read(stand([40, 40, 40, 95, 95, 95]))
        self._build()
        self.assertFalse(self._told(self._build()))

    def test_department_without_a_user_goes_to_the_gm(self):
        self.truck.sudo().x_department_id = self.empty
        self._read(stand([80, 80, 80, 68, 68, 68]))
        event = self._build()
        self.assertTrue(event.with_user(self.gm).x_is_pending_my_action)
        self._build()
        self.assertIn(self.gm.partner_id, self._told(event).res_partner_id)
        self.assertEqual(self.Event.with_user(self.gm).search([('x_is_pending_my_action', '=', True), ('id', '=', event.id)]), event)

    def test_nobody_edits_the_figures_and_the_reviewer_only_reads(self):
        self._read(stand([80, 80, 80, 68, 68, 68]))
        event = self._build()
        with self.assertRaises(UserError):
            event.with_user(self.supervisor).write({'change': 0})
        with self.assertRaises(UserError):
            event.with_user(self.supervisor).write({'state': 'explained'})
        self.assertEqual(event.with_user(self.reviewer).change, -12)
        with self.assertRaises(UserError):
            event.with_user(self.reviewer).write({'note': 'x'})

    def test_event_that_was_not_one_disappears_and_refills_need_no_answer(self):
        self._read(stand([80, 80, 74, 74]) + stand([95, 95, 95], start=300))
        self.assertIn('refill', self._build().mapped('kind'))
        self.assertEqual(self.Event.search([('vehicle_id', '=', self.truck.id), ('kind', '=', 'refill')]).state, 'info')
        self.env['ksw.eagle.engine.reading'].search([('asset_id', '=', self.asset.id)]).unlink()
        self.assertFalse(self._build())

    def test_high_trip_is_flagged_against_its_own_client(self):
        for i in range(5):
            self.Trip.create({'vehicle_id': self.truck.id, 'client_name': 'Client WT-A', 'state': 'done', 'km': 33,
                              'start_time': T0 - timedelta(days=5 + i), 'fuel_measured': True, 'fuel_used': 3})
        readings = stand([85, 85, 85], every=4) + stand([75, 75, 75], odo=1033.0, start=100, every=3)
        self._read(readings)
        with patch.object(type(self.env['ksw.eagle.api']), '_history_points', autospec=True,
                          return_value=(route([(SITE, 15), (CLIENT_A, 40), (SITE, 20)]), {})), \
                patch.object(type(self.Trip), '_bas_notes', autospec=True, return_value={self.truck.id: [note(5, 'WT-A', 'fk1')]}):
            self.Trip._build(self.truck, T0 - timedelta(hours=13), T0 + timedelta(hours=20))
        trip = self.Trip.search([('note_key', '=', 'fk1')])
        self.assertEqual((trip.fuel_basis, trip.fuel_expected, trip.fuel_used, trip.fuel_high), ('client', 3, 10, True))
        self.assertIn('10', trip.fuel_text)
        event = self.Event.search([('trip_id', '=', trip.id), ('kind', '=', 'trip')])
        self.assertEqual(event.state, 'to_check')
