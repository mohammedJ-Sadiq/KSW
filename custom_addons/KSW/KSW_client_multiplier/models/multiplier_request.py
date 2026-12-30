"""A request to change a client's «الرد المضاعف».

Draft → Waiting for GM → Approved / Refused (or Cancelled by the requester).
The GM may also return it to the requester with a reason (Returned), who
corrects it and sends it again under the same reference.

* **Who asks**: a Water Delivery Supervisor (``group_water_dispatcher``),
  for any client, with a reason and the date the new value starts.
* **Who decides**: the requester's department GM — the same predicate the
  time-off and loan chains use, ``hr.department.x_effective_gm_id`` (which
  already climbs to the parent department), else the company default GM.
  Authority is the person named on the record, never a group: a group cannot
  say *for whom* (KSW, Aug 2026). Resolved at submission and stored, because
  the record rule that lets the GM see the request needs a column.
* **What approval does**: adds one dated line to the client's history. Loads
  before the effective date keep the old value.
* **Back-dated changes** (Nov 2026): the effective date may lie in the past,
  but never before ``BACKDATE_FLOOR_DEFAULT`` (1 Oct 2026, when driver trips
  went back to being weighted on «الرد المضاعف»; overridable with
  ``ksw_client_multiplier.backdate_floor``). Loads already delivered from
  that day on are re-weighted by whoever consumes the history (driver
  commissions: KSW_commissions_multiplier).

* **The GM decides the figures** (Dec 2026): while a request waits on him,
  its GM may change the new value and the effective date before approving
  (MR/2026/0020). Only those two: the client and the reason stay the
  requester's. Each change is re-validated and tracked in the chatter.

* **The GM may review a refusal** (Dec 2026, MR/2026/0022): Review Decision
  puts a refused request back on his desk (Waiting for GM) with his reason
  in the chatter; he then approves, edits, returns or refuses it as before.
  A super admin (``base.group_system``) may reopen it too, on the GM's
  behalf; it still lands on the GM's desk.
* **…and of an approval** (Dec 2026, MR/2026/0022 again): the same button on
  an approved request first **withdraws** what the approval did: the
  client's history goes back to the value before it, and the loads it
  re-weighed are re-weighed back (``_after_withdraw``). Only then does it
  wait for the GM, so a request Waiting for GM is never in force. A request
  whose history line a later one replaced (same client and day) cannot be
  reviewed: that later request is the one in force.
  There is no second approve path: approval stays the one place that checks
  the change, writes the history and re-weights delivered loads.

After submission nothing else on the request is editable; every state change
goes through an action that checks the caller first and then writes as sudo.
"""
from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.addons.KSW_form_guide import at_field

SUPERVISOR = 'KSW_water_delivery.group_water_dispatcher'

#: The earliest effective date a request may carry. Before it, driver trips
#: were weighted on «رد الفاتورة» (the invoice's own value), so a client
#: multiplier has nothing to change there.
BACKDATE_FLOOR_DEFAULT = '2026-10-01'


