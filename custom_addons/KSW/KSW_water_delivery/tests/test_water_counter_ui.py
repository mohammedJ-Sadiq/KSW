"""Browser test: the dispatcher's counter and board, as the desk drives them.

The counter is one screen at the narrowest size in use, read from top to
bottom. It assumes no quantity and no driver, lights the step that is not
answered and says it on its button, takes Enter as "next" up to the button,
which alone sells and says the amount first; it asks nothing twice, is ready
for the next sale, and keeps nothing of a sale left half typed. The board
fits the page in English and in Arabic, opens a row beside the list, and
leads to the dispatch's own page and to the counter.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_water_delivery:TestWaterCounterUI --stop-after-init
"""
from odoo.tests import HttpCase, tagged

from .test_water_cash import WaterCashCommon

TOOLS = """
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const until = async (test) => {
        for (let i = 0; i < 80 && !test(); i++) { await wait(250); }
        return test();
    };
    const one = (selector) => document.querySelector(selector);
    const all = (selector) => [...document.querySelectorAll(selector)];
    const shown = (el) => Boolean(el && el.offsetParent);
    const field = (name) => one('.o_ksw_desk_view .o_field_widget[name=' + name + ']');
    const said = (name) => {
        const el = field(name);
        if (!el) { return ''; }
        const input = el.querySelector('input');
        return (input ? input.value : el.textContent).trim();
    };
    const type = async (name, value) => {
        const input = field(name).querySelector('input');
        input.focus();
        input.value = value;
        input.dispatchEvent(new Event('input', {bubbles: true}));
        input.dispatchEvent(new Event('change', {bubbles: true}));
        await wait(300);
    };
    // Typed and not left: the field has not told the page yet.
    const typing = async (name, value) => {
        const input = field(name).querySelector('input');
        input.focus();
        input.value = value;
        input.dispatchEvent(new Event('input', {bubbles: true}));
        await wait(150);
    };
    const enter = (name) => field(name).querySelector('input').dispatchEvent(
        new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
    // The counter: the head of a step, its one button, what its bar says.
    const head = (step) => one('.o_ksw_desk_head[data-step=' + step + ']');
    const button = () => one('.o_ksw_desk_sell');
    const due = () => (one('.o_ksw_desk_due') || {textContent: ''}).textContent.trim();
    const line = () => (one('.o_ksw_desk_said') || {textContent: ''}).textContent.trim();
    const tile = (name, value) => all('.o_field_widget[name=' + name + '] .o_ksw_desk_tile')
        .find((el) => (el.dataset.value || '').includes(value));
    const sideways = () => {
        const page = document.documentElement;
        const content = one('.o_action_manager .o_content');
        if (page.scrollWidth > page.clientWidth + 1) { return 'the page scrolls sideways'; }
        if (content && content.scrollWidth > content.clientWidth + 1) {
            return 'the content scrolls sideways: ' + content.scrollWidth + ' > ' + content.clientWidth;
        }
        return '';
    };
    const start = async () => {
        // Let the client finish opening its first screen, or that screen
        // arrives late and takes the page's place.
        await until(() => window.odoo && odoo.__WOWL_DEBUG__ && one('.o_action_manager > *'));
        await wait(1000);
        return odoo.__WOWL_DEBUG__.root.env.services.action;
    };
    const heads = () => all('.o_list_table thead th').map((th) => th.innerText.trim()).filter(Boolean);
    const fits = () => {
        const list = one('.o_ksw_rk_main > .o_list_renderer');
        if (list.scrollWidth > list.clientWidth + 1) {
            return 'the list scrolls sideways: ' + list.scrollWidth + ' > ' + list.clientWidth;
        }
        if (sideways()) { return sideways(); }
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
"""


