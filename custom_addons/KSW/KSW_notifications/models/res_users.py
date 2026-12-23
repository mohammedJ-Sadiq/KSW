import html
import logging
import re
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

SCAN_LIMIT = 500        # notifications read to build one page of the list
SUMMARY_PER_KIND = 10   # lines of one kind in the summary email


class ResUsers(models.Model):
    _inherit = 'res.users'

    x_notification_summary_on = fields.Datetime(string='Last Notification Summary', copy=False, readonly=True)

    # ------------------------------------------------------------------
    # The list
    # ------------------------------------------------------------------
    @api.model
    def ksw_notification_count(self):
        """Unread rows of the list: records, not messages (a request with five
        messages is one thing to open)."""
        self.env['mail.notification'].flush_model()
        self.env['mail.message'].flush_model(['model', 'res_id'])
        self.env.cr.execute("""
            SELECT count(DISTINCT CASE WHEN m.model IS NOT NULL AND m.res_id > 0
                                       THEN m.model || ',' || m.res_id ELSE m.id::text END)
              FROM mail_notification n JOIN mail_message m ON m.id = n.mail_message_id
             WHERE n.res_partner_id = %s AND n.is_read IS NOT TRUE AND n.notification_type = 'inbox'
               AND m.model IS DISTINCT FROM 'discuss.channel'""", [self.env.user.partner_id.id])
        return self.env.cr.fetchone()[0]

    @api.model
    def ksw_notifications(self, unread=True, app=None, limit=40):
        """My notifications, newest first, one row per record: ten messages on
        one request are one thing to look at."""
        user = self.env.user
        Notification = self.env['mail.notification'].sudo()
        mine = [('res_partner_id', '=', user.partner_id.id)]
        Notification.search(mine + Notification._ksw_unread_domain(), limit=SCAN_LIMIT)._ksw_sync()
        domain = mine + (Notification._ksw_unread_domain() if unread
                         else [('mail_message_id.model', '!=', 'discuss.channel')])
        notifications = Notification.search(domain, order='id desc', limit=SCAN_LIMIT)

        rows = {}
        for notification in notifications:
            message = notification.mail_message_id
            key = (message.model, message.res_id) if message.model and message.res_id else ('', message.id)
            rows.setdefault(key, []).append(notification)
        titles, pending = {}, {}
        by_model = {}
        for model_name, res_id in rows:
            if model_name:
                by_model.setdefault(model_name, []).append(res_id)
        for model_name, res_ids in by_model.items():
            if model_name not in self.env:
                continue
            records = self.env[model_name].sudo().with_context(active_test=False).browse(res_ids).exists()
            titles.update({(model_name, r.id): r.display_name for r in records})
            pending[model_name] = Notification._ksw_pending_ids(model_name, res_ids, user) or set()

        kinds = self.env['ksw.notification.type']
        result, apps = [], {}
        for (model_name, res_id), group in rows.items():
            if model_name and (model_name, res_id) not in titles:
                continue  # the record was deleted
            kind = kinds._for_model(model_name)
            app_name = kind.app or _('Other')
            apps[app_name] = apps.get(app_name, 0) + 1
            if app and app != app_name:
                continue
            if len(result) >= limit:
                continue
            message = group[0].mail_message_id
            waiting = res_id in pending.get(model_name, ())
            result.append({
                'key': '%s,%s' % (model_name, res_id),
                'ids': [n.id for n in group],
                'title': titles.get((model_name, res_id)) or message.subject or _('Notification'),
                'text': self._ksw_notification_text(message),
                'kind': kind.name or '',
                'app': app_name,
                'icon': kind.icon or 'fa-bell-o',
                'date': fields.Datetime.to_string(message.date),
                'author': message.author_id.name or '',
                'count': len(group),
                'unread': any(n.notification_type == 'inbox' and not n.is_read for n in group),
                'waiting': waiting,
                'done': not waiting and any(n.x_ksw_waiting for n in group),
                'emailed': group[0].notification_type == 'email',
            })
        total = apps.get(app, 0) if app else sum(apps.values())
        return {
            'rows': result,
            'total': total,
            'apps': [{'name': name, 'count': count} for name, count in sorted(apps.items())],
            'unread': self.ksw_notification_count(),
        }

    @api.model
    def _ksw_notification_text(self, message):
        """One line of what it says. An activity or a private notice opens with
        "Dear …"; its subject is the sentence worth reading."""
        body = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', message.body or '')).split())
        if message.message_type == 'user_notification' and message.subject:
            body = message.subject
        body = body or message.subject or ', '.join(
            message.sudo().tracking_value_ids.field_id.mapped('field_description'))
        return body if len(body) <= 180 else body[:179].rstrip() + '…'

    @api.model
    def _ksw_my_notifications(self, ids=None):
        domain = [('res_partner_id', '=', self.env.user.partner_id.id)]
        if ids is not None:
            domain.append(('id', 'in', [int(i) for i in ids]))
        return self.env['mail.notification'].sudo().search(domain)

    @api.model
    def ksw_notification_open(self, ids):
        """Read, and the action that opens the record. False: no longer mine to see."""
        notifications = self._ksw_my_notifications(ids)
        message = notifications.mail_message_id.sorted('id')[-1:]
        notifications._ksw_mark_read()
        if not message.model or not message.res_id or message.model not in self.env:
            return False
        record = self.env[message.model].browse(message.res_id).exists()
        if not record or not record.has_access('read'):
            return False
        # An app may open something better than the form (a daily list).
        if hasattr(record, '_ksw_notification_action'):
            action = record._ksw_notification_action(message)
            if action:
                return action
        return record.get_formview_action()

    @api.model
    def ksw_notification_read(self, ids=None, app=None):
        """Mark these read; with no ids, all of mine (of one app)."""
        if ids is not None:
            self._ksw_my_notifications(ids)._ksw_mark_read()
        else:
            Notification = self.env['mail.notification'].sudo()
            unread = Notification.search(
                [('res_partner_id', '=', self.env.user.partner_id.id)] + Notification._ksw_unread_domain())
            if app:
                kinds = self.env['ksw.notification.type']
                unread = unread.filtered(
                    lambda n: (kinds._for_model(n.mail_message_id.model).app or _('Other')) == app)
            unread._ksw_mark_read()
        return self.ksw_notification_count()

    # ------------------------------------------------------------------
    # The settings
    # ------------------------------------------------------------------
    @api.model
    def _ksw_settings_user(self, user_id=None):
        """Mine, or for a Settings administrator anybody's."""
        if not user_id or user_id == self.env.uid:
            return self.env.user
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_('Only an administrator can change the notifications of someone else.'))
        user = self.browse(user_id).exists()
        if not user or user.share:
            raise UserError(_('Only internal users have notification settings.'))
        return user

    @api.model
    def ksw_notification_settings(self, user_id=None):
        """A line per kind this person can receive, with how it reaches him,
        who decided that, and how many he got in 30 days (what to act on)."""
        user = self._ksw_settings_user(user_id)
        self.env.cr.execute("""
            SELECT m.model, count(*)
              FROM mail_notification n JOIN mail_message m ON m.id = n.mail_message_id
             WHERE n.res_partner_id = %s AND m.date > (now() at time zone 'utc') - interval '30 days'
               AND m.model IS NOT NULL
             GROUP BY m.model""", [user.sudo().partner_id.id])
        received = dict(self.env.cr.fetchall())
        kinds = []
        for kind in self.env['ksw.notification.type'].search([]):
            models_ = [m for m in kind._models() if m in self.env]
            count = sum(received.get(m, 0) for m in models_)
            choice, source = kind._resolve(user)[user.id]
            if not models_ or not (count or source == 'mine' or any(
                    self.env[m].with_user(user).has_access('read') for m in models_)):
                continue
            kinds.append({
                'id': kind.id, 'name': kind.name, 'app': kind.app, 'note': kind.note or '', 'icon': kind.icon,
                'count': count, 'email': choice, 'source': source, 'locked': not kind.user_can_change,
                'phone': kind._phone_choices(user).get(user.id, 'off' if choice == 'now' else 'on') == 'on',
            })
        return {
            'user_id': user.id,
            'user_name': user.name if user != self.env.user else '',
            'general': user.sudo().notification_type,
            'can_configure': self.env.user.has_group('base.group_system'),
            'has_phone': bool(self.env['mail.push.device'].sudo().search_count(
                [('partner_id', '=', user.sudo().partner_id.id)], limit=1)),
            # What reaches him first; the rest only matters when looked for.
            'received': [k for k in kinds if k['count'] or k['source'] == 'mine'],
            'others': [k for k in kinds if not k['count'] and k['source'] != 'mine'],
        }

    @api.model
    def ksw_notification_set(self, type_id, email, user_id=None):
        """`email` False: back to the company default."""
        return self._ksw_notification_choose(type_id, user_id, {'email': email})

    @api.model
    def ksw_notification_set_phone(self, type_id, alert, user_id=None):
        return self._ksw_notification_choose(type_id, user_id, {'phone': 'on' if alert else 'off'})

    @api.model
    def _ksw_notification_choose(self, type_id, user_id, vals):
        user = self._ksw_settings_user(user_id)
        kind = self.env['ksw.notification.type'].browse(type_id).exists()
        if not kind:
            raise UserError(_('This notification no longer exists.'))
        if 'email' in vals and not kind.user_can_change:
            raise UserError(_('"%s" is set by the administrator for everyone.', kind.name))
        Preference = self.env['ksw.notification.preference']
        mine = Preference.search([('user_id', '=', user.id), ('type_id', '=', kind.id)])
        if mine:
            mine.write(vals)
            if not mine.email and not mine.phone:
                mine.unlink()
        elif any(vals.values()):
            Preference.create({'user_id': user.id, 'type_id': kind.id, **vals})
        return self.ksw_notification_settings(user.id)

    @api.model
    def ksw_notification_set_general(self, general, user_id=None):
        """Odoo's own setting (Preferences ▸ Notification): what every line
        without a choice, and every document not listed, follows."""
        user = self._ksw_settings_user(user_id)
        if general not in ('email', 'inbox'):
            raise UserError(_('Unknown setting.'))
        user.sudo().notification_type = general
        return self.ksw_notification_settings(user.id)

    def action_ksw_notification_settings(self):
        """From a user's form (administrator) or one's own Preferences."""
        action = self.env['ir.actions.actions']._for_xml_id('KSW_notifications.action_notification_settings')
        action['context'] = {'ksw_view': 'settings', 'ksw_user_id': self.id or self.env.uid}
        return action

    # ------------------------------------------------------------------
    # The daily summary
    # ------------------------------------------------------------------
    @api.model
    def _cron_ksw_notification_summary(self):
        """One email of what arrived since the last one and is still unread, on
        the kinds set to Daily Summary. Nothing left unread: no email, so it
        is the safety net and not one more thing to delete."""
        Notification = self.env['mail.notification'].sudo()
        groups = Notification._read_group(
            Notification._ksw_unread_domain() + [
                ('mail_message_id.create_date', '>', fields.Datetime.now() - timedelta(days=7))],
            ['res_partner_id'])
        users = self.env['res.users'].sudo().search([
            ('partner_id', 'in', [partner.id for partner, in groups]), ('share', '=', False)])
        for user in users:
            try:
                with self.env.cr.savepoint():
                    user._ksw_send_notification_summary()
            except Exception:  # noqa: BLE001 - one person's summary must not stop the others
                _logger.exception('Notification summary for %s failed', user.login)

    def _ksw_send_notification_summary(self):
        self.ensure_one()
        now = fields.Datetime.now()
        since = self.x_notification_summary_on or now - timedelta(days=1)
        Notification = self.env['mail.notification'].sudo()
        domain = [('res_partner_id', '=', self.partner_id.id)] + Notification._ksw_unread_domain() + [
            ('mail_message_id.create_date', '>', since)]
        Notification.search(domain)._ksw_sync()
        unread = Notification.search(domain, order='id desc')
        self.x_notification_summary_on = now
        kinds = self.env['ksw.notification.type'].with_context(lang=self.lang)
        lines = {}
        for notification in unread:
            message = notification.mail_message_id
            kind = kinds._for_model(message.model)
            if not kind or kind._resolve(self)[self.id][0] != 'daily':
                continue
            lines.setdefault(kind, {}).setdefault((message.model, message.res_id), message)
        if not lines or not self.email:
            return False
        me = self.with_context(lang=self.lang)
        t = me.env._
        base = self.get_base_url()
        total = sum(len(records) for records in lines.values())
        body = Markup('<p>%s</p>') % t('Not opened yet since the last summary:')
        for kind, records in sorted(lines.items(), key=lambda item: item[0].sequence):
            items = Markup('')
            for (model_name, res_id), message in list(records.items())[:SUMMARY_PER_KIND]:
                record = me.env[model_name].sudo().browse(res_id).exists() if model_name in me.env else None
                if not record:
                    continue
                items += Markup('<li><a href="%(url)s">%(title)s</a><br/><span style="color:#6b7280">%(text)s</span></li>') % {
                    'url': '%s/mail/view?model=%s&res_id=%s' % (base, model_name, res_id),
                    'title': record.display_name, 'text': me._ksw_notification_text(message)}
            more = len(records) - SUMMARY_PER_KIND
            if more > 0:
                items += Markup('<li>%s</li>') % t('and %s more', more)
            body += Markup('<p><b>%(app)s: %(kind)s (%(n)s)</b></p><ul>%(items)s</ul>') % {
                'app': kind.app, 'kind': kind.name, 'n': len(records), 'items': items}
        body += Markup('<p><a href="%(url)s">%(open)s</a> · <a href="%(set)s">%(settings)s</a></p>') % {
            'url': base + '/odoo/notifications', 'open': t('Open Notifications'),
            'set': base + '/odoo/notification-settings', 'settings': t('Change what is emailed'),
        }
        if (self.lang or '').startswith('ar'):
            body = Markup('<div dir="rtl">%s</div>') % body
        self.env['mail.mail'].sudo().create({
            'subject': t('%s notifications you have not opened', total),
            'body_html': body,
            'recipient_ids': [(4, self.partner_id.id)],
            'auto_delete': True,
        })
        self.env.ref('mail.ir_cron_mail_scheduler_action').sudo()._trigger()
        return True
