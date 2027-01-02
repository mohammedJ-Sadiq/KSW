"""The accounting lists as worklists: one rule for a document's stage, the
row's words, the figures above the list (each the figure of its filter), and
the row opened beside the list."""
import ast
from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEntryPages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Move = cls.env['account.move']
        cls.today = fields.Date.context_today(cls.Move)
        Account = cls.env['account.account']
        cls.income = Account.create({'name': 'EP sales', 'code': '4999990001', 'account_type': 'income'})
        cls.expense = Account.create({'name': 'EP expense', 'code': '3999990011', 'account_type': 'expense'})
        cls.cash = Account.create({'name': 'EP cash', 'code': '1999990011', 'account_type': 'asset_current'})
        cls.customer = cls.env['res.partner'].create({'name': 'EP Customer', 'customer_rank': 1})
        cls.vendor = cls.env['res.partner'].create({'name': 'EP Vendor', 'supplier_rank': 1})
        group = cls.env.ref('account.group_account_invoice')
        # No password: a database may carry a password policy.
        cls.accountant = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'EP Accountant', 'login': 'ep_accountant',
            'group_ids': [(6, 0, [group.id, cls.env.ref('base.group_user').id])],
        })
        # Every test counts its own documents only.
        cls.page = [('partner_id', 'in', (cls.customer | cls.vendor).ids)]

    def _invoice(self, amount=100.0, due=None, post=True, kind='out_invoice', **values):
        sale = kind.startswith('out')
        move = self.Move.create(dict({
            'move_type': kind, 'partner_id': (self.customer if sale else self.vendor).id,
            'invoice_date': self.today - timedelta(days=40),
            'invoice_date_due': due or self.today + timedelta(days=10),
            'invoice_line_ids': [(0, 0, {
                'name': 'EP water', 'quantity': 2.0, 'price_unit': amount / 2.0, 'tax_ids': False,
                'account_id': (self.income if sale else self.expense).id,
            })],
        }, **values))
        if post:
            move.action_post()
        return move

    def _entry(self, amount=250.0, post=True, **values):
        move = self.Move.create(dict({'move_type': 'entry', 'line_ids': [
            (0, 0, {'account_id': self.expense.id, 'debit': amount, 'name': 'EP rent of the yard'}),
            (0, 0, {'account_id': self.cash.id, 'credit': amount, 'name': 'EP rent of the yard'}),
        ]}, **values))
        if post:
            move.action_post()
        return move

    def _figures(self, domain, kind):
        summary = self.Move.with_user(self.accountant).with_context(
            default_move_type=kind).ksw_summary(domain)
        return {figure['key']: figure for figure in summary['figures']}

    @staticmethod
    def _number(figure):
        return float(figure['values'][0]['text'].replace(',', '')) if figure['values'] else 0.0

    # ------------------------------------------------------------------
    # One rule
    # ------------------------------------------------------------------
    def test_the_stage_rule(self):
        stage = self.Move._entry_stage
        self.assertEqual(stage('draft', 'not_paid', True, False), 'draft')
        self.assertEqual(stage('cancel', 'not_paid', True, True), 'cancel')
        self.assertEqual(stage('posted', 'not_paid', True, False), 'not_paid')
        self.assertEqual(stage('posted', 'not_paid', True, True), 'overdue')
        self.assertEqual(stage('posted', 'partial', True, False), 'partial')
        self.assertEqual(stage('posted', 'partial', True, True), 'partial_overdue')
        self.assertEqual(stage('posted', 'paid', True, True), 'paid')
        self.assertEqual(stage('posted', 'reversed', True, False), 'reversed')
        # A journal entry is never "not paid".
        self.assertEqual(stage('posted', 'not_paid', False, True), 'posted')
        self.assertEqual(stage('posted', 'not_paid', False, False, checked=False), 'to_review')

    # ------------------------------------------------------------------
    # The row
    # ------------------------------------------------------------------
    def test_an_invoice_says_how_late_it_is(self):
        late = self._invoice(due=self.today - timedelta(days=12)).with_user(self.accountant)
        self.assertEqual(late.x_ep_stage, 'overdue')
        self.assertEqual(late.x_ep_stage_tone, 'bad')
        self.assertEqual(late.x_ep_stage_note, '12 days late')
        self.assertIn('due', late.x_ep_due_note)
        on_time = self._invoice(due=self.today + timedelta(days=5)).with_user(self.accountant)
        self.assertEqual(on_time.x_ep_stage, 'not_paid')
        self.assertEqual(on_time.x_ep_stage_note, 'due in 5 days')
        draft = self._invoice(post=False)
        self.assertEqual(draft.x_ep_stage, 'draft')
        self.assertEqual(draft.x_ep_stage_note, 'not posted yet')
        self.assertFalse(draft.x_ep_due_note)

    def test_a_paid_invoice_owes_nothing(self):
        invoice = self._invoice()
        self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids).create({})._create_payments()
        invoice.invalidate_recordset()
        self.assertIn(invoice.x_ep_stage, ('paid', 'in_payment'))
        self.assertFalse(invoice.x_ep_stage_note)
        self.assertFalse(invoice.x_ep_due_note)

    def test_the_row_names_who_and_where_from(self):
        invoice = self._invoice(invoice_origin='S00901', ref='PO 4471')
        self.assertEqual(invoice.x_ep_party, 'EP Customer')
        self.assertIn('S00901', invoice.x_ep_party_note)
        self.assertTrue(invoice.x_ep_when)
        bill = self._invoice(kind='in_invoice', ref='V-7781', invoice_origin='P00901')
        self.assertEqual(bill.x_ep_party, 'EP Vendor')
        # The vendor's own number is what a bill is looked up by.
        self.assertIn('V-7781', bill.x_ep_party_note)

    def test_an_entry_with_nobody_says_what_it_is(self):
        entry = self._entry().with_user(self.accountant)
        self.assertEqual(entry.x_ep_party, 'EP rent of the yard')
        self.assertEqual(entry.x_ep_stage, 'posted' if entry.checked else 'to_review')
        self.assertEqual(entry.x_ep_journal, entry.journal_id.name)
        # An entry has nothing to pay.
        self.assertFalse(entry.x_ep_due_note)
        named = self._entry(ref='Yard rent, January')
        self.assertEqual(named.x_ep_party, 'Yard rent, January')

    # ------------------------------------------------------------------
    # The figures
    # ------------------------------------------------------------------
    def test_invoice_figures_are_the_sums_of_their_filters(self):
        self._invoice(amount=100.0, due=self.today - timedelta(days=3))
        self._invoice(amount=300.0, due=self.today + timedelta(days=30))
        self._invoice(amount=50.0, post=False)
        domain = self.page + [('move_type', '=', 'out_invoice')]
        figures = self._figures(domain, 'out_invoice')
        self.assertEqual(figures['documents']['label'], 'Invoices')
        self.assertEqual(self._number(figures['documents']), 3)
        self.assertEqual(self._number(figures['total']), 400.0)
        self.assertEqual(self._number(figures['open']), 400.0)
        self.assertEqual(self._number(figures['late']), 100.0)
        self.assertEqual(self._number(figures['draft']), 1)
        view = self.Move.with_user(self.accountant).get_view(
            self.env.ref('account.view_account_invoice_filter').id, 'search')
        arch = etree.fromstring(view['arch'])
        for key in ('open', 'draft'):
            node = arch.xpath("//filter[@name='%s']" % figures[key]['filter'])
            self.assertTrue(node, 'no filter for the figure %s' % key)
            found = self.Move.with_user(self.accountant).search(
                domain + ast.literal_eval(node[0].get('domain')))
            expected = (sum(found.mapped('amount_residual_signed')) if key == 'open' else len(found))
            self.assertEqual(self._number(figures[key]), expected, key)
        self.assertTrue(arch.xpath("//filter[@name='late']"))

    def test_bills_are_called_bills(self):
        self._invoice(kind='in_invoice', amount=80.0, due=self.today - timedelta(days=1))
        figures = self._figures(self.page + [('move_type', '=', 'in_invoice')], 'in_invoice')
        self.assertEqual(figures['documents']['label'], 'Bills')
        self.assertEqual(self._number(figures['late']), 80.0)

    def test_entry_figures(self):
        posted = self._entry()
        draft = self._entry(post=False)
        figures = self._figures([('id', 'in', (posted | draft).ids)], 'entry')
        self.assertEqual(self._number(figures['entries']), 2)
        self.assertEqual(self._number(figures['unposted']), 1)
        self.assertNotIn('open', figures)

    def test_journal_item_figures_and_matching(self):
        invoice = self._invoice(amount=120.0)
        Line = self.env['account.move.line'].with_user(self.accountant)
        figures = {figure['key']: figure for figure in Line.ksw_summary(
            [('move_id', '=', invoice.id)])['figures']}
        self.assertEqual(self._number(figures['items']), 2)
        self.assertEqual(self._number(figures['debit']), 120.0)
        self.assertEqual(self._number(figures['credit']), 120.0)
        self.assertFalse(figures['balance']['values'], 'a balanced entry has no balance to show')
        self.assertEqual(self._number(figures['unreconciled']), 1)
        receivable = invoice.line_ids.filtered(lambda l: l.account_id.reconcile)
        self.assertEqual(receivable.x_ep_stage, 'open')
        self.assertIn('120.00', receivable.x_ep_stage_note)
        sale = invoice.line_ids - receivable
        self.assertFalse(sale.x_ep_stage, 'matching says nothing about a sales line')
        self.assertEqual(sale.x_ep_account, self.income.display_name)
        self.assertEqual(receivable.x_ep_party, 'EP Customer')

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def test_an_opened_invoice_shows_its_lines_and_its_payment(self):
        invoice = self._invoice(amount=200.0, due=self.today - timedelta(days=2))
        peek = invoice.with_user(self.accountant).ksw_peek()
        self.assertEqual(peek['title'], invoice.name)
        self.assertEqual(peek['chip'], {'text': 'Overdue', 'tone': 'bad'})
        self.assertEqual(peek['open']['res_id'], invoice.id)
        facts = {fact['label']: fact['value'] for section in peek['sections']
                 for fact in section['facts']}
        self.assertEqual(facts['Customer'], 'EP Customer')
        self.assertIn('200.00', facts['Left to Pay'])
        self.assertEqual(facts['Late By'], '2 days')
        self.assertEqual([line['name'] for line in peek['lists'][0]['lines']], ['EP water'])
        self.assertEqual(peek['flow'], [], 'a document alone has no flow to draw')
        self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids).create({})._create_payments()
        invoice.invalidate_recordset()
        flow = invoice.with_user(self.accountant).ksw_peek()['flow']
        self.assertEqual([step['current'] for step in flow][:1], [True])
        self.assertEqual(flow[-1]['kind'], 'Payment')

    def test_a_stock_entry_leads_back_to_its_transfer(self):
        if 'stock_move_ids' not in self.Move._fields:
            self.skipTest('no stock on this database')
        env = self.env
        kind = env['stock.picking.type'].search([('code', '=', 'internal')], limit=1)
        product = env['product.product'].create({'name': 'EP tyre', 'is_storable': True})
        here, there = kind.default_location_src_id, kind.default_location_dest_id
        picking = env['stock.picking'].create({
            'picking_type_id': kind.id, 'location_id': here.id, 'location_dest_id': there.id,
            'move_ids': [(0, 0, {
                'product_id': product.id, 'product_uom_qty': 1.0, 'product_uom': product.uom_id.id,
                'location_id': here.id, 'location_dest_id': there.id})],
        })
        entry = self._entry()
        picking.move_ids.account_move_id = entry
        entry.invalidate_recordset()
        flow = entry.with_user(self.accountant).ksw_peek()['flow']
        self.assertEqual([step['name'] for step in flow], [picking.name, entry.name])
        self.assertEqual([step['current'] for step in flow], [False, True])
        # A link for whoever may open the transfer (who may is Inventory's rule).
        self.assertEqual(entry.ksw_peek()['flow'][0]['action']['res_id'], picking.id)

    def test_an_opened_item_shows_the_whole_entry(self):
        entry = self._entry()
        line = entry.line_ids.filtered('debit').with_user(self.accountant)
        peek = line.ksw_peek()
        self.assertEqual(peek['title'], entry.name)
        self.assertEqual(peek['open']['res_id'], entry.id)
        self.assertEqual(peek['open']['res_model'], 'account.move')
        lines = peek['lists'][0]['lines']
        self.assertEqual(len(lines), 2)
        self.assertEqual([item['tone'] for item in lines].count('info'), 1)
        self.assertEqual(line.action_open_entry()['res_id'], entry.id)
