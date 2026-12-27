"""The dialogs of an IT ticket: facts, the input, the effect before the
commit, one primary button named for the act, Discard."""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field

from ..models.helpdesk_ticket_category import AGENT


class HelpdeskTicketAssignWizard(models.TransientModel):
    _name = 'helpdesk.ticket.assign.wizard'
    _description = 'Assign IT Ticket'

    ticket_id = fields.Many2one('helpdesk.ticket', required=True, readonly=True)
    current_user_id = fields.Many2one(related='ticket_id.user_id', string='Now With')
    allowed_user_ids = fields.Many2many('res.users', compute='_compute_allowed')
    is_reassign = fields.Boolean(compute='_compute_allowed')
    user_id = fields.Many2one('res.users', string='Assign To', required=True, domain="[('id', 'in', allowed_user_ids)]")
    reason = fields.Char(help='Why it moves to someone else: the previous agent reads it.')
    load_html = fields.Html(compute='_compute_load_html', sanitize=False)

    @api.depends('ticket_id')
    def _compute_allowed(self):
        team = self.env.ref(AGENT).sudo().all_user_ids.filtered(lambda u: u.active and not u.share)
        for w in self:
            w.allowed_user_ids = team - w.ticket_id.employee_id.sudo().user_id
            w.is_reassign = bool(w.ticket_id.user_id)

    @api.depends('allowed_user_ids', 'user_id')
    def _compute_load_html(self):
        Ticket = self.env['helpdesk.ticket'].sudo()
        now = fields.Datetime.now()
        for w in self:
            users = w.allowed_user_ids._origin
            chosen = w.user_id._origin
            open_ = dict(Ticket._read_group([('user_id', 'in', users.ids), ('is_closed', '=', False)],
                                            ['user_id'], ['__count']))
            late = dict(Ticket._read_group([('user_id', 'in', users.ids), ('is_closed', '=', False),
                                            ('x_due_date', '<', now)], ['user_id'], ['__count']))
            rows = Markup('')
            for u in users.sorted(lambda u: (open_.get(u, 0), u.name)):
                cls = Markup(' class="is_changed"') if u == chosen else Markup('')
                rows += Markup('<tr%(c)s><td>%(n)s</td><td class="text-end">%(o)s</td>'
                               '<td class="text-end">%(l)s</td></tr>') % {
                    'c': cls, 'n': u.name, 'o': open_.get(u, 0), 'l': late.get(u, 0) or '-'}
            w.load_html = Markup(
                '<table class="o_ksw_plan"><thead><tr><th>%(h1)s</th><th class="text-end">%(h2)s</th>'
                '<th class="text-end">%(h3)s</th></tr></thead><tbody>%(r)s</tbody></table>') % {
                'h1': _('IT Team'), 'h2': _('Open'), 'h3': _('Late'), 'r': rows}

    def action_assign(self):
        self.ensure_one()
        t = self.ticket_id
        if not t.x_can_assign:
            raise UserError(_('Only the IT Team assigns tickets.'))
        if t.user_id and t.user_id != self.user_id and not (self.reason or '').strip():
            raise at_field(UserError(_('Say why it moves from %s: they will read it.', t.user_id.name)), self, 'reason')
        t._assign_to(self.user_id, reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}


class HelpdeskTicketAskWizard(models.TransientModel):
    _name = 'helpdesk.ticket.ask.wizard'
    _description = 'Ask the Requester'

    ticket_id = fields.Many2one('helpdesk.ticket', required=True, readonly=True)
    question = fields.Text(required=True)
    how_text = fields.Char(compute='_compute_how_text')

    @api.depends('ticket_id')
    def _compute_how_text(self):
        for w in self:
            t = w.ticket_id
            emp = t.employee_id.sudo().name
            if t.x_reply_user_id and t.x_reply_user_id == t.employee_id.sudo().user_id:
                w.how_text = _('%s gets it in Odoo and by email. The clock is paused until they reply.', emp)
            elif t.x_reply_user_id:
                w.how_text = _('%(emp)s has no login: %(who)s, who raised it, answers in Odoo.',
                               emp=emp, who=t.x_reply_user_id.name)
            else:
                w.how_text = _('%(emp)s has no login: call %(phone)s, then click Answer Received.', emp=emp,
                               phone=t.caller_mobile_phone or t.caller_work_phone or _('no phone on record'))

    def action_ask(self):
        self.ensure_one()
        self.ticket_id._do_ask(self.question.strip())
        return {'type': 'ir.actions.act_window_close'}


class HelpdeskTicketHoldWizard(models.TransientModel):
    _name = 'helpdesk.ticket.hold.wizard'
    _description = 'Put IT Ticket on Hold'

    ticket_id = fields.Many2one('helpdesk.ticket', required=True, readonly=True)
    reason = fields.Selection([('part', 'Waiting for a part'), ('other', 'Other')], required=True, default='part')
    expected_date = fields.Date(string='Expected')
    note = fields.Char(required=True, help='What it waits for: the requester reads it.')
    effect_text = fields.Char(compute='_compute_effect_text')

    @api.depends('reason')
    def _compute_effect_text(self):
        for w in self:
            w.effect_text = _('The clock is paused while it waits for the part; on the expected date it comes back '
                              'to your Home.') if w.reason == 'part' else \
                _('The clock keeps running: use this only for what IT itself waits on.')

    def action_hold(self):
        self.ensure_one()
        self.ticket_id._do_hold(self.reason, self.note.strip(), self.expected_date)
        return {'type': 'ir.actions.act_window_close'}


