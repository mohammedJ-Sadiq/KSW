"""Browser test: Stock on Hand fits the page in English and in Arabic, a row
opens beside the list, and its Movements button leads to the Stock Movement
report and back.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_stock_movement:TestOnHandListUI --stop-after-init
"""
import json
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, new_test_user, tagged

# The list as the page holds it: '' or what is wrong with it.
FITS = """
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const until = async (test) => {
        for (let i = 0; i < 80 && !test(); i++) { await wait(250); }
        return test();
    };
    const one = (selector) => document.querySelector(selector);
    const all = (selector) => [...document.querySelectorAll(selector)];
    const heads = () => all('.o_list_table thead th').map((th) => th.innerText.trim()).filter(Boolean);
    const fits = () => {
        const list = one('.o_ksw_rk_main > .o_list_renderer');
        if (list.scrollWidth > list.clientWidth + 1) {
            return 'the list scrolls sideways: ' + list.scrollWidth + ' > ' + list.clientWidth;
        }
        const page = document.documentElement;
        if (page.scrollWidth > page.clientWidth + 1) {
            return 'the page scrolls sideways';
        }
        // A heading cut short, or folded onto a second line.
        const headings = all('.o_list_table thead th span').filter((el) => {
            if (!el.textContent.trim() || el.children.length) { return false; }
            const line = parseFloat(getComputedStyle(el).lineHeight) || 20;
            return el.scrollWidth > el.clientWidth + 1 || el.getBoundingClientRect().height > line * 1.6;
        });
        if (headings.length) {
            return 'a heading does not fit: ' + headings.map((el) => el.textContent.trim()).join(' | ');
        }
        const cut = all('.o_list_table .o_ksw_cell_num .o_ksw_cell_main, .o_list_table tfoot td')
            .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
            .map((el) => el.textContent.trim().slice(0, 30));
        return cut.length ? 'cut short: ' + cut.join(' | ') : '';
    };
    const open = async (action) => {
        // Let the client finish opening its first screen, or that screen
        // arrives late and takes the report's place.
        await until(() => window.odoo && odoo.__WOWL_DEBUG__ && one('.o_action_manager > *'));
        await wait(1000);
        await odoo.__WOWL_DEBUG__.root.env.services.action.doAction(action);
        if (!await until(() => one('.o_ksw_rk .o_data_row'))) { return 'the report did not open'; }
        await until(() => one('.o_ksw_rk_figures'));
        await wait(500);
        return '';
    };
"""


