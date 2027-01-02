from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestStockMovement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        stock = cls.env.ref('stock.stock_location_stock')
        Location = cls.env['stock.location']
        cls.loc_a = Location.create({'name': 'KSW Test A', 'usage': 'internal',
                                     'location_id': stock.id})
        cls.loc_b = Location.create({'name': 'KSW Test B', 'usage': 'internal',
                                     'location_id': stock.id})
        cls.supplier = cls.env.ref('stock.stock_location_suppliers')
        cls.customer = cls.env.ref('stock.stock_location_customers')
        cls.product = cls.env['product.product'].create({
            'name': 'KSW Test Water', 'type': 'consu', 'is_storable': True})
        cls.other = cls.env['product.product'].create({
            'name': 'KSW Test Other', 'type': 'consu', 'is_storable': True})

    def _move(self, src, dest, qty, product=None, days_ago=0, done=True):
        product = product or self.product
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

    def _summary(self, domain):
        """The band's figures, by key."""
        summary = self.env['ksw.stock.movement.line'].ksw_summary(domain)
        return dict(summary, figures={figure['key']: figure for figure in summary['figures']})

    def _rows(self, **vals):
        wizard = self.env['ksw.stock.movement.wizard'].create(dict(
            {'location_ids': [(6, 0, self.loc_a.ids)], 'product_ids': [(6, 0, self.product.ids)]},
            **vals))
        action = wizard.action_show()
        return wizard.line_ids, action

    def test_in_and_out_give_the_closing_balance(self):
        self._move(self.supplier, self.loc_a, 10.0)
        self._move(self.loc_a, self.customer, 4.0)
        rows, _action = self._rows(show_opening=False)
        self.assertEqual(sorted(rows.mapped('kind')), ['in', 'out'])
        self.assertEqual(sum(rows.mapped('qty_in')), 10.0)
        self.assertEqual(sum(rows.mapped('qty_out')), 4.0)
        self.assertEqual(sum(rows.mapped('qty_net')), 6.0)
        out = rows.filtered(lambda r: r.kind == 'out')
        self.assertEqual(out.location_id, self.loc_a)
        self.assertEqual(out.other_location_id, self.customer)

    def test_a_transfer_between_two_chosen_stocks_is_two_rows(self):
        self._move(self.loc_a, self.loc_b, 3.0)
        rows, _action = self._rows(
            location_ids=[(6, 0, (self.loc_a | self.loc_b).ids)], show_opening=False)
        out = rows.filtered(lambda r: r.kind == 'out')
        in_ = rows.filtered(lambda r: r.kind == 'in')
        self.assertEqual((out.location_id, out.qty_net), (self.loc_a, -3.0))
        self.assertEqual((in_.location_id, in_.qty_net), (self.loc_b, 3.0))
        self.assertEqual(sum(rows.mapped('qty_net')), 0.0)

    def test_the_opening_row_carries_what_moved_before_the_period(self):
        self._move(self.supplier, self.loc_a, 7.0, days_ago=40)
        self._move(self.loc_a, self.customer, 2.0)
        rows, _action = self._rows(show_opening=True)
        opening = rows.filtered(lambda r: r.kind == 'opening')
        self.assertEqual(opening.qty_net, 7.0)
        self.assertEqual(opening.date, self.env['ksw.stock.movement.wizard']._report_today().replace(day=1))
        self.assertEqual(sum(rows.mapped('qty_net')), 5.0, 'opening + in - out = closing')

    def test_pending_moves_only_when_asked(self):
        self._move(self.supplier, self.loc_a, 9.0)
        self._move(self.loc_a, self.customer, 5.0, done=False)
        rows, _action = self._rows(show_opening=False)
        self.assertFalse(rows.filtered(lambda r: r.state == 'pending'))
        rows, _action = self._rows(show_opening=False, include_pending=True)
        pending = rows.filtered(lambda r: r.state == 'pending')
        self.assertEqual((pending.kind, pending.qty_out), ('out', 5.0))

    def test_the_item_filter_leaves_other_items_out(self):
        self._move(self.supplier, self.loc_a, 1.0, product=self.other)
        self._move(self.supplier, self.loc_a, 2.0)
        rows, _action = self._rows(show_opening=False)
        self.assertEqual(rows.product_id, self.product)

    def test_a_warehouse_covers_every_location_inside_it(self):
        self._move(self.supplier, self.loc_a, 4.0)
        warehouse = self.env.ref('stock.warehouse0')
        rows, _action = self._rows(location_ids=[(5,)],
                                   warehouse_ids=[(6, 0, warehouse.ids)], show_opening=False)
        self.assertIn(self.loc_a, rows.location_id)

    def test_show_opens_the_grouped_list(self):
        self._move(self.supplier, self.loc_a, 1.0)
        _rows, action = self._rows(group_by='product', group_by_2='location')
        self.assertEqual(action['res_model'], 'ksw.stock.movement.line')
        self.assertEqual(action['context']['group_by'], ['product_id', 'location_id'])

    def test_dates_the_wrong_way_round_are_refused(self):
        wizard = self.env['ksw.stock.movement.wizard'].create({
            'date_from': fields.Date.today(), 'date_to': fields.Date.today() - timedelta(days=1)})
        with self.assertRaises(UserError):
            wizard.action_show()

    def test_no_opening_row_unless_asked(self):
        self._move(self.supplier, self.loc_a, 7.0, days_ago=40)
        self._move(self.loc_a, self.customer, 2.0)
        rows, _action = self._rows()
        self.assertFalse(rows.filtered(lambda r: r.kind == 'opening'))
        self.assertEqual(rows.kind, 'out')

    def test_a_sales_delivery_carries_its_price_and_vat(self):
        if 'sale_line_id' not in self.env['stock.move']._fields:
            self.skipTest('Sales is not installed')
        tax = self.env['account.tax'].create({
            'name': 'KSW SM VAT 15', 'amount': 15.0, 'amount_type': 'percent',
            'type_tax_use': 'sale'})
        partner = self.env['res.partner'].create({'name': 'KSW SM Customer'})
        order = self.env['sale.order'].create({
            'partner_id': partner.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id, 'product_uom_qty': 4.0,
                'price_unit': 12.5, 'discount': 20.0, 'tax_ids': [(6, 0, tax.ids)]})],
        })
        order.action_confirm()
        picking = order.picking_ids
        self._move(self.supplier, picking.location_id, 4.0)
        picking.move_ids.write({'quantity': 4.0, 'picked': True})
        picking.button_validate()
        rows, _action = self._rows(location_ids=[(6, 0, picking.location_id.ids)])
        row = rows.filtered(lambda r: r.kind == 'out' and r.picking_id == picking)
        self.assertEqual(row.price_unit, 10.0, '12.5 less 20 %')
        self.assertEqual(row.amount_untaxed, 40.0)
        self.assertEqual(row.amount_tax, 6.0)
        self.assertEqual(row.amount_total, 46.0)

    def test_a_transfer_has_no_price(self):
        self._move(self.supplier, self.loc_a, 3.0)
        rows, _action = self._rows()
        self.assertFalse(rows.price_unit)
        self.assertFalse(rows.amount_untaxed)

    def test_a_receipt_shows_its_vendor_bill(self):
        if 'purchase.order' not in self.env:
            self.skipTest('purchase_stock is not installed')
        vendor = self.env['res.partner'].create({'name': 'KSW Test Supplier'})
        # The bill line needs an account; dev's chart gives a bare product none.
        expense = self.env['account.account'].search([('account_type', '=', 'expense')], limit=1)
        self.product.product_tmpl_id.property_account_expense_id = expense
        po = self.env['purchase.order'].create({
            'partner_id': vendor.id, 'partner_ref': 'SUP-77',
            'order_line': [(0, 0, {'product_id': self.product.id, 'product_qty': 5.0, 'price_unit': 20.0})],
        })
        po.button_confirm()
        receipt = po.picking_ids
        receipt.move_ids.write({'quantity': 5.0, 'picked': True})
        receipt.button_validate()
        rows, _action = self._rows(location_ids=[(6, 0, receipt.location_dest_id.ids)])
        row = rows.filtered(lambda r: r.picking_id == receipt)
        self.assertEqual(row.invoice_status, 'to invoice')
        self.assertFalse(row.invoice_name)
        po.action_create_invoice()
        bill = po.invoice_ids
        bill.write({'invoice_date': fields.Date.today(), 'ref': 'BAS 006 #123'})
        bill.action_post()
        rows, _action = self._rows(location_ids=[(6, 0, receipt.location_dest_id.ids)])
        row = rows.filtered(lambda r: r.picking_id == receipt)
        self.assertEqual(row.invoice_move_id, bill.id)
        self.assertEqual(row.invoice_name, bill.display_name)
        self.assertEqual(row.invoice_date, bill.invoice_date)
        self.assertEqual(row.invoice_ref, 'BAS 006 #123')
        self.assertEqual(row.invoice_status, 'invoiced')
        self.assertEqual(row.amount_untaxed, 100.0)

    # ------------------------------------------------------------------
    # The list that fits the page (19.0.1.5.0): what a row says about itself,
    # the figures above the list, the row opened beside it
    # ------------------------------------------------------------------
    def test_a_row_says_what_kind_of_movement_it_was(self):
        self._move(self.supplier, self.loc_a, 5.0)
        self._move(self.loc_a, self.customer, 2.0)
        self._move(self.loc_a, self.loc_b, 1.0)
        rows, _action = self._rows()
        self.assertEqual({(r.kind, r.operation) for r in rows},
                         {('in', 'receipt'), ('out', 'delivery'), ('out', 'internal')})
        transfer = rows.filtered(lambda r: r.operation == 'internal')
        self.assertTrue(transfer.other_is_stock, 'a transfer names both of our stocks')
        self.assertFalse((rows - transfer).filtered('other_is_stock'),
                         'where a delivery goes is said by the word Delivery')

    def test_a_row_carries_its_item_code_and_its_move(self):
        self.product.default_code = 'KSW-W1'
        move = self._move(self.supplier, self.loc_a, 5.0)
        rows, _action = self._rows()
        self.assertEqual((rows.item_code, rows.move_id), ('KSW-W1', move))

    def test_a_side_nothing_moved_on_has_no_column(self):
        self._move(self.supplier, self.loc_a, 7.0, days_ago=40)
        self._move(self.loc_a, self.customer, 2.0)
        _rows, action = self._rows()
        self.assertFalse(action['context']['ksw_sm_in'])
        self.assertTrue(action['context']['ksw_sm_out'])

    def test_the_figures_follow_what_the_list_shows(self):
        self._move(self.supplier, self.loc_a, 5.0)
        self._move(self.loc_a, self.customer, 2.0)
        _rows, action = self._rows()
        summary = self._summary(action['domain'])
        figures = summary['figures']
        unit = self.product.uom_id.name
        self.assertEqual(figures['count']['values'], [{'text': '2'}])
        self.assertEqual((figures['in']['values'], figures['out']['values']),
                         ([{'text': '5.00', 'unit': unit}], [{'text': '2.00', 'unit': unit}]))
        self.assertEqual((figures['in']['filter'], figures['out']['filter']), ('f_in', 'f_out'),
                         'a figure that is a question narrows the list to it')
        self.assertEqual({s['key']: (s['count'], s['filter']) for s in summary['shortcuts']},
                         {'receipt': ('1', 'f_op_receipt'), 'delivery': ('1', 'f_op_delivery')})
        self.assertNotIn('value', figures, 'nothing here was sold or bought')
        narrowed = self._summary(action['domain'] + [('kind', '=', 'out')])['figures']
        self.assertEqual((narrowed['count']['values'], narrowed['out']['values'][0]['text']),
                         ([{'text': '1'}], '2.00'))
        self.assertFalse(narrowed['in']['values'])
        self.assertTrue(narrowed['in']['optional'], 'an empty side is left out of the band')

    def test_the_report_says_what_was_asked_for(self):
        wizard = self.env['ksw.stock.movement.wizard'].create({
            'location_ids': [(6, 0, self.loc_a.ids)],
            'product_ids': [(6, 0, (self.product | self.other).ids)],
            'include_pending': True})
        picks = wizard.ksw_selection()
        self.assertEqual([p['label'] for p in picks], ['Period', 'Stocks', 'Items', 'Also'])
        self.assertEqual(picks[1]['value'], self.loc_a.display_name)
        self.assertIn(self.product.display_name, picks[2]['value'])
        everything = self.env['ksw.stock.movement.wizard'].create({}).ksw_selection()
        self.assertEqual([p['value'] for p in everything[1:]], ['All', 'All'])

    def test_stocks_of_two_kinds_are_named_together(self):
        """A warehouse and a location in one selection: two models in one phrase."""
        wizard = self.env['ksw.stock.movement.wizard'].create({
            'warehouse_ids': [(6, 0, self.env.ref('stock.warehouse0').ids)],
            'location_ids': [(6, 0, (self.loc_a | self.loc_b).ids)]})
        stocks = wizard.ksw_selection()[1]['value']
        self.assertIn('1 more', stocks)

    def test_changing_the_selection_replaces_the_report(self):
        self._move(self.supplier, self.loc_a, 1.0)
        wizard = self.env['ksw.stock.movement.wizard'].create({
            'location_ids': [(6, 0, self.loc_a.ids)]})
        result = wizard.with_context(ksw_rk_replace=True).action_show()
        self.assertEqual(result['type'], 'ir.actions.act_window_close')
        action = result['infos']['ksw_rk_action']
        self.assertEqual((action['res_model'], action['context']['ksw_rk_wizard_id']),
                         ('ksw.stock.movement.line', wizard.id))

    def test_a_period_shortcut_sets_the_dates(self):
        wizard = self.env['ksw.stock.movement.wizard'].new({'period': 'last_month'})
        wizard._onchange_period()
        first = wizard._report_today().replace(day=1)
        self.assertEqual(wizard.date_to, first - timedelta(days=1))
        self.assertEqual((wizard.date_from.day, wizard.date_from.month), (1, wizard.date_to.month))
        wizard.period = 'today'
        wizard._onchange_period()
        self.assertEqual(wizard.date_from, wizard.date_to)

    def test_the_document_number_opens_the_transfer(self):
        picking = self._delivery()
        rows, _action = self._rows(location_ids=[(6, 0, picking.location_id.ids)])
        row = rows.filtered(lambda r: r.picking_id == picking)
        action = row.action_open_picking()
        self.assertEqual((action['type'], action['res_model'], action['res_id'], action['target']),
                         ('ir.actions.act_window', 'stock.picking', picking.id, 'current'))
        self.assertEqual(row.operation, 'delivery')

    def _delivery(self, qty=2.0):
        """A delivery made as a transfer (not from a sale)."""
        stock = self.env.ref('stock.stock_location_stock')
        self._move(self.supplier, stock, qty)
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.env.ref('stock.picking_type_out').id,
            'location_id': stock.id, 'location_dest_id': self.customer.id,
            'move_ids': [(0, 0, {
                'product_id': self.product.id, 'product_uom_qty': qty,
                'location_id': stock.id, 'location_dest_id': self.customer.id})],
        })
        picking.action_confirm()
        picking.move_ids.write({'quantity': qty, 'picked': True})
        picking.button_validate()
        return picking

    def test_the_opened_row_of_a_plain_transfer(self):
        picking = self._delivery()
        rows, _action = self._rows(location_ids=[(6, 0, picking.location_id.ids)])
        row = rows.filtered(lambda r: r.picking_id == picking)
        opened = row.ksw_peek()
        self.assertEqual((opened['title'], opened['kind'], opened['chip']),
                         (picking.name, 'Delivery', False))
        self.assertEqual(opened['open']['res_id'], picking.id)
        self.assertEqual([(d['name'], d['current']) for d in opened['flow']], [(picking.name, True)])
        movement = {f['label']: f for f in opened['sections'][0]['facts']}
        self.assertEqual(movement['Item']['filter'],
                         {'field': 'product_id', 'value': self.product.id,
                          'label': self.product.display_name})
        self.assertIn('Out', movement)
        self.assertNotIn('Partner', movement, 'an empty fact is left out')
        self.assertNotIn('Value', [s['title'] for s in opened['sections']], 'nothing was priced')

    def _sold_and_invoiced(self):
        # The invoice line needs an account; a bare product has none here.
        income = self.env['account.account'].search([('account_type', '=', 'income')], limit=1)
        self.product.product_tmpl_id.property_account_income_id = income
        partner = self.env['res.partner'].create({'name': 'KSW SM Flow Customer'})
        order = self.env['sale.order'].create({
            'partner_id': partner.id,
            'order_line': [(0, 0, {
                'product_id': self.product.id, 'product_uom_qty': 4.0, 'price_unit': 10.0,
                'tax_ids': [(5,)]})],
        })
        order.action_confirm()
        picking = order.picking_ids
        self._move(self.supplier, picking.location_id, 4.0)
        picking.move_ids.write({'quantity': 4.0, 'picked': True})
        picking.button_validate()
        invoice = order._create_invoices()
        invoice.action_post()
        return order, picking, invoice

    def test_the_opened_row_shows_the_documents_around_it(self):
        if 'sale_line_id' not in self.env['stock.move']._fields:
            self.skipTest('Sales is not installed')
        order, picking, invoice = self._sold_and_invoiced()
        rows, _action = self._rows(location_ids=[(6, 0, picking.location_id.ids)])
        row = rows.filtered(lambda r: r.picking_id == picking)
        opened = row.ksw_peek()
        self.assertEqual([(d['kind'], d['key'], d['current']) for d in opened['flow']], [
            ('Sales Order', 'sale.order,%s' % order.id, False),
            ('Delivery', 'stock.picking,%s' % picking.id, True),
            ('Invoice', 'account.move,%s' % invoice.id, False),
        ])
        self.assertTrue(all(d['action'] for d in opened['flow']), 'each one is a link')
        self.assertFalse(opened['flow'][0]['status'], 'a status that only repeats the kind is not said')
        self.assertEqual([s['title'] for s in opened['sections']], ['Movement', 'Value'])
        figures = self._summary([('id', '=', row.id)])['figures']
        self.assertIn('40.00', figures['value']['values'][0]['text'])
        self.assertFalse(figures['to_invoice']['values'], 'it is invoiced')
        self.assertEqual(figures['to_invoice']['filter'], 'f_to_invoice')
        self.assertTrue(_action['context']['ksw_sm_value'])
        self.assertTrue(_action['context']['ksw_sm_invoice'])

    def test_a_number_is_plain_text_for_whoever_cannot_open_it(self):
        if 'sale_line_id' not in self.env['stock.move']._fields:
            self.skipTest('Sales is not installed')
        _order, picking, invoice = self._sold_and_invoiced()
        user = new_test_user(self.env, 'sm_storekeeper_flow', groups='stock.group_stock_user')
        wizard = self.env['ksw.stock.movement.wizard'].with_user(user).create({
            'location_ids': [(6, 0, picking.location_id.ids)],
            'product_ids': [(6, 0, self.product.ids)]})
        wizard.action_show()
        row = wizard.line_ids.filtered(lambda r: r.picking_id == picking)
        flow = {d['kind']: d for d in row.ksw_peek()['flow']}
        self.assertTrue(flow['Delivery']['action'], 'the transfer is the storekeeper\'s own')
        self.assertFalse(flow['Invoice']['action'], 'an invoice is accounting\'s to open')
        self.assertEqual(flow['Invoice']['name'], invoice.name, 'its number is still shown')
        self.assertNotEqual(flow['Invoice']['status'], 'Paid')
        self.assertFalse(row.action_open_invoice())

    # ------------------------------------------------------------------
    # Balance: what was left after each movement
    # ------------------------------------------------------------------
    def test_each_row_states_what_was_left(self):
        self._move(self.supplier, self.loc_a, 10.0, days_ago=3)
        self._move(self.loc_a, self.customer, 4.0, days_ago=2)
        self._move(self.supplier, self.loc_a, 1.0)
        rows, action = self._rows(date_from=fields.Date.today() - timedelta(days=10))
        self.assertEqual(rows.sorted('id').mapped('balance'), [10.0, 6.0, 7.0])
        self.assertEqual(set(rows.mapped('balance_rows')), {1})
        self.assertEqual(set(rows.mapped('balance_location')), {7.0},
                         'what was left at the end, on every row of the stock')
        self.assertEqual(self.product.with_context(location=self.loc_a.id).qty_available, 7.0,
                         'the same figure as Odoo has on hand')
        self.assertTrue(action['context']['ksw_sm_balance'])

    def test_the_balance_counts_what_happened_before_the_period(self):
        self._move(self.supplier, self.loc_a, 10.0, days_ago=40)
        self._move(self.loc_a, self.customer, 4.0)
        rows, _action = self._rows(date_from=fields.Date.today() - timedelta(days=5))
        self.assertEqual((rows.kind, rows.balance), ('out', 6.0),
                         'the receipt is not listed, and is still in the stock')

    def test_the_opening_row_starts_the_balance(self):
        self._move(self.supplier, self.loc_a, 10.0, days_ago=40)
        self._move(self.supplier, self.loc_a, 3.0, product=self.other, days_ago=40)
        self._move(self.loc_a, self.customer, 4.0)
        rows, _action = self._rows(
            date_from=fields.Date.today() - timedelta(days=5), show_opening=True,
            product_ids=[(6, 0, (self.product | self.other).ids)])
        ours = rows.filtered(lambda r: r.product_id == self.product).sorted('sequence')
        self.assertEqual(ours.mapped('balance'), [10.0, 6.0])
        self.assertEqual(set(ours.mapped('balance_location')), {6.0})
        still = rows.filtered(lambda r: r.product_id == self.other)
        self.assertEqual((still.kind, still.balance, still.balance_location), ('opening', 3.0, 3.0),
                         'a stock that did not move ends the period as it began')

    def test_a_transfer_leaves_one_stock_for_the_other(self):
        self._move(self.supplier, self.loc_a, 10.0, days_ago=2)
        self._move(self.loc_a, self.loc_b, 3.0)
        rows, _action = self._rows(location_ids=[(6, 0, (self.loc_a | self.loc_b).ids)],
                                   date_from=fields.Date.today() - timedelta(days=5))
        left = {(row.location_id, row.kind): row.balance for row in rows}
        self.assertEqual(left, {(self.loc_a, 'in'): 10.0, (self.loc_a, 'out'): 7.0,
                                (self.loc_b, 'in'): 3.0})
        by_stock = {row.location_id: row.balance_location for row in rows}
        self.assertEqual(by_stock, {self.loc_a: 7.0, self.loc_b: 3.0})
        self.assertEqual(set(rows.mapped('balance_item')), {10.0},
                         'the item over both stocks: the transfer moved nothing out')
        self.assertEqual(set(rows.mapped('balance_warehouse')), {10.0})

    def test_the_balance_is_the_stocks_whoever_the_rows_are_narrowed_to(self):
        first = self.env['res.partner'].create({'name': 'KSW SM First Customer'})
        second = self.env['res.partner'].create({'name': 'KSW SM Second Customer'})
        self._move(self.supplier, self.loc_a, 10.0, days_ago=3)
        self._move(self.loc_a, self.customer, 4.0, days_ago=2).partner_id = first
        self._move(self.loc_a, self.customer, 1.0, days_ago=1).partner_id = second
        self._move(self.loc_a, self.customer, 2.0).partner_id = first
        rows, _action = self._rows(date_from=fields.Date.today() - timedelta(days=10),
                                   partner_ids=[(6, 0, second.ids)])
        self.assertEqual((len(rows), rows.balance, rows.balance_location), (1, 5.0, 3.0),
                         'his one delivery, what was left after it, and at the end')

    def test_a_row_not_validated_yet_states_no_balance(self):
        self._move(self.supplier, self.loc_a, 10.0)
        self._move(self.loc_a, self.customer, 3.0, done=False)
        rows, _action = self._rows(include_pending=True)
        pending = rows.filtered(lambda r: r.state == 'pending')
        self.assertEqual((pending.balance_rows, pending.balance), (0, 0.0))
        self.assertEqual(pending.balance_item, 10.0,
                         'its group still reads what is left: nothing has left yet')
        self.assertNotIn('Balance After', [
            fact['label'] for fact in pending.ksw_peek()['sections'][0]['facts']])
        done = (rows - pending).ksw_peek()['sections'][0]['facts']
        self.assertIn('Balance After', [fact['label'] for fact in done])

    def test_an_item_whose_stock_is_not_tracked_has_no_balance(self):
        loose = self.env['product.product'].create({
            'name': 'KSW Test Loose', 'type': 'consu', 'is_storable': False})
        self._move(self.supplier, self.loc_a, 5.0, product=loose)
        rows, action = self._rows(product_ids=[(6, 0, loose.ids)])
        self.assertEqual((len(rows), rows.balance_rows), (1, 0))
        self.assertFalse(action['context']['ksw_sm_balance'], 'no column of nothing')
        self.assertFalse(action['context']['ksw_sm_value'])
        self.assertFalse(action['context']['ksw_sm_invoice'])

    def test_a_stock_gone_below_zero_is_a_figure_of_its_own(self):
        self._move(self.supplier, self.loc_a, 1.0, days_ago=1)
        self._move(self.loc_a, self.customer, 3.0)
        rows, action = self._rows(date_from=fields.Date.today() - timedelta(days=5))
        # Odoo takes the one in stock first, then the two that are not there.
        self.assertEqual(rows.sorted('id').mapped('balance'), [1.0, 0.0, -2.0])
        negative = self._summary(action['domain'])['figures']['negative']
        self.assertEqual((negative['values'], negative['filter'], negative['tone']),
                         ([{'text': '1'}], 'f_negative', 'bad'))
        fine = self._summary(action['domain'] + [('kind', '=', 'in')])['figures']['negative']
        self.assertFalse(fine['values'])
        self.assertTrue(fine['optional'], 'nothing below zero, nothing said')
