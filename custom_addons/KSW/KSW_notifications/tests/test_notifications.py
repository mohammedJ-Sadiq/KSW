from datetime import timedelta

from markupsafe import Markup

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


class NotificationsCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def user(login, general='email', groups=('base.group_user',)):
            person = Users.create({
                'name': login, 'login': login, 'email': '%s@notif.test' % login,
                'group_ids': [(6, 0, [cls.env.ref(g).id for g in groups])]})
            person.notification_type = general
            return person

        cls.mailer = user('notif_mailer')
        cls.inboxer = user('notif_inboxer', general='inbox')
        cls.admin_user = user('notif_admin', groups=('base.group_user', 'base.group_system'))
        # Any chattered document will do: the kind that owns contacts.
        cls.kind = cls.env['ksw.notification.type'].search([]).filtered(
            lambda k: 'res.partner' in k._models())
        cls.kind.write({'default_email': False, 'user_can_change': True})
        cls.record = cls.env['res.partner'].create({'name': 'Notified About'})

    def _post(self, users, record=None, **kwargs):
        return (record or self.record).message_post(
            body='Something happened', partner_ids=users.partner_id.ids,
            subtype_xmlid='mail.mt_comment', **kwargs)

    def _notif(self, message, user):
        notification = message.notification_ids.filtered(lambda n: n.res_partner_id == user.partner_id)
        self.assertEqual(len(notification), 1)
        return notification

    def _choose(self, user, email):
        return self.env['res.users'].with_user(user).ksw_notification_set(self.kind.id, email)

    def _commit_pass(self):
        self.env.cr.flush()


