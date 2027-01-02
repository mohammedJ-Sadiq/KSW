"""The list of items and an item's own page (models/item_card.py)."""
from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestItemCard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Warehouse = cls.env['stock.warehouse']
        cls.main = Warehouse.create({'name': 'KSW IC Main Store', 'code': 'KIC1'})
        cls.branch = Warehouse.create({'name': 'KSW IC Branch Store', 'code': 'KIC2'})
        cls.stock = cls.main.lot_stock_id
        cls.far = cls.branch.lot_stock_id
        cls.supplier = cls.env.ref('stock.stock_location_suppliers')
        cls.customer = cls.env.ref('stock.stock_location_customers')
        cls.tyres = cls.env['product.category'].create({'name': 'Tyres - الكفرات'})
        Product = cls.env['product.product']
        cls.tyre = Product.create({
            'name': 'KSW IC Tyre', 'default_code': 'IC-TYRE', 'type': 'consu',
            'is_storable': True, 'standard_price': 10.0, 'categ_id': cls.tyres.id})
        cls.filter = Product.create({
            'name': 'KSW IC Filter', 'default_code': 'IC-FILTER', 'type': 'consu',
            'is_storable': True, 'standard_price': 25.0})
        cls.never = Product.create({
            'name': 'KSW IC Never Stocked', 'default_code': 'IC-NEVER', 'type': 'consu',
            'is_storable': True})
        cls.rental = Product.create({
            'name': 'KSW IC Daily Rent', 'default_code': 'IC-RENT', 'type': 'consu'})
        cls.ours = (cls.tyre | cls.filter | cls.never | cls.rental).product_tmpl_id
        cls.Template = cls.env['product.template']
        cls.keeper = new_test_user(
            cls.env, 'ic_storekeeper', groups='base.group_user,stock.group_stock_user')
        cls.clerk = new_test_user(cls.env, 'ic_office_clerk', groups='base.group_user')

    def _move(self, src, dest, qty, product=None, days_ago=0):
        product = product or self.tyre
        move = self.env['stock.move'].create({
            'product_id': product.id, 'product_uom': product.uom_id.id,
            'product_uom_qty': qty, 'location_id': src.id, 'location_dest_id': dest.id,
        })
        move._action_confirm()
        move._action_assign()
        move.quantity = qty
        move.picked = True
        move._action_done()
        if days_ago:
            when = fields.Datetime.now() - timedelta(days=days_ago)
            move.write({'date': when})
            move.move_line_ids.write({'date': when})
        return move

    def _stocked(self):
        """A tyre in two stores that sold yesterday, a filter in one that
        nobody touched for four months."""
        self._move(self.supplier, self.stock, 10.0, days_ago=30)
        self._move(self.stock, self.customer, 3.0, days_ago=1)
        self._move(self.supplier, self.far, 4.0, days_ago=200)
        self._move(self.supplier, self.stock, 6.0, product=self.filter, days_ago=120)
        self.env.invalidate_all()

    def _only(self, domain):
        return self.Template.search([('id', 'in', self.ours.ids)] + domain)

    def _figures(self, domain=()):
        summary = self.Template.ksw_summary([('id', 'in', self.ours.ids)] + list(domain))
        return {figure['key']: figure for figure in summary['figures']}

    # ------------------------------------------------------------------
    # The list
    # ------------------------------------------------------------------
    def test_a_row_says_what_stock_on_hand_says(self):
        self._stocked()
        tyre, filter_ = self.tyre.product_tmpl_id, self.filter.product_tmpl_id
        wizard = self.env['ksw.stock.onhand.wizard'].create({
            'warehouse_ids': [(6, 0, (self.main | self.branch).ids)]})
        wizard.action_show()
        rows = wizard.line_ids.filtered(lambda row: row.product_id == self.tyre)
        self.assertEqual(tyre.x_ksw_on_hand, 11.0)
        self.assertEqual(tyre.x_ksw_on_hand, sum(rows.mapped('qty')))
        self.assertEqual(tyre.x_ksw_on_hand, self.tyre.qty_available)
        self.assertEqual(tyre.x_ksw_value, sum(rows.mapped('value')))
        self.assertEqual(tyre.x_ksw_where, '2 stocks')
        self.assertEqual(filter_.x_ksw_where, 'KSW IC Main Store')
        # The item last moved where it moved last: the branch's four months
        # of stillness do not make a tyre sold yesterday "not moving".
        self.assertEqual(tyre.x_ksw_last_date, fields.Date.today() - timedelta(days=1))
        self.assertEqual(tyre.x_ksw_idle_days, 1)
        self.assertTrue(tyre.x_ksw_in_stock)
        self.assertFalse(tyre.x_ksw_not_moving)
        self.assertTrue(filter_.x_ksw_not_moving)
        self.assertEqual(filter_.x_ksw_last_operation, 'Receipt')
        never = self.never.product_tmpl_id
        self.assertEqual((never.x_ksw_on_hand, never.x_ksw_where, never.x_ksw_last_date), (0.0, False, False))
        self.assertTrue(never.x_ksw_never_moved)
        self.assertFalse(tyre.x_ksw_never_moved)

    def test_an_item_whose_stock_is_not_kept_has_moved_once_delivered(self):
        rental = self.rental.product_tmpl_id
        self.assertTrue(rental.x_ksw_never_moved)
        self._move(self.stock, self.customer, 1.0, product=self.rental)
        self.env.invalidate_all()
        self.assertFalse(rental.x_ksw_never_moved)
        self.assertFalse(rental.x_ksw_in_stock)
        self.assertNotIn(rental, self._only([('x_ksw_never_moved', '=', True)]))

    def test_the_filters_find_what_the_rows_say(self):
        self._stocked()
        tyre, filter_ = self.tyre.product_tmpl_id, self.filter.product_tmpl_id
        never, rental = self.never.product_tmpl_id, self.rental.product_tmpl_id
        self.assertEqual(self._only([('x_ksw_in_stock', '=', True)]), tyre | filter_)
        self.assertEqual(self._only([('x_ksw_in_stock', '=', False)]), never | rental)
        self.assertEqual(self._only([('x_ksw_in_stock', '!=', True)]), never | rental)
        self.assertEqual(self._only([('x_ksw_not_moving', '=', True)]), filter_)
        self.assertEqual(self._only([('x_ksw_never_moved', '=', True)]), never | rental)
        self.assertEqual(self._only([('x_ksw_never_moved', '=', False)]), tyre | filter_)
        self.assertFalse(self._only([('x_ksw_below_zero', '=', True)]))
        # More went out than came in.
        self._move(self.far, self.customer, 9.0)
        self.env.invalidate_all()
        self.assertEqual(self._only([('x_ksw_below_zero', '=', True)]), tyre)
        self.assertTrue(tyre.x_ksw_below_zero)
        # 7 in one store and 5 short in the other: 2 on hand, and in stock.
        self.assertEqual(tyre.x_ksw_on_hand, 2.0)

    def test_the_figures_are_of_the_items_shown(self):
        self._stocked()
        figures = self._figures()
        text = lambda key: figures[key]['values'][0]['text']  # noqa: E731
        self.assertEqual(text('items'), '4')
        self.assertEqual(text('in_stock'), '2')
        self.assertEqual(figures['in_stock']['note'], 'in 2 stocks')
        self.assertEqual(figures['in_stock']['filter'], 'f_in_stock')
        self.assertEqual(text('never'), '2')
        self.assertEqual(figures['idle']['filter'], 'f_not_moving')
        self.assertIn('1 items', figures['idle']['note'])
        self.assertFalse(figures['below']['values'])
        total = sum(self.ours.mapped('x_ksw_value'))
        self.assertTrue(total)
        self.assertIn('%.2f' % total, text('value').replace(',', ''))
        # Narrowed, the figures are of what is left.
        narrowed = self._figures([('x_ksw_not_moving', '=', True)])
        self.assertEqual(narrowed['items']['values'][0]['text'], '1')
        # Every filter a figure names is in the search view.
        arch = etree.fromstring(self.Template.get_view(
            self.env.ref('stock.product_template_search_form_view_stock').id, 'search')['arch'])
        names = set(arch.xpath('//filter/@name'))
        for figure in figures.values():
            if figure['filter']:
                self.assertIn(figure['filter'], names)

    def test_the_category_is_named_in_the_readers_language(self):
        Card = self.env['ksw.item.card']
        self.assertEqual(self.tyre.product_tmpl_id.x_ksw_category, 'Tyres')
        self.env['res.lang']._activate_lang('ar_001')
        self.assertEqual(Card.with_context(lang='ar_001')._category_label(self.tyres), 'الكفرات')
        plain = self.env['product.category'].create({'name': 'Spare - Parts'})
        self.assertEqual(Card._category_label(plain), 'Spare - Parts')
        self.assertEqual(Card._category_label(self.env['product.category']), '')

    def test_the_list_sorts_by_what_it_shows_and_opens_on_what_moved_last(self):
        self._stocked()
        tyre, filter_ = self.tyre.product_tmpl_id, self.filter.product_tmpl_id
        never, rental = self.never.product_tmpl_id, self.rental.product_tmpl_id
        ours = [('id', 'in', self.ours.ids)]
        # The order the list opens in: the tyre sold yesterday, the filter
        # received four months ago, then what never moved, by code.
        opened = self.Template.search(ours, order='x_ksw_last_date desc, default_code')
        self.assertEqual(opened.ids, (tyre | filter_ | never | rental).ids)
        # Oldest first still leaves "never" at the end.
        self.assertEqual(self.Template.search(ours, order='x_ksw_last_date asc, default_code').ids,
                         (filter_ | tyre | never | rental).ids)
        self.assertEqual(self.Template.search(ours, order='x_ksw_on_hand desc, default_code').ids[:2],
                         (tyre | filter_).ids)
        # The order is the one of the figures shown.
        self.assertEqual(opened[:2].mapped('x_ksw_on_hand'), [11.0, 6.0])
        described = self.Template.fields_get(
            ['x_ksw_last_date', 'x_ksw_on_hand', 'x_ksw_value'], ['sortable'])
        self.assertTrue(described['x_ksw_last_date']['sortable'])
        self.assertTrue(described['x_ksw_on_hand']['sortable'])
        self.assertFalse(described['x_ksw_value']['sortable'])
        arch = self.Template.get_view(self.env.ref('KSW_inventory.view_ksw_item_list').id, 'list')['arch']
        self.assertIn('default_order="x_ksw_last_date desc, default_code"', arch)

    def test_products_opens_on_the_list(self):
        action = self.env.ref('stock.product_template_action_product')
        self.assertEqual(action.views[0], (self.env.ref('KSW_inventory.view_ksw_item_list').id, 'list'))
        self.assertEqual([mode for _view, mode in action.views], ['list', 'kanban', 'form'])
        # No item is hidden by default.
        self.assertNotIn('search_default', action.context)
        self.assertIn('default_is_storable', action.context)
        # The list is not the one a picker falls back on.
        default = self.Template.get_view(view_type='list')
        self.assertNotIn('ksw_report_list', default['arch'])

    # ------------------------------------------------------------------
    # The item opened beside the list
    # ------------------------------------------------------------------
    def test_an_opened_item_says_where_it_is_and_what_moved_last(self):
        self._stocked()
        peek = self.tyre.product_tmpl_id.with_user(self.keeper).ksw_peek()
        self.assertEqual(peek['title'], 'KSW IC Tyre')
        self.assertEqual(peek['date'], 'IC-TYRE · Tyres')
        self.assertEqual(peek['chip']['text'], 'In stock')
        self.assertEqual([entry['key'] for entry in peek['actions']], ['open', 'movements', 'count'])
        lists = {block['key']: block for block in peek['lists']}
        self.assertEqual(list(lists), ['where', 'movements', 'purchases'])
        where = lists['where']['lines']
        self.assertEqual([line['name'] for line in where], ['KSW IC Main Store', 'KSW IC Branch Store'])
        self.assertEqual(where[0]['method'], 'ksw_item_movements')
        self.assertEqual(where[0]['args'], [self.stock.id])
        # 200 days without a movement in the branch: marked there.
        self.assertEqual((where[0]['tone'], where[1]['tone']), ('', 'warn'))
        moves = lists['movements']['lines']
        self.assertEqual(len(moves), 3)
        self.assertIn('-', moves[0]['value'])
        self.assertIn('3.00', moves[0]['value'])
        # In two stores: each line says which, and what that store had left.
        self.assertIn('KSW IC Main Store', moves[0]['note'])
        self.assertIn('7.00', moves[0]['note'])
        # In one store there is nothing to tell apart.
        one = self.filter.product_tmpl_id.with_user(self.keeper).ksw_peek()
        note = {block['key']: block for block in one['lists']}['movements']['lines'][0]['note']
        self.assertNotIn('KSW IC Main Store', note)
        self.assertIn('6.00', note)
        facts = {fact['label']: fact['value'] for section in peek['sections'] for fact in section['facts']}
        self.assertIn('11.00', facts['On Hand'])
        self.assertNotIn('Reserved', facts)
        self.assertEqual(facts['Item Category'], 'Tyres')

    def test_an_item_that_never_moved_offers_no_movements(self):
        peek = self.never.product_tmpl_id.with_user(self.keeper).ksw_peek()
        self.assertEqual(peek['chip']['text'], 'Never moved')
        self.assertEqual([entry['key'] for entry in peek['actions']], ['open', 'count'])
        lists = {block['key']: block for block in peek['lists']}
        self.assertNotIn('movements', lists)
        self.assertFalse(lists['where']['lines'])
        self.assertEqual(lists['where']['empty'], 'None in any stock.')
        # A rental: no stock to keep, so no "where".
        rental = self.rental.product_tmpl_id.with_user(self.keeper).ksw_peek()
        self.assertNotIn('where', [block['key'] for block in rental['lists']])
        self.assertEqual([entry['key'] for entry in rental['actions']], ['open'])

    def test_someone_outside_the_store_reads_the_stock_and_is_led_nowhere(self):
        self._stocked()
        tyre = self.tyre.product_tmpl_id.with_user(self.clerk)
        self.assertEqual(tyre.x_ksw_on_hand, 11.0)
        peek = tyre.ksw_peek()
        self.assertEqual([entry['key'] for entry in peek['actions']], ['open'])
        lists = {block['key']: block for block in peek['lists']}
        # No purchases for whoever may not read them.
        self.assertNotIn('purchases', lists)
        self.assertFalse(any(line['method'] for line in lists['where']['lines']))
        self.assertFalse(any(line['action'] for line in lists['movements']['lines']))
        self.assertNotIn('more_entry', lists['movements'])
        self.assertNotIn('link', lists['movements'])
        self.assertFalse(tyre.ksw_item_overview()['movements'])

    def test_movements_lead_to_the_stock_movement_report(self):
        self._stocked()
        tyre = self.tyre.product_tmpl_id.with_user(self.keeper)
        Line = self.env['ksw.stock.movement.line']
        action = tyre.ksw_item_movements()
        self.assertEqual(action['res_model'], 'ksw.stock.movement.line')
        # In two stores: each under its own name, with what it started from.
        self.assertEqual(action['context']['group_by'], ['location_id'])
        rows = Line.search(action['domain'])
        self.assertEqual(rows.product_id, self.tyre)
        self.assertEqual(set(rows.location_id.ids), {self.stock.id, self.far.id})
        wizard = rows.wizard_id
        self.assertTrue(wizard.show_opening)
        # A year back is not enough for the branch: from its last movement.
        self.assertLessEqual(wizard.date_from, fields.Date.today() - timedelta(days=365))
        self.assertEqual(wizard.date_to, wizard._report_today())
        one = tyre.ksw_item_movements(self.stock.id)
        self.assertEqual(one['context']['group_by'], [])
        self.assertEqual(Line.search(one['domain']).location_id, self.stock)
        # One variant's page leads to the same report.
        variant = self.tyre.with_user(self.keeper).ksw_item_movements(self.far.id)
        self.assertEqual(Line.search(variant['domain']).location_id, self.far)

    def test_the_last_purchase_is_on_the_page(self):
        self._stocked()
        vendor = self.env['res.partner'].create({'name': 'KSW IC Tyre Vendor'})
        order = self.env['purchase.order'].create({
            'partner_id': vendor.id,
            'order_line': [(0, 0, {'product_id': self.tyre.id, 'product_qty': 5.0, 'price_unit': 12.5})],
        })
        order.button_confirm()
        overview = self.tyre.product_tmpl_id.with_user(self.keeper).ksw_item_overview()
        figures = {figure['key']: figure for figure in overview['figures']}
        # The order's receipt is planned, not validated yet: it is coming in.
        self.assertEqual(list(figures), ['on_hand', 'incoming', 'value', 'last', 'bought'])
        self.assertEqual(figures['incoming']['values'][0]['text'], '5.00')
        self.assertIn('12.50', figures['bought']['values'][0]['text'])
        self.assertIn('KSW IC Tyre Vendor', figures['bought']['note'])
        self.assertEqual(figures['on_hand']['note'], 'in 2 stocks')
        lists = {block['key']: block for block in overview['lists']}
        line = lists['purchases']['lines'][0]
        self.assertEqual(line['name'], order.name)
        # The order is a link for whoever may read it (a storekeeper may:
        # he receives against it).
        self.assertEqual(line['action']['res_model'], 'purchase.order')
        self.assertEqual(line['action']['res_id'], order.id)
        self.assertEqual(lists['purchases']['link']['method'], 'action_view_po')
        # The page of one variant says the same.
        variant = self.tyre.with_user(self.keeper).ksw_item_overview()
        self.assertEqual([figure['key'] for figure in variant['figures']], list(figures))

    # ------------------------------------------------------------------
    # The page
    # ------------------------------------------------------------------
    def test_the_tabs_are_sections_of_one_page(self):
        Card = self.env['ksw.item.card']
        for model, ref in (('product.template', 'product.product_template_only_form_view'),
                           ('product.product', 'product.product_normal_form_view')):
            view = self.env.ref(ref)
            # The form as every module left it, and the same form as a page.
            before = etree.fromstring(view.get_combined_arch())
            after = Card._one_page(etree.fromstring(view.get_combined_arch()))
            pages = before.xpath('//sheet/notebook/page')
            self.assertGreater(len(pages), 4, model)
            self.assertFalse(after.xpath('//notebook'), model)
            # What the screen is given is that page.
            served = etree.fromstring(self.env[model].get_view(view.id, 'form')['arch'])
            self.assertFalse(served.xpath('//notebook'), model)
            self.assertEqual(len(served.xpath("//widget[@name='ksw_item_overview']")), 1, model)
            self.assertTrue(served.xpath(
                "//div[hasclass('o_ksw_item_sections')]/details[@name='inventory']"), model)
            self.assertEqual(len(after.xpath("//widget[@name='ksw_item_overview']")), 1, model)
            self.assertTrue(after.xpath("//field[@name='write_date']"), model)
            # General Information is open; the rest open in place.
            self.assertTrue(after.xpath(
                "//div[hasclass('o_ksw_item_sections')]/div[@name='general_information']"), model)
            sections = after.xpath("//div[hasclass('o_ksw_item_sections')]/*")
            self.assertEqual([section.get('name') for section in sections],
                             [page.get('name') for page in pages], model)
            for page, section in zip(pages, sections):
                self.assertEqual(section.tag, 'div' if page.get('name') == 'general_information' else 'details')
                self.assertEqual(section[0].get('class'), 'o_ksw_card_title')
                self.assertEqual(section[0].text, page.get('string'))
                # Shown when its tab was, to whom its tab was.
                self.assertEqual(section.get('invisible'), page.get('invisible'))
            # Nothing Odoo or another module put on the form is lost.
            named = lambda arch: sorted(  # noqa: E731
                field.get('name') for field in arch.xpath('//sheet//field[not(ancestor::field)]'))
            self.assertEqual(
                [name for name in named(after) if name != 'write_date'],
                [name for name in named(before) if name != 'write_date'], model)

    def test_a_form_without_those_tabs_is_left_alone(self):
        arch = self.env['product.product'].get_view(
            self.env.ref('product.product_variant_easy_edit_view').id, 'form')['arch']
        self.assertNotIn('ksw_item_overview', arch)


