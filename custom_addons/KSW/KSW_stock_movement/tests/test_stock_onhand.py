from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestStockOnHand(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Warehouse = cls.env['stock.warehouse']
        cls.main = Warehouse.create({'name': 'KSW OH Main Store', 'code': 'KOH1'})
        cls.branch = Warehouse.create({'name': 'KSW OH Branch Store', 'code': 'KOH2'})
        cls.stock = cls.main.lot_stock_id
        cls.far = cls.branch.lot_stock_id
        cls.shelf = cls.env['stock.location'].create({
            'name': 'Shelf 7', 'usage': 'internal', 'location_id': cls.stock.id})
        cls.supplier = cls.env.ref('stock.stock_location_suppliers')
        cls.customer = cls.env.ref('stock.stock_location_customers')
        Product = cls.env['product.product']
        cls.tyre = Product.create({
            'name': 'KSW OH Tyre', 'default_code': 'OH-TYRE', 'type': 'consu',
            'is_storable': True, 'standard_price': 10.0})
        cls.filter = Product.create({
            'name': 'KSW OH Filter', 'default_code': 'OH-FILTER', 'type': 'consu',
            'is_storable': True, 'standard_price': 25.0})
        cls.unused = Product.create({
            'name': 'KSW OH Never Stocked', 'default_code': 'OH-NEVER', 'type': 'consu',
            'is_storable': True})
        cls.Wizard = cls.env['ksw.stock.onhand.wizard']
        cls.Line = cls.env['ksw.stock.onhand.line']

    def _move(self, src, dest, qty, product=None, days_ago=0, done=True):
        product = product or self.tyre
        move = self.env['stock.move'].create({
            'product_id': product.id, 'product_uom': product.uom_id.id,
            'product_uom_qty': qty, 'location_id': src.id, 'location_dest_id': dest.id,
        })
        move._action_confirm()
        if not done:
            return move
        move._action_assign()
        move.quantity = qty
        move.picked = True
        move._action_done()
        if days_ago:
            when = fields.Datetime.now() - timedelta(days=days_ago)
            move.write({'date': when})
            move.move_line_ids.write({'date': when})
        return move

    def _show(self, **vals):
        wizard = self.Wizard.create(dict(
            {'warehouse_ids': [(6, 0, (self.main | self.branch).ids)]}, **vals))
        return wizard, wizard.action_show()

    def _rows(self, **vals):
        return self._show(**vals)[0].line_ids

    def _row(self, rows, location, product=None):
        return rows.filtered(
            lambda r: r.location_id == location and r.product_id == (product or self.tyre))

    def _figures(self, rows):
        summary = self.Line.ksw_summary([('id', 'in', rows.ids)])
        return {figure['key']: figure for figure in summary['figures']}

    # ------------------------------------------------------------------
    # Quantities
    # ------------------------------------------------------------------
    def test_a_row_per_item_and_stock_is_odoos_own_on_hand(self):
        self._move(self.supplier, self.stock, 10.0)
        self._move(self.stock, self.customer, 3.0)
        self._move(self.supplier, self.far, 4.0)
        self._move(self.supplier, self.stock, 6.0, product=self.filter)
        rows = self._rows()
        self.assertEqual(len(rows), 3, 'one row per item and stock, and none for what is not there')
        self.assertEqual(self._row(rows, self.stock).qty, 7.0)
        self.assertEqual(self._row(rows, self.far).qty, 4.0)
        self.assertEqual(self._row(rows, self.stock, self.filter).qty, 6.0)
        for warehouse in (self.main, self.branch):
            listed = sum(rows.filtered(
                lambda r: r.warehouse_id == warehouse and r.product_id == self.tyre).mapped('qty'))
            self.assertEqual(listed, self.tyre.with_context(warehouse_id=warehouse.id).qty_available)
        self.assertNotIn(self.unused, rows.product_id)
        self.assertEqual(self._row(rows, self.stock).state, 'stock')
        self.assertEqual(self._row(rows, self.stock).item_code, 'OH-TYRE')

    def test_an_earlier_day_takes_the_later_movements_off_again(self):
        self._move(self.supplier, self.stock, 10.0, days_ago=40)
        self._move(self.stock, self.customer, 3.0, days_ago=20)
        self._move(self.stock, self.customer, 2.0)
        day = fields.Date.today() - timedelta(days=10)
        rows = self._rows(as_of='custom', date=day)
        self.assertEqual(self._row(rows, self.stock).qty, 7.0)
        self.assertEqual(self._row(self._rows(), self.stock).qty, 5.0)
        # As Odoo's own "Inventory at Date" counts it.
        at_date = self.tyre.with_context(warehouse_id=self.main.id, to_date=fields.Datetime.to_string(
            fields.Datetime.now() - timedelta(days=10)))
        self.assertEqual(self._row(rows, self.stock).qty, at_date.qty_available)
        # Before the first receipt there was nothing, and nothing is listed.
        self.assertFalse(self._rows(as_of='custom', date=fields.Date.today() - timedelta(days=60)))

    def test_a_day_that_has_not_come_is_refused(self):
        wizard = self.Wizard.create({'as_of': 'custom', 'date': fields.Date.today() + timedelta(days=3)})
        with self.assertRaises(UserError):
            wizard.action_show()

    def test_it_agrees_with_the_stock_movement_report(self):
        self._move(self.supplier, self.stock, 12.0, days_ago=3)
        self._move(self.stock, self.customer, 5.0, days_ago=2)
        self._move(self.stock, self.far, 2.0, days_ago=1)
        rows = self._rows()
        movement = self.env['ksw.stock.movement.wizard'].create({
            'warehouse_ids': [(6, 0, (self.main | self.branch).ids)],
            'product_ids': [(6, 0, self.tyre.ids)], 'period': 'this_year', 'layout': 'flat',
            'date_from': fields.Date.today() - timedelta(days=30), 'date_to': fields.Date.today()})
        movement.action_show()
        for location in (self.stock, self.far):
            closing = movement.line_ids.filtered(lambda r: r.location_id == location)[:1].balance_location
            self.assertEqual(self._row(rows, location).qty, closing)

    # ------------------------------------------------------------------
    # Value
    # ------------------------------------------------------------------
    def test_value_is_what_is_on_hand_at_the_unit_cost(self):
        self._move(self.supplier, self.stock, 7.0)
        row = self._row(self._rows(), self.stock)
        cost = self.tyre.avg_cost if 'avg_cost' in self.tyre._fields else self.tyre.standard_price
        self.assertTrue(cost)
        self.assertEqual(row.unit_cost, cost)
        self.assertEqual(row.value, row.currency_id.round(7.0 * cost))
        self.assertEqual(row.currency_id, self.env.company.currency_id)

    # ------------------------------------------------------------------
    # What wants attention
    # ------------------------------------------------------------------
    def test_a_stock_that_ran_out_is_listed_only_when_asked(self):
        self._move(self.supplier, self.stock, 5.0, product=self.filter, days_ago=5)
        self._move(self.stock, self.customer, 5.0, product=self.filter)
        self.assertFalse(self._row(self._rows(), self.stock, self.filter))
        rows = self._rows(include_zero=True)
        row = self._row(rows, self.stock, self.filter)
        self.assertEqual((row.qty, row.state, row.last_kind), (0.0, 'zero', 'out'))
        self.assertNotIn(self.unused, rows.product_id, 'an item that never was there did not run out')
        self.assertEqual(self._figures(rows)['zero']['values'], [{'text': '1'}])

    def test_a_stock_below_zero_is_flagged(self):
        self._move(self.stock, self.customer, 2.0, product=self.filter)
        rows = self._rows()
        row = self._row(rows, self.stock, self.filter)
        self.assertEqual((row.qty, row.state, row.negative_rows), (-2.0, 'negative', 1))
        figures = self._figures(rows)
        self.assertEqual(figures['negative']['values'], [{'text': '1'}])
        self.assertEqual(figures['negative']['filter'], 'f_negative')
        self.assertEqual(row.ksw_peek()['chip']['tone'], 'bad')

    def test_not_moving_is_counted_from_the_last_movement(self):
        self._move(self.supplier, self.stock, 8.0, days_ago=120)
        self._move(self.supplier, self.far, 1.0, days_ago=5)
        rows = self._rows()
        old, fresh = self._row(rows, self.stock), self._row(rows, self.far)
        self.assertTrue(old.idle)
        self.assertEqual((old.idle_days, old.idle_rows, old.last_kind), (120, 1, 'in'))
        self.assertFalse(fresh.idle)
        figure = self._figures(rows)['idle']
        self.assertTrue(figure['values'])
        self.assertEqual(figure['filter'], 'f_idle')
        self.assertIn('90', figure['note'])
        # The number of days is the reader's to choose.
        self.assertFalse(self._row(self._rows(idle_days=200), self.stock).idle)
        # Counted to the day of the report, not to today.
        earlier = self._rows(as_of='custom', date=fields.Date.today() - timedelta(days=100))
        self.assertEqual(self._row(earlier, self.stock).idle_days, 20)

    # ------------------------------------------------------------------
    # Columns that appear only when there is something to say
    # ------------------------------------------------------------------
    def test_a_shelf_and_what_is_on_its_way(self):
        self._move(self.supplier, self.shelf, 3.0)
        wizard, action = self._show()
        row = self._row(wizard.line_ids, self.shelf)
        self.assertEqual((row.sublocation, row.warehouse_id), ('Shelf 7', self.main))
        context = action['context']
        self.assertTrue(context['ksw_oh_sublocation'])
        self.assertFalse(context['ksw_oh_incoming'] or context['ksw_oh_outgoing'] or context['ksw_oh_reserved'])

        self._move(self.supplier, self.far, 6.0, done=False)
        self._move(self.shelf, self.customer, 1.0, done=False)
        wizard, action = self._show()
        self.assertEqual(self._row(wizard.line_ids, self.far).incoming, 6.0)
        self.assertEqual(self._row(wizard.line_ids, self.far).qty, 0.0)
        self.assertEqual(self._row(wizard.line_ids, self.shelf).outgoing, 1.0)
        self.assertTrue(action['context']['ksw_oh_incoming'] and action['context']['ksw_oh_outgoing'])
        # What was planned on an earlier day is not kept: only the stock is.
        past, action = self._show(as_of='custom', date=fields.Date.today() - timedelta(days=1))
        self.assertFalse(action['context']['ksw_oh_incoming'])

    def test_show_opens_the_list_grouped_as_asked(self):
        self._move(self.supplier, self.stock, 1.0)
        wizard, action = self._show()
        self.assertEqual(action['res_model'], 'ksw.stock.onhand.line')
        self.assertEqual(action['context']['group_by'], ['warehouse_id'])
        self.assertEqual(action['views'][0][0], self.env.ref(
            'KSW_stock_movement.view_stock_onhand_line_list_expanded').id)
        _wizard, action = self._show(layout='collapsed', group_by='product', group_by_2='warehouse')
        self.assertEqual(action['context']['group_by'], ['product_id', 'warehouse_id'])
        _wizard, action = self._show(layout='flat')
        self.assertEqual(action['context']['group_by'], [])
        chips = {chip['label']: chip['value'] for chip in wizard.ksw_selection()}
        self.assertIn('Now', chips['As of'])
        self.assertIn('KSW OH Main Store', chips['Stocks'])

    # ------------------------------------------------------------------
    # The row opened beside the list
    # ------------------------------------------------------------------
    def test_the_opened_row_lists_its_last_movements_and_leads_on(self):
        self._move(self.supplier, self.stock, 10.0, days_ago=3)
        self._move(self.stock, self.customer, 4.0, days_ago=2)
        self._move(self.stock, self.far, 1.0, days_ago=1)
        rows = self._rows()
        row = self._row(rows, self.stock)
        peek = row.ksw_peek()
        self.assertEqual(peek['title'], 'KSW OH Tyre')
        self.assertIn('OH-TYRE', peek['date'])

        movements = peek['lists'][0]['lines']
        self.assertEqual(len(movements), 3)
        # Newest first, each signed and with what was left after it.
        self.assertIn('-1.00', movements[0]['value'])
        self.assertIn('+10.00', movements[2]['value'])
        self.assertIn('5.00', movements[0]['note'])
        self.assertIn('10.00', movements[2]['note'])

        self.assertEqual([entry['key'] for entry in peek['actions']], ['movements', 'count', 'item'])
        self.assertEqual(peek['siblings'][0]['id'], self._row(rows, self.far).id)
        facts = {fact['label']: fact for section in peek['sections'] for fact in section['facts']}
        self.assertIn('6.00', facts['In All Stocks Listed']['value'])
        self.assertEqual(facts['Item']['filter'], {
            'field': 'product_id', 'value': self.tyre.id, 'label': self.tyre.display_name})

        # Movements: the Stock Movement report, on this item in this stock.
        action = row.action_movements()
        self.assertEqual(action['res_model'], 'ksw.stock.movement.line')
        moved = self.env['ksw.stock.movement.line'].search(action['domain'])
        self.assertEqual(moved.product_id, self.tyre)
        self.assertEqual(moved.location_id, self.stock)
        self.assertEqual(sum(moved.mapped('qty_net')), row.qty)
        # Count: Odoo's Physical Inventory, on this item in this stock.
        count = row.action_count()
        self.assertEqual(count['res_model'], 'stock.quant')
        self.assertEqual(self.env['stock.quant'].search(count['domain']).quantity, row.qty)
        self.assertEqual(row.action_open_item()['res_id'], self.tyre.id)

        # A day gone by is not counted now.
        past = self._row(self._rows(as_of='custom', date=fields.Date.today() - timedelta(days=2)), self.stock)
        self.assertNotIn('count', [entry['key'] for entry in past.ksw_peek()['actions']])
        self.assertEqual(len(past.ksw_peek()['lists'][0]['lines']), 2)

    # ------------------------------------------------------------------
    # Who and where
    # ------------------------------------------------------------------
    def test_an_inventory_user_runs_it(self):
        self._move(self.supplier, self.stock, 2.0)
        user = new_test_user(self.env, 'oh_store_keeper', groups='stock.group_stock_user')
        wizard = self.Wizard.with_user(user).create({'warehouse_ids': [(6, 0, self.main.ids)]})
        action = wizard.action_show()
        rows = self.Line.with_user(user).search(action['domain'])
        self.assertEqual(rows.qty, 2.0)
        self.assertTrue(rows.ksw_peek()['lists'][0]['lines'])
        self.assertTrue(self.Line.with_user(user).ksw_summary(action['domain'])['figures'])
        self.assertEqual(rows.action_movements()['res_model'], 'ksw.stock.movement.line')

    def test_the_report_takes_the_place_of_odoos_stock_list(self):
        menu = self.env.ref('KSW_stock_movement.menu_stock_onhand')
        self.assertEqual(menu.action, self.env.ref('KSW_stock_movement.action_stock_onhand_wizard'))
        self.assertEqual(menu.parent_id, self.env.ref('stock.menu_warehouse_report'))
        # One way to the stock on hand, not two.
        self.assertFalse(self.env.ref('stock.menu_product_stock').active)
