# -*- coding: utf-8 -*-
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

REVIEW_FIELDS = {'x_review_supervisor_id', 'x_prepared_by_id',
                 'x_sent_back_reason', 'x_sent_back_by_id'}
# Writes that never change the request itself (chatter, attachments).
REVIEW_HARMLESS = {'message_follower_ids', 'message_ids', 'activity_ids',
                   'message_main_attachment_id'}


class KswAssistantReviewMixin(models.AbstractModel):
    """A request a Manager Assistant prepares and his supervisor confirms (Dec 2026).

    The two keys of the Manager Assistant role, the same in every app: the
    assistant prepares and presses Submit; the request stays where it is and
    waits for the supervisor (`x_review_supervisor_id`). The supervisor's own
    Submit is the confirmation and runs the normal chain; Send Back returns it
    to the assistant with a reason. A request the supervisor raises himself
    never stops here.

    A model inheriting this provides:
      * `_ksw_review_department()`: the department the request is for;
      * `_ksw_review_covers(user, department)`: does `user` answer for that
        department HIMSELF (not through an assistant link)?
      * `_ksw_review_open_domain()`: the records still being prepared;
    and in its submit action, after its own checks, submits only
    `self - self._ksw_review_hold()`. Its Waiting-for-Me domain ORs in
    `_ksw_review_pending_domain()` and leaves out `_ksw_review_held_domain()`
    from the requester's own drafts."""
    _name = 'ksw.assistant.review.mixin'
    _description = 'Prepared by an Assistant, Confirmed by the Supervisor'

    x_review_supervisor_id = fields.Many2one(
        'res.users', string='Waiting for Supervisor', readonly=True, copy=False, index=True,
        help='The supervisor who confirms what his assistant prepared.')
    x_prepared_by_id = fields.Many2one(
        'res.users', string='Prepared By', readonly=True, copy=False, index=True,
        help='The assistant who prepared it for his supervisor.')
    x_sent_back_reason = fields.Text(string='Sent Back Because', readonly=True, copy=False)
    x_sent_back_by_id = fields.Many2one('res.users', string='Sent Back By', readonly=True, copy=False)
    # No model-level groups= on these: the views' invisible= read them (gotcha #31).
    x_submit_for_review = fields.Boolean(compute='_compute_ksw_review')
    x_can_review = fields.Boolean(compute='_compute_ksw_review')
    x_waits_on_supervisor = fields.Boolean(compute='_compute_ksw_review')

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------
    def _ksw_review_department(self):
        return self.department_id

    def _ksw_review_covers(self, user, department):
        return True

    def _ksw_review_open_domain(self):
        return Domain('state', '=', 'draft')

    # ------------------------------------------------------------------
    # Who
    # ------------------------------------------------------------------
    def _ksw_review_supervisor_for(self, user):
        """The manager `user` assists who answers for this record's
        department: his to confirm. Empty when `user` is no assistant here."""
        self.ensure_one()
        department = self.sudo()._ksw_review_department()
        if not department:
            return self.env['res.users']
        for manager in self.env['res.users'].sudo().browse(user._ksw_assisted_manager_ids()):
            # The same reach as the assistant's scope: what the manager
            # answers for in this app, or a department he heads.
            if self._ksw_review_covers(manager, department) \
                    or department.id in manager._ksw_headed_department_ids():
                return manager
        return self.env['res.users']

    def _ksw_review_prepares(self, user):
        """Would `user`'s Submit stop at his supervisor?"""
        self.ensure_one()
        department = self.sudo()._ksw_review_department()
        return bool(department) and not self._ksw_review_covers(user, department) \
            and bool(self._ksw_review_supervisor_for(user))

    @api.depends_context('uid')
    @api.depends('x_review_supervisor_id')
    def _compute_ksw_review(self):
        user = self.env.user
        for rec in self:
            waiting = rec.x_review_supervisor_id
            rec.x_can_review = bool(waiting) and waiting == user
            rec.x_waits_on_supervisor = bool(waiting) and waiting != user
            rec.x_submit_for_review = not waiting and not self.env.su \
                and rec._ksw_review_prepares(user)

    # ------------------------------------------------------------------
    # Guard
    # ------------------------------------------------------------------
    def write(self, vals):
        if not self.env.su:
            if REVIEW_FIELDS & set(vals):
                raise UserError(_('Use Submit or Send Back to move a prepared request on.'))
            if set(vals) - REVIEW_HARMLESS:
                held = self.filtered(lambda r: r.x_review_supervisor_id
                                     and r.x_review_supervisor_id != self.env.user)
                if held:
                    raise UserError(_(
                        '%(name)s is waiting for %(who)s to confirm it. Ask %(who)s to send it '
                        'back if it needs changing.',
                        name=held[0].display_name, who=held[0].x_review_supervisor_id.name))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Submit
    # ------------------------------------------------------------------
    def _ksw_review_hold(self):
        """Call from the submit action, after its own checks. Returns the
        records that now wait for the supervisor; the caller submits the
        rest. The supervisor's own Submit passes here as his confirmation."""
        held = self.browse()
        if self.env.su:
            return held
        user = self.env.user
        confirmed = self.browse()
        for rec in self:
            waiting = rec.x_review_supervisor_id
            if waiting:
                if waiting != user:
                    raise UserError(_('%(name)s is waiting for %(who)s to confirm it.',
                                      name=rec.display_name, who=waiting.name))
                confirmed |= rec
                continue
            supervisor = rec._ksw_review_supervisor_for(user) if rec._ksw_review_prepares(user) \
                else self.env['res.users']
            if not supervisor:
                continue
            held |= rec
            rec.sudo().write({'x_review_supervisor_id': supervisor.id, 'x_prepared_by_id': user.id,
                              'x_sent_back_reason': False, 'x_sent_back_by_id': False})
            rec.sudo().message_post(
                body=Markup('<strong>%(title)s</strong><br/><b>%(l_by)s</b> %(by)s<br/><i>%(next)s</i>') % {
                    'title': _('📝 Prepared for your confirmation'),
                    'l_by': _('Prepared by:'), 'by': user.name,
                    'next': _('Submit it to send it on, or Send Back with a reason.')},
                partner_ids=supervisor.partner_id.ids, subtype_xmlid='mail.mt_comment')
        for rec in confirmed:
            rec.sudo().message_post(
                body=Markup('<strong>%(title)s</strong><br/><b>%(l_by)s</b> %(by)s') % {
                    'title': _('✅ Confirmed by the supervisor'), 'l_by': _('By:'), 'by': user.name},
                subtype_xmlid='mail.mt_note')
        # Whatever goes on now is no longer waiting or sent back.
        (self - held).filtered(lambda r: r.x_review_supervisor_id or r.x_sent_back_reason).sudo().write(
            {'x_review_supervisor_id': False, 'x_sent_back_reason': False, 'x_sent_back_by_id': False})
        return held

    def _ksw_review_send_back(self, reason):
        """The supervisor's no, with the reason the assistant sees."""
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Say why it is going back: the assistant needs to know what to fix.'))
        for rec in self:
            if not rec.x_review_supervisor_id:
                raise UserError(_('%s is not waiting for a confirmation.', rec.display_name))
            if not self.env.su and rec.x_review_supervisor_id != self.env.user:
                raise UserError(_('Only %(who)s can send %(name)s back.',
                                  who=rec.x_review_supervisor_id.name, name=rec.display_name))
            assistant = rec.x_prepared_by_id
            rec.sudo().write({'x_review_supervisor_id': False, 'x_sent_back_reason': reason,
                              'x_sent_back_by_id': self.env.uid})
            rec.sudo().message_post(
                body=Markup('<strong>%(title)s</strong><br/><b>%(l_by)s</b> %(by)s<br/>'
                            '<b>%(l_why)s</b> %(why)s') % {
                    'title': _('↩ Sent back by the supervisor'), 'l_by': _('By:'),
                    'by': self.env.user.name, 'l_why': _('Reason:'), 'why': reason},
                partner_ids=assistant.partner_id.ids, subtype_xmlid='mail.mt_comment')
        return True

    def action_ksw_open_send_back(self):
        self.ensure_one()
        dialog = self.env['ksw.assistant.send.back'].create({'res_model': self._name, 'res_id': self.id})
        return {
            'type': 'ir.actions.act_window', 'name': _('Send Back to %s', self.x_prepared_by_id.name),
            'res_model': dialog._name, 'res_id': dialog.id, 'view_mode': 'form', 'target': 'new',
        }

    # ------------------------------------------------------------------
    # Waiting for Me
    # ------------------------------------------------------------------
    def _ksw_review_pending_domain(self):
        """Waiting on the current user: his confirmation as the supervisor,
        or his correction of what the supervisor sent back."""
        uid = self.env.uid
        return self._ksw_review_open_domain() & (
            Domain('x_review_supervisor_id', '=', uid)
            | (Domain('x_sent_back_reason', '!=', False) & Domain('x_prepared_by_id', '=', uid)))

    def _ksw_review_held_domain(self):
        return Domain('x_review_supervisor_id', '!=', False)


class KswAssistantSendBack(models.TransientModel):
    _name = 'ksw.assistant.send.back'
    _description = 'Send a Prepared Request Back to the Assistant'

    res_model = fields.Char(required=True, readonly=True)
    res_id = fields.Integer(required=True, readonly=True)
    # Required in the view, not here: the dialog opens before it is typed.
    reason = fields.Text(help='The assistant sees this on the request.')

    def action_confirm(self):
        self.ensure_one()
        Model = self.env[self.res_model]
        if not isinstance(Model, KswAssistantReviewMixin):
            raise UserError(_('This record cannot be sent back.'))
        Model.browse(self.res_id).exists()._ksw_review_send_back(self.reason)
        return {'type': 'ir.actions.act_window_close'}
