from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDefaultDriverFollowsCustody(TransactionCase):

    def test_default_driver_moves_with_the_custody(self):
        Vehicle, Employee = self.env['ksw.fleet.vehicle'], self.env['hr.employee']
        asim, other = Employee.create({'name': 'DD Asim'}), Employee.create({'name': 'DD Other'})
        t1 = Vehicle.create({'name': 'DD-T1', 'vehicle_type': 'trailer'})
        t2 = Vehicle.create({'name': 'DD-T2', 'vehicle_type': 'trailer'})
        t1._ksw_set_custodian(asim)
        t1.driver_id = asim                      # what a done handover form writes
        t1._ksw_set_custodian(Employee.browse())  # Asim moves on
        t2._ksw_set_custodian(asim)
        self.assertFalse(t1.driver_id)
        t2.driver_id = asim
        t2._ksw_set_custodian(other)
        self.assertEqual(t2.driver_id, other)

    def test_a_default_driver_set_apart_stays(self):
        Vehicle, Employee = self.env['ksw.fleet.vehicle'], self.env['hr.employee']
        holder, water = Employee.create({'name': 'DD Holder'}), Employee.create({'name': 'DD Water'})
        isuzu = Vehicle.create({'name': 'DD-IS1', 'vehicle_type': 'isuzu', 'driver_id': water.id})
        isuzu._ksw_set_custodian(holder)
        self.assertEqual(isuzu.driver_id, water)