class HelpdeskTicketHandoverWizard(models.TransientModel):
    _name = 'helpdesk.ticket.handover.wizard'
    _description = 'Hand Over IT Ticket'

    ticket_id = fields.Many2one('helpdesk.ticket', required=True, readonly=True)
    mode = fields.Selection([('colleague', 'A Colleague'), ('vendor', 'A Vendor')], string='Carried Out By',
                            required=True, default='vendor')
    user_id = fields.Many2one('res.users', string='Colleague', domain=[('share', '=', False)])
    vendor_id = fields.Many2one('res.partner', string='Vendor',
                                help='The internet provider, printer company, Odoo partner... Add them as a contact if new.')
    reference = fields.Char(string="Vendor's Reference", help='Their ticket or case number.')
    expected_date = fields.Date(string='Expected Back')
    note = fields.Text(string='What to Do', required=True)
    asset_id = fields.Many2one(related='ticket_id.asset_id')
    repair_asset = fields.Boolean(string='The Asset Goes with Them', default=True,
                                  help="Record a repair on the asset: it shows In Repair, keeps its holder, and "
                                       "comes back when the ticket is resolved or taken back.")
    effect_text = fields.Char(compute='_compute_effect_text')

    @api.depends('mode', 'user_id', 'ticket_id')
    def _compute_effect_text(self):
        for w in self:
            agent = w.ticket_id.user_id.name or ''
            if w.mode == 'colleague':
                w.effect_text = _('%(who)s gets it on Home and by email and clicks Work Done to send it back to '
                                  '%(agent)s, who stays responsible. The clock keeps running.',
                                  who=w.user_id.name or _('The colleague'), agent=agent)
            else:
                w.effect_text = _('%s stays responsible. The clock is paused; on the expected date it comes back to '
                                  'your Home if the vendor has not finished.', agent)

    def action_hand_over(self):
        self.ensure_one()
        self.ticket_id._do_hand_over(self.mode, self.note.strip(), user=self.user_id, vendor=self.vendor_id,
                                     reference=self.reference, expected=self.expected_date,
                                     repair=self.mode == 'vendor' and self.repair_asset)
        return {'type': 'ir.actions.act_window_close'}


class HelpdeskTicketResolveWizard(models.TransientModel):
    _name = 'helpdesk.ticket.resolve.wizard'
    _description = 'Resolve IT Ticket'

    ticket_id = fields.Many2one('helpdesk.ticket', required=True, readonly=True)
    notes = fields.Html(string='How It Was Solved', compute='_compute_notes', store=True, readonly=False)
    solution = fields.Boolean(string='Reusable Solution',
                              help='Shown on new tickets of this type, so the next person may solve it alone.')
    solution_title = fields.Char(help='e.g. "Outlook keeps asking for the password"')
    child_count = fields.Integer(related='ticket_id.x_child_count')
    send_text = fields.Char(compute='_compute_send_text')

    @api.depends('ticket_id')
    def _compute_notes(self):
        for w in self:
            w.notes = w.ticket_id.resolution_notes

    @api.depends('ticket_id', 'child_count')
    def _compute_send_text(self):
        for w in self:
            t = w.ticket_id
            email = t._ksw_employee_email()
            parts = [_('Sent to %s with how it was solved.', email) if email else
                     _('%s has no email on record: tell them by phone.', t.employee_id.sudo().name)]
            if w.child_count == 1:
                parts.append(_('The ticket linked to this known issue is resolved with it, and its requester told.'))
            elif w.child_count:
                parts.append(_('The %s tickets linked to this known issue are resolved with it, and their '
                               'requesters told.', w.child_count))
            w.send_text = ' '.join(parts)

    def action_resolve(self):
        self.ensure_one()
        if self.solution and not (self.solution_title or '').strip():
            raise at_field(
                UserError(_('Give the reusable solution a title people will recognise.')),
                self, 'solution_title')
        self.ticket_id._do_resolve(self.notes, self.solution, self.solution_title)
        return {'type': 'ir.actions.act_window_close'}


class HelpdeskTicketNoteWizard(models.TransientModel):
    """One sentence and one button: Work Done, Cancel, Refuse, Mark as Known Issue."""
    _name = 'helpdesk.ticket.note.wizard'
    _description = 'IT Ticket Step'

    ticket_id = fields.Many2one('helpdesk.ticket', required=True, readonly=True)
    mode = fields.Selection([('work_done', 'Work Done'), ('cancel', 'Cancel'), ('refuse', 'Refuse'),
                             ('known_issue', 'Known Issue')], required=True, readonly=True)
    note = fields.Char(required=True)

    def action_confirm(self):
        self.ensure_one()
        note = self.note.strip()
        {'work_done': self.ticket_id._do_work_done, 'cancel': self.ticket_id._do_cancel,
         'refuse': self.ticket_id._do_refuse, 'known_issue': self.ticket_id._do_mark_known_issue}[self.mode](note)
        return {'type': 'ir.actions.act_window_close'}
