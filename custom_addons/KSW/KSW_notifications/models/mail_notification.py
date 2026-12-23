import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

PRECOMMIT = 'ksw.notifications'
# The "it is this person's turn" flags of the KSW apps (CLAUDE.md, Home).
PENDING_FIELDS = ('x_is_pending_my_action', 'is_pending_my_action')


class MailNotification(models.Model):
    _inherit = 'mail.notification'

    x_ksw_waiting = fields.Boolean(
        string='Announced a Step', readonly=True,
        help="Its record was waiting for this person: once it no longer is, whoever "
             'did the step, the notification is over.')

    @api.model
    def _ksw_unread_domain(self):
        return [('notification_type', '=', 'inbox'), ('is_read', '=', False),
                ('mail_message_id.model', '!=', 'discuss.channel')]

    @api.model
    def _ksw_pending_ids(self, model_name, res_ids, user):
        """Which of these records wait for `user`; None when the app has no such flag."""
        Model = self.env.get(model_name)
        if Model is None or not res_ids:
            return None
        name = next((f for f in PENDING_FIELDS if f in Model._fields), None)
        if not name or not (Model._fields[name].store or Model._fields[name].search):
            return None
        Model = Model.with_user(user).with_context(
            allowed_company_ids=user.sudo().company_ids.ids, active_test=False)
        try:
            # flush=False: this runs inside the cursor's own flush.
            with self.env.cr.savepoint(flush=False):
                if not Model.has_access('read'):
                    return set()
                return set(Model.search([('id', 'in', list(res_ids)), (name, '=', True)]).ids)
        except Exception:  # noqa: BLE001 - a notification never blocks the work it is about
            _logger.warning('Notifications: cannot tell whether %s waits for %s',
                            model_name, user.login, exc_info=True)
            return None

    def _ksw_mark_read(self):
        """Read, and every open tab of the person told so (as core does)."""
        todo = self.sudo().filtered(lambda n: not n.is_read)
        if not todo:
            return
        todo.write({'is_read': True})
        for partner, notifications in todo.grouped('res_partner_id').items():
            user = partner.user_ids.filtered(lambda u: u.active and not u.share)[:1]
            if user:
                user._bus_send('mail.message/mark_as_read', {
                    'message_ids': notifications.mail_message_id.ids,
                    'needaction_inbox_counter': partner._get_needaction_count(),
                })

    def _ksw_sync(self):
        """Unread notifications against what their records say now: flag those
        announcing a step of the person, close those whose step is done."""
        todo = self.sudo().filtered(lambda n: n.mail_message_id.model and n.mail_message_id.res_id)
        over = self.browse()
        for (partner, model_name), notifications in todo.grouped(
                lambda n: (n.res_partner_id, n.mail_message_id.model)).items():
            user = partner.user_ids.filtered(lambda u: u.active and not u.share)[:1]
            if not user:
                continue
            pending = self._ksw_pending_ids(
                model_name, set(notifications.mapped('mail_message_id.res_id')), user)
            if pending is None:
                continue
            waiting = notifications.filtered(lambda n: n.mail_message_id.res_id in pending)
            waiting.filtered(lambda n: not n.x_ksw_waiting).write({'x_ksw_waiting': True})
            over |= (notifications - waiting).filtered('x_ksw_waiting')
        over._ksw_mark_read()

    # ------------------------------------------------------------------
    # At commit: one pass over the records that got a message
    # ------------------------------------------------------------------
    @api.model
    def _ksw_on_messages(self, messages):
        """Every message on a record (a post, or a tracked change of its state)
        is the moment its earlier notifications may be over. The apps often
        post first and write the state after, so the pass waits for the end of
        the transaction."""
        cr = self.env.cr
        data = cr.precommit.data.get(PRECOMMIT)
        for message in messages:
            if not message.model or not message.res_id or message.model == 'discuss.channel':
                continue
            if data is None:
                data = cr.precommit.data[PRECOMMIT] = {'records': {}, 'acted': {}}
                cr.precommit.add(self.sudo()._ksw_precommit)
            data['records'].setdefault(message.model, set()).add(message.res_id)
            if message.author_id:
                key = (message.author_id.id, message.model, message.res_id)
                data['acted'][key] = max(message.id, data['acted'].get(key, 0))

    @api.model
    def _ksw_precommit(self):
        data = self.env.cr.precommit.data.pop(PRECOMMIT, None)
        if not data:
            return
        for model_name, res_ids in data['records'].items():
            unread = self.search(self._ksw_unread_domain() + [
                ('mail_message_id.model', '=', model_name),
                ('mail_message_id.res_id', 'in', list(res_ids))])
            if not unread:
                continue
            # He wrote on the record after it: he has seen it.
            acted = unread.filtered(lambda n: n.mail_message_id.id < data['acted'].get(
                (n.res_partner_id.id, model_name, n.mail_message_id.res_id), 0))
            acted._ksw_mark_read()
            (unread - acted)._ksw_sync()
        self.env.flush_all()
