"""Dec 2026 access review: the Loan GM sees the departments he signs for, and the
accounting / loan roles read employees without being able to edit them (with write,
an accountant could change an employee's manager and so his own scope)."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDeductionEmployeeScope(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        Emp = cls.env['hr.employee']

        def _user(login, *groups):
            return Users.create({'name': login, 'login': login, 'email': f'{login}@scope.test',
                                 'group_ids': [(6, 0, [cls.env.ref(g).id for g in ('base.group_user',) + groups])]})
        cls.loan_gm = _user('scope_loan_gm', 'KSW_deduction.group_loan_gm')
        cls.loan_acc = _user('scope_loan_acc', 'KSW_deduction.group_loan_acc')
        gm_emp = Emp.create({'name': 'Scope Loan GM', 'user_id': cls.loan_gm.id})
        cls.mine = cls.env['hr.department'].create({'name': 'Scope Loan Dept', 'x_gm_id': gm_emp.id})
        cls.in_dept = Emp.create({'name': 'Scope Loan In', 'department_id': cls.mine.id})
        cls.outside = Emp.create({'name': 'Scope Loan Out', 'department_id': cls.env['hr.department'].create({'name': 'Elsewhere'}).id})

    def test_loan_gm_sees_his_departments(self):
        visible = self.env['hr.employee'].with_user(self.loan_gm).search([])
        self.assertIn(self.in_dept, visible)
        self.assertNotIn(self.outside, visible)

    def test_loan_accountant_reads_every_employee_but_edits_none(self):
        Emp = self.env['hr.employee'].with_user(self.loan_acc)
        self.assertIn(self.outside, Emp.search([]))
        with self.assertRaises(AccessError):
            self.outside.with_user(self.loan_acc).write({'parent_id': self.in_dept.id})
