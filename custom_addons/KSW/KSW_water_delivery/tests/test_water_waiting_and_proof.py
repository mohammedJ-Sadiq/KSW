"""Water Delivery revision (Dec 2026): the supervisor's and dispatcher's work
reaches Home, and an issued note's proof of delivery no longer moves."""
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_water_delivery import HERE, WaterDeliveryCommon

PENDING = [('x_is_pending_my_action', '=', True)]


@tagged('post_install', '-at_install')
class TestWaterWaitingAndProof(WaterDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.supervisor_user = cls.env['res.users'].create({
            'name': 'Wait Supervisor', 'login': 'wait-sup@ksw.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_water_delivery.group_water_dispatcher').id])]})
        cls.supervisor = cls.env['hr.employee'].create({'name': 'Wait Supervisor',
                                                        'user_id': cls.supervisor_user.id})
        cls.driver.parent_id = cls.supervisor
        cls.billing_user = cls.env['res.users'].create({
            'name': 'Wait Billing', 'login': 'wait-bill@ksw.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_water_delivery.group_water_billing').id])]})

    def test_a_client_location_waits_on_the_supervisor_until_decided(self):
        self.env['res.partner'].sudo()._water_receive_pins([{
            'uuid': 'wait-loc-1', 'partner_id': self.customer.id, 'latitude': HERE[0], 'longitude': HERE[1],
            'accuracy': 12.0, 'captured_at': '2026-12-15 08:00:00', 'app_version': '1.0.7'}], self.driver)
        Request = self.env['ksw.water.location.request']
        request = Request.sudo().search([('uuid', '=', 'wait-loc-1')])
        self.assertIn(request, Request.with_user(self.supervisor_user).search(PENDING))
        request.with_user(self.supervisor_user).action_approve()
        self.assertNotIn(request, Request.with_user(self.supervisor_user).search(PENDING))

    def test_a_held_delivery_waits_on_the_supervisor(self):
        Capture = self.env['ksw.water.capture']
        capture = Capture.sudo().create({
            'uuid': 'wait-cap-1', 'driver_id': self.driver.id, 'partner_id': self.customer.id,
            'product_id': self.water.id, 'entered_qty': 1, 'state': 'held', 'hold_reason': 'Off the route',
            'captured_at': '2026-12-15 08:00:00'})
        self.assertIn(capture, Capture.with_user(self.supervisor_user).search(PENDING))
        self.assertNotIn(capture, Capture.with_user(self.driver_user).search(PENDING))
        capture.sudo().state = 'rejected'
        self.assertNotIn(capture, Capture.with_user(self.supervisor_user).search(PENDING))

    def test_an_issued_note_keeps_its_proof(self):
        wizard = self._issue_note()
        note = wizard.picking_id
        self.assertEqual(note.state, 'done')
        Picking = self.env['stock.picking']
        with self.assertRaises(UserError):
            Picking.with_user(self.billing_user).browse(note.id).write({'x_signed_by': 'Someone else'})
        with self.assertRaises(UserError):
            Picking.with_user(self.supervisor_user).browse(note.id).write({'x_entered_qty': 99})
        admin = self.env.ref('base.user_admin')
        Picking.with_user(admin).browse(note.id).write({'x_signed_by': 'Corrected by admin'})
        self.assertEqual(note.x_signed_by, 'Corrected by admin')
