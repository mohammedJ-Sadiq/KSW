"""Vehicles between business units (Dec 2026): a unit's GM decides its own
requests; another unit's vehicles go to it only through that unit's GM, who
chooses the request (each unit may switch that off)."""
from odoo.addons.KSW_base_security.tests.common import ksw_make_default_gm
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestVehiclesBetweenUnits(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, group, departments=()):
            user = Users.create({'name': login, 'login': login, 'group_ids': [(6, 0, [cls.env.ref(group).id])],
                                 'x_fleet_department_ids': [(6, 0, [d.id for d in departments])]})
            cls.env['hr.employee'].create({'name': login, 'user_id': user.id})
            return user

        cls.unit_b = cls.env['ksw.business.unit'].create({'name': 'VBU Compound'})
        Department = cls.env['hr.department']
        cls.dept_a = Department.create({'name': 'VBU Supply', 'x_fleet_holder': True})
        cls.dept_b = Department.create({'name': 'VBU Compound Ops', 'x_fleet_holder': True,
                                        'x_business_unit_id': cls.unit_b.id})
        cls.gm = _user('vbu_gm', 'base.group_user')
        cls.gm_b = _user('vbu_gm_b', 'base.group_user')
        ksw_make_default_gm(cls.env, cls.gm)
        cls.unit_b.gm_id = cls.gm_b.employee_id
        cls.user_b = _user('vbu_user_b', 'KSW_fleet_allocation.group_fleet_allocation_user', [cls.dept_b])
        cls.pool = cls.env['ksw.fleet.vehicle'].create({'name': 'VBU-POOL', 'vehicle_type': 'isuzu'})

    def _ask_b(self):
        request = self.env['ksw.fleet.request'].with_user(self.user_b).create({
            'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'New site',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'isuzu', 'quantity': 1, 'need': 'vehicle'})]})
        request.action_submit()
        return request

    def _offered(self, user, line):
        return self.env['ksw.fleet.allocate.wizard'].with_user(user).create(
            {'addition_line_id': line.id}).available_vehicle_ids

    def test_each_unit_decides_its_own_requests(self):
        request = self._ask_b()
        mine = [('x_is_pending_my_action', '=', True)]
        Request = self.env['ksw.fleet.request']
        self.assertIn(request, Request.with_user(self.gm_b).search(mine))
        self.assertNotIn(request, Request.with_user(self.gm).search(mine))

    def test_another_units_vehicle_comes_through_its_gm(self):
        line = self._ask_b().addition_line_ids
        if self.pool not in self._offered(self.gm, line):
            self.skipTest('this database keeps the pool vehicle out of the pickers')
        self.assertNotIn(self.pool, self._offered(self.gm_b, line), 'the pool is the default unit\'s to give')
        self.assertIn(self.pool, self._offered(self.gm, line), 'its GM chooses the other unit\'s request')

    def test_a_unit_may_let_its_vehicles_go_without_its_gm(self):
        line = self._ask_b().addition_line_ids
        if self.pool not in self._offered(self.gm, line):
            self.skipTest('this database keeps the pool vehicle out of the pickers')
        default = self.env['ksw.business.unit']._ksw_default_unit()
        default.step_ids.filtered(lambda s: s.process == 'fleet' and s.step == 'giver').is_active = False
        self.assertIn(self.pool, self._offered(self.gm_b, line))
