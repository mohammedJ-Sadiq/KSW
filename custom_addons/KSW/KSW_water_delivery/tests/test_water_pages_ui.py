"""Browser test: the supervisor's worklists fit the narrowest screen in use,
in English and in Arabic, and a row opens beside the list.

Delivery Notes, App Deliveries, Client Locations, Clients and Their Locations
(report kit lists), and Branches (six read columns and a settings page).

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_water_delivery:TestWaterPagesUI --stop-after-init
"""
import json

from odoo.tests import HttpCase, tagged

from .test_offline_capture import OfflineCaptureCommon
from .test_water_counter_ui import TOOLS
from .test_water_delivery import HERE

PAGES = [
    ('Delivery Notes', 'KSW_water_delivery.action_water_delivery_all_notes'),
    ('App Deliveries', 'KSW_water_delivery.action_water_captures'),
    ('Client Locations', 'KSW_water_delivery.action_water_location_requests'),
    ('Clients and Their Locations', 'KSW_water_delivery.action_water_client_locations'),
]

BODY = """
    const action = await start();
    const rows = () => all('.o_ksw_rk .o_data_row');
    const clear = async () => {
        // The page without its default filter and grouping: every row.
        for (let i = 0; i < 6 && one('.o_searchview .o_facet_remove'); i++) {
            one('.o_searchview .o_facet_remove').click();
            await wait(700);
        }
    };
    for (const [name, id] of %(pages)s) {
        await action.doAction(id, {clearBreadcrumbs: true});
        if (!await until(() => one('.o_ksw_rk_main > .o_list_renderer') && one('.o_ksw_rk_figures'))) {
            console.error(name + ' did not open as a worklist'); return;
        }
        await clear();
        if (!await until(() => rows().length)) { console.error(name + ' shows no row'); return; }
        await wait(400);
        let wrong = fits();
        console.log('KSW_PAGE ' + JSON.stringify({name, heads: heads(), rows: rows().length, wrong}));
        if (wrong) { console.error(name + ': ' + wrong); return; }
        // A row opens beside the list, and the list still fits.
        rows()[0].querySelector('td.o_data_cell:nth-of-type(3)').click();
        if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
            console.error(name + ': the row did not open beside the list'); return;
        }
        wrong = fits();
        if (wrong) { console.error(name + ', with a row open: ' + wrong); return; }
    }
    // Branches: read in six columns, and a branch opens on its settings.
    await action.doAction(%(branches)d, {clearBreadcrumbs: true});
    if (!await until(() => one('.o_list_table .o_data_row'))) { console.error('Branches did not open'); return; }
    await wait(500);
    const list = one('.o_list_renderer');
    if (list.scrollWidth > list.clientWidth + 1 || sideways()) {
        console.error('Branches scrolls sideways: ' + list.scrollWidth + ' > ' + list.clientWidth); return;
    }
    if (heads().length !== 6) { console.error('Branches has ' + heads().length + ' columns: ' + heads()); return; }
    one('.o_list_table .o_data_row td.o_data_cell').click();
    if (!await until(() => one('.o_form_view .o_field_widget[name=x_issue_mode]'))) {
        console.error('A branch did not open on its settings page'); return;
    }
    if (sideways()) { console.error('The branch page: ' + sideways()); return; }
"""


@tagged('post_install', '-at_install')
class TestWaterPagesUI(OfflineCaptureCommon, HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.picking_type.x_issue_mode = 'driver'
        # Names as long as the real ones, in both languages.
        cls.driver.name = 'ABDELRAHMAN MOHAMED SAID ABDELKARIM ABDELMONEIM'
        cls.customer.name = 'شركة مصنع الجبيل المتحدة للخرسانة الجاهزة والمنتجات الاسمنتية المحدودة'
        cls.admin = cls.env.ref('base.user_admin')
        if 'ksw_tour_done' in cls.admin._fields:
            # The quick tour takes a user Home and away from the page.
            cls.admin.ksw_tour_done = True

    def _rows(self):
        """One row on each page, with a reason long enough to test the fit."""
        self._issue_note()
        self.Capture.create({
            'uuid': 'ui-held', 'driver_id': self.driver.id, 'partner_id': self.customer.id,
            'product_id': self.water.id, 'entered_qty': 2, 'state': 'held',
            'hold_reason': '1.8 km from the client (300 m allowed)',
            'captured_at': '2026-12-15 08:00:00'})
        self.env['res.partner'].sudo()._water_receive_pins([{
            'uuid': 'ui-pin', 'partner_id': self.customer.id, 'latitude': HERE[0],
            'longitude': HERE[1], 'accuracy': 12.0, 'captured_at': '2026-12-15 08:00:00',
            'app_version': '1.0.7'}], self.driver)

    def _run(self):
        self._rows()
        body = BODY % {
            'pages': json.dumps([[name, self.env.ref(xmlid).id] for name, xmlid in PAGES]),
            'branches': self.env.ref('KSW_water_delivery.action_water_branches').id,
        }
        code = """
            (async () => {
                %s
                %s
                console.log('test successful');
            })();
        """ % (TOOLS, body)
        self.browser_js('/odoo', code, login=self.admin.login, timeout=300)

    def test_the_pages_fit_and_a_row_opens_beside_the_list(self):
        self._run()

    def test_the_pages_fit_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.admin.lang = 'ar_001'
        self._run()