@tagged('post_install', '-at_install')
class TestItemTwins(TransactionCase):
    """One item under each code the BAS import doubled (13037)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Product = cls.env['product.product']
        cls.category = cls.env['product.category'].create({'name': 'KSW Twin Water'})
        cls.kept = Product.create({
            'name': 'KSW Twin Kept', 'default_code': 'KSWT-13037', 'type': 'consu',
            'list_price': 1.0, 'categ_id': cls.category.id})
        cls.twin = Product.create({
            'name': 'KSW Twin Import', 'default_code': 'KSWT-13037', 'type': 'consu',
            'x_bas_code': 'KSWT-13037'})

    def test_the_kept_item_takes_the_link_and_the_unused_twin_is_archived(self):
        Product = self.env['product.product']
        merged = Product._ksw_merge_code_twins()
        self.assertIn(self.kept, merged)
        self.assertEqual(self.kept.x_bas_code, 'KSWT-13037')
        self.assertFalse(self.twin.x_bas_code)
        self.assertFalse(self.twin.active)
        self.assertFalse(self.twin.product_tmpl_id.active)
        self.assertTrue(self.kept.active)
        self.assertEqual(Product.search([('default_code', '=', 'KSWT-13037')]), self.kept)
        # What the kept item was is untouched.
        self.assertEqual((self.kept.list_price, self.kept.categ_id), (1.0, self.category))
        self.assertIn('KSWT-13037', self.kept.product_tmpl_id.message_ids[0].body)
        # A second run finds nothing to do.
        self.assertNotIn(self.kept, Product._ksw_merge_code_twins())
        self.assertTrue(self.kept.active)

    def test_a_twin_that_was_used_is_left_for_a_person(self):
        self.twin.is_storable = True
        store = self.env['stock.warehouse'].create({'name': 'KSW Twin Store', 'code': 'KTW1'})
        self.env['stock.quant']._update_available_quantity(self.twin, store.lot_stock_id, 2.0)
        self.assertNotIn(self.kept, self.env['product.product']._ksw_merge_code_twins())
        self.assertTrue(self.twin.active)
        self.assertEqual(self.twin.x_bas_code, 'KSWT-13037')
        self.assertFalse(self.kept.x_bas_code)

    def test_two_items_a_person_made_under_one_code_are_not_touched(self):
        self.twin.x_bas_code = False
        self.assertFalse(self.env['product.product']._ksw_merge_code_twins() & (self.kept | self.twin))
        self.assertTrue(self.twin.active)
        # Nor the pair where the linked item is the older one.
        self.kept.x_bas_code = 'KSWT-13037'
        self.assertFalse(self.env['product.product']._ksw_merge_code_twins() & (self.kept | self.twin))
        self.assertTrue(self.twin.active)
