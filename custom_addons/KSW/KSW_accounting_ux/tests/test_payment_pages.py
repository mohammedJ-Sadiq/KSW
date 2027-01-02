"""Payments and Analytic Items as worklists: one rule for a payment's stage,
what is left on account, the figures above the list (each the figure of its
filter), and the row opened beside the list."""
import ast
from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPaymentPages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.Payment = env['account.payment']
        cls.today = fields.Date.context_today(cls.Payment)
        Account = env['account.account']
        cls.income = Account.create({'name': 'PP sales', 'code': '4999990031', 'account_type': 'income'})
        outstanding = Account.create({
            'name': 'PP receipts on the way', 'code': '1999990031',
            'account_type': 'asset_current', 'reconcile': True})
        cls.bank = env['account.journal'].create({'name': 'PP Bank', 'code': 'PPB', 'type': 'bank'})
        # A payment books an entry of its own only through an account for
        # money on the way; without one it has nothing to set against.
        cls.bank.inbound_payment_method_line_ids.payment_account_id = outstanding
        cls.bank.outbound_payment_method_line_ids.payment_account_id = outstanding
        cls.customer = env['res.partner'].create({'name': 'PP Customer', 'customer_rank': 1})
        cls.vendor = env['res.partner'].create({'name': 'PP Vendor', 'supplier_rank': 1})
        # No password: a database may carry a password policy.
        cls.accountant = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'PP Accountant', 'login': 'pp_accountant',
            'group_ids': [(6, 0, [env.ref('account.group_account_invoice').id,
                                  env.ref('analytic.group_analytic_accounting').id,
                                  env.ref('base.group_user').id])],
        })
        # Every test counts its own payments only.
        cls.page = [('partner_id', 'in', (cls.customer | cls.vendor).ids)]

    def _invoice(self, amount=200.0):
        move = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.customer.id,
            'invoice_date': self.today - timedelta(days=5),
            'invoice_line_ids': [(0, 0, {
                'name': 'PP water', 'quantity': 1.0, 'price_unit': amount, 'tax_ids': False,
                'account_id': self.income.id})],
        })
        move.action_post()
        return move

    def _payment(self, amount=500.0, post=True, way='inbound'):
        payment = self.Payment.create({
            'payment_type': way, 'partner_type': 'customer' if way == 'inbound' else 'supplier',
            'partner_id': (self.customer if way == 'inbound' else self.vendor).id,
            'amount': amount, 'journal_id': self.bank.id, 'date': self.today, 'memo': 'PP 010/26009139',
        })
        if post:
            payment.action_post()
        return payment

    def _pay(self, invoice):
        return self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids,
        ).create({'journal_id': self.bank.id})._create_payments()

    def _set_against(self, payment, invoice):
        lines = (payment.move_id.line_ids | invoice.line_ids).filtered(
            lambda line: line.account_id.account_type == 'asset_receivable' and not line.reconciled)
        lines.reconcile()
        payment.invalidate_recordset()
        invoice.invalidate_recordset()

    def _figures(self, way=None):
        Payment = self.Payment.with_user(self.accountant)
        if way:
            Payment = Payment.with_context(default_payment_type=way)
        return {figure['key']: figure for figure in Payment.ksw_summary(self.page)['figures']}

    @staticmethod
    def _number(figure):
        return float(figure['values'][0]['text'].replace(',', '')) if figure['values'] else 0.0

    # ------------------------------------------------------------------
    # One rule
    # ------------------------------------------------------------------
    def test_the_stage_rule(self):
        stage = self.Payment._payment_stage
        self.assertEqual(stage('draft', True, False), 'draft')
        self.assertEqual(stage('paid', True, True), 'paid')
        self.assertEqual(stage('paid', True, False), 'on_account')
        self.assertEqual(stage('in_process', True, False), 'on_account')
        self.assertEqual(stage('in_process', True, True), 'in_process')
        self.assertEqual(stage('canceled', True, False), 'canceled')
        self.assertEqual(stage('paid', False, False), 'paid', 'no entry of its own: nothing to set against')

    # ------------------------------------------------------------------
    # The row
    # ------------------------------------------------------------------
    def test_a_payment_of_an_invoice_names_it(self):
        invoice = self._invoice()
        payment = self._pay(invoice).with_user(self.accountant)
        self.assertIn(payment.x_pp_stage, ('in_process', 'paid'))
        self.assertEqual(payment.x_pp_stage_note, invoice.name)
        self.assertEqual(payment.x_pp_party, 'PP Customer')
        self.assertFalse(payment.x_pp_journal_note, '"Manual Payment" says nothing')
        self.assertEqual(payment.action_open_payment()['res_id'], payment.id)

    def test_a_payment_with_no_invoice_is_on_account(self):
        payment = self._payment(500.0).with_user(self.accountant)
        self.assertTrue(payment.move_id)
        self.assertEqual(payment.x_pp_stage, 'on_account')
        self.assertEqual(payment.x_pp_stage_tone, 'warn')
        self.assertEqual(payment.x_pp_stage_note, 'no invoice against it')
        self.assertIn('PP 010/26009139', payment.x_pp_party_note)
        draft = self._payment(70.0, post=False).with_user(self.accountant)
        self.assertEqual((draft.x_pp_stage, draft.x_pp_stage_note), ('draft', 'not posted yet'))

    def test_what_is_left_on_account(self):
        payment = self._payment(500.0)
        invoice = self._invoice(200.0)
        self._set_against(payment, invoice)
        row = payment.with_user(self.accountant)
        self.assertEqual(row.x_pp_stage, 'on_account')
        self.assertIn('300.00', row.x_pp_stage_note)
        self.assertAlmostEqual(payment._pp_left(), 300.0)
        self.assertAlmostEqual(self._number(self._figures()['on_account']), 300.0)
        # The rest set against another invoice: nothing is left.
        self._set_against(payment, self._invoice(300.0))
        self.assertNotEqual(payment.with_user(self.accountant).x_pp_stage, 'on_account')
        self.assertFalse(self._figures()['on_account']['values'])

    def test_the_direction_is_said_where_both_are_listed(self):
        payment = self._payment(90.0)
        self.assertEqual(payment.x_pp_amount_note, 'received')
        self.assertFalse(payment.with_context(default_payment_type='inbound').x_pp_amount_note)
        self.assertEqual(self._payment(40.0, way='outbound').x_pp_amount_note, 'paid out')

    # ------------------------------------------------------------------
    # The band
    # ------------------------------------------------------------------
    def test_figures_are_the_sums_of_their_filters(self):
        self._pay(self._invoice(200.0))
        self._payment(500.0)
        self._payment(70.0, post=False)
        self._payment(40.0, way='outbound')
        figures = self._figures()
        self.assertEqual(self._number(figures['payments']), 4)
        self.assertAlmostEqual(self._number(figures['received']), 700.0)
        self.assertAlmostEqual(self._number(figures['paid_out']), 40.0)
        self.assertAlmostEqual(self._number(figures['on_account']), 540.0)
        self.assertEqual(self._number(figures['draft']), 1)
        view = self.Payment.with_user(self.accountant).get_view(view_type='search')
        search = etree.fromstring(view['arch'])
        for key, stages in (('on_account', {'on_account'}), ('draft', {'draft'})):
            name = figures[key]['filter']
            [node] = search.xpath("//filter[@name='%s']" % name)
            found = self.Payment.search(self.page + ast.literal_eval(node.get('domain')))
            self.assertTrue(found)
            self.assertEqual(set(found.mapped('x_pp_stage')), stages, name)

    def test_a_page_of_one_direction_counts_that_direction(self):
        self._payment(500.0)
        self._payment(40.0, way='outbound')
        self.assertNotIn('paid_out', self._figures('inbound'))
        self.assertNotIn('received', self._figures('outbound'))
        self.assertEqual(set(self._figures()) & {'received', 'paid_out'}, {'received', 'paid_out'})

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def test_an_opened_payment_shows_what_it_was_set_against(self):
        invoice = self._invoice(200.0)
        payment = self._payment(500.0)
        self._set_against(payment, invoice)
        peek = payment.with_user(self.accountant).ksw_peek()
        self.assertEqual(peek['title'], payment.name)
        self.assertEqual(peek['kind'], 'Customer Payment')
        self.assertEqual(peek['chip'], {'text': 'On Account', 'tone': 'warn'})
        self.assertEqual(peek['open']['res_id'], payment.id)
        self.assertEqual([step['name'] for step in peek['flow']],
                         [invoice.name, payment.name, payment.move_id.display_name])
        self.assertEqual([step['current'] for step in peek['flow']], [False, True, False])
        facts = {fact['label']: fact['value'] for fact in peek['sections'][0]['facts']}
        self.assertIn('500.00', facts['Amount'])
        self.assertIn('300.00', facts['Left on Account'])
        self.assertEqual([line['name'] for line in peek['lists'][0]['lines']], [invoice.name])

    def test_the_lists_are_the_kit_ones(self):
        for xmlid, heading in (('account.view_account_payment_tree', 'Customer'),
                               ('account.view_account_supplier_payment_tree', 'Vendor'),
                               ('account.view_account_various_payment_tree', 'Partner')):
            view = self.Payment.with_user(self.accountant).get_view(
                view_id=self.env.ref(xmlid).id, view_type='list')
            arch = etree.fromstring(view['arch'])
            self.assertEqual(arch.get('js_class'), 'ksw_report_list', xmlid)
            self.assertEqual(arch.xpath("//field[@name='x_pp_party']/@string"), [heading])
            shown = [node.get('name') for node in arch.xpath('//field')
                     if not node.get('column_invisible') and node.get('optional') != 'hide']
            self.assertEqual(shown, ['name', 'x_pp_party', 'x_pp_journal',
                                     'amount_company_currency_signed', 'x_pp_stage'], xmlid)


