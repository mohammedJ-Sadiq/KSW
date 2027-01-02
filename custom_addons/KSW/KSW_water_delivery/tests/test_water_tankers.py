"""Water Delivery ▸ Fleet Management as a worklist (models/water_tankers.py).

Every tanker says whether it can deliver and, if not, the one thing in the
way; the figures above the list count each answer; the row opened beside the
list says who fixes it and where. Driven as a supervisor with no HR rights.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_offline_capture import OfflineCaptureCommon


@tagged('post_install', '-at_install')
class TestWaterTankers(OfflineCaptureCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Vehicle = cls.env['ksw.fleet.vehicle']
        own = {'client_id': cls.company.partner_id.id, 'state': 'confirmed'}
        cls.second = Vehicle.create(dict(
            own, name='IS-800', vehicle_type='isuzu', driver_id=cls.other_driver.id,
            x_picking_type_id=cls.picking_type.id))
        cls.standing = Vehicle.create(dict(own, name='IS-700', vehicle_type='isuzu'))
        cls.tedder = Vehicle.create(dict(own, name='TD-70', vehicle_type='tank'))
        cls.mine = cls.vehicle | cls.second | cls.standing | cls.tedder
        cls.tanker_group.vehicle_ids = [(6, 0, cls.mine.ids)]
        cls.foreign = Vehicle.create(dict(own, name='IS-900', vehicle_type='isuzu'))
        cls.action = cls.env.ref('KSW_water_delivery.action_water_tankers')
        cls.gm = cls.env['res.users'].create({
            'name': 'Water GM', 'login': 'water-gm@ksw.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_water_delivery.group_water_gm').id])],
        })
        cls.desk = cls.env['res.users'].create({
            'name': 'Branch Desk', 'login': 'tanker-desk@ksw.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_water_delivery.group_water_dispatch').id])],
        })
        cls.picking_type.write({
            'x_issue_mode': 'dispatch', 'x_dispatcher_user_ids': [(6, 0, cls.desk.ids)]})

    def _screen(self, user=None):
        Vehicle = self.env['ksw.fleet.vehicle'].with_user(user or self.dispatcher_user)
        return Vehicle.with_context(**dict(eval(self.action.context))), eval(self.action.domain)

    def _states(self):
        self.env.flush_all()
        self.mine.invalidate_recordset(['x_water_state'])
        return {vehicle.name: vehicle.x_water_state for vehicle in self.mine}

    def _figures(self, user=None):
        Vehicle, domain = self._screen(user)
        return {figure['key']: figure for figure in Vehicle.ksw_summary(domain)['figures']}

    def _dispatch(self, driver_user, qty=3.0):
        dispatch = self.env['ksw.water.dispatch'].with_user(self.desk).create({
            'picking_type_id': self.picking_type.id, 'partner_id': self.customer.id,
            'entered_qty': qty, 'driver_user_id': driver_user.id})
        dispatch.action_dispatch()
        return dispatch

    # ------------------------------------------------------------------
    # The status
    # ------------------------------------------------------------------
    def test_a_tanker_says_whether_it_can_deliver(self):
        self.assertEqual(self._states(), {
            'T-100': 'ready', 'IS-800': 'ready', 'IS-700': 'standing', 'TD-70': 'tedder'})

    def test_a_tanker_without_a_branch_is_to_set_up(self):
        self.second.x_picking_type_id = False
        self.assertEqual(self._states()['IS-800'], 'gap_branch')
        Vehicle, _domain = self._screen()
        Vehicle.browse(self.second.id).write({'x_picking_type_id': self.picking_type.id})
        self.assertEqual(self._states()['IS-800'], 'ready')

    def test_a_driver_who_cannot_open_the_app_stops_his_tanker(self):
        role = self.env.ref('KSW_water_delivery.group_water_driver')
        self.other_driver_user.group_ids = [(3, role.id)]
        self.assertEqual(self._states()['IS-800'], 'gap_login', 'a login without the Driver role')
        self.other_driver_user.group_ids = [(4, role.id)]
        self.assertEqual(self._states()['IS-800'], 'ready')
        self.other_driver_user.active = False
        self.assertEqual(self._states()['IS-800'], 'gap_login', 'a closed login')
        self.other_driver_user.active = True
        self.other_driver.user_id = False
        self.assertEqual(self._states()['IS-800'], 'gap_login', 'no login at all')

    def test_a_driver_on_two_tankers_stops_both(self):
        """The driver app refuses a driver who is on two tankers
        (`_water_assigned_vehicle`): both say so, also the one nobody touched."""
        self.standing.sudo().driver_id = self.driver
        states = self._states()
        self.assertEqual((states['T-100'], states['IS-700']), ('gap_double', 'gap_double'))
        _vehicle, problem = self.env['stock.picking']._water_assigned_vehicle(self.driver)
        self.assertTrue(problem, 'the status says what the app does')
        self.standing.sudo().driver_id = False
        states = self._states()
        self.assertEqual((states['T-100'], states['IS-700']), ('ready', 'standing'))

    def test_a_tanker_not_in_service_does_not_count_as_a_second_one(self):
        self.standing.sudo().write({'driver_id': self.driver.id, 'state': 'draft'})
        self.assertEqual(self._states()['T-100'], 'ready')

    def test_a_car_no_supervisor_keeps_is_not_asked_for_anything(self):
        """The vehicle master also holds cars and pickups. Their drivers need
        no driver app: only a vehicle put in a tanker group is a tanker."""
        clerk = self.env['hr.employee'].create({'name': 'Office Clerk'})
        car = self.env['ksw.fleet.vehicle'].create({
            'name': 'Sunny 5270', 'vehicle_type': 'other', 'driver_id': clerk.id,
            'client_id': self.company.partner_id.id, 'state': 'confirmed'})
        self.env.flush_all()
        self.assertEqual(car.x_water_state, 'vehicle')
        Vehicle, domain = self._screen(self.env.ref('base.user_admin'))
        figures = {figure['key']: figure for figure in Vehicle.ksw_summary(
            domain + [('id', 'in', (self.mine | car).ids)])['figures']}
        self.assertEqual([line['text'] for line in figures['all']['values']], ['3'])
        self.assertIn('1 other vehicle', figures['all']['note'])
        self.assertFalse(figures['gaps']['values'], 'nothing to set up on a car')
        peek = Vehicle.browse(car.id).ksw_peek()
        self.assertEqual(peek['chip'], {'text': 'Other Vehicle', 'tone': ''})
        self.assertFalse(self._section(peek, 'What Is Missing'))
        self.assertIn('tanker group', self._section(peek, 'Not a Tanker')['Why'])
        # Put in a tanker group it is a tanker, and its driver's missing
        # login is what stops it.
        self.tanker_group.vehicle_ids = [(4, car.id)]
        self.env.flush_all()
        self.assertEqual(car.x_water_state, 'gap_login')
        self.tanker_group.active = False
        self.env.flush_all()
        self.assertEqual(car.x_water_state, 'vehicle', 'an archived group keeps nothing')

    def test_the_list_opens_on_what_needs_the_supervisor(self):
        self.second.x_picking_type_id = False
        self.env.flush_all()
        Vehicle, domain = self._screen()
        view = self.env['ksw.fleet.vehicle'].with_user(self.dispatcher_user).get_views(
            [(self.action.view_id.id, 'list')])['views']['list']['arch']
        self.assertIn('default_order="x_water_state, name"', view)
        names = Vehicle.search(domain, order='x_water_state, name').mapped('name')
        self.assertEqual(names, ['IS-800', 'T-100', 'IS-700', 'TD-70'])
        self.assertNotIn('IS-900', names, 'a tanker outside his groups')

    # ------------------------------------------------------------------
    # The figures
    # ------------------------------------------------------------------
    def test_the_figures_count_each_answer(self):
        self.second.x_picking_type_id = False
        figures = self._figures()
        value = lambda key: [line['text'] for line in figures[key]['values']]  # noqa: E731
        self.assertEqual(value('all'), ['3'], 'the tedder is not a tanker to drive')
        self.assertIn('1', figures['all']['note'])
        self.assertEqual(value('ready'), ['1'])
        self.assertEqual(value('gaps'), ['1'])
        self.assertIn('No Branch', figures['gaps']['note'])
        self.assertEqual(figures['gaps']['tone'], 'warn')
        self.assertEqual(value('standing'), ['1'])

    def test_each_figure_is_a_filter_of_the_search_view(self):
        search = self.env.ref('KSW_water_delivery.view_water_tanker_search').arch
        for key, figure in self._figures().items():
            if figure['filter']:
                self.assertIn('name="%s"' % figure['filter'], search, key)

    def test_a_figure_follows_the_search(self):
        Vehicle, domain = self._screen()
        figures = {figure['key']: figure for figure in Vehicle.ksw_summary(
            domain + [('x_water_state', '=', 'standing')])['figures']}
        self.assertEqual([line['text'] for line in figures['standing']['values']], ['1'])
        self.assertFalse(figures['ready']['values'])

    # ------------------------------------------------------------------
    # The row
    # ------------------------------------------------------------------
    def _rows(self, user=None):
        Vehicle, domain = self._screen(user)
        spec = {name: {} for name in (
            'name', 'x_water_state', 'x_wt_driver', 'x_wt_driver_note', 'x_wt_clients',
            'x_wt_clients_note', 'x_wt_clients_tone', 'x_wt_last', 'x_wt_last_note',
            'x_wt_can_set_up')}
        return {row['name']: row for row in Vehicle.web_search_read(domain, spec)['records']}

    def test_the_row_says_the_driver_and_his_clients(self):
        self.driver.sudo().x_water_client_ids = [(6, 0, (self.customer | self.unrated_customer).ids)]
        rows = self._rows()
        own = rows['T-100']
        self.assertEqual(own['x_wt_clients'], '2 clients')
        self.assertIn('1 without a price', own['x_wt_clients_note'])
        self.assertIn('Test Water Customer', own['x_wt_clients_note'])
        self.assertEqual(own['x_wt_clients_tone'], 'warn')
        self.assertEqual((rows['IS-800']['x_wt_clients'], rows['IS-800']['x_wt_clients_tone']),
                         ('All', 'quiet'), 'no list of his own: every client of the branch')
        self.assertEqual(rows['IS-700']['x_wt_driver'], 'No driver')
        self.assertFalse(rows['IS-700']['x_wt_clients'])
        self.assertFalse(rows['TD-70']['x_wt_driver'], 'a tedder is never driven')

    def test_the_row_says_what_the_tanker_carries_and_delivered(self):
        """A delivery is the note the driver issues at the client: nearly all
        of them have no dispatch behind them, and they count all the same."""
        self._dispatch(self.other_driver_user)
        note = self._receive(ref='row-1').picking_id.sudo()
        self.assertEqual((note.state, note.x_vehicle_id), ('done', self.vehicle))
        self.assertFalse(note.x_dispatch_id, 'issued from the app, no desk behind it')
        rows = self._rows()
        self.assertIn('1 in hand', rows['IS-800']['x_wt_driver_note'])
        self.assertFalse(rows['IS-800']['x_wt_last'], 'sent to him is not delivered')
        self.assertEqual((rows['T-100']['x_wt_last'], rows['T-100']['x_wt_last_note']),
                         ('Today', '1 delivery'))

    def test_a_dispatch_delivered_counts_once(self):
        dispatch = self._dispatch(self.driver_user)
        self.Capture.with_user(self.driver_user)._receive(
            self._payload(ref='row-2', dispatch_id=dispatch.id), self.driver)
        self.assertEqual(dispatch.state, 'delivered')
        row = self._rows()['T-100']
        self.assertNotIn('in hand', row['x_wt_driver_note'])
        self.assertEqual((row['x_wt_last'], row['x_wt_last_note']), ('Today', '1 delivery'))

    def test_a_delivery_of_another_day_is_dated(self):
        note = self._receive(ref='row-3').picking_id.sudo()
        note.date_done = fields.Datetime.now() - timedelta(days=3)
        row = self._rows()['T-100']
        self.assertTrue(row['x_wt_last'])
        self.assertNotEqual(row['x_wt_last'], 'Today')
        self.assertFalse(row['x_wt_last_note'])

    def test_a_driver_on_two_tankers_names_the_other(self):
        self.standing.sudo().driver_id = self.driver
        self.assertIn('Also on IS-700', self._rows()['T-100']['x_wt_driver_note'])

    # ------------------------------------------------------------------
    # Who may change what
    # ------------------------------------------------------------------
    def test_only_the_supervisor_of_the_tanker_sets_it_up(self):
        rows = self._rows()
        self.assertTrue(rows['T-100']['x_wt_can_set_up'])
        self.assertFalse(rows['TD-70']['x_wt_can_set_up'], 'nothing to set up on a tedder')
        foreign = self.foreign.with_user(self.dispatcher_user)
        self.assertFalse(foreign.x_wt_can_set_up, 'a tanker outside his groups')
        # The General Manager level holds the Supervisor level: what he may
        # change is still the tankers of his own groups, and he has none.
        outsider = self.vehicle.with_user(self.gm)
        self.assertFalse(outsider.x_wt_can_set_up)
        self.assertNotIn('set_up', [entry['key'] for entry in outsider.ksw_peek()['actions']])
        with self.assertRaises(UserError):
            outsider.with_context(ksw_water_tanker_assign=True).write({'x_capacity_m3': 30.0})

    def test_set_up_keeps_the_rules_of_the_page(self):
        tanker = self.vehicle.with_user(self.dispatcher_user)
        action = tanker.action_water_set_up()
        self.assertEqual((action['target'], action['res_id']), ('new', self.vehicle.id))
        self.assertTrue(action['context'].get('ksw_water_tanker_assign'))
        dialog = self.env['ksw.fleet.vehicle'].with_user(self.dispatcher_user).get_views(
            [(action['views'][0][0], 'form')])['views']['form']['arch']
        for name in ('x_picking_type_id', 'x_capacity_m3', 'x_driver_client_ids'):
            self.assertIn('name="%s"' % name, dialog)
        saved = tanker.with_context(**action['context'])
        saved.write({'x_driver_client_ids': [(6, 0, self.customer.ids)], 'x_capacity_m3': 30.0})
        self.assertEqual(self.driver.sudo().x_water_client_ids, self.customer)

    # ------------------------------------------------------------------
    # The tanker opened beside the list
    # ------------------------------------------------------------------
    def _peek(self, vehicle, user=None):
        Vehicle, _domain = self._screen(user)
        return Vehicle.browse(vehicle.id).ksw_peek()

    def _section(self, peek, title):
        return {fact['label']: fact['value'] for section in peek['sections']
                if section['title'] == title for fact in section['facts']}

    def test_the_opened_tanker_says_what_is_missing_and_who_fixes_it(self):
        self.second.x_picking_type_id = False
        self.env.flush_all()
        peek = self._peek(self.second)
        self.assertEqual(peek['chip'], {'text': 'No Branch', 'tone': 'warn'})
        missing = self._section(peek, 'What Is Missing')
        self.assertIn(self.picking_type.display_name, missing['No branch'],
                      'where its notes are numbered meanwhile')
        self.assertIn('Vehicle Custody', self._section(self._peek(self.standing), 'What Is Missing')['No driver'])
        ready = self._peek(self.vehicle)
        self.assertEqual(ready['chip']['tone'], 'ok')
        self.assertFalse(self._section(ready, 'What Is Missing'))

    def test_the_opened_tanker_lists_the_drivers_clients(self):
        self.driver.sudo().x_water_client_ids = [(6, 0, (self.customer | self.unrated_customer).ids)]
        clients = next(block for block in self._peek(self.vehicle)['lists'] if block['key'] == 'clients')
        notes = {line['name']: line['note'] for line in clients['lines']}
        self.assertFalse(notes['Test Water Customer'])
        self.assertIn('No price', notes['Customer With No Rate'])
        everyone = next(block for block in self._peek(self.second)['lists'] if block['key'] == 'clients')
        self.assertFalse(everyone['lines'])
        self.assertIn(self.picking_type.display_name, everyone['empty'])

    def test_the_opened_tanker_lists_its_last_deliveries(self):
        self._dispatch(self.driver_user, qty=4.0)
        note = self._receive(ref='peek-1').picking_id.sudo()
        peek = self._peek(self.vehicle)
        self.assertEqual(self._section(peek, 'Driver')['In Hand Now'], '1 dispatch')
        self.assertEqual(self._section(peek, 'Driver')['Delivered Today'], '1')
        deliveries = next(block for block in peek['lists'] if block['key'] == 'deliveries')
        self.assertEqual([line['name'] for line in deliveries['lines']], [note.name])
        line = deliveries['lines'][0]
        self.assertIn('2.00', line['value'])
        self.assertIn('Test Water Customer', line['note'])
        self.assertEqual(line['action']['res_id'], note.id, "a supervisor opens his driver's note")
        shown = self.vehicle.with_user(self.dispatcher_user).action_water_deliveries()
        self.assertEqual(shown['res_model'], 'stock.picking')
        notes = self.env['stock.picking'].with_user(self.dispatcher_user).search(shown['domain'])
        self.assertEqual(notes, note)

    def test_a_note_he_may_not_read_stays_a_number(self):
        """A supervisor reads the notes of his own drivers: the tanker's note
        by a driver of another team is listed, and does not open."""
        note = self._receive(ref='peek-2').picking_id.sudo()
        self.driver.sudo().parent_id = False
        deliveries = next(block for block in self._peek(self.vehicle)['lists']
                          if block['key'] == 'deliveries')
        self.assertEqual([line['name'] for line in deliveries['lines']], [note.name])
        self.assertFalse(deliveries['lines'][0]['action'])

    def test_the_opened_tanker_names_the_drivers_other_tanker(self):
        self.standing.sudo().driver_id = self.driver
        self.env.flush_all()
        peek = self._peek(self.vehicle)
        self.assertEqual([other['item'] for other in peek['siblings']], ['IS-700'])
        self.assertIn('IS-700', self._section(peek, 'What Is Missing')['Two tankers'])

    def test_trip_volumes_are_not_added_up(self):
        self.assertFalse(self.env['ksw.fleet.vehicle']._fields['x_capacity_m3'].aggregator)
