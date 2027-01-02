"""Browser test: the BAS item movement list fits the page, a line opens beside
the list, and the note's number goes to the delivery Odoo imported from it.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_bas_item_movement:TestItemMovementListUI --stop-after-init
"""
import json
from datetime import datetime
from unittest.mock import patch

from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestItemMovementListUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    def _row(self, number, **kw):
        row = {
            'FTYPE': '600', 'FTYPE2': 3, 'CODE2': 'ZT9', 'NUMBER1': float(number),
            'FDATE': datetime(2026, 10, 21, 22, 14), 'ICODE': '11032',
            'IDSCR': 'Fresh Water Delivered By Trailer Tanker', 'QUAN': 32.0, 'IUNIT': 'cubic m',
            'PRICE': 13.0, 'AMOUNT': 416.0, 'TAX_AMOUNT': 62.4, 'FCODE': '120301053',
            'FNAME': 'A Customer With A Rather Long Trading Name Co. Ltd.', 'FACTORE': 1.0,
            'PHRDIS': 1.25, 'cc1': 'T-197 A TRAILER NOT IN ODOO',
            'cc2': 'A DRIVER WITH A LONG NAME 1365', 'cc3': 'Tabuk Warehouse 2',
        }
        row.update(kw)
        return row

    def test_the_list_fits_the_page_and_a_line_opens_beside_it(self):
        env = self.env
        user = new_test_user(
            env, 'bas_item_list_ui',
            groups='account.group_account_invoice,stock.group_stock_user')
        delivery = env['stock.picking'].create({
            'picking_type_id': env.ref('stock.picking_type_out').id,
            'location_id': env.ref('stock.stock_location_stock').id,
            'location_dest_id': env.ref('stock.stock_location_customers').id,
            'x_bas_key': '600/3/ZT9/7001'})
        rows = [self._row(7001), self._row(7002, PHRDIS=None), self._row(7003, PHRDIS=1.0)]
        wizard = env['ksw.bas.item.movement.wizard'].with_user(user).create({'layout': 'flat'})
        with patch.object(type(wizard), '_fetch_bas', return_value=(rows, {})):
            action = wizard.action_show()
        self.assertEqual(wizard.line_ids.filtered('delivery_id').delivery_id, delivery.id)

        code = """
            (async () => {
                const wait = (ms) => new Promise((r) => setTimeout(r, ms));
                const until = async (test) => {
                    for (let i = 0; i < 60 && !test(); i++) { await wait(250); }
                    return test();
                };
                const one = (selector) => document.querySelector(selector);
                // Let the client finish opening its first screen, or that
                // screen arrives late and takes the report's place.
                await until(() => window.odoo && odoo.__WOWL_DEBUG__ && one('.o_action_manager > *'));
                await wait(1000);
                await odoo.__WOWL_DEBUG__.root.env.services.action.doAction(%(action)s);
                if (!await until(() => one('.o_ksw_rk .o_data_row'))) {
                    console.error('The report did not open as the fitted list'); return;
                }
                await until(() => one('.o_ksw_rk_figures'));
                await wait(500);
                const fits = () => {
                    const list = one('.o_ksw_rk_main > .o_list_renderer');
                    return list.scrollWidth <= list.clientWidth + 1;
                };
                const heads = [...document.querySelectorAll('.o_list_table thead th')]
                    .map((th) => th.innerText.trim()).filter(Boolean);
                const cut = [...document.querySelectorAll('.o_list_table thead th')]
                    .filter((th) => th.innerText.trim())
                    .filter((th) => {
                        const label = th.querySelector('span, div') || th;
                        return label.scrollWidth > label.clientWidth + 1;
                    }).map((th) => th.innerText.trim());
                const list = one('.o_ksw_rk_main > .o_list_renderer');
                const widths = [...document.querySelectorAll('.o_list_table thead th')].map((th) => th.offsetWidth);
                console.log('KSW_LIST ' + JSON.stringify({heads, cut, fits: fits(), widths,
                    scroll: list.scrollWidth, client: list.clientWidth, table: one('.o_list_table').offsetWidth}));
                if (!fits()) { console.error('The list scrolls sideways'); return; }
                if (cut.length) { console.error('Column titles are cut: ' + cut.join(', ')); return; }
                for (const title of ['Driver / Vehicle', 'Invoice Multiplier', 'Customer Multiplier']) {
                    if (!heads.includes(title)) { console.error(title + ' is not shown'); return; }
                }
                if (!one('.o_ksw_rk_pick') || !one('.o_ksw_rk_figure_value')) {
                    console.error('The selection and its figures are not above the list'); return;
                }
                // The invoice with no multiplier says so in the figure's place.
                if (!one('.o_field_widget[name=invoice_factor] .o_ksw_chip.is_bad')) {
                    console.error('A missing invoice multiplier is not marked'); return;
                }
                // "No Invoice Multiplier" in the band narrows the list to it.
                one('.o_ksw_rk_figure[name=missing]').click();
                if (!await until(() => document.querySelectorAll('.o_data_row').length === 1)) {
                    console.error('The figure did not narrow the list'); return;
                }
                one('.o_ksw_rk_figure[name=missing]').click();
                if (!await until(() => document.querySelectorAll('.o_data_row').length === 3)) {
                    console.error('The figure did not release the list'); return;
                }

                // A line opens beside the list, and the list still fits.
                const row = [...document.querySelectorAll('.o_data_row')].find(
                    (candidate) => candidate.textContent.includes('ZT9/7001'));
                row.querySelector('.o_data_cell[name=item_name]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The line did not open beside the list'); return;
                }
                if (one('.o_ksw_rk_peek_title').textContent.trim() !== 'ZT9/7001') {
                    console.error('The opened line is not this note'); return;
                }
                if (!fits()) { console.error('The list scrolls sideways once a line is open'); return; }
                if (!one('.o_ksw_rk_peek .o_ksw_rk_flow a.o_ksw_rk_flow_name')) {
                    console.error('The delivery in Odoo is not a step of the flow'); return;
                }
                one('.o_ksw_rk_peek button[name=next]').click();
                if (!await until(() => one('.o_ksw_rk_peek_title').textContent.trim() !== 'ZT9/7001')) {
                    console.error('The panel did not move to the next line'); return;
                }
                one('.o_ksw_rk_peek button[name=close]').click();
                if (!await until(() => !one('.o_ksw_rk_peek'))) { console.error('The panel did not close'); return; }

                // The number goes to the delivery itself: a page, not a pop-up.
                const links = document.querySelectorAll('.o_field_widget[name=document] a.o_ksw_cell_link');
                if (links.length !== 1) { console.error('Only the imported note is a link: ' + links.length); return; }
                links[0].click();
                if (!await until(() => one('.o_form_view') && !one('.o_ksw_rk'))) {
                    console.error('The number did not open the delivery'); return;
                }
                if (one('.modal')) { console.error('The delivery opened in a pop-up'); return; }
                const back = one('.o_control_panel .breadcrumb-item.o_back_button a')
                    || one('.o_control_panel button.o_back_button');
                if (!back || !back.textContent.includes('Item Movement')) {
                    console.error('The report is not the step before the delivery'); return;
                }
                back.click();
                if (!await until(() => one('.o_ksw_rk .o_data_row'))) {
                    console.error('No way back to the report'); return;
                }
                console.log('test successful');
            })();
        """ % {'action': json.dumps(action)}
        self.browser_js('/odoo', code, login=user.login, timeout=120)
