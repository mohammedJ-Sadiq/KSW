import importlib.util
from pathlib import Path

from odoo.exceptions import UserError
from odoo.addons.KSW_base_security.tests.common import ksw_make_default_gm
from odoo.tests import TransactionCase, tagged


def _migration(version, script):
    path = Path(__file__).parents[1] / 'migrations' / version / script
    spec = importlib.util.spec_from_file_location('ksw_fa_mig_%s' % version.replace('.', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestDocumentsOnlyAndStopped(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Department = cls.env['hr.department']
        cls.dept_a = Department.create({'name': 'DS Alpha', 'x_fleet_holder': True})
        cls.dept_b = Department.create({'name': 'DS Bravo', 'x_fleet_holder': True})
        cls.gm = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ds_gm', 'login': 'ds_gm',
            'group_ids': [(6, 0, [cls.env.ref('KSW_fleet_allocation.group_fleet_allocation_gm').id])]})
        cls.env['hr.employee'].create({'name': 'ds_gm', 'user_id': cls.gm.id})
        ksw_make_default_gm(cls.env, cls.gm)  # the GM of the (default) unit, not just the group
        cls.requester = cls.env['hr.employee'].create({'name': 'DS Requester'})
        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.spare = Vehicle.create({'name': 'DS-T1', 'vehicle_type': 'trailer'})
        cls.theirs = Vehicle.create({'name': 'DS-T2', 'vehicle_type': 'trailer', 'x_documents_only': True})
        cls.stopped = Vehicle.create({'name': 'DS-T3', 'vehicle_type': 'trailer', 'x_department_id': cls.dept_a.id})
        cls.stopped_at_ws = Vehicle.create({'name': 'DS-T4', 'vehicle_type': 'trailer',
                                            'x_department_id': cls.dept_a.id})
        cls.driver = cls.env['hr.employee'].create({'name': 'DS Driver'})
        cls.stopped._ksw_set_custodian(cls.driver)
        # As the Nov 2026 list script left them: stopped, still in custody.
        (cls.stopped | cls.stopped_at_ws).sudo().write({'x_is_stopped': True, 'x_stopped_since': '2026-11-25'})

    def _wizard(self, department):
        request = self.env['ksw.fleet.request'].sudo().create({
            'request_type': 'addition', 'department_id': department.id, 'reason': 'More work',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'trailer', 'quantity': 1, 'need': 'vehicle'})]})
        request.action_submit()
        return self.env['ksw.fleet.allocate.wizard'].with_user(self.gm).create(
            {'addition_line_id': request.addition_line_ids.id})

    def _available(self, department):
        return self._wizard(department).available_vehicle_ids

    def test_another_entitys_vehicle_is_never_offered(self):
        available = self._available(self.dept_b)
        self.assertIn(self.spare, available)
        self.assertNotIn(self.theirs, available)

    def test_a_fleet_vehicle_cannot_be_marked_another_entitys(self):
        with self.assertRaises(UserError):
            self.stopped_at_ws.write({'x_documents_only': True})

    def test_past_stopped_vehicles_are_at_the_workshop_without_custody(self):
        workshop_request = self.env['ksw.workshop.request'].sudo().create({
            'description': 'Engine', 'employee_id': self.requester.id, 'vehicle_id': self.stopped_at_ws.id,
            'x_imported': True})
        self.assertIn(workshop_request.state, ('new', 'in_progress'))
        _migration('19.0.1.10.0', 'end-migrate.py').migrate(self.env.cr, '19.0.1.9.0')
        self.env.invalidate_all()
        for vehicle in self.stopped | self.stopped_at_ws:
            self.assertEqual(vehicle.x_allocation_state, 'holding')
            self.assertFalse(vehicle.x_department_id)
            self.assertFalse(vehicle.x_is_stopped)
            self.assertFalse(vehicle.x_custodian_id)
            move = vehicle.x_move_ids.filtered(lambda m: m.kind == 'holding')
            self.assertEqual(move.from_department_id, self.dept_a)
        self.assertFalse(self.stopped.x_custody_ids.filtered(lambda c: not c.date_to))
        self.assertEqual(self.stopped_at_ws.x_move_ids.filtered(lambda m: m.kind == 'holding').workshop_request_id,
                         workshop_request)
        # The GM may give the first now; the second is given now too, but
        # moves only once the workshop is done.
        wizard = self._wizard(self.dept_b)
        self.assertIn(self.stopped, wizard.available_vehicle_ids)
        self.assertNotIn(self.stopped, wizard.after_checkup_vehicle_ids)
        self.assertIn(self.stopped_at_ws, wizard.after_checkup_vehicle_ids)
        # From now on, stopping keeps the vehicle in its department.
        fresh = self.env['ksw.fleet.vehicle'].create({'name': 'DS-T5', 'vehicle_type': 'trailer',
                                                      'x_department_id': self.dept_b.id})
        fresh.with_user(self.gm).action_mark_stopped()
        self.assertEqual((fresh.x_department_id, fresh.x_allocation_state), (self.dept_b, 'assigned'))
