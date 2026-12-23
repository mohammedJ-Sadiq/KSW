"""A department's commissions on an account of its own (Equipment Rental:
3206010011), from a given month, set on its posting group."""
from dateutil.relativedelta import relativedelta

from odoo.exceptions import UserError, ValidationError

from odoo.addons.KSW_commissions.tests.test_commission_settlement import SettlementCommon

OWN = '9926010011'
COMPONENT = '3201010006'
ACCRUAL = '2107010001'


class TestCommissionAccount(SettlementCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.own = env['account.account'].sudo().create(
            {'code': OWN, 'name': 'Transport commissions', 'account_type': 'expense'})
        cls.category = env.ref('KSW_payroll_ledger.posting_category_commission')
        cls.group = env['ksw.payroll.posting.group'].sudo().create({'name': 'Commission test group'})

    def _row(self, date_from):
        return self.env['ksw.payroll.posting.map'].sudo().create({
            'group_id': self.group.id, 'category_id': self.category.id,
            'account_id': self.own.id, 'date_from': date_from})

    def _month(self):
        batch = self._commission_entry(self.emp_a, 1200.0).batch_id
        batch.department_id.sudo().x_posting_group_id = self.group
        return self._approve(batch)

    def test_01_expense_moves_and_the_accrual_stays(self):
        run = self._month()
        # Any day of the month means the whole month.
        self._row(run.period + relativedelta(days=20))
        self.assertEqual(self._codes(self._export(run)._bas_rows()), [
            (OWN, 1200.0, 0.0), (ACCRUAL, 0.0, 1200.0)])
        # Odoo's own entry and the comparison with BAS read the same account.
        self.assertEqual(self._codes(run._bas_journal_rows())[0], (OWN, 1200.0, 0.0))
        self.assertIn(('expense', OWN), run._odoo_compare_figures()[1])
        self.assertNotIn(('expense', COMPONENT), run._odoo_compare_figures()[1])

    def test_02_an_exported_earlier_month_is_not_touched(self):
        run = self._month()
        self._export(run)
        self._row(run.period + relativedelta(months=1))
        with self.assertRaisesRegex(UserError, 'Nothing changed'):
            self._export(run, number='26009002')
        self.assertEqual(self._codes(run._bas_journal_rows())[0], (COMPONENT, 1200.0, 0.0))

    def test_03_a_group_without_the_row_keeps_the_component_account(self):
        run = self._month()
        self._row(run.period)
        run.line_ids.employee_id.sudo().x_posting_group_id = self.group
        other = self.env['ksw.payroll.posting.group'].sudo().create({'name': 'No commission row'})
        run._all_entries().department_id.sudo().x_posting_group_id = other
        self.assertEqual(self._codes(run._bas_journal_rows())[0], (COMPONENT, 1200.0, 0.0))

    def test_04_the_department_that_recorded_it_not_his_current_one(self):
        run = self._month()
        self._row(run.period)
        elsewhere = self.env['hr.department'].sudo().create({'name': 'Moved to'})
        self.emp_a.sudo().department_id = elsewhere
        self.assertEqual(self._codes(run._bas_journal_rows())[0], (OWN, 1200.0, 0.0))

    def test_05_the_month_is_required(self):
        with self.assertRaises(ValidationError):
            self._row(False)
