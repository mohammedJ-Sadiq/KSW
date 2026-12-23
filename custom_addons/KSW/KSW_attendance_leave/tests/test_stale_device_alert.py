# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestStaleDeviceAlert(TransactionCase):
    """A device that stops syncing is announced once to the Settings
    administrators. It crashed on res.groups.users (gone in Odoo 19) every 30
    minutes, so the Workshop device was off for three days (20 to 23 Dec 2026)
    without anyone being told."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Device = cls.env['biometric.device.details']
        cls.Device.search([]).write({'auto_download': False})
        cls.device = cls.Device.create({
            'name': 'Stale Test Device', 'device_ip': '192.0.2.77', 'port_number': 4370,
            'auto_download': True,
            'last_download_time': fields.Datetime.now() - timedelta(days=3)})
        cls.admin = new_test_user(
            cls.env, login='stale_admin', email='stale_admin@example.com',
            groups='base.group_user,base.group_system')
        cls.clerk = new_test_user(
            cls.env, login='stale_clerk', email='stale_clerk@example.com',
            groups='base.group_user')
        (cls.admin + cls.clerk).write({'notification_type': 'inbox'})

    def _alerts(self):
        return self.env['mail.message'].sudo().search([
            ('model', '=', 'biometric.device.details'), ('res_id', '=', self.device.id)])

    def test_administrators_are_told_in_odoo(self):
        mails = self.env['mail.mail'].sudo().search_count([])
        self.Device.cron_check_stale_devices()
        alert = self._alerts()
        self.assertEqual(len(alert), 1)
        self.assertIn('Stale Test Device', alert.subject)
        self.assertIn('192.0.2.77', alert.body)
        told = alert.notification_ids.filtered(lambda n: n.notification_type == 'inbox')
        self.assertIn(self.admin.partner_id, told.res_partner_id)
        self.assertNotIn(self.clerk.partner_id, alert.notification_ids.res_partner_id)
        self.assertTrue(self.device.x_stale_alert_sent)
        by_email = alert.notification_ids.filtered(lambda n: n.notification_type == 'email')
        if not by_email:
            self.assertEqual(self.env['mail.mail'].sudo().search_count([]), mails)

    def test_an_administrator_through_another_role_is_told(self):
        role = self.env['res.groups'].create({
            'name': 'Stale Test Role',
            'implied_ids': [(4, self.env.ref('base.group_system').id)]})
        user = new_test_user(
            self.env, login='stale_role', email='stale_role@example.com',
            groups='base.group_user')
        user.write({'group_ids': [(4, role.id)]})
        self.Device.cron_check_stale_devices()
        self.assertIn(user.partner_id, self._alerts().notification_ids.res_partner_id)

    def test_one_alert_per_outage(self):
        self.Device.cron_check_stale_devices()
        self.Device.cron_check_stale_devices()
        self.assertEqual(len(self._alerts()), 1)
        self.device.last_download_time = fields.Datetime.now()
        self.Device.cron_check_stale_devices()
        self.assertFalse(self.device.x_stale_alert_sent)
        self.device.last_download_time = fields.Datetime.now() - timedelta(hours=2)
        self.Device.cron_check_stale_devices()
        self.assertEqual(len(self._alerts()), 2)

    def test_a_working_device_alerts_nobody(self):
        self.device.last_download_time = fields.Datetime.now() - timedelta(minutes=30)
        self.Device.cron_check_stale_devices()
        self.assertFalse(self._alerts())
        self.assertFalse(self.device.x_stale_alert_sent)
