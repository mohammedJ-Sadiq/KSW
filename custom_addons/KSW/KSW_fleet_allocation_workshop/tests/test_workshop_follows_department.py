from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWorkshopFollowsDepartment(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Department = cls.env['hr.department']
        cls.dept_a = Department.create({'name': 'FW Alpha', 'x_fleet_holder': True})
        cls.dept_b = Department.create({'name': 'FW Bravo', 'x_fleet_holder': True})
        cls.dept_maint = Department.create({'name': 'FW Maintenance'})
        Employee = cls.env['hr.employee']
        cls.supervisor_a = Employee.create({'name': 'FW Sup A', 'department_id': cls.dept_a.id})
        cls.driver_a = Employee.create({'name': 'FW Driver A', 'department_id': cls.dept_a.id,
                                        'parent_id': cls.supervisor_a.id})
        user_b = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'FW Manager B', 'login': 'fw_manager_b',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])],
            'x_fleet_department_ids': [(6, 0, cls.dept_b.ids)]})
        cls.manager_b = Employee.create({'name': 'FW Manager B', 'department_id': cls.dept_b.id,
                                         'user_id': user_b.id})
        cls.maint = Employee.create({'name': 'FW Maint', 'department_id': cls.dept_maint.id})
        cls.maint_driver = Employee.create({'name': 'FW Maint Driver', 'department_id': cls.dept_maint.id,
                                            'parent_id': cls.maint.id})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({
            'name': 'FW-IS1', 'vehicle_type': 'isuzu', 'driver_id': cls.driver_a.id,
            'x_department_id': cls.dept_a.id})
        if 'x_bas_driver_id' in cls.truck._fields:
            cls.truck.x_bas_driver_id = False

    def _scope(self, employee):
        return self.env['ksw.fleet.vehicle']._workshop_scope_for_employees(employee)

    def test_scope_moves_with_the_department(self):
        self.assertIn(self.truck.id, self._scope(self.supervisor_a))
        self.assertNotIn(self.truck.id, self._scope(self.manager_b))
        self.truck.write({'x_department_id': self.dept_b.id})   # e.g. a received transfer
        # Same driver still on it, but it is Bravo's now.
        self.assertNotIn(self.truck.id, self._scope(self.supervisor_a))
        self.assertIn(self.truck.id, self._scope(self.manager_b))

    def test_outside_vehicle_departments_unchanged(self):
        self.truck.write({'driver_id': self.maint_driver.id})
        self.assertIn(self.truck.id, self._scope(self.maint))

    def test_hand_edit_still_wins(self):
        self.truck.write({'x_department_id': self.dept_b.id})
        self.supervisor_a.sudo().write({'x_workshop_vehicle_added_ids': [(4, self.truck.id)]})
        self.assertIn(self.truck.id, self._scope(self.supervisor_a))

    def test_a_spare_tedder_is_its_departments(self):
        """Placed nowhere, a tedder on no head is shared by the main
        workshop's trailer supervisors; placed in a department, it is only
        for whoever has that department's trailers (Tabuk's spares)."""
        Vehicle = self.env['ksw.fleet.vehicle']
        branch = self.env['ksw.workshop'].create({'name': 'FW Branch Workshop'})
        self.dept_b.x_workshop_id = branch
        Vehicle.create([
            {'name': 'T9401', 'vehicle_type': 'trailer', 'driver_id': self.driver_a.id,
             'x_department_id': self.dept_a.id},
            {'name': 'T9402', 'vehicle_type': 'trailer', 'x_department_id': self.dept_b.id}])
        spare = Vehicle.create({'name': 'FW تيدر 9401', 'vehicle_type': 'tank'})

        def bookable(employee):
            return spare.id in Vehicle._workshop_bookable_ids(employee)
        self.assertTrue(bookable(self.supervisor_a))
        self.assertFalse(bookable(self.manager_b))
        spare.x_department_id = self.dept_b
        self.assertFalse(bookable(self.supervisor_a))
        self.assertTrue(bookable(self.manager_b))
        # Pulled by Alpha's head, it is Alpha's, whatever department it was placed in.
        spare._ksw_couple(Vehicle.search([('name', '=', 'T9401')]))
        self.assertTrue(bookable(self.supervisor_a))
        self.assertFalse(bookable(self.manager_b))