@tagged('post_install', '-at_install')
class TestNotificationRouting(NotificationsCommon):

    def test_nobody_chose_anything_so_nothing_changes(self):
        message = self._post(self.mailer | self.inboxer)
        self.assertEqual(self._notif(message, self.mailer).notification_type, 'email')
        self.assertEqual(self._notif(message, self.inboxer).notification_type, 'inbox')

    def test_the_company_default_applies_to_who_chose_nothing(self):
        self.kind.default_email = 'off'
        self.assertEqual(self._notif(self._post(self.mailer), self.mailer).notification_type, 'inbox')
        self.kind.default_email = 'now'
        self.assertEqual(self._notif(self._post(self.inboxer), self.inboxer).notification_type, 'email')

    def test_the_persons_choice_wins_for_him_alone(self):
        self.kind.default_email = 'now'
        self._choose(self.mailer, 'off')
        message = self._post(self.mailer | self.admin_user)
        self.assertEqual(self._notif(message, self.mailer).notification_type, 'inbox')
        self.assertEqual(self._notif(message, self.admin_user).notification_type, 'email')
        self._choose(self.mailer, False)
        self.assertEqual(self._notif(self._post(self.mailer), self.mailer).notification_type, 'email')

    def test_another_kind_is_not_touched(self):
        self._choose(self.mailer, 'off')
        other = self.env['ksw.notification.type']._for_model('res.country')
        self.assertFalse(other)
        self.assertEqual(other._resolve(self.mailer)[self.mailer.id], ('now', 'general'))

    def test_a_locked_kind_ignores_and_refuses_choices(self):
        self._choose(self.mailer, 'off')
        self.kind.write({'default_email': 'now', 'user_can_change': False})
        self.assertEqual(self._notif(self._post(self.mailer), self.mailer).notification_type, 'email')
        with self.assertRaises(UserError):
            self._choose(self.mailer, 'daily')

    def test_a_locked_kind_refuses_a_direct_write(self):
        self.kind.user_can_change = False
        with self.assertRaises(UserError):
            self.env['ksw.notification.preference'].with_user(self.mailer).create({
                'user_id': self.mailer.id, 'type_id': self.kind.id, 'email': 'off'})

    def test_only_an_administrator_sets_someone_elses(self):
        Users = self.env['res.users']
        with self.assertRaises(AccessError):
            Users.with_user(self.mailer).ksw_notification_set(self.kind.id, 'off', self.inboxer.id)
        with self.assertRaises(AccessError):
            Users.with_user(self.mailer).ksw_notification_settings(self.inboxer.id)
        with self.assertRaises(AccessError):
            self.env['ksw.notification.preference'].with_user(self.mailer).create({
                'user_id': self.inboxer.id, 'type_id': self.kind.id, 'email': 'off'})
        Users.with_user(self.admin_user).ksw_notification_set(self.kind.id, 'off', self.mailer.id)
        self.assertEqual(self.kind._resolve(self.mailer)[self.mailer.id], ('off', 'mine'))

    def test_nobody_hands_his_choice_to_someone_else(self):
        """Odoo checks the "own lines" rule before a write, not after: a person
        set "never" for himself and moved the line onto an approver, whose emails
        of that kind then stopped."""
        self._choose(self.mailer, 'off')
        Preference = self.env['ksw.notification.preference']
        mine = Preference.with_user(self.mailer).search([('user_id', '=', self.mailer.id)])
        self.assertEqual(len(mine), 1)
        with self.assertRaises(UserError):
            mine.write({'user_id': self.inboxer.id})
        self.assertEqual(self.kind._resolve(self.inboxer)[self.inboxer.id][1], 'general', 'nothing was chosen for him')
        with self.assertRaises(UserError):
            mine.with_user(self.admin_user).write({'user_id': self.inboxer.id})
        mine.write({'user_id': self.mailer.id, 'phone': 'off'})     # saving his own line as it is
        self.assertEqual(mine.user_id, self.mailer)

    def test_the_phone_follows_the_choice(self):
        """Core alerts a phone of what lands in Odoo, never of what is emailed."""
        def alerted(user):
            message = self._post(user)
            data = self.record._notify_get_recipients(message, msg_vals={})
            return user.partner_id.id in self.record._notify_get_recipients_for_extra_notifications(message, data)
        Users = self.env['res.users']
        self.assertFalse(alerted(self.mailer))
        self.assertTrue(alerted(self.inboxer))
        Users.with_user(self.mailer).ksw_notification_set_phone(self.kind.id, True)
        Users.with_user(self.inboxer).ksw_notification_set_phone(self.kind.id, False)
        self.assertTrue(alerted(self.mailer))
        self.assertFalse(alerted(self.inboxer))
        # The email part is untouched, and resetting it keeps the phone choice.
        self.assertEqual(self.kind._resolve(self.mailer)[self.mailer.id], ('now', 'general'))
        self._choose(self.mailer, 'off')
        self._choose(self.mailer, False)
        self.assertEqual(self.kind._phone_choices(self.mailer), {self.mailer.id: 'on'})

    def test_a_document_belongs_to_one_kind(self):
        with self.assertRaises(ValidationError):
            self.env['ksw.notification.type'].create({
                'name': 'Twice', 'app': 'Test', 'model_names': 'res.country, res.partner'})

    def test_the_settings_page_says_who_decided(self):
        def line(user):
            data = self.env['res.users'].with_user(user).ksw_notification_settings()
            return next(k for k in data['received'] + data['others'] if k['id'] == self.kind.id)
        self.assertEqual((line(self.mailer)['email'], line(self.mailer)['source']), ('now', 'general'))
        self.kind.default_email = 'daily'
        self.assertEqual((line(self.mailer)['email'], line(self.mailer)['source']), ('daily', 'company'))
        self._choose(self.mailer, 'off')
        self.assertEqual((line(self.mailer)['email'], line(self.mailer)['source']), ('off', 'mine'))
        self._post(self.mailer)
        self.assertEqual(line(self.mailer)['count'], 1)


