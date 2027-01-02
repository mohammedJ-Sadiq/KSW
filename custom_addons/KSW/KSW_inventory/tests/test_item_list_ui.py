"""Browser test: Inventory ▸ Products opens on a list that fits the page in
English and in Arabic, an item opens beside it, and its own page is one page
with the stock at its head and the tabs as sections.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_inventory:TestItemListUI --stop-after-init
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
        const cut = all('.o_list_table .o_ksw_cell_num .o_ksw_cell_main')
            .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
            .map((el) => el.textContent.trim().slice(0, 30));
        return cut.length ? 'cut short: ' + cut.join(' | ') : '';
    };
    const open = async (action) => {
        // Let the client finish opening its first screen, or that screen
        // arrives late and takes the list's place.
        await until(() => window.odoo && odoo.__WOWL_DEBUG__ && one('.o_action_manager > *'));
        await wait(1000);
        await odoo.__WOWL_DEBUG__.root.env.services.action.doAction(action);
        if (!await until(() => one('.o_ksw_rk .o_data_row'))) { return 'the list did not open'; }
        await until(() => one('.o_ksw_rk_figures'));
        await wait(500);
        return '';
    };
"""


@tagged('post_install', '-at_install')
class TestItemListUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    def _items(self):
        """Long names in both languages, an item in two stores, one that
        stopped moving, one below zero and two that never moved."""
        env = self.env
        main = env['stock.warehouse'].create({
            'name': 'IC UI Central Spare Parts And Tyres Warehouse Of The Eastern Region', 'code': 'ICU1'})
        branch = env['stock.warehouse'].create({'name': 'مستودع قطع الغيار والكفرات فرع تبوك', 'code': 'ICU2'})
        supplier = env.ref('stock.stock_location_suppliers')
        customer = env.ref('stock.stock_location_customers')
        category = env['product.category'].create({
            'name': 'Vehicle Spare Parts - قطع غيار السيارات'})
        products = env['product.product'].create([{
            'name': name, 'default_code': code, 'type': 'consu', 'is_storable': True,
            'standard_price': price, 'categ_id': category.id,
        } for name, code, price in (
            ('IC UI Truck Tyre 315/80 R22.5 Steer Axle Long Haul Premium Line', 'ICUI-0001', 1234.56),
            ('فلتر زيت محرك ايسوزو اف في ار الاصلي مع حلقة الاحكام', 'ICUI-0002', 187.5),
            ('IC UI Brake Pad Set', 'ICUI-0003', 96.0),
            ('IC UI Wiper Blade Never Bought', 'ICUI-0004', 0.0),
            ('IC UI Fan Belt Never Bought', 'ICUI-0005', 0.0),
        )])
        tyre, oil_filter, pads = products[:3]

        def move(src, dest, product, qty, days_ago=0):
            record = env['stock.move'].create({
                'product_id': product.id, 'product_uom': product.uom_id.id, 'product_uom_qty': qty,
                'location_id': src.id, 'location_dest_id': dest.id})
            record._action_confirm()
            record._action_assign()
            record.quantity = qty
            record.picked = True
            record._action_done()
            if days_ago:
                when = fields.Datetime.now() - timedelta(days=days_ago)
                record.write({'date': when})
                record.move_line_ids.write({'date': when})

        move(supplier, main.lot_stock_id, tyre, 123456.0, days_ago=200)
        move(main.lot_stock_id, customer, tyre, 6.0, days_ago=2)
        move(supplier, branch.lot_stock_id, tyre, 8.0, days_ago=1)
        move(supplier, main.lot_stock_id, oil_filter, 40.0, days_ago=150)
        move(branch.lot_stock_id, customer, pads, 5.0)
        action = env['ir.actions.act_window']._for_xml_id('stock.product_template_action_product')
        action['domain'] = [('id', 'in', products.product_tmpl_id.ids)]
        return action

    def _reader(self, login, lang=False):
        user = new_test_user(self.env, login, groups='stock.group_stock_user', lang=lang or 'en_US')
        if 'ksw_tour_done' in user._fields:
            # The quick tour takes a new user Home and away from the list.
            user.ksw_tour_done = True
        return user

    def test_the_list_fits_an_item_opens_beside_it_and_its_page_is_one_page(self):
        action = self._items()
        user = self._reader('ic_list_reader')
        code = """
            (async () => {
                %(fits)s
                let wrong = await open(%(action)s);
                if (wrong) { console.error(wrong); return; }
                wrong = fits();
                console.log('KSW_ITEMS ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error(wrong); return; }
                for (const head of ['Item', 'Category', 'Stock', 'On Hand', 'Value', 'Last Movement']) {
                    if (!heads().includes(head)) { console.error('No column ' + head); return; }
                }
                if (all('.o_data_row').length !== 5) { console.error('Not every item is listed'); return; }
                const figures = all('.o_ksw_rk_figure_label').map((el) => el.textContent.trim());
                for (const figure of ['Items', 'In Stock', 'Stock Value', 'Not Moving', 'Below Zero',
                                      'Never Moved']) {
                    if (!figures.includes(figure)) { console.error('No figure ' + figure + ': ' + figures); return; }
                }
                // The category in the reader's language, the stock by its name or their number.
                const text = one('.o_list_table tbody').innerText;
                if (!text.includes('Vehicle Spare Parts') || text.includes('قطع غيار السيارات')) {
                    console.error('The category is not named in English only'); return;
                }
                if (!text.includes('2 stocks')) { console.error('An item in two stores does not say so'); return; }

                // A figure narrows the list to itself, and gives it back.
                one('.o_ksw_rk_figure[name=f_never_moved]').click();
                if (!await until(() => all('.o_data_row').length === 2)) {
                    console.error('Never Moved did not narrow the list'); return;
                }
                one('.o_ksw_rk_figure[name=f_never_moved]').click();
                if (!await until(() => all('.o_data_row').length === 5)) {
                    console.error('The list did not come back'); return;
                }

                // An item opens beside the list, and the list still fits.
                const row = all('.o_data_row').find((el) => el.textContent.includes('ICUI-0001'));
                row.querySelector('.o_data_cell[name=name]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The item did not open beside the list'); return;
                }
                if (!one('.o_ksw_rk_peek_title').textContent.includes('Truck Tyre')) {
                    console.error('The opened item is not the tyre'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With an item open, ' + wrong); return; }
                if (!await until(() => all('.o_ksw_rk_peek .o_ksw_rk_docs li').length >= 4)) {
                    console.error('The opened item does not list its stocks and movements'); return;
                }
                for (const name of ['open', 'movements', 'count']) {
                    if (!one('.o_ksw_rk_peek .o_ksw_rp_actions button[name=' + name + ']')) {
                        console.error('No way on: ' + name); return;
                    }
                }

                // Its own page: the stock at its head, the tabs as sections.
                one('.o_ksw_rk_peek .o_ksw_rp_actions button[name=open]').click();
                if (!await until(() => one('.o_form_view .o_ksw_item_overview .o_ksw_rk_figure'))) {
                    console.error('The item page does not open on its figures'); return;
                }
                if (one('.o_form_view .o_notebook')) { console.error('The item page still has tabs'); return; }
                const labels = all('.o_ksw_item_overview .o_ksw_rk_figure_label').map((el) => el.textContent.trim());
                for (const figure of ['On Hand', 'Stock Value', 'Last Movement']) {
                    if (!labels.includes(figure)) { console.error('No figure ' + figure + ' on the page'); return; }
                }
                if (all('.o_ksw_item_overview .o_ksw_item_list').length < 2) {
                    console.error('The page does not list the stocks and the movements'); return;
                }
                const sheet = one('.o_form_view .o_form_sheet_bg') || one('.o_form_view');
                if (sheet.scrollWidth > sheet.clientWidth + 1) {
                    console.error('The item page scrolls sideways'); return;
                }
                if (!one('.o_ksw_item_sections > div[name=general_information] .o_field_widget[name=type]')) {
                    console.error('General Information is not open on the page'); return;
                }
                const section = one('.o_ksw_item_sections > details[name=inventory]');
                if (!section || section.open) { console.error('Inventory is not a closed section'); return; }
                section.querySelector('summary').click();
                if (!await until(() => section.open && section.querySelector('.o_field_widget').offsetParent)) {
                    console.error('The Inventory section does not open in place'); return;
                }

                // A stock leads to the item's movements there, and back.
                const where = one('.o_ksw_item_list[name=where] .o_ksw_rk_docs a');
                if (!where) { console.error('A stock is not a way to its movements'); return; }
                where.click();
                if (!await until(() => one('.o_ksw_rk .o_data_row .o_field_widget[name=reference]'))) {
                    console.error('The stock did not open the Stock Movement report'); return;
                }
                if (one('.modal')) { console.error('The movements opened in a pop-up'); return; }
                const back = one('.o_control_panel .breadcrumb-item.o_back_button a')
                    || one('.o_control_panel button.o_back_button');
                if (!back) { console.error('No way back to the item'); return; }
                back.click();
                if (!await until(() => one('.o_form_view .o_ksw_item_overview .o_ksw_rk_figure'))) {
                    console.error('The way back is not the item page'); return;
                }
                console.log('test successful');
            })();
        """ % {'fits': FITS, 'action': json.dumps(action)}
        self.browser_js('/odoo', code, login=user.login, timeout=180)

    def test_the_list_fits_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        action = self._items()
        user = self._reader('ic_arabic_reader', lang='ar_001')
        code = """
            (async () => {
                %(fits)s
                let wrong = await open(%(action)s);
                if (wrong) { console.error(wrong); return; }
                if (getComputedStyle(document.body).direction !== 'rtl') {
                    console.error('The page is not right to left'); return;
                }
                wrong = fits();
                console.log('KSW_ITEMS_AR ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error(wrong); return; }
                const text = one('.o_list_table tbody').innerText;
                if (!text.includes('قطع غيار السيارات') || text.includes('Vehicle Spare Parts')) {
                    console.error('The category is not named in Arabic only'); return;
                }
                all('.o_data_row')[0].querySelector('.o_data_cell[name=name]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The item did not open beside the list'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With an item open, ' + wrong); return; }
                console.log('test successful');
            })();
        """ % {'fits': FITS, 'action': json.dumps(action)}
        self.browser_js('/odoo', code, login=user.login, timeout=180)
