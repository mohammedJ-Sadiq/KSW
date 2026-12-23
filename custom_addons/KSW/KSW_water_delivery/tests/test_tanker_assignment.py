"""Water Delivery > Tankers: dispatch assigns drivers, in the water app.

Driven as a dispatcher with NO HR rights, because that is who uses it -- an
admin-run test would pass through every gate this screen depends on.
"""
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_offline_capture import OfflineCaptureCommon


@tagged('post_install', '-at_install')
class TestTankerAssignment(OfflineCaptureCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        assert not cls.dispatcher_user.has_group('hr.group_hr_user')
        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.spare = Vehicle.create({
            'name': 'T-500', 'client_id': cls.company.partner_id.id,
            'vehicle_type': 'trailer', 'plate_number': 'SPR 5000',
            'state': 'confirmed', 'x_capacity_m3': 32.0,
            'x_picking_type_id': cls.picking_type.id,
        })
        cls.clients_truck = Vehicle.create({
            'name': 'WS-1', 'client_id': cls.customer.id, 'state': 'confirmed',
        })
        cls.tanker_group.vehicle_ids = [(4, cls.spare.id)]
        cls.no_login = cls.env['hr.employee'].create({
            'name': 'Yard Hand', 'parent_id': cls.driver.parent_id.id})

    def _screen(self):
        action = self.env.ref('KSW_water_delivery.action_water_tankers')
        Vehicle = self.env['ksw.fleet.vehicle'].with_user(self.dispatcher_user)
        return Vehicle.with_context(**dict(eval(action.context))), eval(action.domain)

    def test_the_screen_loads_for_a_dispatcher(self):
        """What the list actually reads, including the two pickers' labels."""
        Vehicle, domain = self._screen()
        result = Vehicle.web_search_read(domain, {
            'name': {}, 'vehicle_type': {}, 'plate_number': {},
            'driver_id': {'fields': {'display_name': {}}},
            'x_picking_type_id': {'fields': {'display_name': {}}},
            'x_capacity_m3': {},
        })
        ids = [r['id'] for r in result['records']]
        self.assertIn(self.vehicle.id, ids)
        self.assertNotIn(self.clients_truck.id, ids,
                         "a workshop client's vehicle is not one of our tankers")

    def test_the_pickers_work_for_a_dispatcher(self):
        employees = self.env['hr.employee'].with_user(self.dispatcher_user).name_search('Driver')
        self.assertTrue(employees)
        types = self.env['stock.picking.type'].with_user(self.dispatcher_user).name_search(
            '', [('x_is_water_delivery', '=', True)])
        self.assertTrue(types)

    def test_the_driver_changes_in_custody_not_here(self):
        """Who drives a vehicle is Vehicle Custody's (Dec 2026): refused from
        this screen for a supervisor and an administrator alike; the custody
        handover writes it as superuser."""
        Vehicle, _domain = self._screen()
        with self.assertRaisesRegex(UserError, 'Vehicle Custody'):
            Vehicle.browse(self.spare.id).write({'driver_id': self.driver.id})
        admin = self.env['res.users'].create({
            'name': 'Water Admin', 'login': 'water-admin-assign@ksw.test',
            'group_ids': [(6, 0, [
                self.env.ref('KSW_water_delivery.group_water_dispatcher').id,
                self.env.ref('base.group_system').id])],
        })
        action = self.env.ref('KSW_water_delivery.action_water_tankers')
        with self.assertRaisesRegex(UserError, 'Vehicle Custody'):
            self.env['ksw.fleet.vehicle'].with_user(admin).with_context(
                **dict(eval(action.context))).browse(self.spare.id).write(
                {'driver_id': self.driver.id})
        self.spare.sudo().with_context(**dict(eval(action.context))).write(
            {'driver_id': self.driver.id})
        self.assertEqual(self.spare.driver_id, self.driver)

    def test_outside_this_screen_nothing_is_moved(self):
        """In Workshop, 'default driver' is information; HR may put one name
        on several vehicles and this must not undo it."""
        self.spare.write({'driver_id': self.driver.id})
        self.assertEqual(self.vehicle.driver_id, self.driver)

    def test_a_dispatcher_changes_only_dispatch_fields(self):
        Vehicle, _domain = self._screen()
        tanker = Vehicle.browse(self.spare.id)
        tanker.write({'x_capacity_m3': 30.0, 'x_picking_type_id': self.picking_type.id})
        self.assertEqual(self.spare.x_capacity_m3, 30.0)
        with self.assertRaisesRegex(UserError, 'only change the clients'):
            tanker.write({'plate_number': 'HACK 1'})
        with self.assertRaisesRegex(UserError, 'only change the clients'):
            self.env['ksw.fleet.vehicle'].with_user(self.dispatcher_user).browse(
                self.spare.id).write({'driver_id': self.driver.id})

    def test_a_driver_cannot_assign_tankers(self):
        with self.assertRaises(Exception):
            self.spare.with_user(self.driver_user).write({'driver_id': self.driver.id})


@tagged('post_install', '-at_install')
class TestAssistantSetsTankers(OfflineCaptureCommon):
    """A supervisor's Manager Assistant keeps his drivers' tankers: clients,
    branch, trip volume (KSWCO, Dec 2026: the assistant reached no driver, they
    report to the supervisor). Scope on Tankers only, never the supervisor's
    decisions; the driver itself changes in Vehicle Custody."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        supervisor = cls.dispatcher_user.employee_id
        cls.assistant = cls.env['res.users'].create({
            'name': 'Dispatch Assistant', 'login': 'dispatch-assistant@ksw.test',
            'group_ids': [(6, 0, [
                cls.env.ref('KSW_water_delivery.group_water_dispatcher').id,
                cls.env.ref('KSW_base_security.group_manager_assistant').id,
            ])],
        })
        assistant_employee = cls.env['hr.employee'].create({
            'name': 'Dispatch Assistant', 'user_id': cls.assistant.id,
            'parent_id': supervisor.id,
        })
        cls.tanker_group.supervisor_ids = [(4, assistant_employee.id)]

    def _screen(self, user):
        action = self.env.ref('KSW_water_delivery.action_water_tankers')
        return self.env['ksw.fleet.vehicle'].with_user(user).with_context(
            **dict(eval(action.context)))

    def test_the_assistant_keeps_his_supervisors_tankers(self):
        tanker = self._screen(self.assistant).browse(self.vehicle.id)
        tanker.write({
            'x_driver_client_ids': [(6, 0, self.customer.ids)],
            'x_capacity_m3': 30.0, 'x_picking_type_id': self.picking_type.id,
        })
        self.assertEqual(self.driver.sudo().x_water_client_ids, self.customer)
        self.assertEqual(self.vehicle.x_capacity_m3, 30.0)

    def test_without_the_role_the_team_is_his_own(self):
        self.assistant.group_ids = [(3, self.env.ref('KSW_base_security.group_manager_assistant').id)]
        with self.assertRaisesRegex(UserError, 'not in your team'):
            self._screen(self.assistant).browse(self.vehicle.id).write(
                {'x_driver_client_ids': [(6, 0, self.customer.ids)]})

    def test_the_assistant_does_not_change_the_driver(self):
        with self.assertRaisesRegex(UserError, 'Vehicle Custody'):
            self._screen(self.assistant).browse(self.vehicle.id).write({'driver_id': False})

    def test_the_assistant_reads_the_supervisors_deliveries(self):
        """Reversed 2026-12-22 (user): deliveries are reviewed by the
        supervisor and his assistant, so the assistant reads the notes too."""
        note = self.env['ksw.water.delivery.wizard'].with_user(self.driver_user).create(
            self._wizard_vals(self.driver_user, vehicle_id=self.vehicle.id))
        note.action_confirm()
        notes = self.env['stock.picking'].with_user(self.assistant).search(
            [('x_is_water_delivery', '=', True)])
        self.assertIn(note.picking_id, notes)
