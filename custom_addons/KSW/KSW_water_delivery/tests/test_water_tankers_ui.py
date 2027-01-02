"""Browser test: Water Delivery ▸ Fleet Management, as a supervisor uses it.

The page fits the narrowest screen in use in English and in Arabic; a figure
narrows the list to itself; a click on a cell he cannot change opens the
tanker beside the list, a click on one he can change edits it in place; the
driver's clients open in the Set Up dialog, and what is saved there is on the
list when it closes.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_water_delivery:TestWaterTankersUI --stop-after-init
"""
from odoo.tests import HttpCase, tagged

from .test_offline_capture import OfflineCaptureCommon
from .test_water_counter_ui import TOOLS

PAGE = """
    const figure = (name) => one('.o_ksw_rk_figure[name=' + name + ']');
    const rows = () => all('.o_data_row');
    const row = (text) => rows().find((tr) => tr.textContent.includes(text));
    const cell = (tr, name) => tr.querySelector('td[name=' + name + ']');
    const opened = async () => {
        await start();
        const action = odoo.__WOWL_DEBUG__.root.env.services.action;
        await action.doAction(%(action)d);
        return until(() => one('.o_ksw_rk .o_data_row') && one('.o_ksw_rk_figures'));
    };
"""


@tagged('post_install', '-at_install')
class TestWaterTankersUI(OfflineCaptureCommon, HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Vehicle = cls.env['ksw.fleet.vehicle']
        own = {'client_id': cls.company.partner_id.id, 'state': 'confirmed'}
        # Names and plates as long as the real ones, in both languages.
        cls.driver.name = 'ABDELRAHMAN MOHAMED SAID ABDELKARIM ABDELMONEIM'
        cls.other_driver.name = 'مبروك بكرى تهامى بكرى عبد المنعم عبد النذير'
        cls.second = Vehicle.create(dict(
            own, name='IS-800', vehicle_type='isuzu', driver_id=cls.other_driver.id,
            plate_number='أ ب ج 1234'))
        cls.standing = Vehicle.create(dict(own, name='IS-700', vehicle_type='isuzu'))
        cls.tanker_group.vehicle_ids = [(6, 0, (cls.vehicle | cls.second | cls.standing).ids)]
        cls.driver.sudo().x_water_client_ids = [(6, 0, (cls.customer | cls.unrated_customer).ids)]
        cls.customer.name = 'شركة مصنع الجبيل المتحدة للخرسانة الجاهزة والمنتجات الاسمنتية المحدودة'
        cls.action = cls.env.ref('KSW_water_delivery.action_water_tankers')
        if 'ksw_tour_done' in cls.dispatcher_user._fields:
            # The quick tour takes a new user Home and away from the page.
            cls.dispatcher_user.ksw_tour_done = True

    def _run(self, body):
        code = """
            (async () => {
                %(tools)s
                %(page)s
                if (!await opened()) { console.error('Fleet Management did not open'); return; }
                await wait(500);
                %(body)s
                console.log('test successful');
            })();
        """ % {'tools': TOOLS, 'page': PAGE % {'action': self.action.id}, 'body': body}
        self.browser_js('/odoo', code, login=self.dispatcher_user.login, timeout=180)

    def test_the_page_fits_and_a_tanker_opens_beside_the_list(self):
        self._run("""
            let wrong = fits();
            console.log('KSW_TANKERS ' + JSON.stringify({heads: heads(), wrong}));
            if (wrong) { console.error(wrong); return; }
            for (const head of ['Tanker', 'Driver', 'Branch', 'Clients', 'Last Delivery', 'Status']) {
                if (!heads().includes(head)) { console.error('No column ' + head + ': ' + heads()); return; }
            }
            const labels = all('.o_ksw_rk_figure_label').map((el) => el.textContent.trim());
            for (const label of ['Tankers', 'Ready', 'To Set Up', 'No Driver']) {
                if (!labels.includes(label)) { console.error('No figure ' + label + ': ' + labels); return; }
            }
            // What needs the supervisor first: the tanker with no branch.
            if (!rows()[0].textContent.includes('IS-800')) {
                console.error('The list does not open on what is to set up: ' + rows()[0].textContent); return;
            }
            const text = one('.o_list_table tbody').innerText;
            for (const part of ['No Branch', 'Ready', 'No driver', '2 clients', '1 without a price', 'ABC 1234']) {
                if (!text.includes(part)) { console.error('The list does not say: ' + part); return; }
            }

            // A figure narrows the list to itself, and gives it back.
            const count = rows().length;
            figure('no_driver').click();
            if (!await until(() => rows().length === 1 && rows()[0].textContent.includes('IS-700'))) {
                console.error('No Driver did not narrow the list'); return;
            }
            figure('no_driver').click();
            if (!await until(() => rows().length === count)) { console.error('The list did not come back'); return; }

            // A cell he cannot change opens the tanker beside the list.
            cell(row('T-100'), 'driver_id').click();
            if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                console.error('The tanker did not open beside the list'); return;
            }
            if (one('.o_data_row.o_selected_row')) { console.error('The row went into edit instead'); return; }
            wrong = fits();
            if (wrong) { console.error('With a tanker open, ' + wrong); return; }
            const panel = one('.o_ksw_rk_peek').innerText;
            for (const part of ['T-100', 'Ready', 'Customer With No Rate', 'No price']) {
                if (!panel.includes(part)) { console.error('The opened tanker does not say: ' + part); return; }
            }
            if (!one('.o_ksw_rk_peek button[name=set_up]')) { console.error('No Set Up on the opened tanker'); return; }
        """)

    def test_a_cell_he_can_change_is_edited_in_the_row(self):
        self._run("""
            cell(row('IS-800'), 'x_picking_type_id').click();
            if (!await until(() => one('.o_data_row.o_selected_row td[name=x_picking_type_id] input'))) {
                console.error('The branch is not edited in the row'); return;
            }
            if (one('.o_ksw_rk_peek')) { console.error('The tanker opened instead of the cell'); return; }
            // Another tanker's driver: the row is left, and that tanker opens.
            one('.o_list_button_discard').click();
            await until(() => !one('.o_data_row.o_selected_row'));
            cell(row('T-100'), 'x_capacity_m3').click();
            if (!await until(() => one('.o_data_row.o_selected_row td[name=x_capacity_m3] input'))) {
                console.error('The trip volume is not edited in the row'); return;
            }
            cell(row('IS-700'), 'name').click();
            if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title') && !one('.o_data_row.o_selected_row'))) {
                console.error('Leaving the row did not open the other tanker'); return;
            }
        """)

    def test_the_drivers_clients_open_in_the_set_up_dialog(self):
        self._run("""
            const link = row('T-100').querySelector('.o_ksw_wt_clients_open');
            if (!link) { console.error('The clients are not a way to the dialog'); return; }
            link.click();
            if (!await until(() => one('.modal .o_field_widget[name=x_driver_client_ids]'))) {
                console.error('Set Up did not open'); return;
            }
            if (one('.o_ksw_rk_peek')) { console.error('The tanker opened beside the list as well'); return; }
            const tags = () => all('.modal .o_field_widget[name=x_driver_client_ids] .o_tag');
            if (tags().length !== 2) { console.error('The dialog shows ' + tags().length + ' clients'); return; }
            // One client less, saved: the list says so without a reload by hand.
            tags()[1].querySelector('.o_delete').click();
            await until(() => tags().length === 1);
            one('.modal .modal-footer .btn-primary').click();
            if (!await until(() => !one('.modal') && row('T-100').textContent.includes('1 client'))) {
                console.error('The list does not show the saved clients: ' + row('T-100').textContent); return;
            }
            if (row('IS-700').querySelector('.o_ksw_wt_clients_open')) {
                console.error('A tanker with no driver offers a client list'); return;
            }
        """)
        self.assertEqual(len(self.driver.sudo().x_water_client_ids), 1)

    def test_the_page_fits_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.dispatcher_user.lang = 'ar_001'
        self._run("""
            if (getComputedStyle(document.body).direction !== 'rtl') {
                console.error('The page is not right to left'); return;
            }
            let wrong = fits();
            console.log('KSW_TANKERS_AR ' + JSON.stringify({heads: heads(), wrong}));
            if (wrong) { console.error(wrong); return; }
            cell(rows()[0], 'driver_id').click();
            if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                console.error('The tanker did not open beside the list'); return;
            }
            wrong = fits();
            if (wrong) { console.error('With a tanker open, ' + wrong); return; }
        """)
