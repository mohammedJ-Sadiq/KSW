"""Browser test: Client Multipliers and Multiplier Requests fit the narrowest
screen in use, in English and in Arabic, and a row opens beside the list.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_client_multiplier:TestMultiplierPagesUI --stop-after-init
"""
import json
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged

from odoo.addons.KSW_water_delivery.tests.test_water_counter_ui import TOOLS

PAGES = [
    ('Client Multipliers', 'KSW_client_multiplier.action_client_multipliers'),
    ('Multiplier Requests', 'KSW_client_multiplier.action_multiplier_requests'),
]

BODY = """
    const action = await start();
    const rows = () => all('.o_ksw_rk .o_data_row');
    for (const [name, id] of %(pages)s) {
        await action.doAction(id, {clearBreadcrumbs: true});
        if (!await until(() => one('.o_ksw_rk_main > .o_list_renderer') && one('.o_ksw_rk_figures'))) {
            console.error(name + ' did not open as a worklist'); return;
        }
        if (!await until(() => rows().length)) { console.error(name + ' shows no row'); return; }
        await wait(400);
        let wrong = fits();
        console.log('KSW_PAGE ' + JSON.stringify({name, heads: heads(), rows: rows().length, wrong}));
        if (wrong) { console.error(name + ': ' + wrong); return; }
        rows()[0].querySelector('td.o_data_cell').click();
        if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
            console.error(name + ': the row did not open beside the list'); return;
        }
        wrong = fits();
        if (wrong) { console.error(name + ', with a row open: ' + wrong); return; }
    }
"""


@tagged('post_install', '-at_install')
class TestMultiplierPagesUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls.env.ref('base.user_admin')
        if 'ksw_tour_done' in cls.admin._fields:
            cls.admin.ksw_tour_done = True
        customer = cls.env['ksw.bas.customer'].create({
            'bas_code': '1203UI001',
            'name_ar': 'شركة مصنع الجبيل المتحدة للخرسانة الجاهزة والمنتجات الاسمنتية المحدودة'})
        cls.client = cls.env['ksw.client.multiplier'].create({'customer_id': customer.id})
        cls.env['ksw.client.multiplier.rate'].create({
            'client_id': cls.client.id, 'multiplier': 2.0, 'source': 'opening'})
        today = fields.Date.context_today(cls.env['res.users'])
        cls.env['ksw.client.multiplier.request'].create({
            'client_id': cls.client.id, 'new_multiplier': 2.5,
            'effective_date': today + timedelta(days=5),
            'reason': 'The site moved forty kilometres further out and two drivers asked for it.'})

    def _run(self):
        body = BODY % {'pages': json.dumps(
            [[name, self.env.ref(xmlid).id] for name, xmlid in PAGES])}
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
