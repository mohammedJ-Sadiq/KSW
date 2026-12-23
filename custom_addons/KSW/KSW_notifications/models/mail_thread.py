from odoo import models


class MailThread(models.AbstractModel):
    _inherit = 'mail.thread'

    def _notify_get_recipients(self, message, msg_vals=False, **kwargs):
        """The one place every app's notification passes: email or Odoo, per
        person and kind. "Daily Summary" and "Never" both arrive in Odoo now;
        the summary reads what is still unread (res.users._cron_...)."""
        recipients = super()._notify_get_recipients(message, msg_vals=msg_vals, **kwargs)
        model_name = (msg_vals or {}).get('model') or message.sudo().model
        if not model_name or model_name == 'discuss.channel':
            return recipients
        internal = {
            r['uid']: r for r in recipients
            if r.get('uid') and not r.get('share') and r.get('notif') in ('email', 'inbox')}
        kind = self.env['ksw.notification.type']._for_model(model_name)
        if internal and kind:
            for uid, (choice, _by) in kind._resolve(self.env['res.users'].browse(internal)).items():
                internal[uid]['notif'] = 'email' if choice == 'now' else 'inbox'
        return recipients

    def _notify_get_recipients_for_extra_notifications(self, message, recipients_data, msg_vals=False):
        """Phone alerts. Core alerts whoever is notified in Odoo, not whoever is
        emailed; a person's own choice for the kind overrides that both ways."""
        partner_ids = super()._notify_get_recipients_for_extra_notifications(
            message, recipients_data, msg_vals=msg_vals)
        model_name = (msg_vals or {}).get('model') or message.sudo().model
        kind = self.env['ksw.notification.type']._for_model(model_name)
        by_uid = {r['uid']: r['id'] for r in recipients_data if r.get('uid') and not r.get('share')}
        if not kind or not by_uid:
            return partner_ids
        partner_ids = set(partner_ids)
        for uid, choice in kind._phone_choices(self.env['res.users'].browse(by_uid)).items():
            if choice == 'off':
                partner_ids.discard(by_uid[uid])
            elif by_uid[uid] != message.sudo().author_id.id:
                partner_ids.add(by_uid[uid])
        return partner_ids
