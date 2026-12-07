from datetime import date, timedelta

from odoo.tests import tagged

from odoo.addons.KSW_vehicle_custody.tests.test_vehicle_custody import TestVehicleCustody


@tagged('post_install', '-at_install')
class TestSparePartsDeduction(TestVehicleCustody):
    """A trailer's misuse, valued by Accounting, becomes a draft spare parts
    deduction for the driver who handed it over; an Isuzu's does not."""

    def test_misuse_on_a_trailer_drafts_a_spare_parts_deduction(self):
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        self._receive(receipt, misuse='Tyres cut')
        inspection = receipt.x_inspection_id
        self._values(inspection, values={'Body': 900})
        inspection = inspection.sudo()
        deduction = inspection.deduction_id
        self.assertEqual((inspection.charge_kind, deduction.employee_id, deduction.amount, deduction.state),
                         ('deduction', self.trailer_driver, 900, 'draft'))
        self.assertEqual(deduction.type_id, self.env.ref('KSW_vehicle_custody_deduction.type_spare_parts'))
        self.assertIn(inspection.name, deduction.reason)

    def test_isuzu_damage_drafts_no_deduction(self):
        request, receipt = self._release('holding')
        self._receive(receipt)
        inspection = receipt.x_inspection_id
        self._values(inspection, values={inspection.line_ids[0].name: 300})
        self.assertEqual(inspection.charge_kind, 'clearance')
        self.assertFalse(inspection.deduction_id)


# Reuse the custody fixtures only: the inherited custody tests run in their
# own module.
for _name in [n for n in dir(TestVehicleCustody) if n.startswith('test_')]:
    if _name not in TestSparePartsDeduction.__dict__:
        setattr(TestSparePartsDeduction, _name, None)
