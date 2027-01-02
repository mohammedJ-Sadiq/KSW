from datetime import timedelta

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.KSW_report_kit.tests.common import FITS_JS

A = '2026-11-24'   # before the payment: everything still open
B = '2026-12-05'   # after it: one invoice half paid, one payment unapplied


@tagged('post_install', '-at_install')
class TestAgedBalance(TransactionCase):
    """Dates are after odoo_dev's lock date (2025-12-31) and before "today",
    so the OCA report takes its as-of path too and can be compared."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Account = cls.env['account.account']
        cls.receivable = Account.create({'name': 'ZZ Aged Customer', 'code': '1299990091',
                                         'account_type': 'asset_receivable', 'reconcile': True})
        cls.payable = Account.create({'name': 'ZZ Aged Vendor', 'code': '2299990091',
                                      'account_type': 'liability_payable', 'reconcile': True})
        cls.income = Account.create({'name': 'ZZ Aged Income', 'code': '4999990091', 'account_type': 'income'})
        cls.expense = Account.create({'name': 'ZZ Aged Expense', 'code': '3999990091', 'account_type': 'expense'})
        cls.bank = cls.env['account.journal'].search(
            [('type', '=', 'bank'), ('company_id', '=', cls.env.company.id)], limit=1)
        cls.partner = cls.env['res.partner'].create({'name': 'ZZ Aged Partner', 'ref': 'ZZAP', 'credit_limit': 900.0})
        cls.vendor = cls.env['res.partner'].create({'name': 'ZZ Aged Vendor Co'})
        cls.e1 = cls._entry('2026-11-01', '2026-11-01', 300.0)
        cls.e3 = cls._entry('2026-11-03', '2026-11-03', 400.0)
        cls.e2 = cls._entry('2026-11-20', '2026-12-20', 500.0)
        pay = cls._entry('2026-11-25', '2026-11-25', -150.0, journal=cls.bank)
        (cls._line(cls.e1) | cls._line(pay)).reconcile()
        cls.unapplied = cls._entry('2026-12-01', '2026-12-01', -80.0, journal=cls.bank)

    @classmethod
    def _entry(cls, day, due, amount, journal=None, partner=None, account=None, other=None):
        """``amount`` > 0 debits the partner account (an invoice), < 0 credits it."""
        account = account or cls.receivable
        other = other or cls.income
        side = {'debit': amount} if amount > 0 else {'credit': -amount}
        back = {'credit': amount} if amount > 0 else {'debit': -amount}
        vals = {'move_type': 'entry', 'date': day, 'line_ids': [
            (0, 0, dict(side, account_id=account.id, partner_id=(partner or cls.partner).id, date_maturity=due)),
            (0, 0, dict(back, account_id=(journal.default_account_id.id if journal else other.id)))]}
        if journal:
            vals['journal_id'] = journal.id
        move = cls.env['account.move'].create(vals)
        move.action_post()
        return move

    @classmethod
    def _line(cls, move):
        return move.line_ids.filtered(lambda l: l.account_id.account_type in ('asset_receivable', 'liability_payable'))

    def _report(self, **options):
        return self.env['ksw.aged.balance'].get_report({'partner_ids': [self.partner.id], **options})

    def _partner(self, report):
        self.assertEqual(len(report['groups']), 1)
        return report['groups'][0]['partners'][0]

    def test_as_of_puts_back_a_later_payment(self):
        before = self._partner(self._report(date_at=A))
        # 300 and 400 are 23 and 21 days late; 500 is not due until 20 Dec.
        self.assertEqual(before['buckets'], [500.0, 700.0, 0.0, 0.0, 0.0, 0.0])
        self.assertEqual((before['credits'], before['total'], before['overdue']), (0.0, 1200.0, 700.0))
        self.assertFalse(before['last_payment_date'])

        after = self._partner(self._report(date_at=B))
        self.assertEqual(after['buckets'], [500.0, 0.0, 550.0, 0.0, 0.0, 0.0])
        self.assertEqual((after['credits'], after['total'], after['overdue']), (-80.0, 970.0, 550.0))
        self.assertEqual((after['last_payment_date'], after['last_payment_amount']), ('2026-12-01', 80.0))
        e1 = next(line for line in after['lines'] if line['move_id'] == self.e1.id)
        self.assertEqual((e1['residual'], e1['amount'], e1['overdue_days'], e1['bucket']), (150.0, 300.0, 34, 2))
        self.assertEqual(after['lines'][-1]['bucket'], -1, 'the unapplied payment is listed last')
        self.assertEqual(after['overdue_pct'], round(550 / 1050 * 100, 1))

    def test_totals_equal_the_oca_report(self):
        for day in (A, B):
            wizard = self.env['aged.partner.balance.report.wizard'].create({
                'date_at': day, 'account_ids': [(6, 0, self.receivable.ids)],
                'partner_ids': [(6, 0, self.partner.ids)], 'company_id': self.env.company.id})
            data = wizard._prepare_report_data()
            data['date_at'] = str(data['date_at'])
            values = self.env['report.account_financial_report.aged_partner_balance']._get_report_values(
                wizard.ids, data)
            oca = sum(account['residual'] for account in values['aged_partner_balance'])
            self.assertAlmostEqual(self._report(date_at=day)['totals']['total'], oca, places=2, msg=day)

    def test_document_date_basis_and_period(self):
        report = self._report(date_at=B, basis='invoice', period=15)
        self.assertEqual([c['label'] for c in report['columns']],
                         ['Current', '1–15', '16–30', '31–45', '46–60', 'Older'])
        # By document date: 500 (20 Nov) is 15 days old, 400 (3 Nov) 32, 150 (1 Nov) 34.
        self.assertEqual(self._partner(report)['buckets'], [0.0, 500.0, 0.0, 550.0, 0.0, 0.0])
        # Overdue stays a due-date fact whatever the basis.
        self.assertEqual(self._partner(report)['overdue'], 550.0)

    def test_interval_configuration_replaces_the_period(self):
        config = self.env['account.age.report.configuration'].create({
            'name': 'ZZ 10/40', 'company_id': self.env.company.id,
            'line_ids': [(0, 0, {'name': '1-10', 'inferior_limit': 10}),
                         (0, 0, {'name': '11-40', 'inferior_limit': 40})]})
        report = self._report(date_at=B, config_id=config.id)
        self.assertEqual([c['label'] for c in report['columns']], ['Not due', '1–10', '11–40', 'Older'])
        self.assertEqual(self._partner(report)['buckets'], [500.0, 0.0, 550.0, 0.0])

    def test_filters_and_kpis(self):
        report = self._report(date_at=B)
        kpi = report['kpi']
        self.assertEqual((kpi['partners'], kpi['total'], kpi['credits'], kpi['over_limit']), (1, 970.0, -80.0, 1))
        self.assertTrue(self._partner(report)['over_limit'], '970 against a 900 limit')
        self.assertEqual(kpi['top10_share'], 100.0)
        self.assertEqual(self._report(date_at=B, search='zzap')['partner_count'], 1, 'search reads the reference')
        self.assertEqual(self._report(date_at=B, search='nobody')['groups'], [])
        self.assertEqual(self._report(date_at=B, bucket=3)['groups'], [], 'nothing 61-90 days')
        self.assertEqual(self._report(date_at=B, bucket=-1)['partner_count'], 1)
        self.assertEqual(self._report(date_at=A, overdue_only=True)['partner_count'], 1)
        self.partner.credit_limit = 5000.0
        self.assertEqual(self._report(date_at=B, over_limit_only=True)['groups'], [])
        # The KPIs describe the ledger, not the filtered table.
        self.assertEqual(self._report(date_at=B, search='nobody')['kpi']['total'], 970.0)

    def test_group_by_account(self):
        report = self._report(date_at=B, group_by='account')
        self.assertEqual(report['groups'][0]['name'], '1299990091 ZZ Aged Customer')
        self.assertEqual(report['groups'][0]['total'], 970.0)

    def test_payables_read_as_owed(self):
        self._entry('2026-11-02', '2026-11-02', -600.0, partner=self.vendor, account=self.payable, other=self.expense)
        self._entry('2026-11-30', '2026-11-30', 100.0, partner=self.vendor, account=self.payable, journal=self.bank)
        report = self.env['ksw.aged.balance'].get_report(
            {'mode': 'payable', 'date_at': B, 'partner_ids': [self.vendor.id]})
        vendor = self._partner(report)
        self.assertEqual((vendor['total'], vendor['credits'], vendor['buckets'][2]), (500.0, -100.0, 600.0))
        self.assertEqual(vendor['credit_limit'], 0.0)
        both = self.env['ksw.aged.balance'].get_report(
            {'mode': 'both', 'date_at': B, 'partner_ids': [self.partner.id, self.vendor.id]})
        self.assertEqual(both['totals']['credits'], 0.0, 'Both nets everything into the age columns')
        self.assertAlmostEqual(both['totals']['total'], 970.0 - 500.0)

    def test_only_who_reads_journal_items_gets_the_report(self):
        """The lines are selected by SQL, which knows no access rights: the
        first line of ``get_report`` is what keeps the report to Accounting,
        on the page and on ``/ksw/aged_balance/xlsx`` alike."""
        Report = self.env['ksw.aged.balance']
        clerk = new_test_user(self.env, login='zz_aged_clerk', groups='base.group_user')
        with self.assertRaises(UserError):
            Report.with_user(clerk).get_report({'partner_ids': [self.partner.id], 'date_at': B})
        reader = new_test_user(self.env, login='zz_aged_reader', groups='account.group_account_readonly')
        report = Report.with_user(reader).get_report({'partner_ids': [self.partner.id], 'date_at': B})
        self.assertEqual(report['totals']['total'], 970.0)

    def test_drilldowns(self):
        Report = self.env['ksw.aged.balance']
        partner = self._partner(self._report(date_at=B))
        ids = [line['id'] for line in partner['lines'] if line['bucket'] == 2]
        action = Report.action_open_lines(ids, 'x')
        self.assertEqual(self.env['account.move.line'].search(action['domain']), self._line(self.e1) | self._line(self.e3))
        statement = Report.action_open_statement(self.partner.id, {'date_at': B})
        self.assertEqual(statement['res_model'], 'activity.statement.wizard')
        wizard = self.env['activity.statement.wizard'].with_context(statement['context']).create({})
        self.assertEqual(wizard.partner_ids, self.partner)
        self.assertEqual(str(wizard.date_end), B)
        ledger = Report.action_open_ledger(self.partner.id, {})
        self.assertIn(('partner_id', '=', self.partner.id), ledger['domain'])

    def test_exports(self):
        Report = self.env['ksw.aged.balance']
        options = {'partner_ids': [self.partner.id], 'date_at': B, 'details': True}
        xlsx = Report._xlsx(Report.get_report(options), {'salesperson': True})
        self.assertTrue(xlsx.startswith(b'PK'))
        html, _fmt = self.env['ir.actions.report']._render_qweb_html(
            'KSW_accounting_ux.report_aged_balance', [], data={'options': options})
        self.assertIn(b'ZZ Aged Partner', html)
        self.assertIn(b'970.00', html)
        self.assertIn(self.e1.name.encode(), html, 'details print the documents')


UI_JS = FITS_JS + """
    const t0 = Date.now();
    const fail = (msg) => console.error(msg);
    const q = (s) => document.querySelector(s);
    let step = 0;
    const tick = () => {
        if (Date.now() - t0 > 60000) { return fail('aged balance stuck at step ' + step); }
        if (step === 0 && q('.o_ksw_ag_table .o_ksw_ag_partner')) {
            // Every partner, the ten-million one among them: the columns hold.
            const wrong = fits();
            if (wrong) { return fail(wrong); }
            const input = q('.o_ksw_ag_search input');
            input.value = 'ZZ UI Aged';
            input.dispatchEvent(new Event('input', { bubbles: true }));
            step = 1;
        } else if (step === 1 && document.querySelectorAll('.o_ksw_ag_partner').length === 1
                   && q('.o_ksw_ag_partner').textContent.includes('ZZ UI Aged')) {
            if (!q('.o_ksw_ag_kpis') || !q('.o_ksw_ag_bar .o_ksw_ag_seg')) { return fail('figures or aging bar missing'); }
            // A click on the row opens the partner beside the table.
            q('.o_ksw_ag_partner').click();
            step = 2;
        } else if (step === 2 && q('.o_ksw_rk_peek .o_ksw_ag_line')) {
            const panel = q('.o_ksw_rk_peek');
            if (!q('.o_ksw_ag_partner.is_open')) { return fail('the opened row is not marked'); }
            if (!panel.querySelector('[name=statement]') || !panel.querySelector('[name=ledger]')) {
                return fail('the panel does not lead to the statement and the ledger');
            }
            if (!panel.textContent.includes('1,234.00')) { return fail('the open document is not listed'); }
            if (!q('.o_ksw_ag_table')) { return fail('the table left the screen'); }
            panel.querySelector('.o_ksw_ag_docs [name=as_list]').click();
            step = 3;
        } else if (step === 3 && q('.o_list_view .o_data_row')) {
            console.log('test successful');
            return;
        }
        setTimeout(tick, 300);
    };
    tick();
