"""The dispatcher's counter and board (Dec 2026, models/water_counter.py).

A desk enters a few hundred sales a day. The counter is the form of a
dispatch that is not made yet; the board is the list of the ones that are.
What these guard:

1. The counter's one button makes the dispatch and dispatches it together,
   takes from the page only what a sale is made of, and passes a refusal on
   as it is.
2. The next sale starts from the kind and the product of the dispatcher's
   last one, on the counter only; its quantity and its driver are asked.
3. What the page shows beside the fields: the usual quantities with what
   they cost, trips once a tanker is known, this desk's day, the branch's
   drivers in the order of their tankers, each with his load.
4. The board's figures are the filters of its search view, and every reader
   of the list can read its columns and open a row beside it.
5. New on the Dispatches page is the counter; a dispatch that exists opens on
   its own page.
"""
from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .test_water_cash import WaterCashCommon

COUNTER = 'KSW_water_delivery.view_water_dispatch_counter_form'
PAGE = 'KSW_water_delivery.view_water_dispatch_form'
BOARD = 'KSW_water_delivery.view_water_dispatch_list'


@tagged('post_install', '-at_install')
class TestWaterCounter(WaterCashCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Desk = cls.Dispatch.with_user(cls.dispatch_user).with_context(ksw_water_counter=2)
        # The first page, for as long as a database may still hold its arch.
        cls.FirstDesk = cls.Dispatch.with_user(cls.dispatch_user).with_context(ksw_water_counter=1)

    def _values(self, **extra):
        values = {
            'picking_type_id': self.picking_type.id, 'x_is_cash': True,
            'x_collected_by': 'customer', 'product_id': self.water.id, 'entered_qty': 6.0,
        }
        values.update(extra)
        return values

    def _sell(self, **extra):
        sale = self.Desk.ksw_counter_sell(self._values(**extra))
        return self.Dispatch.browse(sale['id']), sale

    # ------------------------------------------------------------------
    # 1. The one button
    # ------------------------------------------------------------------
    def test_one_button_sells_to_the_customers_tanker(self):
        dispatch, sale = self._sell()
        self.assertEqual(dispatch.state, 'delivered')
        self.assertEqual(dispatch.partner_id, self.cash_customer, 'the cash customer is given')
        self.assertEqual(dispatch.x_cash_received, 69.0, '6 x 10 + 15% VAT')
        self.assertEqual(dispatch.dispatcher_id, self.dispatch_user)
        self.assertEqual((sale['name'], sale['state']), (dispatch.name, 'delivered'))
        self.assertNotIn(dispatch.name, ('New', False))
        self.assertIn(self.water.name, sale['words'])

    def test_one_button_dispatches_to_our_driver(self):
        dispatch, sale = self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id)
        self.assertEqual((dispatch.state, sale['state']), ('dispatched', 'dispatched'))
        self.assertEqual(dispatch.vehicle_id, self.vehicle)
        self.assertEqual(dispatch.x_cash_received, 69.0)
        self.assertIn(self.driver_user.name, sale['words'])

    def test_a_sale_on_account_goes_to_the_driver(self):
        dispatch, _sale = self._sell(
            x_is_cash=False, x_collected_by='ours', partner_id=self.customer.id,
            driver_user_id=self.driver_user.id, entered_qty=2.0)
        self.assertEqual((dispatch.state, dispatch.partner_id), ('dispatched', self.customer))
        self.assertFalse(dispatch.x_cash_received)

    def test_only_a_sale_is_taken_from_the_page(self):
        """The page sends the sale; the number, the cash and the status are
        the server's to say, whatever else arrives."""
        dispatch, _sale = self._sell(
            name='MINE/1', state='cancelled', x_cash_received=1.0,
            dispatcher_id=self.driver_user.id, vehicle_id=self.vehicle.id)
        self.assertEqual(dispatch.state, 'delivered')
        self.assertNotEqual(dispatch.name, 'MINE/1')
        self.assertEqual(dispatch.x_cash_received, 69.0)
        self.assertEqual(dispatch.dispatcher_id, self.dispatch_user)
        self.assertFalse(dispatch.vehicle_id)

    def test_a_refusal_reaches_the_page_as_it_is(self):
        """A rule's refusal is not swallowed (the request rolls back, and no
        draft is left behind), and where it points at a field, it points at
        the counter's field, not at a record that went with the refusal."""
        with self.assertRaises(UserError) as refused:
            self.Desk.ksw_counter_sell(self._values(entered_qty=0.0))
        place = refused.exception.context['ksw_field']
        self.assertEqual((place['field'], place['id'], place['can_open']), ('entered_qty', False, False))

    def test_no_till_no_sale(self):
        self.picking_type.x_cash_journal_id = False
        with self.assertRaises(UserError):
            self.Desk.ksw_counter_sell(self._values())

    def test_a_cash_customer_is_never_sold_to_on_account(self):
        """Nobody to bill: not in the picker of a sale on account, and
        refused by the button whichever way it is delivered."""
        sale = self.Desk.new({'picking_type_id': self.picking_type.id, 'x_is_cash': False})
        self.assertNotIn(self.cash_customer, sale.allowed_partner_ids._origin)
        self.assertIn(self.customer, sale.allowed_partner_ids._origin)
        cash = self.Desk.new({'picking_type_id': self.picking_type.id, 'x_is_cash': True})
        self.assertIn(self.cash_customer, cash.allowed_partner_ids._origin)
        for way in ({'x_collected_by': 'customer'},
                    {'x_collected_by': 'ours', 'driver_user_id': self.driver_user.id}):
            with self.assertRaises(UserError):
                self.Desk.ksw_counter_sell(self._values(
                    x_is_cash=False, partner_id=self.cash_customer.id, **way))

    def test_another_branch_is_refused(self):
        self.picking_type.x_dispatcher_user_ids = [(5, 0, 0)]
        with self.assertRaises(UserError):
            self.Desk.ksw_counter_sell(self._values())

    # ------------------------------------------------------------------
    # 2. Where the next sale starts
    # ------------------------------------------------------------------
    FIELDS = ['picking_type_id', 'x_is_cash', 'x_collected_by', 'partner_id', 'product_id',
              'entered_qty', 'entered_uom', 'driver_user_id', 'x_buyer_name']

    def test_the_next_sale_starts_from_the_kind_and_the_product_of_the_last_one(self):
        self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id, entered_qty=32.0,
                   x_buyer_name='Abu Fahad')
        start = self.Desk.default_get(self.FIELDS)
        self.assertEqual(
            (start['picking_type_id'], start['x_is_cash'], start['x_collected_by'], start['product_id']),
            (self.picking_type.id, True, 'ours', self.water.id))
        # Asked at every sale. An empty quantity is also what keeps a key
        # pressed twice from selling twice.
        self.assertEqual(start['entered_qty'], 0.0)
        self.assertEqual(start.get('entered_uom'), 'product')
        self.assertFalse(start.get('driver_user_id'))
        self.assertFalse(start.get('x_buyer_name'))
        self.assertFalse(start.get('partner_id'))

    def test_the_first_page_still_starts_from_the_quantity_too(self):
        """A database that still holds the first counter keeps its ways
        until it is upgraded: the server is shared, the page is data."""
        self._sell(entered_qty=32.0)
        self.assertEqual(self.FirstDesk.default_get(self.FIELDS)['entered_qty'], 32.0)

    def test_only_on_the_counter(self):
        self._sell(entered_qty=32.0)
        start = self.Dispatch.with_user(self.dispatch_user).default_get(self.FIELDS)
        self.assertFalse(start.get('x_is_cash'))
        self.assertEqual(start.get('entered_qty'), 1.0, "the dispatch's own default, off the counter")

    def test_not_from_a_branch_he_left(self):
        self._sell()
        self.picking_type.x_dispatcher_user_ids = [(5, 0, 0)]
        start = self.Desk.default_get(self.FIELDS)
        self.assertFalse(start.get('x_is_cash'))
        self.assertNotEqual(start.get('picking_type_id'), self.picking_type.id)

    def test_not_from_another_desk(self):
        other = self.dispatch_user.copy({'login': 'second.desk@ksw.test', 'name': 'Second Desk'})
        self.picking_type.x_dispatcher_user_ids = [(4, other.id)]
        self._sell()
        start = self.Dispatch.with_user(other).with_context(ksw_water_counter=2).default_get(self.FIELDS)
        self.assertFalse(start.get('x_is_cash'))
        self.assertEqual(start['entered_qty'], 0.0)

    def test_the_counter_opens_on_the_last_kind_of_sale_and_asks_the_quantity(self):
        self._sell()
        self.env.invalidate_all()
        form = Form(self.Desk, view=COUNTER)
        self.assertTrue(form.x_is_cash)
        self.assertEqual(form.x_collected_by, 'customer')
        self.assertEqual(form.partner_id, self.cash_customer)
        self.assertEqual(form.product_id, self.water)
        self.assertEqual(form.entered_qty, 0.0, 'no quantity is assumed')
        self.assertFalse(form.x_cash_amount, 'and so nothing to collect yet')
        form.entered_qty = 6.0
        self.assertEqual(form.x_cash_amount, 69.0)
        self.assertIn('11.50', form.x_sale_note, 'the price of one, VAT included, as the amount is')
        form.entered_qty = 2.0
        self.assertEqual(form.x_cash_amount, 23.0)

    def test_the_page_is_the_steps_in_the_order_they_are_said_and_one_button(self):
        arch = etree.fromstring(self.Desk.get_view(self.env.ref(COUNTER).id, 'form')['arch'])
        self.assertEqual(arch.xpath("//widget[@name='ksw_desk_step']/@step"),
                         ['kind', 'client', 'product', 'quantity', 'driver'])
        answers = [step.xpath('.//field/@name') for step in arch.xpath("//div[hasclass('o_ksw_desk_step')]")]
        self.assertEqual(answers, [['x_is_cash', 'x_collected_by'], ['partner_id'], ['product_id'],
                                   ['entered_qty'], ['driver_user_id']])
        self.assertEqual(len(arch.xpath("//widget[@name='ksw_desk_bar']")), 1)
        self.assertFalse(arch.xpath('//button'), "the one button is the bar's")

    def test_a_dispatcher_of_one_branch_is_not_asked_which(self):
        self.assertTrue(self.Desk.new({}).x_branch_given)
        other = self.picking_type.copy({'name': 'Second Branch', 'sequence_code': 'SB2'})
        other.x_dispatcher_user_ids = [(4, self.dispatch_user.id)]
        self.env.invalidate_all()
        self.assertFalse(self.Desk.new({}).x_branch_given)

    def test_switching_cash_keeps_who_delivers_on_the_counter_only(self):
        self.env.invalidate_all()
        counter = Form(self.Desk, view=COUNTER)
        counter.x_collected_by = 'ours'
        counter.x_is_cash = True
        self.assertEqual(counter.x_collected_by, 'ours', 'the two choices sit side by side')
        counter.x_is_cash = False
        self.assertEqual(counter.x_collected_by, 'ours')
        page = Form(self.Dispatch.with_user(self.dispatch_user), view=PAGE)
        page.x_is_cash = True
        self.assertEqual(page.x_collected_by, 'customer', "the dispatch's own page is unchanged")

    # ------------------------------------------------------------------
    # 3. Beside the fields
    # ------------------------------------------------------------------
    def test_the_usual_quantities_most_common_first(self):
        for quantity in (6.0, 32.0, 6.0, 5.0, 6.0, 32.0):
            self._sell(entered_qty=quantity)
        sale = self.Desk.new({'picking_type_id': self.picking_type.id, 'product_id': self.water.id})
        self.assertEqual(sale.x_usual_qtys, [6.0, 32.0, 5.0])
        other = self.Desk.new({'picking_type_id': self.picking_type.id,
                               'product_id': self.water_other.id})
        self.assertFalse(other.x_usual_qtys)

    def test_a_usual_quantity_says_what_it_costs_in_cash(self):
        """The buyer asks the price first: each button answers, with the
        figure the sale itself will show."""
        for quantity in (6.0, 2.0, 6.0):
            self._sell(entered_qty=quantity)
        sale = {'picking_type_id': self.picking_type.id, 'product_id': self.water.id,
                'x_collected_by': 'customer'}
        cash = self.Desk.new(dict(sale, x_is_cash=True, partner_id=self.cash_customer.id,
                                  entered_qty=3.0))
        self.assertEqual([one['qty'] for one in cash.x_quick_qtys], [6.0, 2.0])
        self.assertIn('69.00', cash.x_quick_qtys[0]['amount'])
        self.assertIn('23.00', cash.x_quick_qtys[1]['amount'])
        self.assertEqual((cash.entered_qty, cash.x_cash_amount), (3.0, 34.5),
                         'asking a price changes nothing of the sale')
        account = self.Desk.new(dict(sale, x_is_cash=False, partner_id=self.customer.id))
        self.assertEqual([(one['qty'], one['amount']) for one in account.x_quick_qtys],
                         [(6.0, ''), (2.0, '')], 'nothing is collected on account')

    def test_trips_only_once_our_tanker_is_known(self):
        new = self.Desk.new
        self.assertFalse(new({'x_collected_by': 'customer'}).x_trip_allowed)
        self.assertFalse(new({'x_collected_by': 'ours'}).x_trip_allowed, 'no driver, no tanker yet')
        self.assertTrue(new({'x_collected_by': 'ours', 'vehicle_id': self.vehicle.id}).x_trip_allowed)
        self.assertTrue(new({'x_collected_by': 'ours', 'entered_uom': 'trip'}).x_trip_allowed,
                        'a sale already in trips can go back')

    def test_the_unit_by_its_name(self):
        sale = self.Desk.new({'product_id': self.water.id})
        self.assertEqual((sale.x_unit_name, sale.x_product_unit), ('m³', 'm³'))
        sale.entered_uom = 'trip'
        self.assertEqual((sale.x_unit_name, sale.x_product_unit), ('trips', 'm³'))

    def test_this_desk_today(self):
        other = self.dispatch_user.copy({'login': 'second.desk@ksw.test', 'name': 'Second Desk'})
        self.picking_type.x_dispatcher_user_ids = [(4, other.id)]
        self.Dispatch.with_user(other).ksw_counter_sell(self._values(entered_qty=100.0))
        self._sell()
        last, _sale = self._sell(entered_qty=2.0)
        self._sell(x_is_cash=False, x_collected_by='ours', partner_id=self.customer.id,
                   driver_user_id=self.driver_user.id)
        self.env.invalidate_all()
        desk = self.Desk.new({})
        self.assertEqual(desk.x_desk_count, 3)
        self.assertEqual(desk.x_desk_cash, 69.0 + 23.0)
        self.assertEqual(desk.x_desk_last_id.x_is_cash, False)
        self.assertIn(self.driver_user.name, desk.x_desk_last_note)
        self.assertTrue(last.exists())

    def test_a_driver_is_listed_with_his_tanker_and_load(self):
        Users = self.env['res.users'].with_user(self.dispatch_user)
        picker = Users.with_context(formatted_display_name=True, ksw_water_driver_facts=True)
        name = picker.browse(self.driver_user.id).display_name
        self.assertIn('\t --', name)
        self.assertIn(self.vehicle.display_name, name)
        self.assertIn('free', name)
        self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id)
        self.env.invalidate_all()
        self.assertIn('1 in hand', picker.browse(self.driver_user.id).display_name)
        # Everywhere else a user is his name.
        self.assertEqual(Users.browse(self.driver_user.id).display_name, self.driver_user.name)
        self.assertEqual(
            Users.with_context(formatted_display_name=True).browse(self.driver_user.id).display_name,
            self.driver_user.name)

    def _tanker(self, name, user):
        return self.env['ksw.fleet.vehicle'].create({
            'name': name, 'client_id': self.company.partner_id.id, 'vehicle_type': 'trailer',
            'plate_number': 'KSW %s' % name, 'driver_id': user.employee_id.id,
            'state': 'confirmed', 'x_capacity_m3': 6.0,
            'x_picking_type_id': self.picking_type.id,
        })

    def test_the_drivers_stand_in_the_order_of_their_tankers(self):
        """One button each, where the dispatcher's eye last found him: by
        tanker number (99 before 253), never by who is busy."""
        # Numbers no real tanker carries (a name is unique per owner).
        tankers = self.vehicle | self._tanker('ZK99', self.other_driver_user) \
            | self._tanker('ZK253', self._make_driver('Driver Three')) \
            | self._tanker('39000', self._make_driver('Driver   Four '))
        self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id)
        self.env.invalidate_all()
        sale = self.Desk.new({'picking_type_id': self.picking_type.id, 'x_collected_by': 'ours'})
        everyone = sale.x_driver_choices
        self.assertEqual({row['id'] for row in everyone}, set(sale.allowed_driver_user_ids._origin.ids),
                         'the buttons are the picker, no more and no less')
        # The database may hold tankers of its own that every branch may use:
        # the order is read among the four of this test.
        ours = set(tankers.mapped('display_name'))
        rows = [row for row in everyone if row['tanker'] in ours]
        by_name = {tanker.name: tanker.display_name for tanker in tankers}
        self.assertEqual([row['tanker'] for row in rows],
                         [by_name[name] for name in ('39000', 'T-100', 'ZK99', 'ZK253')])
        self.assertEqual(rows[0]['name'], 'Driver Four', 'a name is said without its stray spaces')
        self.assertEqual([row['hand'] for row in rows], [0, 1, 0, 0])
        self.assertEqual(rows[1]['id'], self.driver_user.id)
        pickup = self.Desk.new({'picking_type_id': self.picking_type.id, 'x_collected_by': 'customer'})
        self.assertFalse(pickup.x_driver_choices, "nobody to choose for the customer's own tanker")

    # ------------------------------------------------------------------
    # 4. The board
    # ------------------------------------------------------------------
    def _figures(self, user=None, domain=()):
        Board = self.Dispatch.with_user(user or self.dispatch_user)
        return {figure['key']: figure for figure in Board.ksw_summary(list(domain))['figures']}

    def test_the_figures_are_what_is_out_and_what_today_brought(self):
        mine = [('picking_type_id', '=', self.picking_type.id)]
        before = self._figures(domain=mine)
        self.assertFalse(before['out']['values'])
        self._sell()
        self._sell(entered_qty=2.0)
        out, _sale = self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id)
        back, _sale = self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id,
                                 x_is_cash=False, partner_id=self.customer.id, entered_qty=1.0)
        back._water_driver_unable(self.driver, 'closed')
        self.env.invalidate_all()
        figures = self._figures(domain=mine)
        self.assertEqual(figures['out']['values'][0]['text'], '1')
        self.assertEqual(figures['returned']['values'][0]['text'], '1')
        self.assertEqual(figures['delivered']['values'][0]['text'], '2')
        # 69 + 23 at the desk, 69 with the driver: cash is taken when it is sold.
        self.assertEqual(figures['cash']['values'][0]['text'], '161.00')
        self.assertFalse(figures['drafts']['values'])
        self.assertEqual(out.state, 'dispatched')

    def test_every_figure_is_a_filter_of_the_search_view(self):
        arch = etree.fromstring(self.Dispatch.get_view(
            self.env.ref('KSW_water_delivery.view_water_dispatch_search').id, 'search')['arch'])
        filters = set(arch.xpath('//filter/@name'))
        for key, figure in self._figures().items():
            self.assertIn(figure.get('filter'), filters, 'the figure %s filters nothing' % key)

    def test_a_filter_shows_what_its_figure_counted(self):
        self._sell()
        self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id)
        arch = etree.fromstring(self.Dispatch.get_view(
            self.env.ref('KSW_water_delivery.view_water_dispatch_search').id, 'search')['arch'])
        domains = {node.get('name'): node.get('domain') for node in arch.xpath('//filter[@domain]')}
        self.assertIn("('state', '=', 'dispatched')", domains['with_driver'])
        self.assertIn('x_returned_reason', domains['returned'])
        self.assertIn('to_utc', domains['delivered_today'], "today starts at the reader's midnight")
        self.assertIn('to_utc', domains['cash_today'])

    def _columns(self, user):
        Board = self.Dispatch.with_user(user)
        view = Board.get_view(self.env.ref(BOARD).id, 'list')
        return Board, {
            name: {'fields': {'display_name': {}}} if Board._fields[name].relational else {}
            for name in view['models']['ksw.water.dispatch'] if name in Board._fields}

    def test_every_reader_of_the_board_reads_its_columns_and_opens_a_row(self):
        dispatch, _sale = self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id)
        pickup, _sale = self._sell()
        billing = self.env['res.users'].create({
            'name': 'Board Billing', 'login': 'board.billing@ksw.test',
            'group_ids': [(6, 0, [self.env.ref('KSW_water_delivery.group_water_billing').id])]})
        # The desk and billing read both; a supervisor reads his team's
        # drivers' dispatches, so not the sale nobody of his delivered.
        for user, seen in ((self.dispatch_user, dispatch | pickup),
                           (self.dispatcher_user, dispatch), (billing, dispatch | pickup)):
            self.env.invalidate_all()
            Board, spec = self._columns(user)
            rows = Board.web_search_read([('id', 'in', (dispatch | pickup).ids)], spec)['records']
            self.assertEqual({r['id'] for r in rows}, set(seen.ids), user.name)
            row = next(r for r in rows if r['id'] == dispatch.id)
            self.assertEqual(row['x_board_client'], 'Cash Sale')
            self.assertEqual(row['x_board_driver'], self.driver_user.name)
            self.assertIn(self.vehicle.display_name, row['x_board_driver_note'])
            for record in seen:
                peek = record.with_user(user).ksw_peek()
                self.assertEqual(peek['title'], record.name)
                self.assertTrue(peek['sections'])
                self.assertEqual(peek['flow'][0]['current'], True)
            Board.ksw_summary([])

    def test_the_row_opened_says_where_it_is(self):
        dispatch, _sale = self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id)
        other, _sale = self._sell(x_collected_by='ours', driver_user_id=self.driver_user.id,
                                  entered_qty=2.0)
        peek = dispatch.with_user(self.dispatch_user).ksw_peek()
        self.assertEqual(peek['chip']['tone'], 'info')
        self.assertEqual(peek['open']['res_id'], dispatch.id)
        self.assertEqual([row['id'] for row in peek['siblings']], [other.id])
        facts = {fact['label']: fact['value'] for section in peek['sections'] for fact in section['facts']}
        self.assertEqual(facts['Driver'], self.driver_user.name)
        self.assertEqual(facts['Tanker'], self.vehicle.display_name)
        self.assertIn('Payment', facts)
        self.assertNotIn('Buyer', facts, 'an empty fact is not a row')
        pickup, _sale = self._sell()
        kinds = [doc['kind'] for doc in pickup.with_user(self.dispatch_user).ksw_peek()['flow']]
        self.assertEqual(kinds[:2], ['Dispatch', 'Delivery Note'])

    # ------------------------------------------------------------------
    # 5. One page each
    # ------------------------------------------------------------------
    def test_new_on_the_dispatches_page_is_the_counter(self):
        action = self.env['ir.actions.act_window']._for_xml_id(
            'KSW_water_delivery.action_water_dispatches')
        views = dict((mode, view_id) for view_id, mode in action['views'])
        self.assertEqual(views['form'], self.env.ref(COUNTER).id)
        self.assertEqual(views['list'], self.env.ref(BOARD).id)
        self.assertIn("'ksw_water_counter': 2", str(action['context']),
                      'the page this server serves, not the first one')

    def test_a_dispatch_that_exists_opens_on_its_own_page(self):
        dispatch, _sale = self._sell()
        self.assertEqual(self.Dispatch.get_view(False, 'form')['id'], self.env.ref(PAGE).id,
                         'the counter is never the form a link opens')
        action = dispatch.with_user(self.dispatch_user).action_open_dispatch()
        self.assertEqual(action['res_id'], dispatch.id)
        self.assertEqual(action['views'][0][0], self.env.ref(PAGE).id)
        waiting = self.env['ir.actions.act_window']._for_xml_id(
            'KSW_water_delivery.action_water_dispatches_waiting')
        self.assertIn("'create': False", str(waiting['context']))

    def test_the_delivery_note_opens_for_whoever_may_read_it(self):
        pickup, _sale = self._sell()
        self.env.invalidate_all()
        self.assertFalse(pickup.with_user(self.dispatch_user).x_can_open_note,
                         'a dispatcher has no stock rights')
        self.assertTrue(pickup.with_user(self.env.ref('base.user_admin')).x_can_open_note)
