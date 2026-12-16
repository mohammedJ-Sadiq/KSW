from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged

PENDING = [('x_is_pending_my_action', '=', True)]


@tagged('post_install', '-at_install')
class TestVehiclesWaiting(TransactionCase):
    """Dec 2026: an own Isuzu or trailer nobody answers for waits on its
    department's supervisors; a vehicle held more than 14 days waits on the GM."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.env['hr.department'].create({'name': 'VW Alpha', 'x_fleet_holder': True})
        cls.other = cls.env['hr.department'].create({'name': 'VW Bravo', 'x_fleet_holder': True})
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, group, departments=()):
            user = Users.create({'name': login, 'login': login,
                                 'group_ids': [(6, 0, [cls.env.ref(group).id])],
                                 'x_fleet_department_ids': [(6, 0, [d.id for d in departments])]})
            cls.env['hr.employee'].create({'name': login, 'user_id': user.id})
            return user

        cls.supervisor = _user('vw_sup', 'KSW_fleet_allocation.group_fleet_allocation_user', [cls.dept])
        cls.outsider = _user('vw_out', 'KSW_fleet_allocation.group_fleet_allocation_user', [cls.other])
        cls.gm = _user('vw_gm', 'KSW_fleet_allocation.group_fleet_allocation_gm')
        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.truck = Vehicle.create({'name': 'VW-IS1', 'vehicle_type': 'isuzu', 'x_department_id': cls.dept.id,
                                    'client_id': cls.env.company.partner_id.id})

    def test_a_vehicle_nobody_answers_for_waits_on_its_supervisors(self):
        Vehicle = self.env['ksw.fleet.vehicle']
        self.assertFalse(self.truck.x_custodian_id)
        self.assertIn(self.truck, Vehicle.with_user(self.supervisor).search(PENDING))
        self.assertNotIn(self.truck, Vehicle.with_user(self.outsider).search(PENDING))
        driver = self.env['hr.employee'].create({'name': 'VW Driver', 'department_id': self.dept.id})
        self.truck._ksw_set_custodian(driver)
        self.assertNotIn(self.truck, Vehicle.with_user(self.supervisor).search(PENDING))

    def test_a_vehicle_held_more_than_14_days_waits_on_the_gm(self):
        Vehicle = self.env['ksw.fleet.vehicle']
        held = Vehicle.create({'name': 'VW-IS2', 'vehicle_type': 'isuzu',
                               'client_id': self.env.company.partner_id.id})
        # Normally set by the GM's decision; the flow's own context, as the allocation code does.
        held.sudo().with_context(ksw_fleet_allocation=True).write({'x_allocation_state': 'holding'})
        move = self.env['ksw.fleet.move'].sudo().create({
            'vehicle_id': held.id, 'kind': 'holding', 'state': 'done',
            'date': fields.Datetime.now() - timedelta(days=3)})
        self.assertNotIn(held, Vehicle.with_user(self.gm).search(PENDING))
        move.date = fields.Datetime.now() - timedelta(days=20)
        self.env.invalidate_all()
        self.assertIn(held, Vehicle.with_user(self.gm).search(PENDING))
        self.assertEqual(held.x_holding_days, 20)
        self.assertNotIn(held, Vehicle.with_user(self.supervisor).search(PENDING))