class KswClientMultiplierRequest(models.Model):
    _name = 'ksw.client.multiplier.request'
    _description = 'Client Multiplier Change Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(string='Reference', readonly=True, copy=False, default='/')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('pending', 'Waiting for GM'),
        ('returned', 'Returned to Requester'),
        ('approved', 'Approved'),
        ('refused', 'Refused'),
        ('cancel', 'Cancelled'),
    ], string='Status', default='draft', required=True, readonly=True, tracking=True, index=True)

    client_id = fields.Many2one('ksw.client.multiplier', string='Client', required=True,
                                index=True, tracking=True)
    bas_code = fields.Char(related='client_id.bas_code', string='Account Code')
    current_multiplier = fields.Float(
        related='client_id.current_multiplier', string='Multiplier Today')
    old_multiplier = fields.Float(
        string='Multiplier Before', readonly=True, digits=(16, 2),
        help='The value in force on the effective date when the request was submitted.')
    new_multiplier = fields.Float(string='New Multiplier', required=True, digits=(16, 2),
                                  tracking=True)
    effective_date = fields.Date(string='Effective From', required=True, tracking=True,
                                 default=fields.Date.context_today)
    reason = fields.Text(string='Reason', required=True)

    requested_by_id = fields.Many2one('res.users', string='Requested By', readonly=True,
                                      default=lambda self: self.env.user)
    request_date = fields.Date(string='Request Date', readonly=True,
                               default=fields.Date.context_today)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True,
                                 default=lambda self: self.env.company)
    gm_employee_id = fields.Many2one(
        'hr.employee', string='Approver (GM)', compute='_compute_gm', store=True)
    gm_user_id = fields.Many2one(
        'res.users', string='GM User', compute='_compute_gm', store=True, index=True)

    approved_by_id = fields.Many2one('res.users', string='Decided By', readonly=True)
    approved_on = fields.Datetime(string='Decided On', readonly=True)
    refuse_reason = fields.Text(string='Refusal Reason', readonly=True)
    return_reason = fields.Text(
        string='Return Reason', readonly=True,
        help='Why the GM sent the request back. The requester corrects it '
             'and sends it again.')

    can_approve = fields.Boolean(compute='_compute_permissions')
    can_cancel = fields.Boolean(compute='_compute_permissions')
    can_review = fields.Boolean(compute='_compute_permissions')
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action')

    # ------------------------------------------------------------------
    @api.depends('department_id.x_effective_gm_id.user_id',
                 'company_id.x_default_gm_id.user_id', 'state')
    def _compute_gm(self):
        for rec in self:
            if rec.state == 'draft':
                # Unknown until it is sent: the requester's department is
                # stamped at submission.
                rec.gm_employee_id = rec.gm_user_id = False
                continue
            gm = rec.department_id.sudo().x_effective_gm_id \
                or rec.company_id.sudo().x_default_gm_id
            rec.gm_employee_id = gm
            rec.gm_user_id = gm.sudo().user_id

    @api.depends_context('uid')
    @api.depends('state', 'gm_user_id', 'requested_by_id')
    def _compute_permissions(self):
        user = self.env.user
        signs_for = user._ksw_signs_for_ids()
        for rec in self:
            rec.can_approve = rec.state == 'pending' and rec.gm_user_id.id in signs_for
            rec.can_cancel = rec.state in ('draft', 'pending', 'returned') and (
                rec.requested_by_id == user or user.has_group('base.group_system'))
        in_force = self.env['ksw.client.multiplier.rate'].sudo().search(
            [('request_id', 'in', self._origin.ids)]).request_id
        for rec in self:
            reviewable = rec.state == 'refused' or (
                rec.state == 'approved' and rec._origin in in_force)
            rec.can_review = reviewable and (
                (rec.gm_user_id.id in signs_for and rec.requested_by_id != user)
                or user.has_group('base.group_system'))

    @api.model
    def _pending_domain(self):
        """The steps a person takes on a request: the GM's decision, and the
        requester's correction of one the GM returned."""
        return ['|',
                '&', ('state', '=', 'pending'), ('gm_user_id', 'in', self.env.user._ksw_signs_for_ids()),
                '&', ('state', '=', 'returned'), ('requested_by_id', '=', self.env.uid)]

    @api.depends_context('uid')
    @api.depends('state', 'gm_user_id', 'requested_by_id')
    def _compute_is_pending_my_action(self):
        mine = self.sudo().search(self._pending_domain() + [('id', 'in', self.ids)])
        for rec in self:
            rec.x_is_pending_my_action = rec in mine

    def _search_is_pending_my_action(self, operator, value):
        # Odoo 19 hands '=' as 'in' with an OrderedSet (gotcha #24).
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        ids = self.sudo().search(self._pending_domain()).ids
        return [('id', 'in' if positive else 'not in', ids)]

    @api.model
    def _backdate_floor(self):
        value = self.env['ir.config_parameter'].sudo().get_param(
            'ksw_client_multiplier.backdate_floor', BACKDATE_FLOOR_DEFAULT)
        return fields.Date.to_date(value or BACKDATE_FLOOR_DEFAULT)

    @api.constrains('new_multiplier')
    def _check_multiplier(self):
        for rec in self:
            if rec.new_multiplier <= 0:
                raise at_field(
                    ValidationError(_('The new multiplier must be greater than zero.')),
                    rec, 'new_multiplier')

    # ------------------------------------------------------------------
    # Nothing changes after submission except through the actions below.
    # ------------------------------------------------------------------
    #: Set by the buttons only, never by a form or an RPC call: the status,
    #: who asked, who decided and what the request was measured against.
    ROUTE_FIELDS = frozenset({
        'state', 'name', 'requested_by_id', 'request_date', 'department_id', 'company_id',
        'old_multiplier', 'gm_employee_id', 'gm_user_id', 'approved_by_id', 'approved_on',
        'refuse_reason', 'return_reason'})

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            if not self.env.user.has_group(SUPERVISOR):
                raise UserError(_('Only a Water Delivery Supervisor can request a multiplier change.'))
            # Born a draft of the person who raises it, whatever was sent.
            vals_list = [{key: value for key, value in vals.items() if key not in self.ROUTE_FIELDS}
                         for vals in vals_list]
        return super().create(vals_list)

    #: What the GM may change while the request waits on him: the decision,
    #: never the client or the requester's reason.
    GM_EDITABLE = {'new_multiplier', 'effective_date'}

    def write(self, vals):
        if self.env.su:
            return super().write(vals)
        gm_edit = self.filtered(lambda r: r.state == 'pending')
        if gm_edit:
            if self != gm_edit:
                raise UserError(_('Save one request at a time.'))
            if not all(gm_edit.mapped('can_approve')) or set(vals) - self.GM_EDITABLE:
                raise UserError(_(
                    '%(ref)s is waiting for the GM. Only he can change it, and only '
                    'the new multiplier and the effective date.', ref=gm_edit[0].name))
            res = super().write(vals)
            for rec in gm_edit:
                rec._check_change()
                rec.sudo().old_multiplier = rec._value_before()
            return res
        locked = self.filtered(lambda r: r.state not in ('draft', 'returned'))
        if locked:
            raise UserError(_('%(ref)s has been sent and can no longer be edited.',
                              ref=locked[0].name))
        if 'client_id' in vals and self.filtered(lambda r: r.state == 'returned'):
            raise UserError(_('A returned request stays on its client; cancel it and '
                              'raise a new one for another client.'))
        if not self.env.user.has_group(SUPERVISOR):
            raise UserError(_('Only a Water Delivery Supervisor can edit a request.'))
        if self.ROUTE_FIELDS & set(vals):
            raise UserError(_('A request is sent, decided and cancelled only with its buttons.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and self.filtered(lambda r: r.state != 'draft'):
            raise UserError(_('A request that has been sent is kept; cancel it instead.'))
        return super().unlink()

    # ------------------------------------------------------------------
    def _check_change(self):
        """What a sent request must be: on or after the back-date floor, and
        an actual change. Checked at submission and on every GM edit."""
        self.ensure_one()
        floor = self._backdate_floor()
        if self.effective_date < floor:
            raise UserError(_(
                'The effective date cannot be before %(day)s: before that day '
                'driver trips were weighted on «رد الفاتورة», not on the '
                'client\'s multiplier.', day=floor))
        if self.new_multiplier <= 0:
            raise at_field(ValidationError(_('The new multiplier must be greater than zero.')), self, 'new_multiplier')
        before = self.client_id.sudo()._rate_on(self.effective_date)
        if before and abs(before.multiplier - self.new_multiplier) < 0.0001:
            raise UserError(_('%(client)s is already at %(value)s on that date.',
                              client=self.client_id.name, value=self.new_multiplier))

    def _check_no_other_pending(self):
        self.ensure_one()
        other = self.sudo().search([('client_id', '=', self.client_id.id),
                                    ('state', '=', 'pending'), ('id', '!=', self.id)], limit=1)
        if other:
            raise UserError(_('%(client)s already has a request waiting for the GM (%(ref)s).',
                              client=self.client_id.name, ref=other.name))

    def _value_before(self):
        before = self.client_id.sudo()._rate_on(self.effective_date)
        return before.multiplier if before else 0.0

    def action_submit(self):
        if not self.env.su and not self.env.user.has_group(SUPERVISOR):
            raise UserError(_('Only a Water Delivery Supervisor can send a request.'))
        for rec in self:
            if rec.state not in ('draft', 'returned'):
                raise UserError(_('%(ref)s has already been sent.', ref=rec.name))
            if rec.state == 'returned' and not self.env.su \
                    and rec.requested_by_id != self.env.user:
                raise UserError(_('Only %(user)s, who raised %(ref)s, can send it again.',
                                  user=rec.requested_by_id.name, ref=rec.name))
            resent = rec.state == 'returned'
            rec._check_change()
            rec._check_no_other_pending()
            employee = rec.requested_by_id.sudo().employee_id
            vals = {
                'state': 'pending',
                'old_multiplier': rec._value_before(),
                'department_id': employee.department_id.id,
                'company_id': (employee.company_id or rec.company_id).id,
                'return_reason': False,
            }
            if not rec.name or rec.name == '/':
                # A returned request keeps its reference.
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code(
                    'ksw.client.multiplier.request') or '/'
            rec.sudo().write(vals)
            if resent:
                rec._close_activities(_('Sent again'))
            if not rec.gm_user_id:
                raise UserError(_(
                    'No General Manager is set for %(dept)s, so nobody could approve '
                    'this request. Ask HR to set the department\'s General Manager '
                    '(or the company default GM).',
                    dept=rec.department_id.display_name or _('your department')))
            if rec.gm_user_id == rec.requested_by_id:
                # The GM role includes Supervisor (Oct 2026), so a GM can raise
                # a request; it must never land on his own desk.
                raise UserError(_(
                    'You are the General Manager who would approve this request, so '
                    'you cannot raise it yourself. Ask a Supervisor to raise it.'))
            rec.sudo().activity_schedule(
                'mail.mail_activity_data_todo', user_id=rec.gm_user_id.id,
                summary=_('Approve «الرد المضاعف» change for %(client)s', client=rec.client_id.name))
            rec.sudo().message_post(
                body=Markup(_('Sent to %(gm)s for approval: %(old)s → <b>%(new)s</b> from '
                              '%(day)s.<br/>Reason: %(reason)s')) % {
                    'gm': rec.gm_user_id.name, 'old': rec.old_multiplier,
                    'new': rec.new_multiplier, 'day': rec.effective_date, 'reason': rec.reason},
                subtype_xmlid='mail.mt_note')
        return True

    def action_return_open(self):
        self._check_gm()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Return to Requester'),
            'res_model': 'ksw.client.multiplier.refuse.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_request_id': self.id, 'default_mode': 'return'},
        }

    def _return(self, reason):
        """The GM sends it back to the requester to correct and resend."""
        self._check_gm()
        for rec in self:
            rec.sudo().write({'state': 'returned', 'return_reason': reason})
            rec._close_activities(_('Returned'))
            rec.sudo().activity_schedule(
                'mail.mail_activity_data_todo', user_id=rec.requested_by_id.id,
                summary=_('Correct and resend «الرد المضاعف» change for %(client)s',
                          client=rec.client_id.name))
            rec.sudo().message_post(
                body=Markup(_('Returned to %(user)s by %(gm)s.<br/>Reason: %(reason)s')) % {
                    'user': rec.requested_by_id.name, 'gm': self.env.user.name,
                    'reason': reason},
                partner_ids=rec.requested_by_id.partner_id.ids,
                subtype_xmlid='mail.mt_comment')

    def _check_gm(self):
        if self.env.su:
            return
        for rec in self:
            if rec.state != 'pending':
                raise UserError(_('%(ref)s is not waiting for approval.', ref=rec.name))
            if rec.requested_by_id == self.env.user:
                raise UserError(_('You cannot decide on a request you raised yourself (%(ref)s).',
                                  ref=rec.name))
            if rec.gm_user_id.id not in self.env.user._ksw_signs_for_ids():
                raise UserError(_('Only %(gm)s, the General Manager of %(dept)s, can decide on '
                                  '%(ref)s.', gm=rec.gm_user_id.name or _('the GM'),
                                  dept=rec.department_id.display_name or _('this department'),
                                  ref=rec.name))

    def action_approve(self):
        self._check_gm()
        for rec in self:
            if rec.state != 'pending':
                raise UserError(_('%(ref)s is not waiting for approval.', ref=rec.name))
            rec.sudo()._apply()
            rec.sudo().write({'state': 'approved', 'approved_by_id': self.env.user.id,
                              'approved_on': fields.Datetime.now()})
            rec._close_activities(_('Approved'))
            rec.sudo().message_post(
                body=Markup(_('Approved. %(client)s is at <b>%(new)s</b> from %(day)s; loads '
                              'before that keep %(old)s.')) % {
                    'client': rec.client_id.name, 'new': rec.new_multiplier,
                    'day': rec.effective_date, 'old': rec.old_multiplier},
                partner_ids=rec.requested_by_id.partner_id.ids,
                subtype_xmlid='mail.mt_comment')
            rec.client_id.sudo().message_post(
                body=Markup(_('«الرد المضاعف» %(old)s → <b>%(new)s</b> from %(day)s (%(ref)s, '
                              'approved by %(gm)s).')) % {
                    'old': rec.old_multiplier, 'new': rec.new_multiplier,
                    'day': rec.effective_date, 'ref': rec.name, 'gm': self.env.user.name},
                subtype_xmlid='mail.mt_note')
            rec.sudo()._after_approve()
        return True

    def _after_approve(self):
        """Hook: the value is in the history. Consumers that already used the
        old value for days from the effective date re-weight them here."""
        return True

    def _rate_until(self):
        """The last day this request's value applies: the day before the
        client's next dated change, or ``None`` when it is the latest."""
        self.ensure_one()
        later = self.env['ksw.client.multiplier.rate'].sudo().search([
            ('client_id', '=', self.client_id.id),
            ('date_from', '>', self.effective_date)], order='date_from', limit=1)
        return later.date_from - relativedelta(days=1) if later else None

    def _apply(self):
        """Add the approved value to the client's history, from its effective date."""
        Rate = self.env['ksw.client.multiplier.rate'].sudo()
        for rec in self:
            same_day = Rate.search([('client_id', '=', rec.client_id.id),
                                    ('date_from', '=', rec.effective_date)])
            vals = {'multiplier': rec.new_multiplier, 'source': 'request', 'request_id': rec.id}
            if same_day:
                same_day.write(vals)
            else:
                Rate.create(dict(vals, client_id=rec.client_id.id, date_from=rec.effective_date))

    def action_refuse_open(self):
        self._check_gm()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Refuse'),
            'res_model': 'ksw.client.multiplier.refuse.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_request_id': self.id},
        }

    def _refuse(self, reason):
        self._check_gm()
        for rec in self:
            rec.sudo().write({'state': 'refused', 'refuse_reason': reason,
                              'approved_by_id': self.env.user.id,
                              'approved_on': fields.Datetime.now()})
            rec._close_activities(_('Refused'))
            rec.sudo().message_post(
                body=Markup(_('Refused by %(gm)s.<br/>Reason: %(reason)s')) % {
                    'gm': self.env.user.name, 'reason': reason},
                partner_ids=rec.requested_by_id.partner_id.ids,
                subtype_xmlid='mail.mt_comment')

    def action_review_open(self):
        self._check_review()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Review Decision'),
            'res_model': 'ksw.client.multiplier.refuse.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_request_id': self.id, 'default_mode': 'review'},
        }

    def _check_review(self):
        for rec in self:
            if rec.state not in ('refused', 'approved'):
                raise UserError(_('Only a refused or approved request can have its decision '
                                  'reviewed (%(ref)s).', ref=rec.name))
            if rec.state == 'approved' and not rec._own_rate():
                holder = self.env['ksw.client.multiplier.rate'].sudo().search([
                    ('client_id', '=', rec.client_id.id),
                    ('date_from', '=', rec.effective_date)], limit=1).request_id
                raise UserError(_(
                    '%(ref)s is no longer in force: %(other)s replaced its value from '
                    '%(day)s. Review %(other)s instead.',
                    ref=rec.name, other=holder.name or _('a later change'),
                    day=rec.effective_date))
            if self.env.su:
                continue
            if not rec.can_review:
                raise UserError(_('Only %(gm)s, the General Manager of %(dept)s, or an '
                                  'administrator can review the decision on %(ref)s.',
                                  gm=rec.gm_user_id.name or _('the GM'),
                                  dept=rec.department_id.display_name or _('this department'),
                                  ref=rec.name))

    def _reopen(self, reason):
        """The decision is withdrawn (by the GM, or a super admin on his
        behalf): the request waits for the GM's decision again, checked as if
        it had just been sent. An approval is undone first."""
        self._check_review()
        for rec in self:
            if rec.state == 'approved':
                rec._reopen_approval(reason)
                continue
            rec._check_change()
            rec._check_no_other_pending()
            refused_on, refused_for = rec.approved_on, rec.refuse_reason
            rec.sudo().write({'state': 'pending', 'old_multiplier': rec._value_before(),
                              'refuse_reason': False, 'approved_by_id': False,
                              'approved_on': False})
            rec.sudo().activity_schedule(
                'mail.mail_activity_data_todo', user_id=rec.gm_user_id.id,
                summary=_('Approve «الرد المضاعف» change for %(client)s', client=rec.client_id.name))
            rec.sudo().message_post(
                body=Markup(_('Decision reviewed by %(user)s: the refusal of %(day)s is '
                              'withdrawn and the request is waiting for the decision of '
                              '%(gm)s again.<br/>Refused for: %(old)s<br/>'
                              'Reason for the review: %(reason)s')) % {
                    'user': self.env.user.name, 'gm': rec.gm_user_id.name,
                    'day': fields.Date.to_date(refused_on) if refused_on else '',
                    'old': refused_for or '', 'reason': reason},
                partner_ids=rec.requested_by_id.partner_id.ids,
                subtype_xmlid='mail.mt_comment')

    def _own_rate(self):
        """The history line this request wrote, while it is still its own."""
        self.ensure_one()
        return self.env['ksw.client.multiplier.rate'].sudo().search(
            [('request_id', '=', self.id)], limit=1)

    def _withdraw(self):
        """Put the client's history back as it was before this approval.

        ``old_multiplier`` is what was in force on the effective date when the
        GM approved. If an earlier approval wrote that same day, its line is
        handed back to it; if the value only carried on from before the day,
        the line goes."""
        self.ensure_one()
        line = self._own_rate()
        earlier = self.sudo().search([
            ('client_id', '=', self.client_id.id), ('state', '=', 'approved'),
            ('effective_date', '=', self.effective_date), ('id', '!=', self.id),
            ('approved_on', '<=', self.approved_on)], order='approved_on desc, id desc', limit=1)
        before = self.client_id.sudo()._rate_on(self.effective_date - relativedelta(days=1))
        if earlier:
            line.write({'multiplier': self.old_multiplier, 'request_id': earlier.id})
        elif not self.old_multiplier or (
                before and abs(before.multiplier - self.old_multiplier) < 0.0001):
            line.unlink()
        else:
            # A value of that very day that no request wrote: keep it.
            line.write({'multiplier': self.old_multiplier, 'request_id': False})

    def _reopen_approval(self, reason):
        approved_on, value = self.approved_on, self.new_multiplier
        self.sudo()._withdraw()
        self._check_change()
        self._check_no_other_pending()
        self.sudo().write({'state': 'pending', 'old_multiplier': self._value_before(),
                           'approved_by_id': False, 'approved_on': False})
        self.sudo().activity_schedule(
            'mail.mail_activity_data_todo', user_id=self.gm_user_id.id,
            summary=_('Approve «الرد المضاعف» change for %(client)s', client=self.client_id.name))
        self.sudo().message_post(
            body=Markup(_('Decision reviewed by %(user)s: the approval of %(day)s is '
                          'withdrawn. %(client)s is back at <b>%(old)s</b> from %(from)s '
                          '(was %(new)s), and the request is waiting for the decision of '
                          '%(gm)s again.<br/>Reason for the review: %(reason)s')) % {
                'user': self.env.user.name, 'gm': self.gm_user_id.name,
                'day': fields.Date.to_date(approved_on) if approved_on else '',
                'client': self.client_id.name, 'old': self.old_multiplier,
                'from': self.effective_date, 'new': value, 'reason': reason},
            partner_ids=self.requested_by_id.partner_id.ids,
            subtype_xmlid='mail.mt_comment')
        self.client_id.sudo().message_post(
            body=Markup(_('«الرد المضاعف» back to <b>%(old)s</b> from %(day)s: the approval '
                          'of %(ref)s (%(new)s) was withdrawn by %(user)s.')) % {
                'old': self.old_multiplier, 'day': self.effective_date, 'ref': self.name,
                'new': value, 'user': self.env.user.name},
            subtype_xmlid='mail.mt_note')
        self.sudo()._after_withdraw(value)

    def _after_withdraw(self, withdrawn_value):
        """Hook: the approved value ``withdrawn_value`` is out of the history.
        Consumers that re-weighed for it re-weigh back here."""
        return True

    def action_cancel(self):
        for rec in self:
            if not self.env.su and not rec.can_cancel:
                raise UserError(_('Only the requester can cancel %(ref)s, and only before '
                                  'the GM decides.', ref=rec.name))
            rec.sudo().write({'state': 'cancel'})
            rec._close_activities(_('Cancelled'))
        return True

    def _close_activities(self, feedback):
        self.sudo().activity_ids.action_feedback(feedback=feedback)

    def _open(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name,
                'res_id': self.id, 'view_mode': 'form', 'target': 'current'}
