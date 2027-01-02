"""Browser test: the accounting lists (Invoices, Journal Entries, Journal
Items) fit the page in English and in Arabic with long names in both, their
figures narrow the list, and a document opens beside it.

Needs the project venv (`websocket-client`); with another interpreter the
test is skipped without a word:

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_accounting_ux:TestEntryPagesUI --stop-after-init
"""
import json
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged

TOOLS = """
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const until = async (test) => {
        for (let i = 0; i < 80 && !test(); i++) { await wait(250); }
        return test();
    };
    const one = (selector) => document.querySelector(selector);
    const all = (selector) => [...document.querySelectorAll(selector)];
    const heads = () => all('.o_list_table thead th').map((th) => th.innerText.trim()).filter(Boolean);
    // '' or what is wrong with the list as the page holds it.
    const fits = () => {
        const list = one('.o_ksw_rk_main > .o_list_renderer');
        if (!list) { return 'no report list on the page'; }
        if (list.scrollWidth > list.clientWidth + 1) {
            return 'the list scrolls sideways: ' + list.scrollWidth + ' > ' + list.clientWidth;
        }
        const content = one('.o_action_manager .o_content');
        if (content && content.scrollWidth > content.clientWidth + 1) {
            return 'the page scrolls sideways: ' + content.scrollWidth + ' > ' + content.clientWidth;
        }
        const page = document.documentElement;
        if (page.scrollWidth > page.clientWidth + 1) { return 'the window scrolls sideways'; }
        const headings = all('.o_list_table thead th span').filter((el) => {
            if (!el.textContent.trim() || el.children.length) { return false; }
            const line = parseFloat(getComputedStyle(el).lineHeight) || 20;
            return el.scrollWidth > el.clientWidth + 1 || el.getBoundingClientRect().height > line * 1.6;
        });
        if (headings.length) {
            return 'a heading does not fit: ' + headings.map((el) => el.textContent.trim()).join(' | ');
        }
        const cut = all('.o_list_table .o_ksw_cell_main')
            .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
            .map((el) => el.textContent.trim().slice(0, 30));
        return cut.length ? 'cut short: ' + cut.join(' | ') : '';
    };
    const open = async (action) => {
        await until(() => window.odoo && odoo.__WOWL_DEBUG__ && one('.o_action_manager > *'));
        await wait(1000);
        await odoo.__WOWL_DEBUG__.root.env.services.action.doAction(action, {clearBreadcrumbs: true});
        if (!await until(() => one('.o_ksw_rk .o_data_row'))) { return 'the list did not open'; }
        await until(() => one('.o_ksw_rk_figures'));
        await wait(600);
        return '';
    };
"""


