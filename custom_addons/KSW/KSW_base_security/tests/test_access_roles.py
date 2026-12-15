from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.KSW_base_security.models.ksw_access_role import seed_access_roles


@tagged('post_install', '-at_install')
class TestAccessRoles(TransactionCase):
    """Access Roles and conflicting rights (Settings revision, Dec 2026)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Users = cls.env['res.users'].with_context(no_reset_password=True, tracking_disable=True)
        cls.Role = cls.env['ksw.access.role']
        cls.g_user = cls.env.ref('base.group_user')
        cls.hr_user = cls.env.ref('hr.group_hr_user')
        cls.att_user = cls.env.ref('hr_attendance.group_hr_attendance_user')
        cls.admin2 = cls.Users.create({'name': 'Roles Admin', 'login': 'roles_admin', 'group_ids': [
            (6, 0, [cls.g_user.id, cls.env.ref('base.group_system').id])]})
        cls.role_a = cls.Role.create({'name': 'Role A', 'group_ids': [(6, 0, [cls.hr_user.id])]})
        cls.role_b = cls.Role.create({'name': 'Role B', 'group_ids': [(6, 0, [cls.att_user.id])]})

    def _user(self, login, groups=()):
        return self.Users.create({'name': login, 'login': login,
                                  'group_ids': [(6, 0, [self.g_user.id] + [g.id for g in groups])]})

    def test_role_gives_and_takes_its_rights(self):
        user = self._user('roles_u1')
        user.write({'x_role_ids': [(4, self.role_a.id), (4, self.role_b.id)]})
        self.assertIn(self.hr_user, user.all_group_ids)
        self.assertIn(self.att_user, user.all_group_ids)
        user.write({'x_role_ids': [(3, self.role_b.id)]})
        self.assertNotIn(self.att_user, user.group_ids)
        self.assertIn(self.hr_user, user.all_group_ids, "a right another role gives stays")

    def test_editing_a_role_reaches_its_holders(self):
        user = self._user('roles_u2')
        user.write({'x_role_ids': [(4, self.role_a.id)]})
        self.role_a.with_user(self.admin2).write({'group_ids': [(4, self.att_user.id)]})
        self.assertIn(self.att_user, user.all_group_ids)
        self.role_a.with_user(self.admin2).write({'group_ids': [(3, self.att_user.id)]})
        self.assertNotIn(self.att_user, user.group_ids)

    def test_exceptions_list_what_no_role_gives(self):
        user = self._user('roles_u3', [self.att_user])
        user.write({'x_role_ids': [(4, self.role_a.id)]})
        self.assertIn(self.att_user.name, user.x_access_exceptions or '')
        self.assertNotIn(self.hr_user.name + ',', (user.x_access_exceptions or '') + ',')

    def test_seed_keeps_everyones_access(self):
        sup = self.env.ref('KSW_base_security.group_hr_employee_supervisor')
        att = self.env.ref('KSW_base_security.group_hr_attendance_supervisor')
        pay = self.env.ref('KSW_payroll.group_hr_payroll_supervisor_cascade', raise_if_not_found=False)
        if not pay:
            self.skipTest('KSW_payroll not installed')
        user = self._user('roles_seed', [sup, att, pay])
        before = set(user.all_group_ids.ids)
        seed_access_roles(self.env)
        self.env.invalidate_all()
        team = self.env.ref('KSW_base_security.role_team_supervisor')
        self.assertIn(team, user.x_role_ids)
        self.assertEqual(set(user.all_group_ids.ids), before, "day one changes nobody's access")
        self.assertTrue(self.env.ref('KSW_base_security.conflict_payroll_bank', raise_if_not_found=False))

    def test_conflicting_grant_needs_a_reason_and_is_flagged(self):
        a = self.env.ref('om_hr_payroll.group_hr_payroll_manager')
        b = self.env.ref('account.group_validate_bank_account', raise_if_not_found=False)
        if not b:
            self.skipTest('account not installed')
        rule = self.env['ksw.access.conflict'].create({'name': 'Payroll and bank', 'group_a_id': a.id,
                                                       'group_b_id': b.id})
        user = self._user('roles_conf', [a])
        Users = self.Users.with_user(self.admin2)
        with self.assertRaises(UserError):
            Users.browse(user.id).write({'group_ids': [(4, b.id)]})
        Users.browse(user.id).write({'group_ids': [(4, b.id)], 'x_access_reason': 'Covering for March'})
        self.assertIn(rule, user.x_conflict_ids)
        self.assertIn(user, self.env['res.users'].search([('x_conflict_ids', '!=', False)]))
        row = self.env['ksw.user.group.log'].search([('user_id', '=', user.id), ('group_id', '=', b.id),
                                                     ('action', '=', 'added')], limit=1)
        self.assertTrue(row.x_needs_review)
        self.assertIn('Covering for March', row.x_review_reason)

    def test_automatic_conflicting_grant_is_flagged_not_refused(self):
        a = self.env.ref('om_hr_payroll.group_hr_payroll_manager')
        b = self.env.ref('account.group_validate_bank_account', raise_if_not_found=False)
        if not b:
            self.skipTest('account not installed')
        self.env['ksw.access.conflict'].create({'name': 'Payroll and bank', 'group_a_id': a.id,
                                                'group_b_id': b.id})
        user = self._user('roles_auto', [a])
        self.Users.with_user(self.admin2).browse(user.id).sudo().write({'group_ids': [(4, b.id)]})
        row = self.env['ksw.user.group.log'].search([('user_id', '=', user.id), ('group_id', '=', b.id),
                                                     ('action', '=', 'added')], limit=1)
        self.assertTrue(row.x_needs_review)
        self.assertIn('automatically', row.x_review_reason)

    def test_login_from_employee_proposes_the_jobs_roles(self):
        job = self.env['hr.job'].create({'name': 'Roles Test Job'})
        self.role_a.job_ids = [(4, job.id)]
        emp = self.env['hr.employee'].create({'name': 'Roles Emp', 'job_id': job.id})
        defaults = self.env['res.users'].with_context(default_create_employee_id=emp.id).default_get(['x_role_ids'])
        self.assertEqual(defaults.get('x_role_ids'), [(6, 0, [self.role_a.id])])

    def test_users_list_statuses(self):
        user = self._user('roles_status')
        self.assertEqual(user.x_signin_status, 'never')
        self.assertEqual(user.x_employee_status, 'none')
        emp = self.env['hr.employee'].create({'name': 'Status Emp', 'user_id': user.id})
        user.invalidate_recordset()
        self.assertEqual(user.x_employee_status, 'active')
        self.assertIn(user, self.env['res.users'].search([('x_signin_status', '=', 'never')]))
        emp.action_archive()
        self.assertIn(user, self.env['res.users'].with_context(active_test=False).search(
            [('x_employee_status', '=', 'archived')]))
