from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDepartmentPosting(TransactionCase):
    """Departments are HR Managers' to edit (KSW_base_security 19.0.1.16.0);
    accountants still say where a department's salaries are booked."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.accountant, cls.plain = [Users.create({'name': login, 'login': login, 'group_ids': [
            (6, 0, [cls.env.ref(x).id for x in groups])]}) for login, groups in (
                ('dpost_acc', ['base.group_user', 'account.group_account_manager']),
                ('dpost_plain', ['base.group_user']))]
        cls.dept = cls.env['hr.department'].create({'name': 'Posting Dept'})
        cls.group = cls.env['ksw.payroll.posting.group'].create({'name': 'Posting Dept Group'})

    def test_accountant_places_a_department_from_the_posting_group(self):
        group = self.group.with_user(self.accountant)
        group.write({'department_ids': [(4, self.dept.id)]})
        self.assertEqual(self.dept.x_posting_group_id, self.group)
        group.write({'department_ids': [(3, self.dept.id)]})
        self.assertFalse(self.dept.x_posting_group_id)

    def test_accountant_edits_nothing_else(self):
        dept = self.dept.with_user(self.accountant)
        for vals in ({'name': 'Mine'}, {'manager_id': False},
                     {'x_posting_group_id': self.group.id, 'name': 'Mine'}):
            with self.assertRaises(AccessError):
                dept.write(vals)

    def test_ordinary_login_cannot_move_the_booking(self):
        with self.assertRaises(AccessError):
            self.dept.with_user(self.plain).write({'x_posting_group_id': self.group.id})
