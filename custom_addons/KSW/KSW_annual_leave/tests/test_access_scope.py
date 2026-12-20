"""Dec 2026 access review: a unit GM sees his departments, not the company.

The Time Off GM tier implies Odoo's Time Off Officer and, through it, Employees /
Officer; their "all records" rules made T. Shakhs (GM of one department on KSWCO)
see all 468 employees and every allocation, and let him write other employees'
allocations. Those rules now cover only company-wide roles.
"""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestTimeOffGmScope(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        Emp = cls.env['hr.employee']

        def _user(login, *groups):
            user = Users.create({'name': login, 'login': login, 'email': f'{login}@scope.test',
                                 'group_ids': [(6, 0, [cls.env.ref(g).id for g in ('base.group_user',) + groups])]})
            return user
        cls.gm_user = _user('scope_gm', 'KSW_annual_leave.group_annual_leave_gm')
        cls.hr_user = _user('scope_hr', 'KSW_annual_leave.group_annual_leave_hr')
        gm_emp = Emp.create({'name': 'Scope GM', 'user_id': cls.gm_user.id})
        cls.mine = cls.env['hr.department'].create({'name': 'Scope GM Dept', 'x_gm_id': gm_emp.id})
        cls.other = cls.env['hr.department'].create({'name': 'Scope Other Dept'})
        cls.in_dept = Emp.create({'name': 'Scope In Dept', 'department_id': cls.mine.id})
        cls.outside = Emp.create({'name': 'Scope Outside', 'department_id': cls.other.id})
        leave_type = cls.env['hr.leave.type'].create({'name': 'Scope Type', 'requires_allocation': True})
        cls.alloc_outside = cls.env['hr.leave.allocation'].create({
            'employee_id': cls.outside.id, 'holiday_status_id': leave_type.id, 'number_of_days': 2})

    def test_gm_holds_the_officer_groups_only_by_implication(self):
        self.assertTrue(self.gm_user.has_group('hr.group_hr_user'))
        self.assertFalse(self.gm_user._ksw_company_wide_hr())
        self.assertFalse(self.gm_user._ksw_company_wide_time_off())
        self.assertTrue(self.hr_user._ksw_company_wide_hr())

    def test_gm_sees_his_departments_not_the_company(self):
        Emp = self.env['hr.employee'].with_user(self.gm_user)
        self.assertIn(self.in_dept, Emp.search([]))
        self.assertNotIn(self.outside, Emp.search([]))
        Version = self.env['hr.version'].with_user(self.gm_user)
        self.assertIn(self.in_dept.current_version_id, Version.search([]))
        self.assertNotIn(self.outside.current_version_id, Version.search([]))
        # Company-wide HR still sees everyone.
        self.assertIn(self.outside, self.env['hr.employee'].with_user(self.hr_user).search([]))

    def test_gm_cannot_read_or_write_other_departments_allocations(self):
        Alloc = self.env['hr.leave.allocation'].with_user(self.gm_user)
        self.assertNotIn(self.alloc_outside, Alloc.search([]))
        self.assertFalse(self.alloc_outside.with_user(self.gm_user)._filtered_access('write'))
        self.assertIn(self.alloc_outside, self.env['hr.leave.allocation'].with_user(self.hr_user).search([]))

    def test_time_off_administrator_alone_is_not_company_wide(self):
        """KSWCO: eight branch logins hold Time Off Administrator (from the default template)."""
        branch = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'scope_branch', 'login': 'scope_branch', 'email': 'scope_branch@scope.test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr_holidays.group_hr_holidays_manager').id])]})
        self.assertFalse(branch._ksw_company_wide_time_off())
        Alloc = self.env['hr.leave.allocation'].with_user(branch)
        self.assertNotIn(self.alloc_outside, Alloc.search([]))
