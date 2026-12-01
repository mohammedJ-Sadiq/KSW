from datetime import date
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAccountStatement(TransactionCase):

    def setUp(self):
        super().setUp()
        Account = self.env['account.account']
        self.accrued = Account.create({'name': 'ZZ accrued salaries', 'code': '2999990041',
                                       'account_type': 'liability_current'})
        self.accrued2 = Account.create({'name': 'ZZ accrued salaries 2', 'code': '2999990042',
                                        'account_type': 'liability_current'})
        self.expense = Account.create({'name': 'ZZ salaries', 'code': '3999990041', 'account_type': 'expense'})
        self.partner = self.env['res.partner'].create({'name': 'ZZ Bank'})
        # Dates after odoo_dev's lock date (a test entry before it is silently moved).
        self.m1 = self._entry('2026-11-05', 100.0, self.accrued)                 # before: opening
        self.m2 = self._entry('2026-11-10', 250.0, self.accrued, partner=self.partner)
        self.m3 = self._entry('2026-11-12', 40.0, self.accrued, reverse=True)   # a debit
        self.m4 = self._entry('2026-11-15', 70.0, self.accrued2)

    def _entry(self, day, amount, liability, partner=False, reverse=False):
        exp, lia = ({'debit': amount}, {'credit': amount}) if not reverse else ({'credit': amount}, {'debit': amount})
        m = self.env['account.move'].create({'move_type': 'entry', 'date': day, 'line_ids': [
            (0, 0, dict(exp, account_id=self.expense.id)),
            (0, 0, dict(lia, account_id=liability.id, partner_id=partner and partner.id))]})
        m.action_post()
        return m

    def test_one_account_opening_and_running_balance(self):
        wiz = self.env['ksw.account.statement'].create({
            'account_id': self.accrued.id, 'date_from': '2026-11-08', 'date_to': '2026-12-31'})
        action = wiz.action_show()
        lines = self.env['ksw.account.statement.line'].search(action['domain'])
        self.assertEqual(lines.mapped('is_opening'), [True, False, False])
        self.assertEqual(wiz.opening_balance, -100.0)
        self.assertEqual(lines[1].move_id, self.m2)
        self.assertEqual(lines[1].partner_id, self.partner)
        self.assertEqual(lines.mapped('running_balance'), [-100.0, -350.0, -310.0])
        self.assertEqual((wiz.total_debit, wiz.total_credit, wiz.closing_balance), (40.0, 250.0, -310.0))
        self.assertEqual(lines[2].action_open_document()['res_id'], self.m3.id)
        # Partner filter: only that partner's movements, and its opening.
        wiz.partner_ids = self.partner
        wiz.action_show()
        self.assertEqual((wiz.opening_balance, wiz.closing_balance), (0.0, -250.0))
        html, _fmt = self.env['ir.actions.report']._render_qweb_html(
            'KSW_accounting_ux.report_account_statement', wiz.ids)
        self.assertIn(b'2999990041', html)

    def test_income_expense_opening_starts_at_fiscal_year(self):
        # A fiscal year starting 7 Nov puts m1 (5 Nov) in last year. Patched
        # rather than dated back: odoo_dev's lock date moves old test entries.
        Company = type(self.env.company)
        with patch.object(Company, 'compute_fiscalyear_dates', autospec=True,
                          return_value={'date_from': date(2026, 11, 7), 'date_to': date(2027, 11, 6)}):
            wiz = self.env['ksw.account.statement'].create({
                'account_id': self.expense.id, 'date_from': '2026-11-11', 'date_to': '2026-12-31'})
            wiz.action_show()
            self.assertEqual(wiz.opening_balance, 250.0, 'only this year carried into an expense account')
            wiz.account_id = self.accrued
            wiz.action_show()
            self.assertEqual(wiz.opening_balance, -350.0, 'a balance-sheet account carries all history')

    def test_range_summary_and_drilldown(self):
        wiz = self.env['ksw.account.statement'].create({
            'selection_mode': 'range', 'code_from': '29999900', 'code_to': '29999900',
            'layout': 'summary', 'date_from': '2026-11-08', 'date_to': '2026-12-31'})
        action = wiz.action_show()
        rows = self.env['ksw.account.statement.line'].search(action['domain'])
        self.assertEqual(rows.mapped('account_id'), self.accrued | self.accrued2)
        self.assertEqual(rows.mapped('running_balance'), [-310.0, -70.0])
        self.assertEqual(wiz.closing_balance, -380.0)
        self.env['ir.actions.report']._render_qweb_html('KSW_accounting_ux.report_account_statement', wiz.ids)
        one = rows[0].action_open_account_statement()
        detail = self.env['ksw.account.statement.line'].search(one['domain'])
        self.assertEqual(len(detail), 3)
        # Detailed, several accounts: grouped by account.
        wiz.layout = 'detail'
        self.assertEqual(wiz.action_show()['context']['group_by'], ['account_id'])

    def test_opened_from_chart_of_accounts(self):
        Wiz = self.env['ksw.account.statement']
        one = Wiz.with_context(active_model='account.account', active_ids=self.accrued.ids).default_get(
            ['selection_mode', 'account_id'])
        self.assertEqual((one['selection_mode'], one['account_id']), ('one', self.accrued.id))
        two = Wiz.with_context(active_model='account.account',
                               active_ids=(self.accrued | self.accrued2).ids).default_get(
            ['selection_mode', 'account_ids'])
        self.assertEqual(two['selection_mode'], 'several')
