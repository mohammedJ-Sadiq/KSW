import datetime
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

READ = 'odoo.addons.KSW_employee_ledger.models.personal_ledger.KswBasPersonalLine._ksw_read'


@tagged('post_install', '-at_install')
class TestPersonalLedger(TransactionCase):
    """«مديونية» and «أمانات» mirrored from BAS (Stage 1): balances per
    employee, a re-read authoritative, refreshed for one employee on demand."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('ksw_employee_ledger.source', 'bas')
        Account = cls.env['account.account']
        cls.debt = Account.create({'code': '1207010991', 'name': 'مديونية PL Driver 9901', 'account_type': 'asset_current'})
        cls.amanat = Account.create({'code': '2110010993', 'name': 'امانات PL Driver', 'account_type': 'liability_current'})
        cls.employee = cls.env['hr.employee'].create({'name': 'PL Driver', 'x_employee_no': '9901'})

    def _row(self, number, serial, debit_code, credit_code, amount, ref='x'):
        return {'FTYPE': '018', 'FTYPE2': 0, 'CODE2': '0', 'NUMBER1': number, 'SERIAL': serial,
                'FDATE': datetime.datetime(2026, 11, 22), 'FCODE': debit_code, 'TCODE': credit_code,
                'AMOUNT': amount, 'REF': ref, 'VOUREF': 'v'}

    def _sync(self, openings, rows):
        with patch(READ, return_value=(openings, rows)):
            return self.employee.action_refresh_personal_accounts()

    def test_accounts_linked_and_balances(self):
        self.assertEqual(self.employee._ksw_debt_account(), self.debt)  # his number at the end
        self.employee._ksw_link_personal_accounts_one()
        self.assertEqual(self.employee.x_amanat_account_id, self.amanat)  # same name as his «مديونية»
        self._sync([{'DCODE1': '1207010991', 'OPENING': 500.0}, {'DCODE1': '2110010993', 'OPENING': -1000.0}],
                   [self._row(1, 1, '1207010991', '', 200, 'سلفة'),
                    self._row(2, 1, '', '2110010993', 300, 'تشييك س 1 من فلان الكلتش 20%'),
                    self._row(2, 2, '2110010993', '', 50, 'خصم')])
        self.employee.invalidate_recordset(['x_debt_balance', 'x_amanat_balance'])
        self.assertEqual(self.employee.x_debt_balance, 700)       # he owes 500 + 200
        self.assertEqual(self.employee.x_amanat_balance, 1250)    # held for him 1000 + 300 - 50
        self.assertTrue(self.employee.x_personal_synced)
        # A voucher deleted in BAS disappears here.
        self._sync([{'DCODE1': '1207010991', 'OPENING': 500.0}, {'DCODE1': '2110010993', 'OPENING': -1000.0}],
                   [self._row(1, 1, '1207010991', '', 200)])
        self.employee.invalidate_recordset(['x_debt_balance', 'x_amanat_balance'])
        self.assertEqual(self.employee.x_amanat_balance, 1000)
        lines = self.env['ksw.bas.personal.line'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(len(lines), 3)  # two openings + one line

    def test_a_missing_account_is_created_as_bas_names_it(self):
        other = self.env['hr.employee'].create({'name': 'PL New', 'x_employee_no': '9955'})
        account = other._ksw_ensure_account('amanat')
        self.assertTrue(account.code.startswith('2110010'))
        self.assertEqual(account.name, 'امانات PL New 9955')
        self.assertEqual(other.x_amanat_account_id, account)
        self.assertEqual(other._ksw_ensure_account('amanat'), account)  # not twice

    def test_one_payslip_computed_reads_bas_first(self):
        with patch('odoo.addons.KSW_employee_ledger.models.personal_ledger.HrEmployee.action_refresh_personal_accounts',
                   autospec=True) as refresh:
            payslip = self.env['hr.payslip'].new({'employee_id': self.employee.id})
            try:
                payslip.compute_sheet()
            except Exception:
                pass  # no contract in this fixture: only the read matters
            self.assertTrue(refresh.called)

    def test_matched_links_wait_for_accounting(self):
        """KSWCO: «مديونية المرسي حجي اسماعيل 1508» while no. 1508 is someone
        else. A match from BAS's naming is a proposal until Accounting says so."""
        self.employee._ksw_link_personal_accounts_one()
        self.assertTrue(self.employee.x_debt_account_id and self.employee.x_amanat_account_id)
        self.assertFalse(self.employee.x_personal_accounts_confirmed)
        Link = self.env['ksw.personal.account.link']
        Link.init()
        link = Link.search([('employee_id', '=', self.employee.id)])
        self.assertFalse(link.confirmed)
        clerk = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'pl_clerk', 'login': 'pl_clerk', 'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(Exception):
            link.with_user(clerk).action_confirm()
        accountant = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'pl_acc', 'login': 'pl_acc',
             'group_ids': [(6, 0, [self.env.ref('KSW_annual_leave.group_annual_leave_acc').id])]})
        link.with_user(accountant).action_confirm()
        self.employee.invalidate_recordset(['x_personal_accounts_confirmed'])
        self.assertTrue(self.employee.x_personal_accounts_confirmed)
