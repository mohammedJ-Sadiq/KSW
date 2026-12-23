from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDefaultDriverFollowsCustody(TransactionCase):
    """The usual driver (driver_id, what Water Delivery > Fleet Management and
    the reports read) is the custodian, set by Vehicle Custody only (Dec 2026).
    KSWCO: 159 vehicles seeded from the BAS/department lists had a custodian
    and no driver, because custody moved driver_id only when it already matched."""

    def test_default_driver_moves_with_the_custody(self):
        Vehicle, Employee = self.env['ksw.fleet.vehicle'], self.env['hr.employee']
        asim, other = Employee.create({'name': 'DD Asim'}), Employee.create({'name': 'DD Other'})
        t1 = Vehicle.create({'name': 'DD-T1', 'vehicle_type': 'trailer'})
        t2 = Vehicle.create({'name': 'DD-T2', 'vehicle_type': 'trailer'})
        t1._ksw_set_custodian(asim)
        self.assertEqual(t1.driver_id, asim)
        t1._ksw_set_custodian(Employee.browse())  # Asim moves on
        t2._ksw_set_custodian(asim)
        self.assertFalse(t1.driver_id)
        self.assertEqual(t2.driver_id, asim)
        t2._ksw_set_custodian(other)
        self.assertEqual(t2.driver_id, other)

    def test_a_seeded_custodian_with_no_driver_gets_one(self):
        Vehicle, Employee = self.env['ksw.fleet.vehicle'], self.env['hr.employee']
        holder, water = Employee.create({'name': 'DD Holder'}), Employee.create({'name': 'DD Water'})
        isuzu = Vehicle.create({'name': 'DD-IS1', 'vehicle_type': 'isuzu'})
        isuzu._ksw_set_custodian(holder)
        self.assertEqual(isuzu.driver_id, holder)
        isuzu._ksw_set_custodian(water)
        self.assertEqual(isuzu.driver_id, water)

    def test_the_driver_is_not_set_outside_custody(self):
        Vehicle, Employee = self.env['ksw.fleet.vehicle'], self.env['hr.employee']
        holder, other = Employee.create({'name': 'DD Holder'}), Employee.create({'name': 'DD Other'})
        vehicle = Vehicle.create({'name': 'DD-T3', 'vehicle_type': 'trailer'})
        vehicle._ksw_set_custodian(holder)
        hr_user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'DD HR', 'login': 'dd_hr',
            'group_ids': [(6, 0, [self.env.ref('hr.group_hr_user').id])]})
        with self.assertRaisesRegex(UserError, 'Vehicle Custody'):
            vehicle.with_user(hr_user).write({'driver_id': other.id})
        # Saving the form with the driver unchanged is not a change.
        vehicle.with_user(hr_user).write({'driver_id': holder.id})
        self.assertEqual(vehicle.driver_id, holder)