@tagged('post_install', '-at_install')
class TestOnHandListUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    def _stock(self):
        """Two stores, a shelf, long names, something reserved and on its
        way, something not moving and a stock below zero: every column and
        every figure at once."""
        env = self.env
        main = env['stock.warehouse'].create({
            'name': 'OH UI Central Spare Parts And Tyres Warehouse Of The Eastern Region', 'code': 'OHU1'})
        branch = env['stock.warehouse'].create({'name': 'مستودع قطع الغيار والكفرات فرع تبوك', 'code': 'OHU2'})
        shelf = env['stock.location'].create({
            'name': 'Shelf 12 B', 'usage': 'internal', 'location_id': main.lot_stock_id.id})
        supplier = env.ref('stock.stock_location_suppliers')
        customer = env.ref('stock.stock_location_customers')
        Product = env['product.product']
        products = Product.create([{
            'name': name, 'default_code': code, 'type': 'consu', 'is_storable': True,
            'standard_price': price,
        } for name, code, price in (
            ('OH UI Truck Tyre 315/80 R22.5 Steer Axle Long Haul Premium Line', 'OHUI-0001', 1234.56),
            ('فلتر زيت محرك ايسوزو اف في ار الاصلي مع حلقة الاحكام', 'OHUI-0002', 187.5),
            ('OH UI Brake Pad Set', 'OHUI-0003', 96.0),
        )])
        tyre, oil_filter, pads = products

        def move(src, dest, product, qty, days_ago=0, done=True):
            record = env['stock.move'].create({
                'product_id': product.id, 'product_uom': product.uom_id.id, 'product_uom_qty': qty,
                'location_id': src.id, 'location_dest_id': dest.id})
            record._action_confirm()
            if not done:
                record._action_assign()
                return record
            record.quantity = qty
            record.picked = True
            record._action_done()
            if days_ago:
                when = fields.Datetime.now() - timedelta(days=days_ago)
                record.write({'date': when})
                record.move_line_ids.write({'date': when})
            return record

        move(supplier, main.lot_stock_id, tyre, 123456.0, days_ago=200)
        move(main.lot_stock_id, customer, tyre, 6.0, days_ago=150)
        move(supplier, shelf, oil_filter, 40.0, days_ago=3)
        move(supplier, branch.lot_stock_id, oil_filter, 12.0, days_ago=2)
        move(supplier, branch.lot_stock_id, tyre, 8.0, days_ago=1)
        move(branch.lot_stock_id, customer, pads, 5.0)
        # Reserved, and on its way out and in.
        move(shelf, customer, oil_filter, 4.0, done=False)
        move(supplier, branch.lot_stock_id, pads, 20.0, done=False)
        return main | branch, tyre

    def _reader(self, login, lang=False):
        user = new_test_user(self.env, login, groups='stock.group_stock_user', lang=lang or 'en_US')
        if 'ksw_tour_done' in user._fields:
            # The quick tour takes a new user Home and away from the report.
            user.ksw_tour_done = True
        return user

    def test_the_list_fits_a_row_opens_beside_it_and_leads_to_its_movements(self):
        warehouses, tyre = self._stock()
        user = self._reader('oh_list_reader')
        wizard = self.env['ksw.stock.onhand.wizard'].with_user(user).create({
            'warehouse_ids': [(6, 0, warehouses.ids)]})
        action = wizard.action_show()
        code = """
            (async () => {
                %(fits)s
                let wrong = await open(%(action)s);
                if (wrong) { console.error(wrong); return; }
                wrong = fits();
                console.log('KSW_ONHAND ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error(wrong); return; }
                for (const head of ['Item', 'Shelf', 'On Hand', 'Reserved', 'Coming In',
                                    'Going Out', 'Value', 'Last Movement']) {
                    if (!heads().includes(head)) { console.error('No column ' + head); return; }
                }
                // Grouped by warehouse: the heading says the stock, the rows do not repeat it.
                if (heads().includes('Stock')) { console.error('The stock is repeated on every row'); return; }
                if (all('.o_group_header').length !== 2) { console.error('Not one group per warehouse'); return; }
                const figures = all('.o_ksw_rk_figure_label').map((el) => el.textContent.trim());
                for (const figure of ['Items in Stock', 'On Hand', 'Stock Value', 'Not Moving', 'Below Zero']) {
                    if (!figures.includes(figure)) { console.error('No figure ' + figure + ': ' + figures); return; }
                }
                if (!one('.o_ksw_rk_group_chip')) { console.error('A group does not say what it holds'); return; }

                // A figure narrows the list to itself, and gives it back.
                const rows = all('.o_data_row').length;
                one('.o_ksw_rk_figure[name=f_negative]').click();
                if (!await until(() => all('.o_data_row').length === 1)) {
                    console.error('Below Zero did not narrow the list'); return;
                }
                one('.o_ksw_rk_figure[name=f_negative]').click();
                if (!await until(() => all('.o_data_row').length === rows)) {
                    console.error('The list did not come back'); return;
                }

                // A row opens beside the list, and the list still fits.
                const row = all('.o_data_row').find((el) => el.textContent.includes('OHUI-0001'));
                row.querySelector('.o_data_cell[name=product_id]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The row did not open beside the list'); return;
                }
                if (!one('.o_ksw_rk_peek_title').textContent.includes('Truck Tyre')) {
                    console.error('The opened row is not the tyre'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With a row open, ' + wrong); return; }
                if (!await until(() => all('.o_ksw_rk_peek .o_ksw_rk_docs li').length >= 1)) {
                    console.error('The opened row does not list its last movements'); return;
                }
                for (const name of ['movements', 'count', 'item']) {
                    if (!one('.o_ksw_rk_peek .o_ksw_rp_actions button[name=' + name + ']')) {
                        console.error('No way on: ' + name); return;
                    }
                }
                if (!one('.o_ksw_rk_peek .o_ksw_rk_siblings a')) {
                    console.error('The other stocks of the item are not listed'); return;
                }

                // Movements: the Stock Movement report of this item in this stock...
                one('.o_ksw_rk_peek .o_ksw_rp_actions button[name=movements]').click();
                if (!await until(() => one('.o_ksw_rk .o_data_row .o_field_widget[name=reference]'))) {
                    console.error('Movements did not open the Stock Movement report'); return;
                }
                if (one('.modal')) { console.error('The movements opened in a pop-up'); return; }
                // ... and the way back is this report, as it was.
                const back = one('.o_control_panel .breadcrumb-item.o_back_button a')
                    || one('.o_control_panel button.o_back_button');
                if (!back || !back.textContent.includes('Stock on Hand')) {
                    console.error('Stock on Hand is not the step before the movements'); return;
                }
                back.click();
                if (!await until(() => one('.o_ksw_rk .o_data_row .o_field_widget[name=qty]'))) {
                    console.error('No way back to Stock on Hand'); return;
                }
                console.log('test successful');
            })();
        """ % {'fits': FITS, 'action': json.dumps(action)}
        self.browser_js('/odoo', code, login=user.login, timeout=180)

    def test_the_list_fits_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        warehouses, tyre = self._stock()
        user = self._reader('oh_arabic_reader', lang='ar_001')
        for vals in ({}, {'layout': 'flat'}, {'layout': 'expanded', 'group_by': 'product'}):
            wizard = self.env['ksw.stock.onhand.wizard'].with_user(user).with_context(lang='ar_001').create(
                dict({'warehouse_ids': [(6, 0, warehouses.ids)], 'include_zero': True}, **vals))
            action = wizard.action_show()
            code = """
                (async () => {
                    %(fits)s
                    let wrong = await open(%(action)s);
                    if (wrong) { console.error(wrong); return; }
                    if (getComputedStyle(document.body).direction !== 'rtl') {
                        console.error('The page is not right to left'); return;
                    }
                    wrong = fits();
                    console.log('KSW_ONHAND_AR ' + JSON.stringify({heads: heads(), wrong}));
                    if (wrong) { console.error(wrong); return; }
                    all('.o_data_row')[0].querySelector('.o_data_cell[name=qty]').click();
                    if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                        console.error('The row did not open beside the list'); return;
                    }
                    wrong = fits();
                    if (wrong) { console.error('With a row open, ' + wrong); return; }
                    console.log('test successful');
                })();
            """ % {'fits': FITS, 'action': json.dumps(action)}
            self.browser_js('/odoo', code, login=user.login, timeout=180)
