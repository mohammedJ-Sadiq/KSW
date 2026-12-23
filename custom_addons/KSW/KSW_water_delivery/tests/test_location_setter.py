"""The Location Setter: one person surveys client sites instead of every driver.

Nabiya (Dec 2026) could not train and sign up each driver just to get its
clients located. The guarded properties: a Location Setter sends pins for any
priced client and issues nothing; his pins reach the same supervisor approval
as a driver's but are announced once a day, not one email each; a supervisor
can approve several at once; and a driver's pin still emails at once, because
the driver is waiting at the gate.
"""
import json

from odoo.tests import HttpCase, tagged

from ..models.res_partner import is_location_setter
from .test_water_delivery import HERE, WaterDeliveryCommon


def _pin(ref, partner):
    return {
        'uuid': 'setter-%s' % ref, 'partner_id': partner.id,
        'latitude': HERE[0], 'longitude': HERE[1], 'accuracy': 12.0,
        'captured_at': '2026-12-21 08:00:00', 'app_version': '2.1.0',
    }


@tagged('post_install', '-at_install')
class TestLocationSetter(WaterDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.picking_type.x_location_rule = 'enforce'
        cls.supervisor_user = cls.env['res.users'].create({
            'name': 'Survey Supervisor', 'login': 'survey-sup@ksw.test',
            'email': 'survey-sup@ksw.test',
            'group_ids': [(6, 0, [
                cls.env.ref('KSW_water_delivery.group_water_dispatcher').id])],
        })
        cls.supervisor = cls.env['hr.employee'].create({
            'name': 'Survey Supervisor', 'user_id': cls.supervisor_user.id,
            'work_email': 'survey-sup@ksw.test'})
        cls.setter_user = cls.env['res.users'].create({
            'name': 'Location Setter', 'login': 'setter@ksw.test',
            'group_ids': [(6, 0, [
                cls.env.ref('KSW_water_delivery.group_water_location_setter').id])],
        })
        cls.setter = cls.env['hr.employee'].create({
            'name': 'Location Setter', 'user_id': cls.setter_user.id,
            'parent_id': cls.supervisor.id})
        cls.driver.parent_id = cls.supervisor
        cls.Partner = cls.env['res.partner'].sudo()
        cls.Request = cls.env['ksw.water.location.request'].sudo()

    def _told(self):
        """The supervisor's notifications about client locations."""
        return self.env['mail.message'].sudo().search([
            ('model', '=', 'ksw.water.location.request'),
            ('message_type', '=', 'user_notification'),
            ('notification_ids.res_partner_id', '=', self.supervisor_user.partner_id.id)])

    def test_a_setter_is_not_a_driver_and_a_driver_with_both_stays_one(self):
        self.assertTrue(is_location_setter(self.setter_user))
        self.assertFalse(is_location_setter(self.driver_user))
        self.driver_user.group_ids = [(4, self.env.ref(
            'KSW_water_delivery.group_water_location_setter').id)]
        self.assertFalse(is_location_setter(self.driver_user))

    def test_a_setter_pin_waits_for_the_supervisor_without_a_message_each(self):
        result = self.Partner._water_receive_pins([_pin('a', self.customer)], self.setter)
        self.assertEqual(result[0]['status'], 'pending')
        request = self.Request.search([('uuid', '=', 'setter-a')])
        self.assertEqual(request.source, 'survey')
        self.assertFalse(self._told())
        self.assertTrue(request.with_user(self.supervisor_user).x_is_pending_my_action)

    def test_a_setter_may_pin_a_client_of_any_branch(self):
        """He goes round the sites for the branch; a client listed under
        another branch is still a client he may be standing at."""
        result = self.Partner._water_receive_pins(
            [_pin('b', self.other_branch_customer)], self.setter)
        self.assertEqual(result[0]['status'], 'pending')

    def test_a_driver_pin_is_still_announced_at_once(self):
        self.Partner._water_receive_pins([_pin('d', self.customer)], self.driver)
        request = self.Request.search([('uuid', '=', 'setter-d')])
        self.assertEqual(request.source, 'driver')
        self.assertEqual(len(self._told()), 1)

    def test_the_daily_survey_message_is_one_and_never_repeats(self):
        self.Partner._water_receive_pins(
            [_pin('1', self.customer), _pin('2', self.multi_customer)], self.setter)
        self.Request._cron_survey_digest()
        told = self._told()
        self.assertEqual(len(told), 1)
        self.assertIn(self.customer.display_name, told.body)
        self.assertIn(self.multi_customer.display_name, told.body)
        self.assertTrue(all(self.Request.search(
            [('uuid', 'in', ['setter-1', 'setter-2'])]).mapped('digest_sent')))

        self.Request._cron_survey_digest()
        self.assertEqual(len(self._told()), 1)

    def test_the_supervisor_approves_several_at_once(self):
        self.Partner._water_receive_pins(
            [_pin('x', self.customer), _pin('y', self.multi_customer)], self.setter)
        requests = self.env['ksw.water.location.request'].with_user(
            self.supervisor_user).search([('uuid', 'in', ['setter-x', 'setter-y'])])
        self.assertEqual(len(requests), 2)
        requests.action_approve()
        self.assertEqual(set(requests.mapped('state')), {'approved'})
        self.assertTrue(self.customer.partner_latitude)
        self.assertTrue(self.multi_customer.partner_latitude)

    def test_the_setter_opens_the_phone_app(self):
        action = self.env.ref('KSW_water_delivery.action_water_delivery_home').with_user(
            self.setter_user).run()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertEqual(action['url'], '/water/')


@tagged('post_install', '-at_install')
class TestLocationSetterApp(HttpCase):
    """The routes his phone calls, over HTTP: auth is the point."""

    def setUp(self):
        super().setUp()
        self.setter_user = self.env['res.users'].create({
            'name': 'App Setter', 'login': 'app.setter@ksw.test',
            'password': 'app.setter@ksw.test',
            'group_ids': [(6, 0, [
                self.env.ref('KSW_water_delivery.group_water_location_setter').id])],
        })
        self.env['hr.employee'].create({
            'name': 'App Setter', 'user_id': self.setter_user.id})
        self.authenticate('app.setter@ksw.test', 'app.setter@ksw.test')

    def _rpc(self, route, params=None):
        return self.url_open(route, data=json.dumps({
            'jsonrpc': '2.0', 'method': 'call', 'params': params or {},
        }), headers={'Content-Type': 'application/json'}).json()

    def test_the_reference_is_a_survey_with_no_tanker_and_no_products(self):
        result = self._rpc('/water/reference').get('result')
        self.assertTrue(result)
        self.assertEqual(result['role'], 'setter')
        self.assertIsNone(result['vehicle'])
        self.assertEqual(result['dispatches'], [])
        rated = self.env['ksw.water.pricing'].sudo()._rated_partner_ids()
        self.assertEqual(len(result['clients']), len(rated))
        for client in result['clients'][:5]:
            self.assertEqual(client['products'], [])
            self.assertIn('location_pending', client)

    def test_he_cannot_send_a_delivery(self):
        payload = self._rpc('/water/sync', {'captures': []})
        self.assertIn('error', payload)

    def test_he_can_send_a_pin(self):
        payload = self._rpc('/water/pin', {'pins': []})
        self.assertEqual(payload.get('result'), {'results': []})
