"""Dec 2026 access review: a commission supervisor sees his own team's vacation releases
(the all-records rule overrode the GM's own-departments rule: T. Shakhs saw everyone),
and salesperson profiles and personal pay rates are no longer readable by every user."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCommissionScope(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        Emp = cls.env['hr.employee']

        def _user(login, *groups):
            return Users.create({'name': login, 'login': login, 'email': f'{login}@scope.test',
                                 'group_ids': [(6, 0, [cls.env.ref(g).id for g in ('base.group_user',) + groups])]})
        cls.supervisor = _user('scope_com_sup', 'KSW_commissions.group_commission_supervisor')
        cls.plain = _user('scope_com_plain')
        cls.accountant = _user('scope_com_acc', 'KSW_commissions.group_commission_accountant')
        sup_emp = Emp.create({'name': 'Scope Com Sup', 'user_id': cls.supervisor.id})
        Emp.create({'name': 'Scope Com Plain', 'user_id': cls.plain.id})
        cls.team = Emp.create({'name': 'Scope Com Team', 'parent_id': sup_emp.id})
        cls.outside = Emp.create({'name': 'Scope Com Outside'})
        Release = cls.env['ksw.pay.vacation.release'].sudo()
        cls.rel_team = Release.new({'employee_id': cls.team.id})
        Profile = cls.env['ksw.salesperson.profile'].sudo()
        cls.prof_outside = Profile.create({'employee_id': cls.outside.id}) if 'employee_id' in Profile._fields else Profile

    def _visible(self, user, model):
        return self.env[model].with_user(user).search([])

    def test_vacation_release_rules(self):
        rules = self.env['ir.rule'].sudo().search([('model_id.model', '=', 'ksw.pay.vacation.release'),
                                                   ('domain_force', '=', "[(1, '=', 1)]")])
        holders = rules.groups
        self.assertNotIn(self.env.ref('KSW_commissions.group_commission_supervisor'), holders,
                         'a supervisor must not see every employee\'s release')
        self.assertIn(self.env.ref('KSW_commissions.group_commission_accountant'), holders)

    def test_salesperson_profile_of_another_employee_is_hidden(self):
        if not self.prof_outside:
            self.skipTest('no profile model fields')
        self.assertNotIn(self.prof_outside, self._visible(self.plain, 'ksw.salesperson.profile'))
        self.assertNotIn(self.prof_outside, self._visible(self.supervisor, 'ksw.salesperson.profile'))
        self.assertIn(self.prof_outside, self._visible(self.accountant, 'ksw.salesperson.profile'))

    def test_supervisor_sees_bas_figure_without_bas_access(self):
        """Raw BAS is finance-only; the profile's collection figure is computed for any reader."""
        if 'x_bas_collection_target_today' not in self.env['ksw.salesperson.profile']._fields:
            self.skipTest('no BAS figure on the profile')
        self.assertFalse(self.env['ksw.bas.invoice'].with_user(self.supervisor).has_access('read'))
        prof = self.env['ksw.salesperson.profile'].sudo().create({'employee_id': self.team.id})
        self.assertEqual(prof.with_user(self.supervisor).x_bas_collection_target_today, 0.0)
