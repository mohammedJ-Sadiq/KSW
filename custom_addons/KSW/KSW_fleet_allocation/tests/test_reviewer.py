from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestVehicleReviewer(TransactionCase):
    """Vehicle Review: sees every department's vehicles, requests and transfers;
    acts on none of them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Department = cls.env['hr.department']
        cls.dept_a = Department.create({'name': 'RV Alpha', 'x_fleet_holder': True})
        cls.dept_b = Department.create({'name': 'RV Bravo', 'x_fleet_holder': True})
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.reviewer = Users.create({'name': 'rv_reviewer', 'login': 'rv_reviewer_user', 'group_ids': [
            (6, 0, [cls.env.ref('KSW_fleet_allocation.group_fleet_allocation_reviewer').id])]})
        cls.supervisor = Users.create({'name': 'rv_supervisor', 'login': 'rv_supervisor_user',
                                       'x_fleet_department_ids': [(6, 0, [cls.dept_a.id])]})
        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.v_a = Vehicle.create({'name': 'RV-A1', 'vehicle_type': 'trailer', 'x_department_id': cls.dept_a.id})
        cls.v_b = Vehicle.create({'name': 'RV-B1', 'vehicle_type': 'trailer', 'x_department_id': cls.dept_b.id})
        cls.request_b = cls.env['ksw.fleet.request'].sudo().create({
            'request_type': 'addition', 'department_id': cls.dept_b.id, 'reason': 'More work',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'trailer', 'quantity': 1, 'need': 'vehicle'})]})

    def test_reviewer_sees_every_department(self):
        Vehicle = self.env['ksw.fleet.vehicle'].with_user(self.reviewer)
        scoped = Vehicle.search([('x_in_my_scope', '=', True), ('id', 'in', (self.v_a | self.v_b).ids)])
        self.assertEqual(scoped, self.v_a | self.v_b)
        self.assertIn(self.request_b, self.env['ksw.fleet.request'].with_user(self.reviewer).search([]))
        self.assertTrue(self.env['ksw.fleet.addition.line'].with_user(self.reviewer).search(
            [('request_id', '=', self.request_b.id)]))
        departments = self.env['hr.department'].with_user(self.reviewer).search(
            [('x_fleet_in_my_scope', '=', True), ('id', 'in', (self.dept_a | self.dept_b).ids)])
        self.assertEqual(departments, self.dept_a | self.dept_b, 'the overview shows every department')

    def test_supervisor_scope_unchanged(self):
        scoped = self.env['ksw.fleet.vehicle'].with_user(self.supervisor).search(
            [('x_in_my_scope', '=', True), ('id', 'in', (self.v_a | self.v_b).ids)])
        self.assertEqual(scoped, self.v_a)

    def test_one_line_cumulative_levels(self):
        """Odoo's own pattern (Sales: own, all, administrator): one line on the
        user form, each level including the one below. No privilege per role."""
        line = self.env.ref('KSW_fleet_allocation.privilege_fleet_allocation')
        user = self.env.ref('KSW_fleet_allocation.group_fleet_allocation_user')
        reviewer = self.env.ref('KSW_fleet_allocation.group_fleet_allocation_reviewer')
        gm = self.env.ref('KSW_fleet_allocation.group_fleet_allocation_gm')
        self.assertEqual(line.group_ids, user | reviewer | gm)
        self.assertIn(user, reviewer.all_implied_ids)
        self.assertIn(reviewer, gm.all_implied_ids)
        self.assertEqual(self.reviewer.x_fleet_role, 'reviewer')
        self.assertEqual(len(self.env['res.groups.privilege'].search(
            [('category_id', '=', line.category_id.id)])), 1, 'Vehicle Allocation has one line')

    def test_reviewer_acts_on_nothing_outside_his_departments(self):
        request = self.request_b.with_user(self.reviewer)
        self.assertFalse(request.x_ksw_can_act, 'no Submit / Cancel / Reset on the form')
        with self.assertRaises(AccessError):
            request.write({'reason': 'Changed by the reviewer'})
        with self.assertRaises(AccessError):
            self.env['ksw.fleet.request'].with_user(self.reviewer).create({
                'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'x'})
        with self.assertRaises(AccessError):
            self.request_b.addition_line_ids.with_user(self.reviewer).check_access('write')
        with self.assertRaises(AccessError):
            self.env['ksw.fleet.move'].with_user(self.reviewer).check_access('write')

    def test_reviewer_still_acts_for_his_own_department(self):
        """The level includes Department User: give him a department and he
        works it as before, while still reading every other one."""
        self.reviewer.x_fleet_department_ids = [(6, 0, [self.dept_b.id])]
        self.assertTrue(self.request_b.with_user(self.reviewer).x_ksw_can_act)
        self.request_b.with_user(self.reviewer).write({'reason': 'Updated by its department'})

    def test_seeing_all_is_not_answering_for_all(self):
        """Visibility only: releasing another department's vehicles is still refused."""
        with self.assertRaises(UserError):
            self.v_b.with_user(self.reviewer).action_ksw_fleet_release_selected()
        request_a = self.env['ksw.fleet.request'].sudo().create({
            'request_type': 'addition', 'department_id': self.dept_a.id, 'reason': 'Own work',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'trailer', 'quantity': 1, 'need': 'vehicle'})]})
        self.assertTrue(request_a.with_user(self.supervisor).x_ksw_can_act, 'his own department: buttons as before')