@tagged('post_install', '-at_install')
class TestAnalyticPages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.Line = env['account.analytic.line']
        cls.today = fields.Date.context_today(cls.Line)
        _project, others = env['account.analytic.plan']._get_all_plans()
        if not others:
            raise cls.skipTest(cls, 'one analytic plan only on this database')
        cls.plan = others[0]
        cls.column = cls.plan._column_name()
        cls.centre = env['account.analytic.account'].create({
            'name': 'AP Tanker 179', 'code': 'AP179', 'plan_id': cls.plan.id})
        cls.income = env['account.account'].create({
            'name': 'AP sales', 'code': '4999990041', 'account_type': 'income'})
        cls.customer = env['res.partner'].create({'name': 'AP Customer', 'customer_rank': 1})
        cls.accountant = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'AP Accountant', 'login': 'ap_accountant',
            'group_ids': [(6, 0, [env.ref('account.group_account_invoice').id,
                                  env.ref('analytic.group_analytic_accounting').id,
                                  env.ref('base.group_user').id])],
        })

    def _item(self, amount, **values):
        return self.Line.create(dict({
            'name': 'AP tyres', 'amount': amount, 'date': self.today, self.column: self.centre.id,
        }, **values))

    def _invoice(self, amount=640.0):
        move = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.customer.id, 'invoice_date': self.today,
            'invoice_line_ids': [(0, 0, {
                'name': 'AP sweet water', 'quantity': 1.0, 'price_unit': amount, 'tax_ids': False,
                'account_id': self.income.id,
                'analytic_distribution': {str(self.centre.id): 100},
            })],
        })
        move.action_post()
        return move

    def test_the_row_says_where_it_was_charged(self):
        item = self._item(-40.0).with_user(self.accountant)
        self.assertEqual(item.x_ap_centre, self.centre.display_name)
        self.assertFalse(item.x_ap_centre_note)
        self.assertFalse(item.x_ap_entry)
        self.assertEqual(item.action_open_entry()['res_model'], 'account.analytic.line')

    def test_an_item_of_an_invoice_leads_back_to_it(self):
        invoice = self._invoice()
        item = self.Line.search([('move_line_id', 'in', invoice.line_ids.ids)])
        self.assertEqual(len(item), 1)
        row = item.with_user(self.accountant)
        self.assertEqual(row.x_ap_entry, invoice.name)
        self.assertEqual(row.x_ap_party, 'AP Customer')
        self.assertIn('AP sales', row.x_ap_account)
        opened = row.action_open_entry()
        self.assertEqual((opened['res_model'], opened['res_id']), ('account.move', invoice.id))
        peek = row.ksw_peek()
        self.assertEqual(peek['title'], invoice.name)
        self.assertEqual(peek['chip'], {'text': 'Revenue', 'tone': 'ok'})
        self.assertEqual([step['name'] for step in peek['flow']][:1], [invoice.name])
        self.assertEqual([step['current'] for step in peek['flow']], [False, True])
        [charged] = peek['sections'][0]['facts']
        self.assertEqual(charged['value'], self.centre.display_name)
        self.assertEqual(charged['filter']['field'], self.column, 'the panel narrows to this cost centre')

    def test_figures_are_the_sums_of_their_filters(self):
        items = self._item(100.0) | self._item(250.0) | self._item(-40.0)
        page = [('id', 'in', items.ids)]
        Line = self.Line.with_user(self.accountant)
        figures = {figure['key']: figure for figure in Line.ksw_summary(page)['figures']}
        number = lambda key: float(figures[key]['values'][0]['text'].replace(',', ''))  # noqa: E731
        self.assertEqual(number('items'), 3)
        self.assertAlmostEqual(number('revenue'), 350.0)
        self.assertAlmostEqual(number('costs'), 40.0)
        self.assertAlmostEqual(number('net'), 310.0)
        search = etree.fromstring(Line.get_view(view_type='search')['arch'])
        for key, total in (('revenue', 350.0), ('costs', -40.0)):
            [node] = search.xpath("//filter[@name='%s']" % figures[key]['filter'])
            found = self.Line.search(page + ast.literal_eval(node.get('domain')))
            self.assertAlmostEqual(sum(found.mapped('amount')), total)

    def test_the_plan_columns_give_way_to_one_cost_centre_column(self):
        arch = etree.fromstring(
            self.Line.with_user(self.accountant).get_view(view_type='list')['arch'])
        self.assertEqual(arch.get('js_class'), 'ksw_analytic_list')
        plans = arch.xpath("//field[@name='account_id' or starts-with(@name, 'x_plan')]")
        self.assertGreater(len(plans), 1)
        self.assertEqual({node.get('optional') for node in plans}, {'hide'})
        shown = [node.get('name') for node in arch.xpath('//field')
                 if not node.get('column_invisible') and node.get('optional') != 'hide']
        self.assertEqual(shown, ['x_ap_entry', 'name', 'x_ap_centre', 'x_ap_party', 'amount'])