@tagged('post_install', '-at_install')
class TestWaterCounterUI(WaterCashCommon, HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.action = cls.env.ref('KSW_water_delivery.action_water_dispatches')
        if 'ksw_tour_done' in cls.dispatch_user._fields:
            # The quick tour takes a new user Home and away from the page.
            cls.dispatch_user.ksw_tour_done = True
        # Names as long as the real ones, in both languages.
        cls.customer.name = 'شركة مصنع الجبيل المتحدة للخرسانة الجاهزة والمنتجات الاسمنتية المحدودة'
        cls.water.write({'name': 'Sweet Water Delivered By Tanker To The Site', 'default_code': '11006'})

    def _mine(self):
        return self.Dispatch.search([('dispatcher_id', '=', self.dispatch_user.id)], order='id')

    def test_the_counter_sells_and_is_ready_for_the_next_sale(self):
        code = """
            (async () => {
                %(tools)s
                const action = await start();
                await action.doAction(%(action)d, {viewType: 'form'});
                if (!await until(() => one('.o_ksw_desk') && field('x_is_cash'))) {
                    console.error('New on the Dispatches page is not the counter'); return;
                }
                if (one('.o_form_statusbar')) { console.error('The counter has a status bar'); return; }

                // A cash sale to the customer's own tanker.
                tile('x_is_cash', 'cash').click();
                if (!await until(() => field('product_id').querySelector('.o_ksw_desk_tile.is_on'))) {
                    console.error('The one cash product is not chosen by itself'); return;
                }
                const product = field('product_id').querySelector('.o_ksw_desk_tile.is_on');
                if (!product.textContent.includes('Sweet Water') || !product.textContent.includes('11006')) {
                    console.error('The product is not its name over its code: ' + product.textContent); return;
                }
                tile('x_collected_by', 'customer').click();
                if (!await until(() => !shown(field('driver_user_id')))) {
                    console.error("A driver is asked for the customer's own tanker"); return;
                }
                if (shown(field('partner_id'))) { console.error('The client of a cash sale is asked'); return; }

                // Nothing is assumed: no quantity, nothing to collect, and the
                // page says which step it waits for, three ways.
                await wait(600);
                if (said('entered_qty') !== '') {
                    console.error('A quantity nobody typed: ' + said('entered_qty')); return;
                }
                if (due() !== '') {
                    console.error('Something to collect before a quantity: ' + due()); return;
                }
                if (!head('quantity').classList.contains('is_current')
                        || !head('product').classList.contains('is_done')
                        || !head('kind').classList.contains('is_done')) {
                    console.error('The steps do not say where the sale stands'); return;
                }
                const numbers = all('.o_ksw_desk_head').filter(shown).map((el) => el.dataset.step);
                if (numbers.join() !== 'kind,product,quantity') {
                    console.error('The steps of a cash sale at the tap: ' + numbers); return;
                }
                if (button().dataset.missing !== 'quantity' || !button().textContent.includes('Enter the quantity')) {
                    console.error('The button does not ask for the quantity: ' + button().textContent); return;
                }
                if (!await until(() => document.activeElement === field('entered_qty').querySelector('input'))) {
                    console.error('The keyboard is not on the quantity'); return;
                }
                // Pressed too early, the button sells nothing: it leads to the step.
                button().click();
                await wait(1500);
                if (said('x_desk_count') !== '0') { console.error('Sold with no quantity'); return; }

                // The quantity, then Enter: the amount is said and the button
                // takes the keyboard. Enter in a field never sells.
                await typing('entered_qty', '7');
                enter('entered_qty');
                if (!await until(() => due().includes('80.50'))) {
                    console.error('To Collect is not 80.50: ' + due()); return;
                }
                if (!line().includes('11.50') || !line().includes('Sweet Water') || !line().includes('Cash')) {
                    console.error('The bar does not say the sale and what the amount is made of: ' + line()); return;
                }
                if (!await until(() => document.activeElement === button())) {
                    console.error('Enter did not lead to the button'); return;
                }
                await wait(600);
                if (said('x_desk_count') !== '0') { console.error('Enter in a field sold'); return; }
                if (!button().textContent.includes('Sell and Deliver Now') || button().dataset.missing) {
                    console.error('The button does not say what it will do: ' + button().textContent); return;
                }
                if (!head('quantity').classList.contains('is_done') || one('.o_ksw_desk_head.is_current')) {
                    console.error('An answered sale still shows a step to answer'); return;
                }

                // One screen: the button is there without scrolling, in either direction.
                if (button().getBoundingClientRect().bottom > window.innerHeight) {
                    console.error('The button is below the screen'); return;
                }
                if (sideways()) { console.error(sideways()); return; }

                // The button sells, and asks nothing a second time.
                button().click();
                if (!await until(() => said('x_desk_count') === '1')) {
                    console.error('The sale was not made: ' + said('x_desk_count')); return;
                }
                if (one('.modal')) { console.error('The sale was asked twice'); return; }
                if (one('.o_form_statusbar') || !one('.o_ksw_desk')) {
                    console.error('The counter did not stay for the next sale'); return;
                }
                console.log('KSW_COUNTER ' + JSON.stringify({
                    cash: said('x_desk_cash'), last: said('x_desk_last_note'), qty: said('entered_qty'),
                    due: due()}));
                if (!said('x_desk_cash').includes('80.50')) { console.error('The cash of the day is not said'); return; }
                if (!await until(() => one('.o_ksw_desk_last.is_lit'))) {
                    console.error('The sale just made is not said on its line'); return;
                }
                if (!said('x_desk_last_note').includes('80.50')) {
                    console.error('The line of the last sale: ' + said('x_desk_last_note')); return;
                }

                // The next sale: the same kind and product, and again no quantity.
                if (!tile('x_is_cash', 'cash').classList.contains('is_on')
                        || !field('product_id').querySelector('.o_ksw_desk_tile.is_on')
                        || said('entered_qty') !== '' || due() !== '') {
                    console.error('The next sale does not start as it should: ' + said('entered_qty') + ' / ' + due());
                    return;
                }
                const quick = () => field('entered_qty').querySelector('.o_ksw_desk_quick_qty[data-qty="7"]');
                if (!await until(() => quick() && quick().textContent.includes('80.50'))) {
                    console.error('The usual quantity is not offered with what it costs'); return;
                }

                // To our driver: every driver is a button under his tanker.
                tile('x_collected_by', 'ours').click();
                if (!await until(() => shown(field('driver_user_id')))) {
                    console.error('No driver is asked for our own delivery'); return;
                }
                const drivers = () => all('.o_field_widget[name=driver_user_id] .o_ksw_desk_driver_tile');
                if (!await until(() => drivers().length)) { console.error('No driver is offered'); return; }
                const mine = () => drivers().find((el) => el.textContent.includes('T-100'));
                if (!mine() || !mine().textContent.includes('Driver One')) {
                    console.error('The driver is not under his tanker: ' + drivers().map((el) => el.textContent)); return;
                }
                if (one('.o_field_widget[name=driver_user_id] .o_ksw_desk_driver_tile.is_on')) {
                    console.error('The driver was carried to the next sale'); return;
                }

                // One press on the usual quantity, and the page moves to the driver.
                quick().click();
                if (!await until(() => due().includes('80.50'))) {
                    console.error('The usual quantity did not price the sale: ' + due()); return;
                }
                const box = field('driver_user_id').querySelector('input');
                if (!await until(() => document.activeElement === box)) {
                    console.error('The keyboard did not move to the driver'); return;
                }
                if (button().dataset.missing !== 'driver' || !head('driver').classList.contains('is_current')) {
                    console.error('The page does not ask for the driver: ' + button().textContent); return;
                }
                button().click();
                await wait(1500);
                if (said('x_desk_count') !== '1') { console.error('Dispatched with no driver'); return; }

                // His tanker's number, then Enter: he is taken, and the button is next.
                box.value = '100';
                box.dispatchEvent(new Event('input', {bubbles: true}));
                if (!await until(() => mine() && mine().classList.contains('is_next'))) {
                    console.error('The number did not find the tanker'); return;
                }
                box.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
                if (!await until(() => mine() && mine().classList.contains('is_on'))) {
                    console.error('Enter did not take the driver'); return;
                }
                if (!await until(() => document.activeElement === button())) {
                    console.error('The button is not next after the driver'); return;
                }
                if (!button().textContent.includes('Send to the Driver') || !line().includes('T-100')) {
                    console.error('The bar does not say who takes it: ' + line() + ' / ' + button().textContent); return;
                }
                button().click();
                if (!await until(() => said('x_desk_count') === '2')) {
                    console.error('The dispatch to the driver was not made'); return;
                }
                if (one('.modal')) { console.error('The dispatch was asked twice'); return; }
                if (!await until(() => !one('.o_field_widget[name=driver_user_id] .o_ksw_desk_driver_tile.is_on')
                        && said('entered_qty') === '')) {
                    console.error('The driver or the quantity was carried to the next sale'); return;
                }
                if (!await until(() => mine() && mine().textContent.includes('1 in hand'))) {
                    console.error('The driver does not show what he now carries'); return;
                }

                // Half a sale typed and the page left: nothing is kept.
                await type('entered_qty', '9');
                await action.doAction(%(action)d);
                if (!await until(() => one('.o_ksw_rk .o_data_row'))) {
                    console.error('The board did not open'); return;
                }
                console.log('test successful');
            })();
        """ % {'tools': TOOLS, 'action': self.action.id}
        self.browser_js('/odoo', code, login=self.dispatch_user.login, timeout=180)
        sales = self._mine()
        self.assertEqual(sales.mapped('state'), ['delivered', 'dispatched'], 'two sales, and no draft')
        self.assertEqual(sales.mapped('x_cash_received'), [80.5, 80.5])
        self.assertEqual(sales[1].driver_user_id, self.driver_user)

    def _board(self):
        """A day on the board: with a driver, delivered, on account, came back."""
        Desk = self.Dispatch.with_user(self.dispatch_user)
        sale = {'picking_type_id': self.picking_type.id, 'product_id': self.water.id}
        Desk.ksw_counter_sell(dict(sale, x_is_cash=True, x_collected_by='customer', entered_qty=6.0,
                                   x_buyer_name='Abu Fahad', x_buyer_phone='0500000000'))
        Desk.ksw_counter_sell(dict(sale, x_is_cash=True, x_collected_by='ours', entered_qty=32.0,
                                   driver_user_id=self.driver_user.id))
        back = Desk.ksw_counter_sell(dict(sale, x_is_cash=False, x_collected_by='ours', entered_qty=18.0,
                                          partner_id=self.customer.id,
                                          driver_user_id=self.driver_user.id))
        self.Dispatch.browse(back['id'])._water_driver_unable(self.driver, 'closed')
        Desk.ksw_counter_sell(dict(sale, x_is_cash=False, x_collected_by='ours', entered_qty=123456.0,
                                   partner_id=self.customer.id, driver_user_id=self.driver_user.id))

    def test_the_board_fits_and_leads_to_the_dispatch_and_to_the_counter(self):
        self._board()
        code = """
            (async () => {
                %(tools)s
                const action = await start();
                await action.doAction(%(action)d);
                if (!await until(() => one('.o_ksw_rk .o_data_row') && one('.o_ksw_rk_figures'))) {
                    console.error('The board did not open'); return;
                }
                await wait(500);
                let wrong = fits();
                console.log('KSW_BOARD ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error(wrong); return; }
                for (const head of ['Dispatch', 'Client', 'Product', 'Quantity', 'Delivered By', 'Cash', 'Status']) {
                    if (!heads().includes(head)) { console.error('No column ' + head + ': ' + heads()); return; }
                }
                const figures = all('.o_ksw_rk_figure_label').map((el) => el.textContent.trim());
                for (const figure of ['With Drivers', 'Came Back', 'Delivered Today', 'Cash Today']) {
                    if (!figures.includes(figure)) { console.error('No figure ' + figure + ': ' + figures); return; }
                }
                if (one('.o_group_header')) { console.error('The board opens on closed groups'); return; }
                const text = one('.o_list_table tbody').innerText;
                for (const part of ['Cash Sale', 'Abu Fahad', 'Driver One', 'T-100', 'came back']) {
                    if (!text.includes(part)) { console.error('The board does not say: ' + part); return; }
                }

                // A figure narrows the list to itself, and gives it back.
                const rows = all('.o_data_row').length;
                one('.o_ksw_rk_figure[name=returned]').click();
                if (!await until(() => all('.o_data_row').length === 1)) {
                    console.error('Came Back did not narrow the list'); return;
                }
                one('.o_ksw_rk_figure[name=returned]').click();
                if (!await until(() => all('.o_data_row').length === rows)) {
                    console.error('The list did not come back'); return;
                }

                // A row opens beside the list, which still fits.
                const row = all('.o_data_row').find((el) => el.textContent.includes('Abu Fahad'));
                row.querySelector('.o_data_cell[name=x_board_client]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The dispatch did not open beside the list'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With a dispatch open, ' + wrong); return; }
                const open = one('.o_ksw_rk_peek button[name=open]');
                if (!open) { console.error('No way to the dispatch itself'); return; }

                // Its own page, with its status; never the counter.
                open.click();
                if (!await until(() => one('.o_form_view .o_form_statusbar'))) {
                    console.error("The dispatch's own page did not open"); return;
                }
                if (one('.o_ksw_desk')) { console.error('A dispatch that exists opened on the counter'); return; }
                if (one('.o_form_button_create')) { console.error("The dispatch's page offers New"); return; }

                // Back, and New is the counter.
                const back = one('.o_control_panel .breadcrumb-item.o_back_button a')
                    || one('.o_control_panel button.o_back_button');
                back.click();
                if (!await until(() => one('.o_ksw_rk .o_data_row') && one('.o_list_button_add'))) {
                    console.error('No way back to the board, or no New on it'); return;
                }
                one('.o_list_button_add').click();
                if (!await until(() => one('.o_ksw_desk') && field('entered_qty'))) {
                    console.error('New on the board is not the counter'); return;
                }
                console.log('test successful');
            })();
        """ % {'tools': TOOLS, 'action': self.action.id}
        self.browser_js('/odoo', code, login=self.dispatch_user.login, timeout=180)

    def test_the_board_and_the_counter_fit_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.dispatch_user.lang = 'ar_001'
        self._board()
        code = """
            (async () => {
                %(tools)s
                const action = await start();
                await action.doAction(%(action)d);
                if (!await until(() => one('.o_ksw_rk .o_data_row') && one('.o_ksw_rk_figures'))) {
                    console.error('The board did not open'); return;
                }
                await wait(500);
                if (getComputedStyle(document.body).direction !== 'rtl') {
                    console.error('The page is not right to left'); return;
                }
                let wrong = fits();
                console.log('KSW_BOARD_AR ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error(wrong); return; }
                all('.o_data_row')[0].querySelector('.o_data_cell[name=x_board_client]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The dispatch did not open beside the list'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With a dispatch open, ' + wrong); return; }

                await action.doAction(%(action)d, {viewType: 'form'});
                if (!await until(() => one('.o_ksw_desk') && field('entered_qty'))) {
                    console.error('The counter did not open'); return;
                }
                await wait(800);
                if (sideways()) { console.error('The counter: ' + sideways()); return; }
                if (!button() || button().getBoundingClientRect().bottom > window.innerHeight) {
                    console.error('The button is below the screen'); return;
                }
                console.log('test successful');
            })();
        """ % {'tools': TOOLS, 'action': self.action.id}
        self.browser_js('/odoo', code, login=self.dispatch_user.login, timeout=180)
