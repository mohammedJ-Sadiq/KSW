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


@tagged('post_install', '-at_install')
class TestOnlyTheSupervisorAndHisAssistantReview(WaterDeliveryCommon):
    """KSWCO 2026-12-22: a held AD58 delivery was pushed and emailed to the GM
    and to the supervisor's own manager, and not to his assistant. Driver ->
    supervisor -> his manager (also a Supervisor) -> GM: only the supervisor
    and his assistant review it; the others still read it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sup_group = cls.env.ref('KSW_water_delivery.group_water_dispatcher')

        def user(login, *groups):
            return cls.env['res.users'].create({
                'name': login, 'login': '%s@ksw.test' % login,
                'group_ids': [(6, 0, [g.id for g in groups])]})
        cls.gm_user = user('rv-gm', cls.env.ref('KSW_water_delivery.group_water_gm'))
        cls.upper_user = user('rv-upper', sup_group)
        cls.sup_user = user('rv-sup', sup_group)
        cls.assistant = user('rv-assistant', sup_group,
                             cls.env.ref('KSW_base_security.group_manager_assistant'))
        Employee = cls.env['hr.employee']
        gm = Employee.create({'name': 'RV GM', 'user_id': cls.gm_user.id})
        upper = Employee.create({'name': 'RV Upper', 'user_id': cls.upper_user.id, 'parent_id': gm.id})
        sup = Employee.create({'name': 'RV Sup', 'user_id': cls.sup_user.id, 'parent_id': upper.id})
        Employee.create({'name': 'RV Assistant', 'user_id': cls.assistant.id, 'parent_id': sup.id})
        cls.driver.parent_id = sup

    def _held(self, uuid='rv-cap-1'):
        return self.env['ksw.water.capture'].sudo().create({
            'uuid': uuid, 'driver_id': self.driver.id, 'partner_id': self.customer.id,
            'product_id': self.water.id, 'entered_qty': 1, 'state': 'held',
            'hold_reason': 'Off the route', 'review_note': 'Not delivered',
            'captured_at': '2026-12-15 08:00:00'})

    def _pending(self, user, model='ksw.water.capture'):
        return self.env[model].with_user(user).search(PENDING)

    def test_a_held_delivery_waits_only_on_the_supervisor_and_his_assistant(self):
        capture = self._held()
        self.assertIn(capture, self._pending(self.sup_user))
        self.assertIn(capture, self._pending(self.assistant))
        self.assertNotIn(capture, self._pending(self.upper_user))
        self.assertNotIn(capture, self._pending(self.gm_user))
        # They still read it.
        self.assertTrue(capture.with_user(self.upper_user).read(['state']))
        self.assertTrue(capture.with_user(self.gm_user).read(['state']))

    def test_the_manager_above_cannot_decide_it(self):
        capture = self._held()
        with self.assertRaises(UserError):
            capture.with_user(self.upper_user).action_reject()
        self.assertEqual(capture.state, 'held')
        self.assertFalse(capture.with_user(self.upper_user)._ksw_todo_actions())

    def test_the_assistant_decides_it_and_it_leaves_both_lists(self):
        capture = self._held()
        capture.with_user(self.assistant).action_reject()
        self.assertEqual(capture.state, 'rejected')
        self.assertEqual(capture.reviewed_by, self.assistant)
        self.assertNotIn(capture, self._pending(self.sup_user))
        self.assertNotIn(capture, self._pending(self.assistant))

    def test_the_push_reaches_only_the_supervisor_and_his_assistant(self):
        source = self.env.ref('KSW_backend_theme.inbox_water_captures')
        if 'x_push_arrivals' not in source._fields:
            self.skipTest('KSW_mobile_ui not installed')
        Seen = self.env['ksw.push.seen']
        for user in (self.sup_user, self.assistant, self.upper_user, self.gm_user):
            Seen._push_arrivals_for(user, source)       # first pass records what is there
        capture = self._held('rv-cap-push')
        before = self.env['mail.message'].search([]).ids
        for user in (self.sup_user, self.assistant, self.upper_user, self.gm_user):
            Seen._push_arrivals_for(user, source)
        told = self.env['mail.message'].search([
            ('id', 'not in', before), ('model', '=', capture._name), ('res_id', '=', capture.id)]).partner_ids
        self.assertEqual(told, (self.sup_user | self.assistant).partner_id)

    def test_a_client_location_waits_only_on_the_supervisor_and_his_assistant(self):
        self.env['res.partner'].sudo()._water_receive_pins([{
            'uuid': 'rv-loc-1', 'partner_id': self.customer.id, 'latitude': HERE[0], 'longitude': HERE[1],
            'accuracy': 12.0, 'captured_at': '2026-12-15 08:00:00', 'app_version': '1.0.7'}], self.driver)
        Request = 'ksw.water.location.request'
        request = self.env[Request].sudo().search([('uuid', '=', 'rv-loc-1')])
        self.assertIn(request, self._pending(self.sup_user, Request))
        self.assertIn(request, self._pending(self.assistant, Request))
        self.assertNotIn(request, self._pending(self.upper_user, Request))
        self.assertNotIn(request, self._pending(self.gm_user, Request))
        with self.assertRaises(UserError):
            request.with_user(self.upper_user).action_approve()
