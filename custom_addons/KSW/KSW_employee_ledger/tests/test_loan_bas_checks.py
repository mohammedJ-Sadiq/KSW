"""Accounting's step on a loan reads the employee's BAS accounts (Dec 2026)."""
import datetime
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

READ = 'odoo.addons.KSW_employee_ledger.models.personal_ledger.KswBasPersonalLine._ksw_read'
LOAN = 'odoo.addons.KSW_employee_ledger.models.ksw_deduction.KswDeduction._ksw_bas_balance'


@tagged('post_install', '-at_install')
class TestLoanBasChecks(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Account = cls.env['account.account']
        cls.debt = Account.create({'code': '1207010992', 'name': 'مديونية LB Driver 9902', 'account_type': 'asset_current'})
        cls.employee = cls.env['hr.employee'].create(
            {'name': 'LB Driver', 'x_employee_no': '9902', 'x_loan_acc_no': '1205010992'})
        cls.loan = cls.env['ksw.deduction'].create({
            'employee_id': cls.employee.id, 'type_id': cls.env.ref('KSW_deduction.type_loan').id,
            'amount': 1000, 'installments': 4, 'reason': 'test'})

    def _read(self, debt_owed, loan_balance):
        rows = [{'FTYPE': '018', 'FTYPE2': 0, 'CODE2': '0', 'NUMBER1': 1, 'SERIAL': 1,
                 'FDATE': datetime.datetime(2026, 11, 22), 'FCODE': '1207010992', 'TCODE': '',
                 'AMOUNT': debt_owed, 'REF': 'fee', 'VOUREF': 'v'}] if debt_owed else []
        with patch(READ, return_value=([], rows)), patch(LOAN, return_value=loan_balance):
            self.loan._ksw_read_bas_accounts()

    def _check(self, label):
        return [c for c in self.loan._ksw_acc_checks() if c['label'] == label][0]

    def test_not_read_yet_says_so(self):
        self.assertEqual(self._check('BAS accounts')['status'], 'warn')

    def test_debt_in_bas_is_flagged(self):
        self._read(debt_owed=750.0, loan_balance=0.0)
        self.assertEqual(self.loan.x_bas_debt_balance, 750.0)
        self.assertEqual(self.loan.x_bas_debt_account, '1207010992')
        self.assertEqual(self._check('Debt account in BAS')['status'], 'warn')
        action = self.loan.action_record_bas_debt()
        self.assertEqual(action['context']['default_amount'], 750.0)

    def test_nothing_owed_is_ok(self):
        self._read(debt_owed=0.0, loan_balance=0.0)
        self.assertEqual(self._check('Debt account in BAS')['status'], 'ok')
        self.assertEqual(self._check('BAS loan account')['status'], 'ok')

    def test_bas_loan_not_in_odoo_is_flagged(self):
        self._read(debt_owed=0.0, loan_balance=3000.0)
        check = self._check('BAS loan account')
        self.assertEqual(check['status'], 'warn')
        self.assertIn('in BAS is not in the system', check['detail'])

    def test_odoo_loan_not_in_bas_is_flagged_the_other_way(self):
        self.env['ksw.deduction'].create({
            'employee_id': self.employee.id, 'type_id': self.env.ref('KSW_deduction.type_loan').id,
            'amount': 600, 'installments': 1, 'reason': 'running'})._activate_and_generate_lines()
        self._read(debt_owed=0.0, loan_balance=0.0)
        check = self._check('BAS loan account')
        self.assertEqual(check['status'], 'warn')
        self.assertIn('that BAS does not show', check['detail'])
