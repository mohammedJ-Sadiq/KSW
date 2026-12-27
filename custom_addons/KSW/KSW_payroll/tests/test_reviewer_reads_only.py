"""An accountant who reviews every payslip changes no employee (Dec 2026)."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestReviewerReadsOnly(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The Time Off accountant tier carries Employees / Officer by implication.
        cls.accountant = new_test_user(
            cls.env, 'review_accountant', password='Review-Test-2026',
            groups='base.group_user,KSW_payroll.group_hr_payroll_reviewer,KSW_annual_leave.group_annual_leave_acc')
        cls.hr = new_test_user(cls.env, 'review_hr', password='Review-Test-2026',
                               groups='base.group_user,hr.group_hr_manager')
        cls.emp = cls.env['hr.employee'].create({'name': 'Reviewed Person'})
        cls.own = cls.env['hr.employee'].create({'name': 'Accountant', 'user_id': cls.accountant.id})

    def test_reads_everything(self):
        self.assertEqual(self.emp.with_user(self.accountant).name, 'Reviewed Person')
        self.assertTrue(self.env['hr.payslip'].with_user(self.accountant).has_access('read'))

    def test_changes_nobody_himself_included(self):
        for emp in (self.emp, self.own):
            with self.assertRaises(AccessError):
                emp.with_user(self.accountant).write({'name': 'Changed'})
        with self.assertRaises(AccessError):
            self.env['hr.employee'].with_user(self.accountant).create({'name': 'Typed in a picker'})

    def test_keeps_the_accounting_fields(self):
        self.emp.with_user(self.accountant).write({'x_loan_acc_no': '1205019999'})
        self.assertEqual(self.emp.x_loan_acc_no, '1205019999')
        with self.assertRaises(AccessError):
            self.emp.with_user(self.accountant).write({'x_loan_acc_no': '1', 'name': 'Changed'})

    def test_hr_still_edits(self):
        self.emp.with_user(self.hr).write({'name': 'Edited by HR'})
        self.assertEqual(self.emp.name, 'Edited by HR')