@tagged('post_install', '-at_install')
class TestEntryPagesUI(HttpCase):
    # The narrowest screen in use: what fits here fits everywhere.
    browser_size = '1366x768'

    def _documents(self):
        env = self.env
        today = fields.Date.context_today(env['account.move'])
        Account = env['account.account']
        income = Account.create({
            'name': 'مبيعات المياه العذبة للمصانع والمجمعات السكنية', 'code': '4999990077',
            'account_type': 'income'})
        expense = Account.create({
            'name': 'EP UI Rent Of The Yards And Workshops', 'code': '3999990077',
            'account_type': 'expense'})
        cash = Account.create({'name': 'EP UI cash', 'code': '1999990077', 'account_type': 'asset_current'})
        customer = env['res.partner'].create({
            'name': 'شركة المجموعة العربية المتحدة للمقاولات والصناعات الثقيلة المحدودة', 'customer_rank': 1})
        other = env['res.partner'].create({
            'name': 'EP UI United Contracting And Industrial Services Company', 'customer_rank': 1})
        Move = env['account.move']

        def invoice(partner, amount, due, **values):
            move = Move.create(dict({
                'move_type': 'out_invoice', 'partner_id': partner.id,
                'invoice_date': today - timedelta(days=45), 'invoice_date_due': due,
                'invoice_line_ids': [(0, 0, {
                    'name': 'EP UI fresh water, tanker load', 'quantity': 32.0,
                    'price_unit': amount / 32.0, 'tax_ids': False, 'account_id': income.id})],
            }, **values))
            move.action_post()
            return move

        late = invoice(customer, 18400.0, today - timedelta(days=20), invoice_origin='S00977',
                       ref='PO 4471/2026')
        invoice(other, 2640.0, today + timedelta(days=12), invoice_origin='S00978')
        paid = invoice(other, 960.0, today + timedelta(days=12))
        env['account.payment.register'].with_context(
            active_model='account.move', active_ids=paid.ids).create({})._create_payments()
        entry = Move.create({'move_type': 'entry', 'ref': 'EP UI rent of the yard, January', 'line_ids': [
            (0, 0, {'account_id': expense.id, 'debit': 7500.0, 'name': 'EP UI rent of the yard'}),
            (0, 0, {'account_id': cash.id, 'credit': 7500.0, 'name': 'EP UI rent of the yard'}),
        ]})
        entry.action_post()
        partners = (customer | other).ids
        invoices = env['ir.actions.act_window']._for_xml_id('account.action_move_out_invoice')
        invoices['domain'] = [('move_type', '=', 'out_invoice'), ('partner_id', 'in', partners)]
        entries = env['ir.actions.act_window']._for_xml_id('account.action_move_journal_line')
        entries['domain'] = [('id', 'in', (late | entry).ids)]
        items = env['ir.actions.act_window']._for_xml_id('account.action_account_moves_all')
        items['domain'] = [('move_id', 'in', (late | entry).ids)]
        return invoices, entries, items

    def _reader(self, login, lang='en_US'):
        # No password: a database may carry a password policy.
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'lang': lang,
            'group_ids': [(6, 0, [self.env.ref('account.group_account_user').id,
                                  self.env.ref('base.group_user').id])],
        })
        if 'ksw_tour_done' in user._fields:
            # The quick tour takes a new user Home and away from the list.
            user.ksw_tour_done = True
        return user

    def _check(self, user, rtl):
        invoices, entries, items = self._documents()
        code = """
            (async () => {
                %(tools)s
                let wrong = await open(%(invoices)s);
                if (wrong) { console.error('Invoices: ' + wrong); return; }
                if ((getComputedStyle(document.body).direction === 'rtl') !== %(rtl)s) {
                    console.error('The page is not in the reader\\'s direction'); return;
                }
                wrong = fits();
                console.log('KSW_ENTRIES invoices ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error('Invoices: ' + wrong); return; }
                if (heads().length !== 6) { console.error('Invoices: not six columns: ' + heads()); return; }
                if (all('.o_data_row').length !== 3) { console.error('Not every invoice is listed'); return; }
                if (!one('.o_button_upload_bill')) { console.error('The Upload button is gone'); return; }
                if (all('.o_list_table .o_ksw_cell_status').length !== 3) {
                    console.error('Not every invoice says its status'); return;
                }

                // Overdue narrows the list to the late invoice, and gives it back.
                const late = one('.o_ksw_rk_figure[name=late]');
                if (!late) { console.error('An overdue invoice is not a figure'); return; }
                late.click();
                if (!await until(() => all('.o_data_row').length === 1)) {
                    console.error('Overdue did not narrow the list'); return;
                }
                one('.o_ksw_rk_figure[name=late]').click();
                if (!await until(() => all('.o_data_row').length === 3)) {
                    console.error('The list did not come back'); return;
                }

                // An invoice opens beside the list, and the list still fits.
                const row = all('.o_data_row').find((el) => el.textContent.includes('S00977'));
                row.querySelector('.o_data_cell[name=x_ep_branch]').click();
                if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                    console.error('The invoice did not open beside the list'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With an invoice open, ' + wrong); return; }
                if (!await until(() => all('.o_ksw_rk_peek .o_ksw_rk_docs li').length >= 1)) {
                    console.error('The opened invoice does not list its lines'); return;
                }

                // Journal Entries.
                wrong = await open(%(entries)s);
                if (wrong) { console.error('Entries: ' + wrong); return; }
                wrong = fits();
                console.log('KSW_ENTRIES entries ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error('Entries: ' + wrong); return; }
                if (heads().length !== 6) { console.error('Entries: not six columns: ' + heads()); return; }

                // Journal Items, beside the chart of accounts.
                wrong = await open(%(items)s);
                if (wrong) { console.error('Items: ' + wrong); return; }
                wrong = fits();
                console.log('KSW_ENTRIES items ' + JSON.stringify({heads: heads(), wrong}));
                if (wrong) { console.error('Items: ' + wrong); return; }
                if (all('.o_data_row').length !== 4) { console.error('Not every item is listed'); return; }
                all('.o_data_row')[0].querySelector('.o_data_cell[name=x_ep_account]').click();
                if (!await until(() => all('.o_ksw_rk_peek .o_ksw_rk_docs li').length >= 2)) {
                    console.error('The opened item does not show the whole entry'); return;
                }
                wrong = fits();
                if (wrong) { console.error('With an item open, ' + wrong); return; }
                console.log('test successful');
            })();
        """ % {'tools': TOOLS, 'invoices': json.dumps(invoices), 'entries': json.dumps(entries),
               'items': json.dumps(items), 'rtl': 'true' if rtl else 'false'}
        self.browser_js('/odoo', code, login=user.login, timeout=240)

    def test_the_lists_fit_and_a_document_opens_beside_them(self):
        self._check(self._reader('ep_ui_reader'), rtl=False)

    def test_the_lists_fit_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self._check(self._reader('ep_ui_arabic_reader', lang='ar_001'), rtl=True)


