"""Browser test: the report fits the page, a row opens beside the list, and
the document number goes to the document's own page.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_stock_movement:TestMovementListUI --stop-after-init
"""
import json

from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestMovementListUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    def test_the_list_fits_the_page_and_a_row_opens_beside_it(self):
        env = self.env
        user = new_test_user(env, 'sm_list_ui', groups='stock.group_stock_user')
        stock = env.ref('stock.stock_location_stock')
        customers = env.ref('stock.stock_location_customers')
        partner = env['res.partner'].create({
            'name': 'SM List Customer With A Rather Long Trading Name Co. Ltd.'})
        product = env['product.product'].create({
            'name': 'SM List Water In A Tanker Of Thirty Two Cubic Metres',
            'default_code': 'SM-LIST-1', 'type': 'consu', 'is_storable': True})
        pickings = env['stock.picking']
        for qty in (2.0, 3.0):
            picking = env['stock.picking'].create({
                'picking_type_id': env.ref('stock.picking_type_out').id,
                'partner_id': partner.id,
                'location_id': stock.id, 'location_dest_id': customers.id,
                'move_ids': [(0, 0, {'product_id': product.id, 'product_uom_qty': qty,
                                     'location_id': stock.id, 'location_dest_id': customers.id})],
            })
            picking.action_confirm()
            picking.move_ids.write({'quantity': qty, 'picked': True})
            picking.button_validate()
            pickings |= picking
        # A receipt too, so the list has to fit with both In and Out shown.
        receipt = env['stock.move'].create({
            'product_id': product.id, 'product_uom': product.uom_id.id, 'product_uom_qty': 9.0,
            'location_id': env.ref('stock.stock_location_suppliers').id, 'location_dest_id': stock.id})
        receipt._action_confirm()
        receipt.quantity = 9.0
        receipt.picked = True
        receipt._action_done()
        wizard = env['ksw.stock.movement.wizard'].with_user(user).create({
            'product_ids': [(6, 0, product.ids)], 'layout': 'flat'})
        action = wizard.action_show()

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
                console.log('KSW_LIST ' + JSON.stringify({heads, fits: fits()}));
                if (!fits()) { console.error('The list scrolls sideways'); return; }
                if (!heads.includes('In') || !heads.includes('Out') || !heads.includes('Balance')) {
                    console.error('In, Out and Balance are not all shown'); return;
                }
                if (!one('.o_ksw_rk_pick') || !one('.o_ksw_rk_figure_value')) {
                    console.error('The selection and its figures are not above the list'); return;
                }

                // A row opens beside the list, and the list still fits.
                const delivery = [...document.querySelectorAll('.o_data_row')].find(
                    (row) => %(names)s.some((name) => row.textContent.includes(name)));
                delivery.querySelector('.o_data_cell[name=product_id]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The row did not open beside the list'); return;
                }
                const first = one('.o_ksw_rk_peek_title').textContent.trim();
                if (!%(names)s.includes(first)) { console.error('The opened row is not this delivery: ' + first); return; }
                if (!one('.o_data_row.o_ksw_rk_row_open')) { console.error('The opened row is not marked'); return; }
                if (!fits()) { console.error('The list scrolls sideways once a row is open'); return; }

                // From one movement to the next without going back to the list.
                const step = one('.o_ksw_rk_peek button[name=next]:not([disabled])')
                    || one('.o_ksw_rk_peek button[name=previous]:not([disabled])');
                if (!step) { console.error('No way to the row before or after'); return; }
                step.click();
                if (!await until(() => one('.o_ksw_rk_peek_title')
                        && one('.o_ksw_rk_peek_title').textContent.trim() !== first)) {
                    console.error('The panel did not move to the neighbouring row'); return;
                }
                one('.o_ksw_rk_peek button[name=close]').click();
                if (!await until(() => !one('.o_ksw_rk_peek'))) { console.error('The panel did not close'); return; }

                // The number goes to the document itself: a page, not a pop-up.
                one('.o_data_row .o_field_widget[name=reference] a.o_ksw_cell_link').click();
                if (!await until(() => one('.o_form_view') && !one('.o_ksw_rk'))) {
                    console.error('The number did not open the document'); return;
                }
                if (one('.modal')) { console.error('The document opened in a pop-up'); return; }
                // ... and the way back is the report, as it was.
                const back = one('.o_control_panel .breadcrumb-item.o_back_button a')
                    || one('.o_control_panel button.o_back_button');
                if (!back || !back.textContent.includes('Stock Movement')) {
                    console.error('The report is not the step before the document'); return;
                }
                back.click();
                if (!await until(() => one('.o_ksw_rk .o_data_row'))) {
                    console.error('No way back to the report'); return;
                }
                console.log('test successful');
            })();
        """ % {'action': json.dumps(action), 'names': json.dumps(pickings.mapped('name'))}
        self.browser_js('/odoo', code, login=user.login, timeout=120)
