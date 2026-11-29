"""Sales & collection figures read from the BAS customer ledger
(ksw.sales.commission.bas), the way the accountant's workbook builds them.
"""
from odoo import fields
from odoo.tests.common import TransactionCase


class TestSalesCommissionBas(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        param = env['ir.config_parameter'].sudo()
        param.set_param('ksw_commissions.sc_ledger_prefixes', 'T8')
        # The core tests below predate the workbook imitation: pin the two
        # behaviours they assume. TestWorkbookBehaviour covers the defaults.
        param.set_param('ksw_commissions.sc_sales_doc_types', '002,001')
        param.set_param('ksw_commissions.sc_collection_net_reversals', 'True')
        Emp = env['hr.employee'].sudo()
        cls.march_rep = Emp.create({'name': 'Qazx March Rep'})
        cls.today_rep = Emp.create({'name': 'Qazx Today Rep'})
        cls.collector = Emp.create({'name': 'Qazx Collector'})
        Rep = env['ksw.bas.sales.rep'].sudo()
        for code, emp in (('T8A', cls.march_rep), ('T8B', cls.today_rep),
                          ('T8C', cls.collector)):
            Rep.create({'code': code, 'bas_name': code,
                        'employee_id': emp.id})
        Rep.create({'code': 'T8H', 'bas_name': 'Sales manager',
                    'is_house': True})
        # Customer now belongs to T8B; in March BAS stamped T8A on the
        # invoice. 60-day term, owes 1000 from last year.
        cls.customer = env['ksw.bas.customer'].sudo().create({
            'bas_code': 'T8001', 'name_en': 'T8 Customer',
            'seller_code': 'T8B', 'collector_code': 'T8C',
            'invoice_term_days': 60, 'credit_term_days': 150,
            'opening_balance': 1000.0,
        })
        L = env['ksw.bas.ledger.line'].sudo()

        def line(key, ftype, day, amount, seller, debit=True,
                 account='T8001'):
            L.create({
                'bas_key': key, 'ftype': ftype, 'date': day,
                'debit_account': account if debit else '',
                'credit_account': '' if debit else account,
                'amount': amount, 'seller_code': seller})

        # Month-end invoices Jan, Feb, Mar (VAT incl.)
        line('T8-I1', '002', '2030-01-31', 230.0, 'T8A')
        line('T8-I2', '002', '2030-02-28', 345.0, 'T8A')
        line('T8-I3', '002', '2030-03-31', 1150.0, 'T8A')
        # Receipts: one in Feb, one in March; a reversed March receipt
        line('T8-R1', '018', '2030-02-10', 500.0, 'T8C', debit=False)
        line('T8-R2', '018', '2030-03-15', 690.0, 'T8C', debit=False)
        line('T8-R3', '018', '2030-03-16', 115.0, 'T8C', debit=False)
        line('T8-R3X', '018', '2030-03-17', 115.0, 'T8C', debit=True)
        # Out of scope ledger: ignored everywhere
        line('T8-X1', '002', '2030-03-31', 9999.0, 'T8A', account='X9001')
        # A daily delivery ticket (600) is not a sale
        line('T8-D1', '600', '2030-03-05', 50.0, 'T8A')
        cls.Engine = env['ksw.sales.commission.bas']

    def _by(self, rows, field='employee'):
        out = {}
        for r in rows:
            out[r[field]] = out.get(r[field], 0.0) + r['net']
        return out

    def test_sales_by_rep_on_document_net_of_vat(self):
        f = self.Engine._period_figures('2030-03-01')
        sales = self._by(f['sales'])
        self.assertAlmostEqual(sales.get(self.march_rep), 1000.0, 2)
        self.assertNotIn(self.today_rep, sales)

    def test_sales_by_customer_current_rep_when_configured(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'ksw_commissions.sc_attribution', 'customer')
        f = self.Engine._period_figures('2030-03-01')
        sales = self._by(f['sales'])
        self.assertAlmostEqual(sales.get(self.today_rep), 1000.0, 2)

    def test_vat_rate_is_a_setting(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'ksw_commissions.sc_vat_rate', '0')
        f = self.Engine._period_figures('2030-03-01')
        self.assertAlmostEqual(self._by(f['sales'])[self.march_rep],
                               1150.0, 2)

    def test_collections_net_of_reversal(self):
        f = self.Engine._period_figures('2030-03-01')
        coll = self._by(f['collections'])
        self.assertAlmostEqual(coll.get(self.collector), 600.0, 2)

    def test_target_is_balance_less_invoices_within_term(self):
        # End of Feb balance: 1000 + 230 + 345 - 500 = 1075.
        # 60-day term = 2 months: Jan and Feb invoices not yet due.
        # Target = 1075 - 230 - 345 = 500 (VAT incl.) -> 434.78 net.
        f = self.Engine._period_figures('2030-03-01')
        row = [t for t in f['targets'] if t['account'] == 'T8001'][0]
        self.assertAlmostEqual(row['balance'], 1075.0, 2)
        self.assertAlmostEqual(row['gross'], 500.0, 2)
        self.assertEqual(row['employee'], self.collector)
        self.assertAlmostEqual(
            self.Engine._employee_collection_target(
                self.collector, '2030-03-01'), 500.0 / 1.15, 2)

    def test_term_source_is_a_setting(self):
        # LIMT_DAYS 150 = 5 months: every invoice still within term.
        self.env['ir.config_parameter'].sudo().set_param(
            'ksw_commissions.sc_term_source', 'limt_days')
        f = self.Engine._period_figures('2030-03-01')
        row = [t for t in f['targets'] if t['account'] == 'T8001'][0]
        self.assertAlmostEqual(row['gross'], 500.0, 2)  # 1075-575, floor
        self.assertEqual(row['term_days'], 150)

    def test_out_of_scope_and_delivery_tickets_ignored(self):
        f = self.Engine._period_figures('2030-03-01')
        accounts = {r['account'] for r in f['sales']}
        self.assertEqual(accounts, {'T8001'})
        self.assertAlmostEqual(sum(r['gross'] for r in f['sales']),
                               1150.0, 2)

    def test_pull_writes_detail_and_exclusion(self):
        env = self.env
        env['ksw.salesperson.profile'].sudo().create({
            'employee_id': self.march_rep.id, 'year': 2030,
            'role': 'sales', 'x_sales_excluded_accounts': 'T8001'})
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        line = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.march_rep)
        self.assertAlmostEqual(line.achieved_sales, 0.0, 2)
        det = sheet.x_bas_detail_ids.filtered(
            lambda d: d.kind == 'sales' and d.account == 'T8001')
        self.assertEqual(det.status, 'excluded')
        coll = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.collector)
        self.assertAlmostEqual(coll.target_collection, 500.0 / 1.15, 2)
        self.assertAlmostEqual(coll.achieved_collection, 600.0, 2)

    def test_target_adjustment_survives_pull(self):
        env = self.env
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        coll = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.collector)
        coll.x_target_collection_adjustment = -100.0
        sheet.action_pull_from_bas()
        self.assertAlmostEqual(coll.target_collection,
                               500.0 / 1.15 - 100.0, 2)

    def test_salesman_on_a_receipt_credits_the_customers_collector(self):
        # The salesman carried a cheque in: BAS stamps his code on the
        # receipt, but he is a salesman, so it belongs to the collector.
        env = self.env
        env['ksw.bas.ledger.line'].sudo().create({
            'bas_key': 'T8-R9', 'ftype': '015', 'date': '2030-03-20',
            'credit_account': 'T8001', 'amount': 230.0,
            'seller_code': 'T8A'})
        env['ksw.salesperson.profile'].sudo().create({
            'employee_id': self.march_rep.id, 'year': 2030, 'role': 'sales'})
        f = self.Engine._period_figures('2030-03-01')
        coll = self._by(f['collections'])
        self.assertNotIn(self.march_rep, coll)
        self.assertAlmostEqual(coll.get(self.collector), 600.0 + 200.0, 2)
        # and the target follows the collector, not the last receipt
        row = [t for t in f['targets'] if t['account'] == 'T8001'][0]
        self.assertEqual(row['employee'], self.collector)
        # sales are never moved by role: a collector's sales stay his
        env['ksw.salesperson.profile'].sudo().create({
            'employee_id': self.march_rep.id, 'year': 2031,
            'role': 'collect'})
        sales = self._by(self.Engine._period_figures('2030-03-01')['sales'])
        self.assertIn(self.march_rep, sales)

    def test_repull_clears_figures_no_longer_earned(self):
        env = self.env
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        coll = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.collector)
        self.assertTrue(coll.achieved_collection)
        env['ksw.salesperson.profile'].sudo().create({
            'employee_id': self.collector.id, 'year': 2030, 'role': 'sales'})
        sheet.action_pull_from_bas()
        # Nothing manual on it, and the month gives it no figure: removed.
        self.assertFalse(coll.exists())

    def test_pull_refreshes_role_and_sales_target_from_new_profile(self):
        env = self.env
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        line = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.march_rep)
        self.assertEqual(line.target_sales, 0.0)
        env['ksw.salesperson.profile'].sudo().create({
            'employee_id': self.march_rep.id, 'year': 2030, 'role': 'both',
            'annual_sales_target': 12000.0})
        sheet.action_pull_from_bas()
        # His profile says both: his target is read against all his sales
        # on the Summary, not put on his Salesman section.
        self.assertEqual(line.role, 'sales')
        self.assertAlmostEqual(line.target_sales, 0.0, 2)
        person = sheet.x_person_ids.filtered(
            lambda p: p.employee_id == self.march_rep)
        self.assertAlmostEqual(person.target_sales, 1000.0, 2)
        # a pure salesman: the Salesman section carries the target
        env['ksw.salesperson.profile'].sudo().search([
            ('employee_id', '=', self.march_rep.id),
            ('year', '=', 2030)]).role = 'sales'
        sheet.action_pull_from_bas()
        self.assertAlmostEqual(line.target_sales, 1000.0, 2)

    def test_sales_adjustment_survives_pull(self):
        env = self.env
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        line = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.march_rep)
        line.x_sales_adjustment = -250.0
        sheet.action_pull_from_bas()
        self.assertAlmostEqual(line.achieved_sales, 1000.0 - 250.0, 2)

    def test_one_line_per_type(self):
        """Same person sells and collects one customer (Salesman &
        Collector), only collects another (Collector), only sells a third
        (Salesman): three lines, each with only its own customers."""
        env = self.env
        Cust = env['ksw.bas.customer'].sudo()
        L = env['ksw.bas.ledger.line'].sudo()
        # T8002: T8C sells and collects. T8003: T8C sells, T8A collects.
        Cust.create({'bas_code': 'T8002', 'seller_code': 'T8C',
                     'collector_code': 'T8C', 'invoice_term_days': 30})
        Cust.create({'bas_code': 'T8003', 'seller_code': 'T8C',
                     'collector_code': 'T8A', 'invoice_term_days': 30})
        for key, acc, ftype, amt, seller, debit in (
                ('T8-S2', 'T8002', '002', 115.0, 'T8C', True),
                ('T8-C2', 'T8002', '018', 46.0, 'T8C', False),
                ('T8-S3', 'T8003', '002', 230.0, 'T8C', True)):
            L.create({'bas_key': key, 'ftype': ftype, 'date': '2030-03-25',
                      'debit_account': acc if debit else '',
                      'credit_account': '' if debit else acc,
                      'amount': amt, 'seller_code': seller})
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        mine = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.collector)
        by_type = {l.x_commission_type: l for l in mine}
        self.assertEqual(set(by_type), {'both', 'collect', 'sales'})
        # a section carries only what it pays on: no sales on S&C
        self.assertAlmostEqual(by_type['both'].achieved_sales, 0.0, 2)
        self.assertAlmostEqual(by_type['both'].achieved_collection, 40.0, 2)
        person = sheet.x_person_ids.filtered(
            lambda p: p.employee_id == self.collector)
        self.assertAlmostEqual(person.achieved_sales, 300.0, 2)
        self.assertAlmostEqual(by_type['sales'].achieved_sales, 200.0, 2)
        self.assertAlmostEqual(by_type['sales'].achieved_collection, 0.0, 2)
        # T8001: T8A sold, T8C collects
        self.assertAlmostEqual(by_type['collect'].achieved_sales, 0.0, 2)
        self.assertAlmostEqual(by_type['collect'].achieved_collection,
                               600.0, 2)
        self.assertAlmostEqual(by_type['collect'].target_collection,
                               500.0 / 1.15, 2)
        self.assertEqual(by_type['collect'].role, 'collect')

    def test_rule_per_type(self):
        env = self.env
        Rule = env['ksw.sales.commission.rule'].sudo()
        coll_rule = Rule.create({
            'name': 'T8 collector 1%', 'kind': 'collection',
            'scope': 'employee', 'employee_id': self.collector.id,
            'tier_ids': [(0, 0, {'from_pct': 0, 'to_pct': 0,
                                 'rate_pct': 1, 'base': 'achieved'})]})
        env['ksw.salesperson.profile'].sudo().create({
            'employee_id': self.collector.id, 'year': 2030, 'role': 'both',
            'x_type_rule_ids': [(0, 0, {'commission_type': 'collect',
                                        'rule_id': coll_rule.id})]})
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        line = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.collector
            and l.x_commission_type == 'collect')
        self.assertEqual(line.collection_rule_id, coll_rule)
        self.assertAlmostEqual(line.collection_commission_amount, 6.0, 2)

    def test_line_sits_in_its_rules_workbook_section(self):
        env = self.env
        rule = env['ksw.sales.commission.rule'].sudo().create({
            'name': 'T8 collector 1%', 'kind': 'collection',
            'scope': 'employee', 'employee_id': self.collector.id,
            'x_section_label': 'Collection only', 'x_section_sequence': 20,
            'tier_ids': [(0, 0, {'from_pct': 0, 'to_pct': 0,
                                 'rate_pct': 1, 'base': 'achieved'})]})
        env['ksw.salesperson.profile'].sudo().create({
            'employee_id': self.collector.id, 'year': 2030, 'role': 'both',
            'x_type_rule_ids': [(0, 0, {'commission_type': 'collect',
                                        'rule_id': rule.id})]})
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        line = sheet.line_ids.filtered(
            lambda l: l.employee_id == self.collector
            and l.x_commission_type == 'collect')
        self.assertEqual(line.x_section_label, 'Collection only')
        self.assertEqual(line.x_section_sequence, 20)
        self.assertIn(line, sheet.x_collection_line_ids)
        self.assertNotIn(line, sheet.x_sales_line_ids)
        sales = sheet.line_ids.filtered(
            lambda l: l.x_commission_type == 'sales')
        self.assertTrue(sales)
        self.assertFalse(sales & sheet.x_collection_line_ids)

    def test_defaulted_target_counts_only_defaulted_codes(self):
        env = self.env
        Rep = env['ksw.bas.sales.rep'].sudo()
        Rep.search([('code', '=', 'T8H')]).x_is_defaulted = True
        Rep.create({'code': 'T8P', 'bas_name': 'عملاء قسم المشاريع',
                    'is_house': True})
        sheet = env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        Det = env['ksw.sales.commission.bas.line'].sudo()
        for code, net in (('T8H', 700.0), ('T8P', 50.0)):
            Det.create({'sheet_id': sheet.id, 'kind': 'target',
                        'status': 'house', 'rep_code': code, 'net': net})
        sheet.invalidate_recordset()
        self.assertAlmostEqual(sheet.x_defaulted_target, 700.0, 2)

    def test_month_record_is_the_authority(self):
        """BAS reassigned T8001's collector after March; the month record
        keeps March with the collector it had then."""
        env = self.env
        other = env['hr.employee'].sudo().create({'name': 'Qazx Later'})
        env['ksw.bas.sales.rep'].sudo().create(
            {'code': 'T8L', 'bas_name': 'T8L', 'employee_id': other.id})
        env['ksw.bas.customer.month'].sudo().create({
            'month': '2030-03-01', 'bas_code': 'T8001',
            'seller_code': '', 'collector_code': 'T8L'})
        f = self.Engine._period_figures('2030-03-01')
        row = [t for t in f['targets'] if t['account'] == 'T8001'][0]
        self.assertEqual(row['employee'], other)
        coll = self._by(f['collections'])
        self.assertIn(other, coll)
        self.assertNotIn(self.collector, coll)
        # empty salesman code = not known: the invoice stamp still decides
        sales = self._by(f['sales'])
        self.assertIn(self.march_rep, sales)

    def test_sync_records_current_month_but_keeps_hand_rows(self):
        env = self.env
        M = env['ksw.bas.customer.month'].sudo()
        M._record_current_month()
        month = fields.Date.context_today(M).replace(day=1)
        row = M.search([('month', '=', month), ('bas_code', '=', 'T8001')])
        self.assertEqual(row.collector_code, 'T8C')
        self.assertEqual(row.source, 'sync')
        row.write({'collector_code': 'T8A'})
        self.assertEqual(row.source, 'manual')
        self.customer.collector_code = 'T8B'
        M._record_current_month()
        self.assertEqual(row.collector_code, 'T8A')

    def test_customer_excluded_from_collection_commission(self):
        """A sister company / upfront payer: its receipts and target count
        for nobody, its sales still count."""
        self.customer.write({'x_no_collection_commission': True})
        f = self.Engine._period_figures('2030-03-01')
        self.assertFalse(self._by(f['collections']).get(self.collector))
        row = [t for t in f['targets'] if t['account'] == 'T8001'][0]
        self.assertFalse(row['employee'])
        self.assertTrue(row['excluded'])
        self.assertIn(self.march_rep, self._by(f['sales']))
        sheet = self.env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        det = sheet.x_bas_detail_ids.filtered(
            lambda d: d.kind == 'collection' and d.account == 'T8001')
        self.assertEqual(set(det.mapped('status')), {'customer_excluded'})

    def test_customer_excluded_from_sales_commission(self):
        self.customer.write({'x_no_sales_commission': True})
        f = self.Engine._period_figures('2030-03-01')
        self.assertNotIn(self.march_rep, self._by(f['sales']))
        self.assertIn(self.collector, self._by(f['collections']))

    def test_upfront_customer_counts_only_what_it_owed(self):
        """No grace period: target = whole balance at month start, and only
        that much of its payments counts; paying for the month's own goods
        does not."""
        self.customer.write({'x_no_grace_period': True})
        f = self.Engine._period_figures('2030-03-01')
        row = [t for t in f['targets'] if t['account'] == 'T8001'][0]
        # end-Feb balance 1075, nothing "not yet due"
        self.assertAlmostEqual(row['gross'], 1075.0, 2)
        # March receipts 690 net of reversal (all within what was owed)
        coll = self._by(f['collections'])
        self.assertAlmostEqual(coll.get(self.collector), 600.0, 2)
        # now it owed nothing at the start of the month: nothing counts
        self.customer.write({'opening_balance': -1000.0 - 1075.0})
        f = self.Engine._period_figures('2030-03-01')
        self.assertFalse(self._by(f['collections']).get(self.collector))
        self.assertTrue(any(r.get('excluded') for r in f['collections']))


