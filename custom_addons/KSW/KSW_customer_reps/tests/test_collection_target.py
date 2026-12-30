from odoo import http
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

NOV = '2026-11-01'


def _seed(env):
    """One 30-day customer per case, its BAS ledger, and the rep codes."""
    Employee = env['hr.employee']
    user = env['res.users'].create({'name': 'ZZ CT Rep A', 'login': 'zz_ct_rep_a'})
    rep_a = Employee.create({'name': 'ZZ CT Rep A', 'user_id': user.id})
    rep_b = Employee.create({'name': 'ZZ CT Rep B'})
    Rep = env['ksw.bas.sales.rep'].sudo()
    Rep.create({'code': '9911', 'bas_name': 'ZZ A', 'employee_id': rep_a.id})
    Rep.create({'code': '9912', 'bas_name': 'ZZ B', 'employee_id': rep_b.id})
    Rep.create({'code': '9913', 'bas_name': 'ZZ House', 'is_house': True})
    Customer = env['ksw.bas.customer'].sudo()
    Line = env['ksw.bas.ledger.line'].sudo()
    customers = {}
    for acc, code in (('1203019991', '9911'), ('1203129993', '9912'), ('1203099992', '9913')):
        customers[acc] = Customer.create({
            'bas_code': acc, 'name_ar': f'ZZ CT {acc}', 'seller_code': code,
            'collector_code': code, 'invoice_term_days': 30, 'credit_term_days': 30})
        Line.create([
            {'bas_key': f'zz-{acc}-1', 'ftype': '002', 'date': '2026-09-30', 'debit_account': acc,
             'amount': 1000.0, 'seller_code': code},
            {'bas_key': f'zz-{acc}-2', 'ftype': '002', 'date': '2026-10-31', 'debit_account': acc,
             'amount': 600.0, 'seller_code': code},
        ])
    Line.create({'bas_key': 'zz-rcpt', 'ftype': '018', 'date': '2026-11-10', 'credit_account': '1203019991',
                 'amount': 400.0, 'seller_code': '9911'})
    return rep_a, rep_b, user


@tagged('post_install', '-at_install')
class TestCollectionTarget(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rep_a, cls.rep_b, cls.rep_user = _seed(cls.env)
        cls.Report = cls.env['ksw.collection.target']

    def _rows(self, **options):
        data = self.Report.get_report({'month': NOV, **options})
        return data, {r['account']: (g, r) for g in data['groups'] for r in g['customers_rows']}

    def test_target_collected_remaining(self):
        _data, rows = self._rows(search='1203019991')
        group, row = rows['1203019991']
        # Balance at the end of October 1,600, of which October's 600 is not due yet.
        self.assertEqual((row['balance'], row['not_due'], row['target']), (1600.0, 600.0, 1000.0))
        self.assertEqual((row['collected'], row['remaining'], row['pct'], row['status']), (400.0, 600.0, 40.0, 'partial'))
        self.assertEqual(group['name'], 'ZZ CT Rep A')
        self.assertEqual(row['last_receipt_date'], '2026-11-10')
        _data, net = self._rows(search='1203019991', amounts='net')
        self.assertAlmostEqual(net['1203019991'][1]['target'], 1000.0 / 1.15, places=2)

    def test_scope_and_no_collector(self):
        _data, rows = self._rows(search='ZZ CT 12031', scope='commission')
        self.assertNotIn('1203129993', rows, 'the camps ledger is outside the commission ledgers')
        _data, rows = self._rows(search='ZZ CT 12031')
        self.assertEqual(rows['1203129993'][1]['target'], 1000.0)
        self.assertEqual(rows['1203129993'][1]['status'], 'not_started')
        _data, rows = self._rows(search='1203099992')
        self.assertTrue(rows['1203099992'][0]['no_collector'], 'a No Commission code stands apart')

    def test_filters_and_my_customers(self):
        _data, rows = self._rows(status='partial', search='ZZ CT')
        self.assertEqual(set(rows), {'1203019991'})
        data = self.Report.with_user(self.rep_user).sudo().get_report({'month': NOV, 'mine': True})
        self.assertEqual({g['name'] for g in data['groups']}, {'ZZ CT Rep A'})

    def test_drilldowns_and_excel(self):
        action = self.Report.action_receipts('1203019991', {'month': NOV})
        lines = self.env['ksw.bas.ledger.line'].search(action['domain'])
        self.assertEqual(lines.mapped('amount'), [400.0])
        ledger = self.env['ksw.bas.ledger.line'].search(self.Report.action_ledger('1203019991', {'month': NOV})['domain'])
        self.assertEqual(len(ledger), 3)
        data = self.Report.get_report({'month': NOV, 'search': 'ZZ CT'})
        self.assertTrue(self.Report._xlsx(data).startswith(b'PK'))

    def test_access(self):
        # Explicit groups: this database's default user template grants Accountant.
        outsider = self.env['res.users'].create({'name': 'ZZ Outsider', 'login': 'zz_ct_out',
                                                 'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(AccessError):
            self.Report.with_user(outsider).get_report({'month': NOV})


UI_JS = """
    const t0 = Date.now();
    const q = (s) => document.querySelector(s);
    let step = 0;
    const tick = () => {
        if (Date.now() - t0 > 60000) { return console.error('collection target stuck at ' + step); }
        if (step === 0 && q('.o_ksw_ct_table')) {
            const m = q('.o_ksw_ct_month');
            m.value = '2026-11';
            m.dispatchEvent(new Event('change', { bubbles: true }));
            const s = q('.o_ksw_ct_search input');
            s.value = '1203019991';
            s.dispatchEvent(new Event('input', { bubbles: true }));
            step = 1;
        } else if (step === 1 && document.querySelectorAll('.o_ksw_ct_row').length === 1) {
            if (!q('.o_ksw_ct_kpis') || !q('.o_ksw_ct_meter_fill')) { return console.error('KPIs missing'); }
            q('.o_ksw_ct_row a.o_ksw_ct_cell[href]:not(:first-child), .o_ksw_ct_row td:nth-child(6) a').click();
            step = 2;
        } else if (step === 2 && q('.o_list_view .o_data_row')) {
            console.log('test successful');
            return;
        }
        setTimeout(tick, 300);
    };
    tick();
"""


@tagged('post_install', '-at_install')
class TestCollectionTargetUi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _seed(cls.env)

    def test_page_filters_and_drills_to_receipts(self):
        self.browser_js('/odoo/collection-target', UI_JS, login='admin', timeout=120)

    def test_the_excel_downloads_follow_the_same_access(self):
        """Both pages' Excel routes build the report first, and the report
        refuses whoever may not read it: an ordinary employee gets no workbook."""
        def download(route, login, groups):
            new_test_user(self.env, login=login, groups=groups)
            self.authenticate(login, login)
            return self.url_open(route, data={
                'options': '{"month": "%s"}' % NOV, 'csrf_token': http.Request.csrf_token(self)})

        for index, route in enumerate(('/ksw/collection_target/xlsx', '/ksw/sales_target/xlsx')):
            refused = download(route, 'zz_ct_download_no%d' % index, 'base.group_user')
            self.assertNotEqual(refused.status_code, 200, route)
            self.assertFalse(refused.content.startswith(b'PK'), route)
            served = download(route, 'zz_ct_download_yes%d' % index, 'account.group_account_readonly')
            self.assertEqual(served.status_code, 200, route)
            self.assertTrue(served.content.startswith(b'PK'), route)