@tagged('post_install', '-at_install')
class TestPaymentPagesUI(HttpCase):
    """Payments, Analytic Items and the BAS Mirror lists fit the page in both
    languages, and a payment opens beside its list."""
    browser_size = '1366x768'

    def _pages(self):
        env = self.env
        today = fields.Date.context_today(env['account.move'])
        Account = env['account.account']
        income = Account.create({
            'name': 'مبيعات المياه العذبة للمصانع والمجمعات السكنية', 'code': '4999990087',
            'account_type': 'income'})
        outstanding = Account.create({
            'name': 'PP UI receipts on the way', 'code': '1999990087',
            'account_type': 'asset_current', 'reconcile': True})
        bank = env['account.journal'].create({
            'name': 'البنك السعودي الفرنسي - حساب الشركة الجاري بفرع الجبيل', 'code': 'PPU', 'type': 'bank'})
        bank.inbound_payment_method_line_ids.payment_account_id = outstanding
        customer = env['res.partner'].create({
            'name': 'شركة المجموعة العربية المتحدة للمقاولات والصناعات الثقيلة المحدودة', 'customer_rank': 1})
        _project, plans = env['account.analytic.plan']._get_all_plans()
        centre = env['account.analytic.account'].create({
            'name': 'PP UI Tanker 179 Of The Eastern Branch', 'code': 'PPU179', 'plan_id': plans[0].id})
        invoice = env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': customer.id, 'invoice_date': today,
            'invoice_line_ids': [(0, 0, {
                'name': 'PP UI sweet water: 60 delivery notes of the month, tanker loads',
                'quantity': 60.0, 'price_unit': 40.0, 'tax_ids': False, 'account_id': income.id,
                'analytic_distribution': {str(centre.id): 100}})],
        })
        invoice.action_post()
        env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids).create({'journal_id': bank.id})._create_payments()
        loose = env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': customer.id,
            'amount': 117410.4, 'journal_id': bank.id, 'date': today, 'memo': 'PP UI 010/26009139'})
        loose.action_post()
        mirror = env['ksw.bas.customer'].create([
            {'bas_code': 'PPU120301', 'name_ar': customer.name,
             'name_en': 'PP UI United Contracting And Heavy Industries Company Limited',
             'seller_name': 'PP UI Seller Of The East-K', 'collector_name': 'PP UI Company Collector-K',
             'invoice_term_days': 30},
            {'bas_code': 'PPU120302', 'name_ar': 'PP UI Linked', 'partner_id': customer.id,
             'seller_name': 'PP UI Seller Of The East-K', 'invoice_term_days': 60},
        ])
        accounts = env['ksw.bas.account'].create([
            {'bas_code': 'PPU1205001', 'name_ar': 'سلف موظف / محمد عبدالله الأحمد', 'category': 'advance',
             'opening_balance': -1500.0},
            {'bas_code': 'PPU2201001', 'name_ar': 'PP UI Bank Loan', 'category': 'loan',
             'opening_balance': 7000000.0},
        ])
        ledger = env['ksw.bas.ledger.line'].create([
            {'bas_key': 'PPU-1', 'ftype': '002', 'number': 'PPU22942', 'date': today, 'branch_code': '110',
             'debit_account': '120301093', 'amount': 322000.0, 'description': customer.name,
             'seller_name': 'PP UI Seller Of The East-K', 'seller_code': '1009', 'entered_date': today},
            {'bas_key': 'PPU-2', 'ftype': '018', 'number': 'PPU26012022', 'date': today, 'branch_code': '110',
             'credit_account': '120301093', 'amount': 4305.6, 'description': 'PP UI Receipt',
             'seller_name': 'PP UI Seller Of The East-K', 'seller_code': '1009', 'entered_date': today},
        ])

        def action(xmlid, domain):
            found = env['ir.actions.act_window']._for_xml_id(xmlid)
            found['domain'] = domain
            found['context'] = {}
            return found

        return {
            'payments': action('account.action_account_all_payments', [('partner_id', '=', customer.id)]),
            'analytic': action('analytic.account_analytic_line_action_entries',
                               [('move_line_id', 'in', invoice.line_ids.ids)]),
            'customers': action('KSW_ext_sync.action_bas_customer', [('id', 'in', mirror.ids)]),
            'accounts': action('KSW_ext_sync.action_bas_account', [('id', 'in', accounts.ids)]),
            'ledger': action('KSW_ext_sync.action_bas_ledger_line', [('id', 'in', ledger.ids)]),
        }

    def _reader(self, login, lang='en_US'):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'lang': lang,
            'group_ids': [(6, 0, [self.env.ref('account.group_account_user').id,
                                  self.env.ref('analytic.group_analytic_accounting').id,
                                  self.env.ref('base.group_user').id])],
        })
        if 'ksw_tour_done' in user._fields:
            user.ksw_tour_done = True
        return user

    def _check(self, user, rtl):
        code = """
            (async () => {
                %(tools)s
                const pages = %(pages)s;
                const columns = {payments: 5, analytic: 5, customers: 5, accounts: 7, ledger: 5};
                const rows = {payments: 2, analytic: 1, customers: 2, accounts: 2, ledger: 2};
                for (const name of Object.keys(pages)) {
                    let wrong = await open(pages[name]);
                    if (wrong) { console.error(name + ': ' + wrong); return; }
                    if ((getComputedStyle(document.body).direction === 'rtl') !== %(rtl)s) {
                        console.error('The page is not in the reader\\'s direction'); return;
                    }
                    wrong = fits();
                    console.log('KSW_ENTRIES ' + name + ' ' + JSON.stringify({heads: heads(), wrong}));
                    if (wrong) { console.error(name + ': ' + wrong); return; }
                    if (heads().length !== columns[name]) {
                        console.error(name + ': not ' + columns[name] + ' columns: ' + heads()); return;
                    }
                    if (all('.o_data_row').length !== rows[name]) {
                        console.error(name + ': ' + all('.o_data_row').length + ' rows'); return;
                    }
                    if (name !== 'payments') { continue; }
                    // What is on account narrows the list to the payment with no invoice.
                    one('.o_ksw_rk_figure[name=ksw_on_account]').click();
                    if (!await until(() => all('.o_data_row').length === 1)) {
                        console.error('On Account did not narrow the list'); return;
                    }
                    one('.o_ksw_rk_figure[name=ksw_on_account]').click();
                    if (!await until(() => all('.o_data_row').length === 2)) {
                        console.error('The payments did not come back'); return;
                    }
                    // A payment opens beside the list, and the list still fits.
                    all('.o_data_row')[0].querySelector('.o_data_cell[name=x_pp_journal]').click();
                    if (!await until(() => one('.o_ksw_rk_peek .o_ksw_rk_peek_title'))) {
                        console.error('The payment did not open beside the list'); return;
                    }
                    wrong = fits();
                    if (wrong) { console.error('With a payment open, ' + wrong); return; }
                }
                console.log('test successful');
            })();
        """ % {'tools': TOOLS, 'pages': json.dumps(self._pages()), 'rtl': 'true' if rtl else 'false'}
        self.browser_js('/odoo', code, login=user.login, timeout=300)

    def test_the_lists_fit(self):
        self._check(self._reader('pp_ui_reader'), rtl=False)

    def test_the_lists_fit_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self._check(self._reader('pp_ui_arabic_reader', lang='ar_001'), rtl=True)