class TestWorkbookBehaviour(TestSalesCommissionBas):
    """The commission workbook's own rules (Mar, Aug, Sep, Oct 2026)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        param = cls.env['ir.config_parameter'].sudo()
        param.set_param('ksw_commissions.sc_sales_doc_types',
                        '002,001,018,015')
        param.set_param('ksw_commissions.sc_collection_net_reversals', '')
        L = cls.env['ksw.bas.ledger.line'].sudo()
        L.search([('bas_key', 'like', 'T8-')]).write(
            {'entered_date': '2030-03-31'})

    def test_receipt_debit_is_a_sale_not_a_negative_collection(self):
        # a debit on a receipt voucher with no receipt it reverses
        self.env['ksw.bas.ledger.line'].sudo().create({
            'bas_key': 'T8-RD', 'ftype': '018', 'date': '2030-03-25',
            'number': '9001', 'debit_account': 'T8001', 'amount': 230.0,
            'seller_code': 'T8C', 'entered_date': '2030-03-25'})
        f = self.Engine._period_figures('2030-03-01')
        # 690 receipt; the 115 receipt and its 115 debit next day cancel
        coll = self._by(f['collections'])
        self.assertAlmostEqual(coll.get(self.collector), 600.0, 2)
        sales = self._by(f['sales'])
        self.assertAlmostEqual(sales.get(self.collector), 200.0, 2)

    def test_transfer_voucher_moves_an_invoice(self):
        """One voucher crediting one customer and debiting another by the
        same amount re-allocates the invoice: no receipt, no new sale."""
        L = self.env['ksw.bas.ledger.line'].sudo()
        self.env['ksw.bas.customer'].sudo().create({
            'bas_code': 'T8002', 'seller_code': 'T8A',
            'collector_code': 'T8C', 'invoice_term_days': 30})
        for key, debit, credit in (('T8-TR1', '', 'T8001'),
                                   ('T8-TR2', 'T8002', '')):
            L.create({'bas_key': key, 'ftype': '018', 'number': '9100',
                      'date': '2030-03-31', 'debit_account': debit,
                      'credit_account': credit, 'amount': 1150.0,
                      'seller_code': 'T8A', 'entered_date': '2030-03-31'})
        f = self.Engine._period_figures('2030-03-01')
        by_acc = {}
        for r in f['sales']:
            by_acc[r['account']] = by_acc.get(r['account'], 0) + r['gross']
        self.assertAlmostEqual(by_acc.get('T8001', 0), 0.0, 2)  # moved away
        self.assertAlmostEqual(by_acc.get('T8002', 0), 1150.0, 2)
        self.assertAlmostEqual(
            self._by(f['collections']).get(self.collector), 600.0, 2)

    def test_receipt_keyed_after_the_snapshot_day_is_not_counted(self):
        self.env['ksw.bas.ledger.line'].sudo().search(
            [('bas_key', '=', 'T8-R2')]).write({'entered_date': '2030-04-09'})
        f = self.Engine.with_context(
            ksw_receipts_as_of='2030-04-05')._period_figures('2030-03-01')
        # the 690 receipt keyed on 9 April is out; the 115 pair cancels
        self.assertFalse(self._by(f['collections']).get(self.collector))
        # sales are never cut
        f = self.Engine.with_context(
            ksw_receipts_as_of='2030-04-05')._period_figures('2030-03-01')
        self.assertIn(self.march_rep, self._by(f['sales']))

    def test_pull_stamps_the_snapshot_day(self):
        sheet = self.env['ksw.sales.commission.sheet'].sudo().create(
            {'period': '2030-03-01'})
        sheet.action_pull_from_bas()
        self.assertTrue(sheet.x_bas_receipts_as_of)

    def _paying_customer(self, code, opening, invoice, paid):
        env = self.env
        env['ksw.bas.customer'].sudo().create({
            'bas_code': code, 'seller_code': 'T8A', 'collector_code': 'T8C',
            'invoice_term_days': 30, 'opening_balance': opening})
        L = env['ksw.bas.ledger.line'].sudo()
        if invoice:
            L.create({'bas_key': code + '-I', 'ftype': '002',
                      'date': '2030-02-28', 'debit_account': code,
                      'amount': invoice, 'seller_code': 'T8A',
                      'entered_date': '2030-03-05'})
        L.create({'bas_key': code + '-R', 'ftype': '018',
                  'date': '2030-03-20', 'credit_account': code,
                  'amount': paid, 'seller_code': 'T8C',
                  'entered_date': '2030-03-20'})

    def _target(self, code):
        f = self.Engine._period_figures('2030-03-01')
        return sum(t['gross'] for t in f['targets'] if t['account'] == code)

    def test_owed_nothing_but_paid_the_payment_is_the_target(self):
        self._paying_customer('T8P1', 0.0, 0.0, 3000.0)
        self.assertAlmostEqual(self._target('T8P1'), 3000.0, 2)

    def test_invoice_paid_early_keeps_a_zero_target(self):
        # owed 1150 not yet due (Feb invoice, 30 days), paid exactly it
        self._paying_customer('T8P2', 0.0, 1150.0, 1150.0)
        self.assertAlmostEqual(self._target('T8P2'), 0.0, 2)

    def test_part_payment_of_a_not_due_balance_is_the_target(self):
        self._paying_customer('T8P3', 0.0, 5000.0, 2000.0)
        self.assertAlmostEqual(self._target('T8P3'), 2000.0, 2)

    def test_rule_off_for_a_rep(self):
        self.env['ksw.bas.sales.rep'].sudo().search(
            [('code', '=', 'T8C')]).x_target_from_payment = False
        self._paying_customer('T8P4', 0.0, 0.0, 3000.0)
        self.assertAlmostEqual(self._target('T8P4'), 0.0, 2)

    def test_recorded_term_of_the_month_wins(self):
        # BAS today says 60 days; that month it was 30: Jan invoice is due
        self.env['ksw.bas.customer.month'].sudo().create({
            'month': '2030-03-01', 'bas_code': 'T8001', 'term_days': 30})
        f = self.Engine._period_figures('2030-03-01')
        row = [t for t in f['targets'] if t['account'] == 'T8001'][0]
        self.assertEqual(row['term_days'], 30)
        self.assertAlmostEqual(row['gross'], 1075.0 - 345.0, 2)
