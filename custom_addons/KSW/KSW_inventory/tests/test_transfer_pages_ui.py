"""Browser test: the transfer lists (Stock Issues, Receipts) open on a list
that fits the page in English and in Arabic, with long names in both, and a
transfer opens beside the list with its items and its documents.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_inventory:TestTransferPagesUI --stop-after-init
"""
import json
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged

from .test_item_list_ui import FITS

# A name cut short anywhere in the list ('' when none is).
CUT = """
    const cutNames = () => {
        const cut = all('.o_list_table .o_ksw_cell_main')
            .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
            .map((el) => el.textContent.trim().slice(0, 30));
        return cut.length ? 'cut short: ' + cut.join(' | ') : '';
    };
"""


@tagged('post_install', '-at_install')
class TestTransferPagesUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    def _transfers(self):
        """Issues and receipts of one warehouse, with the long names the
        real ones have."""
        env = self.env
        wh = env['stock.warehouse'].create({
            'name': 'مستودع شركة الكوثر (الكفرات وقطع الغيار والزيوت)', 'code': 'TPU'})
        consumption = env.ref('KSW_inventory.location_consumption')
        suppliers = env.ref('stock.stock_location_suppliers')
        issue_type = env['stock.picking.type'].create({
            'name': 'Stock Issue', 'code': 'outgoing', 'sequence_code': 'ISS',
            'warehouse_id': wh.id, 'default_location_src_id': wh.lot_stock_id.id,
            'default_location_dest_id': consumption.id, 'x_ksw_issue': True})
        account = env['account.account'].create({
            'name': 'حساب مصروفات كفرات السيارات والمعدات الثقيلة', 'code': '3102999977',
            'account_type': 'expense'})
        vendor = env['res.partner'].create({
            'name': 'شركة مجموعة التجارة والصيانة المحدودة للإطارات وقطع الغيار', 'supplier_rank': 1})
        tyre, tube = env['product.product'].create([{
            'name': name, 'default_code': code, 'is_storable': True, 'standard_price': 850.0,
        } for name, code in (
            ('TP UI Truck Tyre 315/80 R22.5 Steer Axle', 'TPUI-0001'),
            ('كفر ميجانا 315/80 مع الجنط والانبوب الداخلي', 'TPUI-0002'),
        )])
        Picking = env['stock.picking']

        def transfer(kind, source, destination, lines, **values):
            picking = Picking.create(dict({
                'picking_type_id': kind.id, 'location_id': source.id,
                'location_dest_id': destination.id,
                'move_ids': [(0, 0, {
                    'product_id': product.id, 'product_uom_qty': qty,
                    'location_id': source.id, 'location_dest_id': destination.id,
                }) for product, qty in lines],
            }, **values))
            picking.action_confirm()
            return picking

        def done(picking):
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            picking.button_validate()
            return picking

        done(transfer(wh.in_type_id, suppliers, wh.lot_stock_id, [(tyre, 40.0), (tube, 12.0)],
                      partner_id=vendor.id, origin='P00977'))
        late = transfer(wh.in_type_id, suppliers, wh.lot_stock_id, [(tyre, 8.0)],
                        partner_id=vendor.id, origin='P00978')
        late.scheduled_date = fields.Datetime.now() - timedelta(days=4)
        # Left to validate: an issue needs its cost centres first.
        transfer(issue_type, wh.lot_stock_id, consumption, [(tyre, 2.0)],
                 origin='تيدر رقم 161', x_issue_account_id=account.id)
        transfer(issue_type, wh.lot_stock_id, consumption, [(tube, 1.0)],
                 x_issue_account_id=account.id)
        action = env['ir.actions.act_window']._for_xml_id('stock.action_picking_tree_all')
        action['domain'] = [('picking_type_id.warehouse_id', '=', wh.id)]
        return action

    def _reader(self, login, lang='en_US'):
        # No password: a database may carry a password policy.
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'lang': lang,
            'group_ids': [(6, 0, [self.env.ref('stock.group_stock_user').id,
                                  self.env.ref('base.group_user').id])],
        })
        if 'ksw_tour_done' in user._fields:
            # The quick tour takes a new user Home and away from the list.
            user.ksw_tour_done = True
        return user

    def _check(self, action, user, rtl):
        code = """
            (async () => {
                %(fits)s
                %(cut)s
                let wrong = await open(%(action)s);
                if (wrong) { console.error(wrong); return; }
                if ((getComputedStyle(document.body).direction === 'rtl') !== %(rtl)s) {
                    console.error('The page is not in the reader\\'s direction'); return;
                }
                wrong = fits() || cutNames();
                console.log('KSW_TRANSFERS ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error(wrong); return; }
                if (heads().length !== 6) { console.error('Not six columns: ' + heads()); return; }
                if (all('.o_data_row').length !== 4) { console.error('Not every transfer is listed'); return; }
                if (all('.o_ksw_rk_figure').length < 3) { console.error('No figures above the list'); return; }
                if (!one('.o_list_table .o_ksw_cell_status')) { console.error('No status on the rows'); return; }

                // The late figure narrows the list to the late receipt, and gives it back.
                const lateFigure = one('.o_ksw_rk_figure[name=ksw_late]');
                if (!lateFigure) { console.error('A late transfer is not a figure'); return; }
                lateFigure.click();
                if (!await until(() => all('.o_data_row').length === 1)) {
                    console.error('Late did not narrow the list'); return;
                }
                one('.o_ksw_rk_figure[name=ksw_late]').click();
                if (!await until(() => all('.o_data_row').length === 4)) {
                    console.error('The list did not come back'); return;
                }

                // A transfer opens beside the list, and the list still fits.
                const row = all('.o_data_row').find((el) => el.textContent.includes('P00977'));
                row.querySelector('.o_data_cell[name=x_tr_items]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The transfer did not open beside the list'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With a transfer open, ' + wrong); return; }
                if (!await until(() => all('.o_ksw_rk_peek .o_ksw_rk_docs li').length >= 2)) {
                    console.error('The opened transfer does not list its items'); return;
                }
                console.log('test successful');
            })();
        """ % {'fits': FITS, 'cut': CUT, 'action': json.dumps(action), 'rtl': 'true' if rtl else 'false'}
        self.browser_js('/odoo', code, login=user.login, timeout=180)

    def test_the_transfers_fit_and_one_opens_beside_the_list(self):
        self._check(self._transfers(), self._reader('tp_ui_reader'), rtl=False)

    def test_the_transfers_fit_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self._check(self._transfers(), self._reader('tp_ui_arabic_reader', lang='ar_001'), rtl=True)
