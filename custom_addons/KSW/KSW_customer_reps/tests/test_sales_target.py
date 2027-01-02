from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.KSW_report_kit.tests.common import FITS_JS

OCT = '2026-10-01'


def _seed(env):
    """A salesperson with a 2026 profile (target 1,000 a month) and a BAS customer
    invoiced 1,150 in September and 2,300 in October (with VAT)."""
    user = env['res.users'].create({'name': 'ZZ ST Rep', 'login': 'zz_st_rep'})
    rep = env['hr.employee'].create({'name': 'ZZ ST Rep', 'user_id': user.id})
    env['ksw.bas.sales.rep'].sudo().create({'code': '9921', 'bas_name': 'ZZ ST', 'employee_id': rep.id})
    profile = env['ksw.salesperson.profile'].sudo().create({
        'employee_id': rep.id, 'year': 2026, 'role': 'sales', 'annual_sales_target': 12000.0})
    profile.target_line_ids.write({'sales_target': 1000.0})
    env['ksw.bas.customer'].sudo().create({
        'bas_code': '1203019981', 'name_ar': 'ZZ ST Customer', 'seller_code': '9921',
        'collector_code': '9921', 'invoice_term_days': 30})
    env['ksw.bas.ledger.line'].sudo().create([
        {'bas_key': 'zz-st-1', 'ftype': '002', 'date': '2026-09-30', 'debit_account': '1203019981',
         'amount': 1150.0, 'seller_code': '9921'},
        {'bas_key': 'zz-st-2', 'ftype': '002', 'date': '2026-10-31', 'debit_account': '1203019981',
         'amount': 2300.0, 'seller_code': '9921'},
    ])
    return rep, user, profile