"""


AR_JS = FITS_JS + """
    const t0 = Date.now();
    const tick = () => {
        const title = document.querySelector('.o_ksw_ag_head h4');
        if (title && document.querySelector('.o_ksw_ag_table .o_ksw_ag_partner')) {
            const rtl = document.documentElement.dir === 'rtl' || document.body.classList.contains('o_rtl');
            const kpi = document.querySelector('.o_ksw_ag_kpi_label').textContent.trim();
            const wrong = fits();
            if (wrong) {
                console.error('Arabic: ' + wrong);
            } else if (title.textContent.trim() === 'أعمار ذمم العملاء' && kpi === 'إجمالي الرصيد' && rtl) {
                console.log('test successful');
            } else {
                console.error('not Arabic/RTL: ' + title.textContent + ' | ' + kpi + ' | rtl=' + rtl);
            }
            return;
        }
        if (Date.now() - t0 > 60000) { return console.error('aged balance never rendered'); }
        setTimeout(tick, 300);
    };
    tick();
"""


@tagged('post_install', '-at_install')
class TestAgedBalanceUi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        account = cls.env['account.account'].create({'name': 'ZZ UI Receivable', 'code': '1299990092',
                                                     'account_type': 'asset_receivable', 'reconcile': True})
        income = cls.env['account.account'].create({'name': 'ZZ UI Income', 'code': '4999990092',
                                                    'account_type': 'income'})
        partner = cls.env['res.partner'].create({'name': 'ZZ UI Aged Customer'})
        move = cls.env['account.move'].create({'move_type': 'entry', 'date': '2026-11-02', 'line_ids': [
            (0, 0, {'account_id': account.id, 'partner_id': partner.id, 'debit': 1234.0,
                    'date_maturity': '2026-11-02'}),
            (0, 0, {'account_id': income.id, 'credit': 1234.0})]})
        move.action_post()
        # A partner owing ten million in every age, with a long Arabic name
        # and a payment not matched yet: the widest figures the columns hold.
        today = fields.Date.context_today(cls.env.user)
        big = cls.env['res.partner'].create({
            'name': 'ZZ شركة الاختبار الكبرى للمقاولات والتجارة العامة المحدودة - فرع المنطقة الشرقية', 'ref': '1203999999'})
        lines = [(0, 0, {'account_id': account.id, 'partner_id': big.id, 'debit': 12345678.91,
                         'date_maturity': today - timedelta(days=days)})
                 for days in (-20, 10, 40, 70, 100, 200)]
        lines.append((0, 0, {'account_id': income.id, 'credit': 12345678.91 * 6}))
        cls.env['account.move'].create({'move_type': 'entry', 'date': '2026-11-02', 'line_ids': lines}).action_post()
        # His last payment, not matched yet, on a day of the month with the
        # longest name in Arabic: the Last payment column must hold it.
        bank = cls.env['account.journal'].search(
            [('type', '=', 'bank'), ('company_id', '=', cls.env.company.id)], limit=1)
        cls.env['account.move'].create({'move_type': 'entry', 'date': '2026-08-26', 'journal_id': bank.id, 'line_ids': [
            (0, 0, {'account_id': account.id, 'partner_id': big.id, 'credit': 876543.21,
                    'date_maturity': '2026-08-26'}),
            (0, 0, {'account_id': bank.default_account_id.id, 'debit': 876543.21})]}).action_post()

    def test_fits_the_page_opens_a_partner_beside_and_drills_down(self):
        self.browser_js('/odoo/aged-receivables', UI_JS, login='admin', timeout=120)

    def test_the_excel_download_follows_the_same_access(self):
        def download(login, groups):
            new_test_user(self.env, login=login, groups=groups)
            self.authenticate(login, login)
            return self.url_open('/ksw/aged_balance/xlsx', data={
                'options': '{}', 'csrf_token': http.Request.csrf_token(self)})

        refused = download('zz_aged_download_no', 'base.group_user')
        self.assertNotEqual(refused.status_code, 200)
        self.assertFalse(refused.content.startswith(b'PK'), 'no workbook for an ordinary employee')
        served = download('zz_aged_download_yes', 'account.group_account_readonly')
        self.assertEqual(served.status_code, 200)
        self.assertTrue(served.content.startswith(b'PK'))

    def test_arabic_reads_right_to_left(self):
        user = self.env['res.users'].create({
            'name': 'ZZ Aged Arabic', 'login': 'zz_aged_ar', 'password': 'zz_aged_ar', 'lang': 'ar_001',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('account.group_account_readonly').id])]})
        # A new account is taken to Home for the quick tour 1.5 s after the
        # page loads, which on a full database is before the report is drawn.
        if 'ksw_tour_done' in user._fields:
            user.ksw_tour_done = True
        self.browser_js('/odoo/aged-receivables', AR_JS, login='zz_aged_ar', timeout=120)
