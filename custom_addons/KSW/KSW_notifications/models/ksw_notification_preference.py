from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .ksw_notification_type import EMAIL_CHOICES


class KswNotificationPreference(models.Model):
    """What one person chose for one kind. Nothing chosen: the company default
    for the email, and for the phone what Odoo does by itself (it alerts a
    registered phone of what is not emailed at once)."""
    _name = 'ksw.notification.preference'
    _description = 'Notification Choice'
    _order = 'type_id, user_id'

    user_id = fields.Many2one(
        'res.users', string='User', required=True, index=True, ondelete='cascade',
        default=lambda self: self.env.user, domain=[('share', '=', False)])
    type_id = fields.Many2one(
        'ksw.notification.type', string='Notification', required=True, index=True, ondelete='cascade')
    email = fields.Selection(EMAIL_CHOICES, string='Email')
    phone = fields.Selection([('on', 'On'), ('off', 'Off')], string='Phone Alert')

    _user_type_unique = models.Constraint(
        'UNIQUE(user_id, type_id)', 'This person already has a choice for this notification.')

    @api.depends('user_id', 'type_id')
    def _compute_display_name(self):
        for choice in self:
            choice.display_name = '%s · %s' % (choice.user_id.name or '', choice.type_id.name or '')

    # In create/write, not @api.constrains: Odoo runs constraints as superuser,
    # where "is this an administrator?" is always yes.
    @api.model_create_multi
    def create(self, vals_list):
        choices = super().create(vals_list)
        choices._check_unlocked()
        return choices

    def write(self, vals):
        # A record rule is checked before a write, not after it: without this a
        # person could set "never" on his own line and hand it to an approver.
        if 'user_id' in vals and not self.env.su and any(
                choice.user_id.id != vals['user_id'] for choice in self.sudo()):
            raise UserError(_('A notification choice stays with the person it was made for.'))
        res = super().write(vals)
        if vals.keys() & {'email', 'type_id'}:
            self._check_unlocked()
        return res

    def _check_unlocked(self):
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        locked = self.sudo().filtered('email').type_id.filtered(lambda kind: not kind.user_can_change)
        if locked:
            raise UserError(_('"%s" is set by the administrator for everyone.', locked[0].name))