@tagged('post_install', '-at_install')
class TestNotificationList(NotificationsCommon):

    def _page(self, user, **kwargs):
        return self.env['res.users'].with_user(user).ksw_notifications(**kwargs)

    def test_one_row_per_record_and_the_count(self):
        self._post(self.inboxer)
        self._post(self.inboxer)
        page = self._page(self.inboxer)
        self.assertEqual([(r['title'], r['count']) for r in page['rows']], [('Notified About', 2)])
        self.assertEqual(page['unread'], 1, 'records, as the list shows them')
        self.assertEqual(page['apps'], [{'name': self.kind.app, 'count': 1}])

    def test_newest_first_in_plain_words(self):
        self._post(self.inboxer)
        newer = self.env['res.partner'].create({'name': 'Newer'})
        newer.message_post(body=Markup('<b>Bold</b> &amp; plain'), partner_ids=self.inboxer.partner_id.ids,
                           subtype_xmlid='mail.mt_comment')
        rows = self._page(self.inboxer)['rows']
        self.assertEqual([r['title'] for r in rows], ['Newer', 'Notified About'])
        self.assertEqual(rows[0]['text'], 'Bold & plain')

    def test_an_emailed_one_is_under_all(self):
        self._post(self.mailer)
        self.assertFalse(self._page(self.mailer)['rows'])
        row = self._page(self.mailer, unread=False)['rows'][0]
        self.assertTrue(row['emailed'])
        self.assertFalse(row['unread'])

    def test_opening_reads_it_and_leads_to_the_record(self):
        self._post(self.inboxer)
        row = self._page(self.inboxer)['rows'][0]
        action = self.env['res.users'].with_user(self.inboxer).ksw_notification_open(row['ids'])
        self.assertEqual((action['res_model'], action['res_id']), ('res.partner', self.record.id))
        self.assertEqual(self.env['res.users'].with_user(self.inboxer).ksw_notification_count(), 0)

    def test_nobody_reads_or_opens_somebody_elses(self):
        notification = self._notif(self._post(self.inboxer), self.inboxer)
        Users = self.env['res.users'].with_user(self.mailer)
        self.assertFalse(Users.ksw_notification_open(notification.ids))
        Users.ksw_notification_read(notification.ids)
        self.assertFalse(notification.is_read)

    def test_a_deleted_record_does_not_break_the_page(self):
        gone = self.env['res.partner'].create({'name': 'Gone'})
        self._post(self.inboxer, record=gone)
        gone.unlink()
        self.assertFalse(self._page(self.inboxer)['rows'])

    def test_acting_on_the_record_reads_it(self):
        notification = self._notif(self._post(self.inboxer), self.inboxer)
        self.record.with_user(self.inboxer).sudo().message_post(body='Done', author_id=self.inboxer.partner_id.id)
        self._commit_pass()
        self.assertTrue(notification.is_read)

    def test_somebody_elses_message_does_not_read_it(self):
        notification = self._notif(self._post(self.inboxer), self.inboxer)
        self.record.message_post(body='More', author_id=self.mailer.partner_id.id)
        self._commit_pass()
        self.assertFalse(notification.is_read)


@tagged('post_install', '-at_install')
class TestNotificationSummary(NotificationsCommon):

    def _run(self):
        self.env['res.users']._cron_ksw_notification_summary()

    def _mails(self, user):
        return self.env['mail.mail'].sudo().search([
            ('recipient_ids', 'in', user.partner_id.ids), ('subject', 'like', 'not opened')])

    def test_one_summary_of_what_is_still_unread(self):
        self._choose(self.mailer, 'daily')
        opened = self.env['res.partner'].create({'name': 'Already Opened'})
        self._post(self.mailer)
        self._notif(self._post(self.mailer, record=opened), self.mailer).is_read = True
        self._run()
        mail = self._mails(self.mailer)
        self.assertEqual(len(mail), 1)
        self.assertIn('Notified About', mail.body_html)
        self.assertNotIn('Already Opened', mail.body_html)
        self._run()
        self.assertEqual(len(self._mails(self.mailer)), 1, 'the same notification is not sent twice')

    def test_nothing_left_means_no_email(self):
        self._choose(self.mailer, 'daily')
        self._notif(self._post(self.mailer), self.mailer).is_read = True
        self._run()
        self.assertFalse(self._mails(self.mailer))

    def test_never_means_never(self):
        self._choose(self.mailer, 'off')
        self._post(self.mailer)
        self._run()
        self.assertFalse(self._mails(self.mailer))
        self.assertTrue(fields.Datetime.now() - self.mailer.x_notification_summary_on < timedelta(minutes=5))
