"""A client location waiting for approval is announced to the supervisor.

Nothing can be issued for an unlocated client, so a request nobody hears about
blocks the driver at the gate. The guarded properties: the nearest Supervisor
up the driver's reporting line (within the record rule's three levels) gets one
notification, through Odoo's own mechanism so his settings apply, a resent pin
does not send a second, and a request with nobody to tell says so on its
chatter instead of failing silently.
"""
from odoo.tests import tagged

from .test_water_delivery import HERE, WaterDeliveryCommon


@tagged('post_install', '-at_install')
class TestLocationRequestNotify(WaterDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.picking_type.x_location_rule = 'enforce'
        cls.supervisor_user = cls.env['res.users'].create({
            'name': 'Field Supervisor', 'login': 'notify-sup@ksw.test',
            'email': 'notify-sup@ksw.test',
            'group_ids': [(6, 0, [
                cls.env.ref('KSW_water_delivery.group_water_dispatcher').id])],
        })
        cls.supervisor = cls.env['hr.employee'].create({
            'name': 'Field Supervisor', 'user_id': cls.supervisor_user.id,
            'work_email': 'notify-sup@ksw.test'})
        cls.Request = cls.env['ksw.water.location.request'].sudo()

    def _send(self, ref='n1'):
        return self.env['res.partner'].sudo()._water_receive_pins([{
            'uuid': 'notify-%s' % ref, 'partner_id': self.customer.id,
            'latitude': HERE[0], 'longitude': HERE[1], 'accuracy': 12.0,
            'captured_at': '2026-11-11 08:00:00', 'app_version': '1.0.7',
        }], self.driver)

    def _told(self, request=None):
        """Who was notified, of any location request (or this one)."""
        domain = [('model', '=', 'ksw.water.location.request'),
                  ('message_type', '=', 'user_notification')]
        if request:
            domain.append(('res_id', '=', request.id))
        return self.env['mail.message'].sudo().search(domain).notification_ids

    def test_the_direct_supervisor_is_notified(self):
        self.driver.parent_id = self.supervisor
        self._send()
        request = self.Request.search([('uuid', '=', 'notify-n1')])
        told = self._told(request).filtered(
            lambda n: n.res_partner_id == self.supervisor_user.partner_id)
        self.assertEqual(len(told), 1)
        self.assertIn(self.customer.display_name, told.mail_message_id.subject)
        self.assertTrue(request.message_ids.filtered(
            lambda m: 'Notified:' in (m.body or '') and 'Field Supervisor' in m.body))

    def test_his_own_setting_decides_how(self):
        """KSWCO, Dec 2026: 46 raw emails in three days that no setting stopped."""
        self.driver.parent_id = self.supervisor
        if 'ksw.notification.type' in self.env:
            kind = self.env['ksw.notification.type']._for_model('ksw.water.location.request')
            self.env['ksw.notification.preference'].create({
                'user_id': self.supervisor_user.id, 'type_id': kind.id, 'email': 'off'})
        else:
            self.supervisor_user.notification_type = 'inbox'
        before = self.env['mail.mail'].sudo().search_count([])
        self._send()
        request = self.Request.search([('uuid', '=', 'notify-n1')])
        told = self._told(request).filtered(
            lambda n: n.res_partner_id == self.supervisor_user.partner_id)
        self.assertEqual(told.notification_type, 'inbox')
        if len(self._told(request)) == 1:
            self.assertEqual(self.env['mail.mail'].sudo().search_count([]), before)

    def test_a_manager_without_the_role_is_skipped_for_the_next_one(self):
        middle = self.env['hr.employee'].create({
            'name': 'Not A Supervisor', 'work_email': 'middle@ksw.test',
            'parent_id': self.supervisor.id})
        self.driver.parent_id = middle
        self._send()
        self.assertIn(self.supervisor_user.partner_id, self._told().res_partner_id)

    def test_a_resent_pin_notifies_once(self):
        self.driver.parent_id = self.supervisor
        self._send()
        before = len(self._told())
        self._send()
        self.assertEqual(len(self._told()), before)

    def test_nobody_to_tell_is_written_on_the_request(self):
        self.driver.parent_id = False
        self._send()
        self.assertFalse(self._told())
        request = self.Request.search([('uuid', '=', 'notify-n1')])
        self.assertTrue(request.message_ids.filtered(
            lambda m: 'nobody was notified' in (m.body or '')))


@tagged('post_install', '-at_install')
class TestAssistantApprovesLocations(TestLocationRequestNotify):
    """A Supervisor who is Manager Assistant to the driver's supervisor sees
    his client locations and approves them himself, without the supervisor
    (KSWCO, Dec 2026: Ahmed Moftah for Mishal). Client locations only: that
    his delivery notes stay the supervisor's is pinned in
    TestAssistantSetsTankers."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.assistant = cls.env['res.users'].create({
            'name': 'Location Assistant', 'login': 'loc-assistant@ksw.test',
            'email': 'loc-assistant@ksw.test',
            'group_ids': [(6, 0, [
                cls.env.ref('KSW_water_delivery.group_water_dispatcher').id,
                cls.env.ref('KSW_base_security.group_manager_assistant').id,
            ])],
        })
        cls.env['hr.employee'].create({
            'name': 'Location Assistant', 'user_id': cls.assistant.id,
            'parent_id': cls.supervisor.id, 'work_email': 'loc-assistant@ksw.test'})
        cls.driver.parent_id = cls.supervisor

    def _request(self):
        self._send()
        return self.Request.search([('uuid', '=', 'notify-n1')])

    def _as(self, user):
        return self.env['ksw.water.location.request'].with_user(user)

    def test_the_assistant_sees_and_approves_it(self):
        request = self._request()
        mine = self._as(self.assistant).search([('x_is_pending_my_action', '=', True)])
        self.assertIn(request, mine)
        mine.browse(request.id).action_approve()
        self.assertEqual(request.state, 'approved')
        self.assertEqual(request.reviewed_by, self.assistant)
        self.assertAlmostEqual(self.customer.partner_latitude, HERE[0], places=6)
        self.assertNotIn(request, self._as(self.supervisor_user).search(
            [('x_is_pending_my_action', '=', True)]))

    def test_the_assistant_is_notified_with_him(self):
        self.assertEqual(self._told(self._request()).res_partner_id,
                         (self.supervisor_user | self.assistant).partner_id)

    def test_done_by_the_assistant_is_over_for_the_supervisor(self):
        """The case that filled a supervisor's mailbox: his assistant approves,
        and his own notification closes by itself."""
        if 'ksw.notification.type' not in self.env:
            self.skipTest('KSW_notifications is not installed')
        request = self._request()
        self.env.cr.flush()
        mine = self._told(request).filtered(
            lambda n: n.res_partner_id == self.supervisor_user.partner_id)
        self.assertEqual(mine.notification_type, 'inbox', 'Water starts on the daily summary')
        self.assertTrue(mine.x_ksw_waiting)
        self.assertFalse(mine.is_read)
        self._as(self.assistant).browse(request.id).action_approve()
        self.env.cr.flush()
        self.assertTrue(mine.is_read)

    def test_without_the_assistant_role_he_sees_nothing(self):
        self.assistant.group_ids = [
            (3, self.env.ref('KSW_base_security.group_manager_assistant').id)]
        request = self._request()
        self.assertNotIn(request, self._as(self.assistant).search([]))
        self.assertNotIn(self.assistant.partner_id, self._told(request).res_partner_id)

    def test_another_supervisors_assistant_sees_nothing(self):
        other = self.env['hr.employee'].create({'name': 'Other Supervisor'})
        # Both halves of the automatic link: his manager and his time-off
        # approver (kept when the new manager has no login).
        self.assistant.employee_id.write({'parent_id': other.id, 'leave_manager_id': False})
        self.env.invalidate_all()
        self.env.registry.clear_cache()
        request = self._request()
        self.assertNotIn(request, self._as(self.assistant).search([]))

