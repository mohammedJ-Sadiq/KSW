from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestTedderScope(TransactionCase):
    """A tedder is booked into the workshop by whoever answers for the head
    pulling it. KSWCO 2026-12-23: the Tabuk manager, who has 10 trailers, was
    offered all 156 tedders."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['ksw.workshop'].create({'name': 'WTS Branch'})
        Department = cls.env['hr.department']
        cls.dept_main = Department.create({'name': 'WTS Supply'})
        cls.dept_branch = Department.create({'name': 'WTS Tabuk', 'x_workshop_id': cls.branch.id})

        cls.main_user, main_driver = cls._supervisor('wts_main', cls.dept_main)
        cls.branch_user, branch_driver = cls._supervisor(
            'wts_branch', cls.dept_branch, 'KSW_workshop.group_workshop_manager')
        cls.branch_user.x_workshop_ids = cls.branch
        cls.isuzu_user, isuzu_driver = cls._supervisor('wts_isuzu', cls.dept_main)

        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.main_head = Vehicle.create({'name': 'T9301', 'vehicle_type': 'trailer', 'driver_id': main_driver.id})
        cls.branch_head = Vehicle.create({'name': 'T9302', 'vehicle_type': 'trailer', 'driver_id': branch_driver.id})
        Vehicle.create({'name': 'IS9303', 'vehicle_type': 'isuzu', 'driver_id': isuzu_driver.id})
        cls.main_tedder, cls.branch_tedder, cls.spare = Vehicle.create([
            {'name': f'WTS تيدر {n}', 'vehicle_type': 'tank'} for n in (9301, 9302, 9303)])
        cls.tedders = cls.main_tedder | cls.branch_tedder | cls.spare
        cls.main_tedder._ksw_couple(cls.main_head)
        cls.branch_tedder._ksw_couple(cls.branch_head)

    @classmethod
    def _supervisor(cls, login, department, *groups):
        user = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'email': f'{login}@wts.test',
            'group_ids': [(6, 0, [cls.env.ref(g).id for g in (
                'base.group_user', 'KSW_workshop.group_workshop_requester', *groups)])]})
        boss = cls.env['hr.employee'].create({
            'name': login, 'user_id': user.id, 'department_id': department.id})
        driver = cls.env['hr.employee'].create({
            'name': f'{login} driver', 'parent_id': boss.id, 'department_id': department.id})
        return user, driver

    def _offered(self, user):
        """What the Vehicle picker lists for him with Vehicle Type = Tedder:
        the field's own domain, as the form sends it."""
        Request = self.env['ksw.workshop.request'].with_user(user)
        draft = Request.new({'vehicle_type': 'tank'})
        domain = Request._fields['vehicle_id'].domain
        values = {'client_id': draft.client_id.id, 'vehicle_type': 'tank', 'vehicle_id': False}
        return self.env['ksw.fleet.vehicle'].with_user(user).search(eval(domain, values)) & self.tedders

    def test_each_supervisor_gets_the_tedders_of_his_trailers(self):
        self.assertEqual(self._offered(self.branch_user), self.branch_tedder)
        self.assertEqual(self._offered(self.main_user), self.main_tedder | self.spare)

    def test_a_supervisor_without_trailers_gets_no_tedder(self):
        self.assertFalse(self._offered(self.isuzu_user))

    def test_the_main_workshop_manager_keeps_every_tedder(self):
        user, _driver = self._supervisor('wts_nabiya', self.dept_main, 'KSW_workshop.group_workshop_manager')
        self.assertEqual(self._offered(user), self.tedders)

    def test_a_swapped_tedder_moves_with_its_new_head(self):
        self.main_tedder._ksw_couple(self.branch_head)
        self.assertEqual(self._offered(self.branch_user), self.main_tedder)
        # Let go by the branch head and on no head: shared at the main workshop.
        self.assertEqual(self._offered(self.main_user), self.branch_tedder | self.spare)

    def test_the_flag_agrees_with_the_search(self):
        for user in (self.branch_user, self.main_user, self.isuzu_user):
            shown = self.tedders.with_user(user).filtered('x_workshop_in_scope')
            self.assertEqual(shown, self._offered(user), user.login)
            hidden = self.env['ksw.fleet.vehicle'].with_user(user).search(
                [('x_workshop_in_scope', '=', False), ('id', 'in', self.tedders.ids)])
            self.assertEqual(hidden, self.tedders - shown, user.login)

    def test_supervisor_search_matches_the_picker(self):
        found = self.env['ksw.fleet.vehicle'].search(
            [('x_workshop_supervisor_id', '=', self.branch_user.employee_id.id)])
        self.assertEqual(found, self.branch_head | self.branch_tedder)

    def test_another_supervisors_tedder_is_refused_on_save(self):
        Request = self.env['ksw.workshop.request'].with_user(self.branch_user)
        vals = {'vehicle_type': 'tank', 'driver_id': self.branch_user.employee_id.id, 'description': 'Leaking'}
        with self.assertRaisesRegex(UserError, 'not one of your tedders'):
            Request.create({**vals, 'vehicle_id': self.main_tedder.id})
        request = Request.create({**vals, 'vehicle_id': self.branch_tedder.id})
        self.assertEqual(request.workshop_id, self.branch)

    def test_reports_and_the_employee_form_stay_trucks_only(self):
        scope = self.env['ksw.fleet.vehicle']._workshop_scope_for_employees(self.branch_user.employee_id)
        self.assertEqual(scope, set(self.branch_head.ids))
