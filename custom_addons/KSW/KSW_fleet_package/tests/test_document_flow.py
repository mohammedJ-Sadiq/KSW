from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDocumentFlow(TransactionCase):
    """Related documents (Dec 2026): each document lists the others of its event."""

    def test_linked_documents_show_each_other(self):
        employee = self.env['hr.employee'].create({'name': 'Flow Driver'})
        vehicle = self.env['ksw.fleet.vehicle'].create({'name': 'FLOW-1', 'vehicle_type': 'isuzu'})
        # Imported history skips the tanker scope check; the links are what is tested.
        Request = self.env['ksw.workshop.request'].sudo().with_context(tracking_disable=True)
        repair = Request.create({'vehicle_type': 'isuzu', 'vehicle_id': vehicle.id,
                                 'driver_id': employee.id, 'employee_id': employee.id, 'description': 'Gearbox', 'x_imported': True})
        other = self.env['ksw.fleet.vehicle'].create({'name': 'FLOW-2', 'vehicle_type': 'isuzu'})
        cover = Request.create({'vehicle_type': 'isuzu', 'vehicle_id': other.id, 'driver_id': employee.id, 'employee_id': employee.id,
                                'description': 'Replacement while FLOW-1 is repaired',
                                'x_repair_request_id': repair.id, 'x_imported': True})
        unrelated = Request.create({'vehicle_type': 'isuzu', 'vehicle_id': other.id, 'driver_id': employee.id, 'employee_id': employee.id,
                                    'description': 'Oil', 'x_imported': True})
        self.assertIn(cover.name, repair.x_flow_html)
        self.assertIn(repair.name, cover.x_flow_html)
        self.assertEqual(repair.x_flow_count, 1)
        self.assertFalse(unrelated.x_flow_html)
        self.assertIn('/odoo/ksw.workshop.request/%d' % cover.id, repair.x_flow_html)