@tagged('post_install', '-at_install')
class TestSalesTarget(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rep, cls.user, cls.profile = _seed(cls.env)
        cls.Report = cls.env['ksw.sales.target']

    def _person(self, **options):
        data = self.Report.get_report({'month': OCT, **options})
        return data, next(p for p in data['people'] if p['name'] == 'ZZ ST Rep')

    def test_month_and_year_without_vat(self):
        _data, p = self._person()
        self.assertAlmostEqual(p['actual'], 2000.0, places=2)
        self.assertEqual((p['target'], p['pct']), (1000.0, 200.0))
        self.assertAlmostEqual(p['ytd_actual'], 3000.0, places=2)
        self.assertEqual(p['ytd_target'], 10000.0)
        self.assertEqual(p['annual_target'], 12000.0)
        self.assertAlmostEqual(p['trend'][8]['actual'], 1000.0, places=2)
        self.assertIsNone(p['trend'][10]['actual'], 'November is still to come')
        row = p['rows'][0]
        self.assertEqual((row['account'], row['share'], row['last_invoice']), ('1203019981', 100.0, '2026-10-31'))

    def test_brought_forward_replaces_early_months(self):
        self.profile.write({'x_sales_ytd_opening': 50000.0, 'x_sales_ytd_opening_until': '2026-09-30'})
        _data, p = self._person()
        self.assertAlmostEqual(p['ytd_actual'], 52000.0, places=2)

    def test_filters_drilldown_access(self):
        data = self.Report.with_user(self.user).sudo().get_report({'month': OCT, 'mine': True})
        self.assertEqual([p['name'] for p in data['people']], ['ZZ ST Rep'])
        data = self.Report.get_report({'month': OCT, 'search': 'ZZ ST Customer'})
        self.assertEqual([p['name'] for p in data['people']], ['ZZ ST Rep'])
        lines = self.env['ksw.bas.ledger.line'].search(self.Report.action_invoices('1203019981', {'month': OCT}, True)['domain'])
        self.assertEqual(len(lines), 2)
        self.assertTrue(self.Report._xlsx(data).startswith(b'PK'))
        # The customer opened beside the table: his invoices of the month,
        # without VAT as the page, also for who may not open the BAS list.
        panel = self.Report.panel_invoices('1203019981', {'month': OCT})
        self.assertEqual(len(panel['lines']), 1)
        self.assertAlmostEqual(panel['lines'][0]['amount'], 2000.0, places=2)
        self.assertTrue(data['can_open_bas'])
        manager = self.env['res.users'].create({
            'name': 'ZZ ST Manager', 'login': 'zz_st_sales_manager',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('sales_team.group_sale_manager').id])]})
        as_manager = self.Report.with_user(manager)
        self.assertFalse(as_manager.get_report({'month': OCT})['can_open_bas'])
        self.assertEqual(len(as_manager.panel_invoices('1203019981', {'month': OCT})['lines']), 1)
        outsider = self.env['res.users'].create({'name': 'ZZ ST Out', 'login': 'zz_st_out',
                                                 'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(AccessError):
            self.Report.with_user(outsider).get_report({'month': OCT})
        with self.assertRaises(AccessError):
            self.Report.with_user(outsider).panel_invoices('1203019981', {'month': OCT})


UI_JS = FITS_JS + """
    const t0 = Date.now();
    const q = (s) => document.querySelector(s);
    let step = 0;
    const tick = () => {
        if (Date.now() - t0 > 60000) { return console.error('sales target stuck at ' + step); }
        if (step === 0 && q('.o_ksw_st .o_ksw_ct_table')) {
            const m = q('.o_ksw_st_month'); m.value = '2026-10'; m.dispatchEvent(new Event('change', { bubbles: true }));
            step = 1;
        } else if (step === 1 && q('.o_ksw_ct_group') && !q('.o_ksw_rp_tools .fa-spin')) {
            // Every salesperson open, every customer on screen: the columns hold.
            const all = q('.o_ksw_rp_tools [name=fold]');
            if (all) { all.click(); }
            step = 2;
        } else if (step === 2 && q('.o_ksw_ct_row')) {
            const wrong = fits();
            if (wrong) { return console.error(wrong); }
            if (document.querySelectorAll('.o_ksw_st_strip_big .o_ksw_st_col').length !== 12) { return console.error('month chart missing'); }
            const s = q('.o_ksw_st_search'); s.value = 'ZZ ST Customer'; s.dispatchEvent(new Event('input', { bubbles: true }));
            step = 3;
        } else if (step === 3 && document.querySelectorAll('.o_ksw_ct_row').length === 1) {
            // A click on the customer opens him beside the table.
            q('.o_ksw_ct_row').click();
            step = 4;
        } else if (step === 4 && q('.o_ksw_rk_peek .o_ksw_st_invoices .o_ksw_rk_docs li')) {
            const panel = q('.o_ksw_rk_peek');
            if (!q('.o_ksw_ct_row.is_open')) { return console.error('the opened row is not marked'); }
            if (!panel.textContent.includes('2,000.00')) { return console.error('the invoice is not listed without VAT'); }
            panel.querySelector('.o_ksw_st_invoices [name=as_list]').click();
            step = 5;
        } else if (step === 5 && q('.o_list_view .o_data_row')) {
            console.log('test successful');
            return;
        }
        setTimeout(tick, 300);
    };
    tick();
"""


AR_JS = FITS_JS + """
    const t0 = Date.now();
    const q = (s) => document.querySelector(s);
    let step = 0;
    const tick = () => {
        if (Date.now() - t0 > 60000) { return console.error('sales target in Arabic stuck at ' + step); }
        if (step === 0 && q('.o_ksw_st .o_ksw_ct_table')) {
            const m = q('.o_ksw_st_month'); m.value = '2026-10'; m.dispatchEvent(new Event('change', { bubbles: true }));
            step = 1;
        } else if (step === 1 && q('.o_ksw_ct_group') && !q('.o_ksw_rp_tools .fa-spin')) {
            const all = q('.o_ksw_rp_tools [name=fold]');
            if (all) { all.click(); }
            step = 2;
        } else if (step === 2 && q('.o_ksw_ct_row')) {
            const rtl = document.documentElement.dir === 'rtl' || document.body.classList.contains('o_rtl');
            const title = q('.o_ksw_rp_title').textContent.trim();
            const wrong = fits();
            if (wrong) { return console.error('Arabic: ' + wrong); }
            if (!rtl || title !== 'هدف المبيعات') { return console.error('not Arabic: ' + title + ' | rtl=' + rtl); }
            console.log('test successful');
            return;
        }
        setTimeout(tick, 300);
    };
    tick();
"""


@tagged('post_install', '-at_install')
class TestSalesTargetUi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _seed(cls.env)

    def test_page_month_chart_and_drill(self):
        self.browser_js('/odoo/sales-target', UI_JS, login='admin', timeout=120)

    def test_the_page_fits_in_arabic(self):
        """Arabic is the wider language (months are never shortened) and the
        one most readers use: every customer on screen, nothing cut."""
        user = new_test_user(self.env, login='zz_st_arabic_reader', lang='ar_001',
                             groups='base.group_user,account.group_account_readonly')
        # A new account is taken to Home for the quick tour 1.5 s after load.
        if 'ksw_tour_done' in user._fields:
            user.ksw_tour_done = True
        self.browser_js('/odoo/sales-target', AR_JS, login='zz_st_arabic_reader', timeout=120)
