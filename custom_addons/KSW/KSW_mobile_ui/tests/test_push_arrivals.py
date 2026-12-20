from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPushArrivals(TransactionCase):
    """A flagged Waiting-for-you list notifies a person with a phone registered
    for push once per new item; the first pass only records what is there."""

    def test_baseline_then_one_notification_per_new_item(self):
        user = new_test_user(self.env, login='ksw_push_user', password='ksw_push_userPw1!',
                             groups='base.group_user,base.group_partner_manager')
        self.env['mail.push.device'].sudo().create({
            'partner_id': user.partner_id.id, 'endpoint': 'https://push.example/ksw', 'keys': '{}'})
        tag = self.env['res.partner.category'].create({'name': 'KSW push test'})
        self.env['ksw.home.inbox.source'].search([]).write({'x_push_arrivals': False})
        source = self.env['ksw.home.inbox.source'].create({
            'name': 'Push test', 'model_name': 'res.partner',
            'domain': "[('category_id', 'in', %d)]" % tag.id, 'x_push_arrivals': True})
        Seen = self.env['ksw.push.seen'].sudo()
        notifications = self.env['mail.message'].sudo()

        def count():
            return notifications.search_count([('message_type', '=', 'user_notification'),
                                               ('partner_ids', 'in', user.partner_id.ids)])

        with patch.object(type(self.env['mail.thread']), '_web_push_send_notification', lambda *a, **k: None):
            self.env['res.partner'].create({'name': 'Already there', 'category_id': [(4, tag.id)]})
            Seen._cron_push_arrivals()
            self.assertEqual(count(), 0, 'the first pass records, it does not notify')
            self.assertTrue(Seen.search([('user_id', '=', user.id), ('source_id', '=', source.id)]))

            self.env['res.partner'].create({'name': 'New arrival', 'category_id': [(4, tag.id)]})
            Seen._cron_push_arrivals()
            self.assertEqual(count(), 1, 'one notification for the one new item')

            Seen._cron_push_arrivals()
            self.assertEqual(count(), 1, 'nothing new, nothing sent')
