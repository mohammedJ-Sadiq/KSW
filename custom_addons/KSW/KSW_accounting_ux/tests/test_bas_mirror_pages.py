"""The BAS Mirror lists as worklists: the row's words, the figures above the
list (each the figure of its filter) and the row opened beside the list."""
import ast

from lxml import etree

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBasMirrorPages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        # BAS data is read by finance only: the pages are tested as finance.
        cls.accountant = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'MP Accountant', 'login': 'mp_accountant',
            'group_ids': [(6, 0, [env.ref('account.group_account_invoice').id,
                                  env.ref('base.group_user').id])],
        })
        cls.contact = env['res.partner'].create({'name': 'MP Contracting Company', 'customer_rank': 1})
        Customer = env['ksw.bas.customer']
        cls.linked = Customer.create({
            'bas_code': 'MP120301', 'name_ar': 'شركة المقاولات', 'name_en': 'MP Contracting Co',
            'seller_name': 'MP Seller', 'seller_code': '1009', 'collector_name': 'MP Collector',
            'collector_code': '1001', 'invoice_term_days': 30, 'partner_id': cls.contact.id,
        })
        cls.unlinked = Customer.create({
            'bas_code': 'MP120302', 'name_ar': 'MP Same Name', 'name_en': 'MP Same Name',
            'seller_name': 'MP Seller', 'collector_name': 'MP Seller', 'invoice_term_days': 0,
        })
        cls.stopped = Customer.create({
            'bas_code': 'MP120303', 'name_ar': 'MP Stopped', 'is_stopped': True,
            'partner_id': cls.contact.id, 'partner_created': True,
        })
        cls.customers = cls.linked | cls.unlinked | cls.stopped

    def _figures(self, model, domain):
        summary = self.env[model].with_user(self.accountant).ksw_summary(domain)
        return {figure['key']: figure for figure in summary['figures']}

    @staticmethod
    def _number(figure):
        return float(figure['values'][0]['text'].replace(',', '')) if figure['values'] else 0.0

    def _filter_domain(self, model, name):
        view = self.env[model].with_user(self.accountant).get_view(view_type='search')
        [node] = etree.fromstring(view['arch']).xpath("//filter[@name='%s']" % name)
        return ast.literal_eval(node.get('domain'))

    # ------------------------------------------------------------------
    # BAS Customers
    # ------------------------------------------------------------------
    def test_a_customer_row_says_its_name_once(self):
        linked = self.linked.with_user(self.accountant)
        self.assertEqual((linked.x_mp_name, linked.x_mp_name_note), ('شركة المقاولات', 'MP Contracting Co'))
        self.assertEqual((linked.x_mp_rep, linked.x_mp_rep_note), ('MP Seller', 'collects: MP Collector'))
        self.assertEqual(linked.x_mp_terms, '30 days')
        self.assertEqual((linked.x_mp_stage, linked.x_mp_stage_note), ('linked', 'MP Contracting Company'))
        same = self.unlinked.with_user(self.accountant)
        self.assertEqual((same.x_mp_name, same.x_mp_name_note), ('MP Same Name', False))
        self.assertFalse(same.x_mp_rep_note, 'one person sells and collects: said once')
        self.assertEqual(same.x_mp_terms, 'Cash')
        self.assertEqual((same.x_mp_stage, same.x_mp_stage_tone), ('unlinked', 'warn'))
        self.assertEqual(self.stopped.with_user(self.accountant).x_mp_stage, 'stopped')

    def test_customer_figures_are_the_counts_of_their_filters(self):
        page = [('id', 'in', self.customers.ids)]
        figures = self._figures('ksw.bas.customer', page)
        self.assertEqual(self._number(figures['customers']), 3)
        for key in ('unlinked', 'stopped'):
            found = self.env['ksw.bas.customer'].search(
                page + self._filter_domain('ksw.bas.customer', figures[key]['filter']))
            self.assertEqual(self._number(figures[key]), len(found), key)
            self.assertEqual(len(found), 1)

    def test_an_opened_customer_leads_to_its_contact(self):
        peek = self.linked.with_user(self.accountant).ksw_peek()
        self.assertEqual(peek['title'], 'MP120301')
        self.assertEqual(peek['chip'], {'text': 'Linked', 'tone': 'ok'})
        self.assertEqual(peek['open']['res_id'], self.contact.id)
        self.assertEqual([step['name'] for step in peek['flow']][-1], self.contact.display_name)
        facts = {fact['label']: fact['value'] for fact in peek['sections'][0]['facts']}
        self.assertEqual(facts['Sales Rep'], 'MP Seller · 1009')
        nobody = self.unlinked.with_user(self.accountant).ksw_peek()
        self.assertFalse(nobody['open'])
        self.assertEqual(nobody['flow'], [])

    # ------------------------------------------------------------------
    # BAS Accounts
    # ------------------------------------------------------------------
    def test_account_rows_and_figures(self):
        Account = self.env['ksw.bas.account']
        accounts = Account.create([
            {'bas_code': 'MP1205001', 'name_ar': 'سلف موظف', 'name_en': 'سلف موظف',
             'category': 'advance', 'opening_balance': -1500.0, 'balance': -1500.0},
            {'bas_code': 'MP1205002', 'name_ar': 'MP Advance Two', 'category': 'advance', 'balance': 0.0},
            # The balance is BAS's own figure: what it opened with and what moved since.
            {'bas_code': 'MP2201001', 'name_ar': 'MP Bank Loan', 'category': 'loan',
             'opening_balance': 2000.0, 'current_debit': 5000.0, 'balance': 7000.0},
        ])
        rows = accounts.with_user(self.accountant)
        self.assertEqual(rows.mapped('x_mp_stage'), ['credit', 'settled', 'debit'])
        self.assertFalse(rows[0].x_mp_name_note)
        self.assertEqual(rows[0].x_mp_category, 'Employee Advance')
        page = [('id', 'in', accounts.ids)]
        figures = self._figures('ksw.bas.account', page)
        self.assertEqual(self._number(figures['accounts']), 3)
        self.assertAlmostEqual(self._number(figures['advances']), -1500.0)
        self.assertAlmostEqual(self._number(figures['loans']), 7000.0)
        for key, total in (('advances', -1500.0), ('loans', 7000.0)):
            found = Account.search(page + self._filter_domain('ksw.bas.account', figures[key]['filter']))
            self.assertAlmostEqual(sum(found.mapped('balance')), total)
        found = Account.search(page + self._filter_domain('ksw.bas.account', figures['nonzero']['filter']))
        self.assertEqual(self._number(figures['nonzero']), len(found))
        peek = rows[2].ksw_peek()
        self.assertEqual((peek['title'], peek['chip']['text']), ('MP2201001', 'Debit Balance'))
        self.assertFalse(peek['open'])

    # ------------------------------------------------------------------
    # BAS Customer Ledger
    # ------------------------------------------------------------------
    def test_ledger_rows_and_figures(self):
        today = fields.Date.context_today(self.env['ksw.bas.ledger.line'])
        self.env['ksw.bas.document.type'].search([('ftype', '=', 'M02')]).unlink()
        self.env['ksw.bas.document.type'].create({'ftype': 'M02', 'ftype2': 0, 'name': 'MP credit sale'})
        Line = self.env['ksw.bas.ledger.line']
        common = {'number': 'MP22942', 'date': today, 'branch_code': '110', 'seller_name': 'MP Seller',
                  'seller_code': '1009', 'description': 'MP STADIUM CONSTRUCTION'}
        sale = Line.create(dict(common, bas_key='MP-1', ftype='M02', debit_account='120301093',
                                amount=322000.0))
        second = Line.create(dict(common, bas_key='MP-2', ftype='M02', debit_account='120301155',
                                  amount=17200.0))
        receipt = Line.create(dict(common, bas_key='MP-3', ftype='018', number='MP26012022',
                                   credit_account='120301093', amount=4305.6))
        row = sale.with_user(self.accountant)
        self.assertEqual(row.x_mp_document, 'MP credit sale MP22942')
        self.assertEqual((row.x_mp_account, row.x_mp_side), ('120301093', 'debit'))
        self.assertEqual(receipt.with_user(self.accountant).x_mp_side, 'credit')
        page = [('id', 'in', (sale | second | receipt).ids)]
        figures = self._figures('ksw.bas.ledger.line', page)
        self.assertEqual(self._number(figures['lines']), 3)
        found = Line.search(page + self._filter_domain('ksw.bas.ledger.line', figures['receipts']['filter']))
        self.assertEqual(found, receipt)
        self.assertAlmostEqual(self._number(figures['receipts']), 4305.6)
        peek = row.ksw_peek()
        self.assertEqual(peek['title'], 'MP credit sale MP22942')
        whole = peek['lists'][0]['lines']
        self.assertEqual(len(whole), 2, 'the other line of the same BAS document')
        self.assertEqual([line['tone'] for line in whole].count('info'), 1)

    def test_the_lists_are_the_kit_ones(self):
        for model, shown in (
            ('ksw.bas.customer', ['bas_code', 'x_mp_name', 'x_mp_rep', 'x_mp_terms', 'x_mp_stage']),
            ('ksw.bas.account', ['bas_code', 'x_mp_name', 'opening_balance', 'current_debit',
                                 'current_credit', 'balance', 'x_mp_stage']),
            ('ksw.bas.ledger.line', ['x_mp_document', 'description', 'amount', 'seller_name',
                                     'x_mp_entered']),
        ):
            arch = etree.fromstring(
                self.env[model].with_user(self.accountant).get_view(view_type='list')['arch'])
            self.assertEqual(arch.get('js_class'), 'ksw_report_list', model)
            self.assertEqual(
                [node.get('name') for node in arch.xpath('//field')
                 if not node.get('column_invisible') and node.get('optional') != 'hide'], shown, model)
