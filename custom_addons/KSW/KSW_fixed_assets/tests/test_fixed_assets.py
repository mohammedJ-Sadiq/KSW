from odoo.tests import HttpCase, TransactionCase, tagged


def _asset(env, cost=1201.0, months=12, start='2026-01-01', name='ZZ FA Truck'):
    Account = env['account.account']
    acc = Account.create({'name': 'ZZ FA Cost', 'code': '1999990071', 'account_type': 'asset_fixed'})
    dep = Account.create({'name': 'ZZ FA Accum', 'code': '2999990071', 'account_type': 'asset_fixed'})
    exp = Account.create({'name': 'ZZ FA Expense', 'code': '3999990071', 'account_type': 'expense_depreciation'})
    journal = env['account.journal'].create({'name': 'ZZ FA Depr', 'code': 'ZZFA', 'type': 'general'})
    profile = env['account.asset.profile'].create({
        'name': 'ZZ FA Vehicles', 'account_asset_id': acc.id, 'account_depreciation_id': dep.id,
        'account_expense_depreciation_id': exp.id, 'journal_id': journal.id,
        'method': 'linear', 'method_time': 'number', 'method_number': months, 'method_period': 'month',
        'prorata': True, 'salvage_type': 'fixed', 'salvage_value': 1.0})
    asset = env['account.asset'].create({
        'name': name, 'profile_id': profile.id, 'purchase_value': cost, 'date_start': start})
    asset.compute_depreciation_board()
    asset.validate()
    return asset


@tagged('post_install', '-at_install')
class TestFixedAssets(TransactionCase):

    def test_book_value_status_and_run_preview(self):
        asset = _asset(self.env)
        self.assertEqual(asset.x_status, 'running')
        self.assertEqual(asset.salvage_value, 1.0)
        self.assertEqual(asset.x_book_value, 1201.0)
        self.assertEqual(asset.x_monthly_charge, 100.0)
        self.assertEqual(asset.x_remaining_months, 12)
        wiz = self.env['account.asset.compute'].create({'date_end': '2026-03-31'})
        self.assertGreaterEqual(wiz.x_lines_to_post, 3)
        lines = asset.depreciation_line_ids.filtered(lambda l: l.type == 'depreciate' and str(l.line_date) <= '2026-03-31')
        lines.create_move()
        self.assertEqual(asset.x_book_value, 901.0)
        self.assertEqual(asset.x_remaining_months, 9)

    def test_fully_depreciated_keeps_one_sar(self):
        asset = _asset(self.env)
        asset.depreciation_line_ids.filtered(lambda l: l.type == 'depreciate').create_move()
        self.assertEqual(asset.state, 'close')
        self.assertEqual(asset.x_status, 'fully')
        self.assertEqual(asset.x_book_value, 1.0, 'kept at its 1 SAR symbolic value')
        self.assertEqual(asset.value_residual, 0.0, '"remaining to depreciate", not book value')

    def test_gl_below_one_sar_is_brought_back(self):
        """BAS's last month took the rounding remainder: GL book value 0.60
        while the register says 1.00. The cap corrects the GL only, once."""
        asset = _asset(self.env)
        dep = asset.profile_id.account_depreciation_id
        asset.x_bas_depreciation_account_id = dep
        asset.depreciation_line_ids.filtered(lambda l: l.type == 'depreciate').create_move()
        other = self.env['account.account'].create({'name': 'ZZ FA Other', 'code': '2899990073', 'account_type': 'equity'})
        self.env['account.move'].create({
            'move_type': 'entry', 'date': '2026-12-31', 'journal_id': asset.profile_id.journal_id.id,
            'line_ids': [(0, 0, {'account_id': other.id, 'debit': 0.40, 'name': 'BAS rounding'}),
                         (0, 0, {'account_id': dep.id, 'credit': 0.40, 'name': 'BAS rounding'})]}).action_post()
        if not self.env['account.account'].search([('x_bas_code', '=', '2302010001')]):
            self.env['account.account'].create({'name': 'ZZ RE', 'code': '2302010001', 'account_type': 'equity',
                                                'x_bas_code': '2302010001'})
        Imp = self.env['ksw.bas.gl.import']
        res = Imp.action_cap_at_symbolic_value('2027-01-01')
        self.assertEqual(res['symbolic_value_amount'], 0.40)
        bal = sum(self.env['account.move.line'].search(
            [('account_id', '=', dep.id), ('parent_state', '=', 'posted')]).mapped('balance'))
        self.assertAlmostEqual(-bal, 1200.0, 2, 'GL book value back to 1 SAR')
        self.assertEqual(asset.x_book_value, 1.0, 'register was right: untouched')
        self.assertEqual(Imp.action_cap_at_symbolic_value('2027-01-01')['assets_capped_at_1_sar'], 0)

    def test_overview_roll_forward(self):
        asset = _asset(self.env)
        asset.depreciation_line_ids.filtered(lambda l: l.type == 'depreciate' and str(l.line_date) <= '2026-06-30').create_move()
        # The roll-forward reads the GL: post the purchase as BAS would.
        cost_acc = asset.profile_id.account_asset_id
        other = self.env['account.account'].create({'name': 'ZZ FA Payable', 'code': '2899990072', 'account_type': 'liability_current'})
        self.env['account.move'].create({
            'move_type': 'entry', 'date': '2026-01-05', 'journal_id': asset.profile_id.journal_id.id,
            'line_ids': [(0, 0, {'account_id': cost_acc.id, 'debit': 1201.0, 'name': asset.name, 'asset_profile_id': False}),
                         (0, 0, {'account_id': other.id, 'credit': 1201.0})]}).action_post()
        Overview = self.env['ksw.fixed.asset.overview']
        data = Overview.get_data({'date_from': '2026-01-01', 'date_to': '2026-06-30'})
        c = next(c for c in data['classes'] if c['name'] == 'ZZ FA Vehicles')
        self.assertEqual((c['open_cost'], c['additions'], c['charge'], c['close_cost'], c['close_accum']),
                         (0.0, 1201.0, 600.0, 1201.0, 600.0))
        self.assertEqual(c['nbv'], 601.0)
        # Bought before the period: opening, not an addition (land and every
        # migrated asset start depreciating on a later date than they were bought).
        data = Overview.get_data({'date_from': '2026-02-01', 'date_to': '2026-06-30'})
        c = next(c for c in data['classes'] if c['name'] == 'ZZ FA Vehicles')
        self.assertEqual((c['open_cost'], c['additions'], c['open_accum'], c['charge'], c['close_accum']),
                         (1201.0, 0.0, 100.0, 500.0, 600.0))
        self.assertEqual(data['status']['running']['count'] >= 1, True)


UI_JS = """
    const t0 = Date.now();
    const tick = () => {
        if (Date.now() - t0 > 60000) { return console.error('fixed assets overview never rendered'); }
        const kpi = document.querySelector('.o_ksw_fa_kpi_main .o_ksw_fa_value');
        if (kpi && document.querySelector('.o_ksw_fa_roll tbody tr') && document.querySelectorAll('.o_ksw_fa_col').length === 12) {
            document.querySelector('.o_ksw_fa_chip_running').click();
            const wait = () => document.querySelector('.o_list_view') ? console.log('test successful') : setTimeout(wait, 300);
            return wait();
        }
        setTimeout(tick, 300);
    };
    tick();
"""


@tagged('post_install', '-at_install')
class TestFixedAssetsUi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _asset(cls.env)

    def test_overview_renders_and_drills(self):
        self.browser_js('/odoo/fixed-assets', UI_JS, login='admin', timeout=120)
