from odoo.exceptions import AccessDenied, AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAccessPolicy(TransactionCase):
    """Settings revision (Dec 2026): template, own access, privileged grants,
    leavers' logins, self-editable fields, password length."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Users = cls.env['res.users'].with_context(no_reset_password=True, tracking_disable=True)
        cls.system = cls.env.ref('base.group_system')
        cls.erp = cls.env.ref('base.group_erp_manager')
        cls.acct = cls.env.ref('account.group_account_manager', raise_if_not_found=False) \
            or cls.env.ref('hr.group_hr_manager')
        cls.hr_user = cls.env.ref('hr.group_hr_user')

        def mk(login, groups=()):
            return cls.Users.create({'name': login, 'login': login, 'group_ids': [
                (6, 0, [cls.env.ref('base.group_user').id] + [g.id for g in groups])]})
        cls.mk = staticmethod(mk)
        cls.admin2 = mk('pol_admin2', [cls.system])
        cls.admin3 = mk('pol_admin3', [cls.system])
        cls.rights = mk('pol_rights', [cls.erp])
        cls.plain = mk('pol_plain')

    # ------------------------------------------------------------ template
    def test_new_login_inherits_no_administrator_role(self):
        template = self.env.ref('base.default_user_group')
        template.sudo().write({'implied_ids': [(4, self.acct.id), (4, self.hr_user.id)]})
        user = self.Users.create({'name': 'Tpl', 'login': 'pol_tpl'})
        self.assertNotIn(self.acct, user.all_group_ids, "an administrator tier never comes from the template")
        self.assertIn(self.hr_user, user.all_group_ids, "a non-administrator template group still applies")
        self.env['res.groups']._ksw_clean_default_template()
        self.assertNotIn(self.acct, template.implied_ids)
        self.assertIn(self.hr_user, template.implied_ids)

    # ------------------------------------------------------------ own access
    def test_nobody_changes_own_access(self):
        # A group nobody holds through implication (a Settings administrator
        # already holds most rights, so granting those changes nothing).
        probe = self.env['res.groups'].create({'name': 'Policy Probe Group'})
        with self.assertRaises(UserError):
            self.Users.with_user(self.admin2).browse(self.admin2.id).write(
                {'group_ids': [(4, probe.id)]})
        with self.assertRaises(UserError):
            self.env['res.groups'].with_user(self.admin2).browse(probe.id).write(
                {'user_ids': [(4, self.admin2.id)]})
        # Another administrator may.
        self.Users.with_user(self.admin3).browse(self.admin2.id).write({'group_ids': [(4, probe.id)]})
        self.assertIn(probe, self.admin2.group_ids)

    def test_access_rights_role_cannot_grant_privileged_or_edit_groups(self):
        with self.assertRaises(UserError):
            self.Users.with_user(self.rights).browse(self.plain.id).write({'group_ids': [(4, self.system.id)]})
        with self.assertRaises(UserError):
            self.env['res.groups'].with_user(self.rights).browse(self.env.ref('base.group_user').id).write(
                {'implied_ids': [(4, self.system.id)]})
        with self.assertRaises(UserError):
            self.env['res.groups'].with_user(self.rights).browse(
                self.env.ref('base.default_user_group').id).write({'implied_ids': [(4, self.acct.id)]})
        # An ordinary grant to someone else still works.
        self.Users.with_user(self.rights).browse(self.plain.id).write({'group_ids': [(4, self.hr_user.id)]})
        self.assertIn(self.hr_user, self.plain.all_group_ids)

    def test_privileged_grant_waits_for_another_administrator(self):
        self.Users.with_user(self.admin2).browse(self.plain.id).write({'group_ids': [(4, self.erp.id)]})
        Log = self.env['ksw.user.group.log']
        row = Log.search([('user_id', '=', self.plain.id), ('group_id', '=', self.erp.id),
                          ('action', '=', 'added')], limit=1)
        self.assertTrue(row.x_needs_review)
        self.assertFalse(Log.with_user(self.admin2).search([('id', '=', row.id), ('x_is_pending_my_action', '=', True)]),
                         "the administrator who granted it does not see it")
        self.assertTrue(Log.with_user(self.admin3).search([('id', '=', row.id), ('x_is_pending_my_action', '=', True)]))
        self.assertFalse(Log.with_user(self.rights).search([('x_is_pending_my_action', '=', True)]))
        with self.assertRaises(UserError):
            row.with_user(self.admin2).action_acknowledge()
        row.with_user(self.admin3).action_acknowledge()
        self.assertEqual(row.x_reviewed_by_id, self.admin3)
        self.assertFalse(Log.with_user(self.admin3).search([('id', '=', row.id), ('x_is_pending_my_action', '=', True)]))
        ordinary = Log.search([('user_id', '=', self.plain.id), ('group_id', '=', self.hr_user.id)], limit=1)
        self.assertFalse(ordinary.x_needs_review)

    # ------------------------------------------------------------ leavers
    def test_archiving_the_employee_closes_and_restoring_reopens_the_login(self):
        user = self.mk('pol_leaver')
        emp = self.env['hr.employee'].create({'name': 'Leaver', 'user_id': user.id})
        emp.action_archive()
        self.assertFalse(user.active)
        self.assertTrue(user.x_closed_with_employee)
        emp.action_unarchive()
        self.assertTrue(user.active)
        self.assertFalse(user.x_closed_with_employee)

    def test_a_closed_login_is_refused_at_the_door(self):
        """The flags are only the record of it: what matters is that the
        leaver's own password no longer opens a session, and does again once
        HR restores the employee."""
        user = self.mk('pol_leaver_door')
        user.password = 'pol-leaver-door-pw'
        emp = self.env['hr.employee'].create({'name': 'Leaver At The Door', 'user_id': user.id})
        credential = {'login': 'pol_leaver_door', 'password': 'pol-leaver-door-pw', 'type': 'password'}
        Users = self.env['res.users']
        self.assertEqual(Users.authenticate(dict(credential), {'interactive': True})['uid'], user.id)
        emp.action_archive()
        with self.assertRaises(AccessDenied):
            Users.authenticate(dict(credential), {'interactive': True})
        emp.action_unarchive()
        self.assertEqual(Users.authenticate(dict(credential), {'interactive': True})['uid'], user.id)

    def test_administrator_login_stays_open(self):
        emp = self.env['hr.employee'].create({'name': 'Admin Emp', 'user_id': self.admin3.id})
        emp.action_archive()
        self.assertTrue(self.admin3.active)

    def test_login_closed_by_hand_is_not_reopened(self):
        user = self.mk('pol_manual')
        emp = self.env['hr.employee'].create({'name': 'Manual', 'user_id': user.id})
        user.action_archive()
        emp.action_archive()
        emp.action_unarchive()
        self.assertFalse(user.active, "only a login this rule closed comes back")

    # ------------------------------------------------------------ self service
    def test_badge_pin_and_job_title_are_hr_only(self):
        self.env['hr.employee'].create({'name': 'Self', 'user_id': self.plain.id})
        me = self.Users.with_user(self.plain).browse(self.plain.id)
        for vals in ({'pin': '4321'}, {'barcode': '777'}, {'job_title': 'GM'}):
            with self.assertRaises(AccessError):
                me.write(vals)
        me.write({'private_email': 'me@example.com'})

    # ------------------------------------------------------------ password
    def test_password_needs_ten_characters(self):
        self.env['ir.config_parameter'].sudo().set_param('auth_password_policy.minlength', 10)
        with self.assertRaises(UserError):
            self.plain.write({'password': 'short'})
        self.plain.write({'password': 'long-enough-1'})


@tagged('post_install', '-at_install')
class TestClosedLoginSession(HttpCase):
    """A leaver is usually still signed in somewhere (his phone, a shared
    desk): closing the login has to end that session too, not only refuse the
    next password."""

    def test_an_open_session_ends_with_the_login(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Leaver Signed In', 'login': 'pol_leaver_session', 'password': 'pol-leaver-session-pw',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        emp = self.env['hr.employee'].create({'name': 'Leaver Signed In', 'user_id': user.id})
        self.authenticate('pol_leaver_session', 'pol-leaver-session-pw')
        self.assertEqual(self.url_open('/odoo', allow_redirects=False).status_code, 200)

        emp.action_archive()
        self.env.flush_all()

        answer = self.url_open('/odoo', allow_redirects=False)
        self.assertIn(answer.status_code, (302, 303), 'sent back to the sign-in page')
        self.assertIn('/web/login', answer.headers.get('Location', ''))
