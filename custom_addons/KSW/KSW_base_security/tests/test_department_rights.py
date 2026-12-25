from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDepartmentRights(TransactionCase):
    """Who may edit a department decides who may approve (audit C2, Dec 2026):
    naming a GM there gives him the approver groups under sudo."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True, tracking_disable=True)

        def mk(login, *groups):
            user = Users.create({'name': login, 'login': login, 'group_ids': [
                (6, 0, [cls.env.ref(x).id for x in ('base.group_user',) + groups])]})
            employee = cls.env['hr.employee'].create({'name': login, 'user_id': user.id})
            return user, employee
        cls.plain, cls.plain_emp = mk('dep_plain')
        cls.officer, cls.officer_emp = mk('dep_officer', 'hr.group_hr_user')
        cls.manager, cls.manager_emp = mk('dep_manager', 'hr.group_hr_manager')
        cls.system, __ = mk('dep_system', 'base.group_system')
        cls.dept = cls.env['hr.department'].create({'name': 'Rights Dept'})
        cls.probe = cls.env['res.groups'].create({'name': 'Rights Probe Approver'})
        cls.env['ir.model.data'].create({
            'module': 'KSW_base_security', 'name': 'test_rights_probe',
            'model': 'res.groups', 'res_id': cls.probe.id})

    def setUp(self):
        super().setUp()
        # Stand in for the approver groups the apps above add.
        self.patch(self.registry['hr.department'], '_ksw_gm_capability_groups',
                   lambda dept: ['KSW_base_security.test_rights_probe'])

    def test_ordinary_login_and_hr_officer_only_read(self):
        for user, employee in ((self.plain, self.plain_emp), (self.officer, self.officer_emp)):
            dept = self.dept.with_user(user)
            self.assertEqual(dept.name, 'Rights Dept')
            for vals in ({'x_gm_id': employee.id}, {'x_accountant_ids': [(4, employee.id)]},
                         {'x_gm_acting_ids': [(4, employee.id)]}, {'manager_id': employee.id},
                         {'parent_id': False}, {'name': 'Mine'}):
                with self.assertRaises(AccessError):
                    dept.write(vals)
            with self.assertRaises(AccessError):
                self.env['hr.department'].with_user(user).create({'name': 'New', 'x_gm_id': employee.id})
            with self.assertRaises(AccessError):
                dept.unlink()
            self.assertNotIn(self.probe, user.all_group_ids)

    def test_hr_manager_and_administrator_edit(self):
        self.dept.with_user(self.manager).write({'x_gm_id': self.officer_emp.id})
        self.assertEqual(self.dept.x_effective_gm_id, self.officer_emp)
        self.assertIn(self.probe, self.officer.all_group_ids)
        self.dept.with_user(self.system).write({'name': 'Renamed'})
        self.assertEqual(self.dept.name, 'Renamed')

    def test_nobody_names_himself_approver(self):
        with self.assertRaises(UserError):
            self.dept.with_user(self.manager).write({'x_gm_id': self.manager_emp.id})
        unit = self.env['ksw.business.unit'].create({'name': 'Rights Unit'})
        with self.assertRaises(UserError):
            unit.with_user(self.manager).write({'gm_id': self.manager_emp.id})
        # Already an approver: naming himself gives nothing new.
        self.probe.write({'user_ids': [(4, self.manager.id)]})
        self.dept.with_user(self.manager).write({'x_gm_id': self.manager_emp.id})
        self.assertEqual(self.dept.x_gm_id, self.manager_emp)


@tagged('post_install', '-at_install')
class TestSettingsSecrets(TransactionCase):
    """Stored keys never leave the Settings page (audit H1, Dec 2026)."""

    def test_settings_values_are_for_administrators(self):
        Users = self.env['res.users'].with_context(no_reset_password=True)
        plain, hr, system = [Users.create({'name': login, 'login': login, 'group_ids': [
            (6, 0, [self.env.ref(x).id for x in groups])]}) for login, groups in (
                ('sec_plain', ['base.group_user']),
                ('sec_hr', ['base.group_user', 'hr.group_hr_manager']),
                ('sec_system', ['base.group_user', 'base.group_system']))]
        Settings = self.env['res.config.settings']
        names = list(Settings._fields)
        for user in (plain, hr):
            with self.assertRaises(AccessError):
                Settings.with_user(user).default_get(names)
            with self.assertRaises(AccessError):
                Settings.with_user(user).get_values()
            with self.assertRaises(AccessError):
                Settings.with_user(user).onchange({}, [], {name: {} for name in names[:5]})
        secrets = [n for n, f in Settings._fields.items() if f.type == 'char' and getattr(f, 'config_parameter', None)
                   and any(w in f.config_parameter for w in ('key', 'secret', 'token', 'password'))]
        for name in secrets:
            self.env['ir.config_parameter'].set_param(Settings._fields[name].config_parameter, 'probe-value')
        values = Settings.with_user(system).default_get(secrets)
        for name in secrets:
            self.assertEqual(values[name], 'probe-value')
