"""The dialogs of an HR request: facts, the input, the effect before the
commit, one primary button named for the act, Discard."""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang
from odoo.addons.KSW_form_guide import at_field

from ..models.hr_desk import TEAM


class KswHrTicketAssignWizard(models.TransientModel):
    _name = 'ksw.hr.ticket.assign.wizard'
    _description = 'Assign HR Request'

    ticket_id = fields.Many2one('ksw.hr.ticket', required=True, readonly=True)
    current_user_id = fields.Many2one(related='ticket_id.user_id', string='Now With')
    allowed_user_ids = fields.Many2many('res.users', compute='_compute_allowed')
    user_id = fields.Many2one('res.users', string='Assign To', required=True,
                              domain="[('id', 'in', allowed_user_ids)]")
    reason = fields.Char(help='Why it moves to someone else: the previous handler reads it.')
    load_html = fields.Html(compute='_compute_load_html', sanitize=False)
    is_reassign = fields.Boolean(compute='_compute_allowed')

    @api.depends('ticket_id')
    def _compute_allowed(self):
        team = self.env.ref(TEAM).sudo().all_user_ids.filtered(lambda u: u.active and not u.share)
        for w in self:
            w.allowed_user_ids = team - w.ticket_id.employee_id.sudo().user_id
            w.is_reassign = bool(w.ticket_id.user_id)

    @api.depends('allowed_user_ids', 'user_id')
    def _compute_load_html(self):
        Ticket = self.env['ksw.hr.ticket'].sudo()
        now = fields.Datetime.now()
        for w in self:
            # In the dialog the record is new: its x2many holds NewIds; read by the real ids.
            users = w.allowed_user_ids._origin
            chosen = w.user_id._origin
            open_ = dict(Ticket._read_group([('user_id', 'in', users.ids), ('is_closed', '=', False)],
                                            ['user_id'], ['__count']))
            late = dict(Ticket._read_group([('user_id', 'in', users.ids), ('is_closed', '=', False),
                                            ('x_due_date', '<', now)], ['user_id'], ['__count']))
            rows = Markup('')
            for u in users.sorted(lambda u: (open_.get(u, 0), u.name)):
                cls = ' class="is_changed"' if u == chosen else ''
                rows += Markup('<tr%(c)s><td>%(n)s</td><td class="text-end">%(o)s</td>'
                               '<td class="text-end">%(l)s</td></tr>') % {
                    'c': Markup(cls), 'n': u.name, 'o': open_.get(u, 0), 'l': late.get(u, 0) or '-'}
            w.load_html = Markup(
                '<table class="o_ksw_plan"><thead><tr><th>%(h1)s</th><th class="text-end">%(h2)s</th>'
                '<th class="text-end">%(h3)s</th></tr></thead><tbody>%(r)s</tbody></table>') % {
                'h1': _('HR Desk Team'), 'h2': _('Open'), 'h3': _('Overdue'), 'r': rows}

    def action_assign(self):
        self.ensure_one()
        ticket = self.ticket_id
        if not ticket.x_can_assign:
            raise UserError(_('Only the HR Desk Manager and the Coordinators assign requests.'))
        if ticket.user_id and ticket.user_id != self.user_id and not (self.reason or '').strip():
            raise at_field(
                UserError(_('Say why it moves from %s: they will read it.', ticket.user_id.name)),
                self, 'reason')
        if self.user_id not in self.allowed_user_ids:
            raise UserError(_('Choose someone from the HR Desk Team other than the employee.'))
        ticket._assign_to(self.user_id, reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}


class KswHrTicketAskWizard(models.TransientModel):
    _name = 'ksw.hr.ticket.ask.wizard'
    _description = 'Ask the Employee'

    ticket_id = fields.Many2one('ksw.hr.ticket', required=True, readonly=True)
    question = fields.Text(required=True)
    how_text = fields.Char(compute='_compute_how_text')

    @api.depends('ticket_id')
    def _compute_how_text(self):
        for w in self:
            t = w.ticket_id
            if t.x_reply_user_id and t.x_reply_user_id == t.employee_id.sudo().user_id:
                w.how_text = _('%s gets it in Odoo and by email; the request waits for the reply.',
                               t.employee_id.sudo().name)
            elif t.x_reply_user_id:
                w.how_text = _('%(emp)s has no login: %(who)s, who raised it, answers in Odoo.',
                               emp=t.employee_id.sudo().name, who=t.x_reply_user_id.name)
            else:
                phone = t.caller_mobile_phone or t.caller_work_phone or _('no phone on record')
                w.how_text = _('%(emp)s has no login: call %(phone)s, then click Answer Received.',
                               emp=t.employee_id.sudo().name, phone=phone)

    def action_ask(self):
        self.ensure_one()
        self.ticket_id._do_ask(self.question.strip())
        return {'type': 'ir.actions.act_window_close'}


class KswHrTicketResolveWizard(models.TransientModel):
    _name = 'ksw.hr.ticket.resolve.wizard'
    _description = 'Resolve HR Request'

    ticket_id = fields.Many2one('ksw.hr.ticket', required=True, readonly=True)
    letter_type = fields.Selection(related='ticket_id.letter_type')
    # Not required= on the field: a stored compute that comes out empty would fail create()
    # on NOT NULL. The dialog asks for it and _do_resolve refuses an empty one.
    response = fields.Html(compute='_compute_response', store=True, readonly=False)
    preview_html = fields.Html(compute='_compute_preview_html', sanitize=False)
    send_text = fields.Char(compute='_compute_preview_html')

    @api.depends('ticket_id')
    def _compute_response(self):
        for w in self:
            w.response = w.ticket_id.response or (
                Markup('<p>%s</p>') % _('Your certificate is attached. It can also be collected from HR.')
                if w.ticket_id.letter_type else False)

    @api.depends('ticket_id')
    def _compute_preview_html(self):
        for w in self:
            t = w.ticket_id
            email = t._ksw_employee_email()
            if not email:
                w.send_text = _('%s has no email on record: tell them by phone that it is ready.',
                                t.employee_id.sudo().name)
            elif t.letter_type:
                w.send_text = _('Sent to %s with the response and the certificate.', email)
            else:
                w.send_text = _('Sent to %s with the response.', email)
            if not t.letter_type:
                w.preview_html = False
                continue
            d = t._ksw_certificate_data()
            money = lambda v: formatLang(self.env, v, currency_obj=d['currency'])  # noqa: E731
            rows = [(_('Employee'), d['emp'].name), (_('ID No.'), d['id_no'] or '-'),
                    (_('Nationality'), d['nationality_en'] or '-'), (_('Job'), d['job'] or '-'),
                    (_('Joined'), d['joined_txt'] or '-'), (_('Addressed To'), d['addressed_to'])]
            if t.letter_type == 'salary':
                rows += [(_('Basic Salary'), money(d['basic'])), (_('Housing'), money(d['housing'])),
                         (_('Transport'), money(d['transport'])), (_('Other Allowances'), money(d['other']))]
            body = Markup('').join(Markup('<tr><td>%s</td><td>%s</td></tr>') % r for r in rows)
            foot = Markup('<tfoot><tr><td>%s</td><td>%s</td></tr></tfoot>') % (
                _('Total Monthly Salary'), money(d['total'])) if t.letter_type == 'salary' else Markup('')
            missing = [label for label, val in rows[:5] if val == '-']
            if t.letter_type == 'salary' and not d['basic']:
                missing.append(_('Basic Salary'))
            warn = Markup('<div class="o_ksw_next o_ksw_next_warn"><i class="fa fa-exclamation-triangle"/>'
                          '<span class="o_ksw_next_text">%s</span></div>') % _(
                'Missing on the employee record: %s. Complete it first, or the certificate prints it empty.',
                ', '.join(missing)) if missing else Markup('')
            w.preview_html = warn + Markup(
                '<table class="o_ksw_plan"><thead><tr><th>%(h)s</th><th></th></tr></thead>'
                '<tbody>%(b)s</tbody>%(f)s</table>') % {
                'h': _('The certificate will state'), 'b': body, 'f': foot}

    def action_resolve(self):
        self.ensure_one()
        self.ticket_id._do_resolve(self.response)
        return {'type': 'ir.actions.act_window_close'}


class KswHrTicketWithdrawWizard(models.TransientModel):
    _name = 'ksw.hr.ticket.withdraw.wizard'
    _description = 'Withdraw HR Request'

    ticket_id = fields.Many2one('ksw.hr.ticket', required=True, readonly=True)
    reason = fields.Char(required=True)

    def action_withdraw(self):
        self.ensure_one()
        self.ticket_id._do_withdraw(self.reason.strip())
        return {'type': 'ir.actions.act_window_close'}


class KswHrTicketRefuseWizard(models.TransientModel):
    _name = 'ksw.hr.ticket.refuse.wizard'
    _description = 'Refuse Request'

    ticket_id = fields.Many2one('ksw.hr.ticket', required=True, readonly=True)
    reason = fields.Char(required=True)

    def action_refuse(self):
        self.ensure_one()
        self.ticket_id._do_refuse(self.reason.strip())
        return {'type': 'ir.actions.act_window_close'}


class KswHrTicketHandoverWizard(models.TransientModel):
    """HR decides how the work is done: by a colleague in another department,
    or by an outside agent. The handler stays responsible either way."""
    _name = 'ksw.hr.ticket.handover.wizard'
    _description = 'Hand Over'

    ticket_id = fields.Many2one('ksw.hr.ticket', required=True, readonly=True)
    mode = fields.Selection([('colleague', 'A Colleague'), ('external', 'An External Agent')],
                            string='Carried Out By', required=True, default='colleague')
    user_id = fields.Many2one('res.users', string='Colleague', domain=[('share', '=', False)])
    partner_id = fields.Many2one('res.partner', string='External Agent',
                                 help='The agent (معقب), contractor or vendor. Add them as a contact if new.')
    reference = fields.Char(string="Agent's Reference")
    fee = fields.Monetary(string='Agreed Fee', currency_field='currency_id')
    currency_id = fields.Many2one(related='ticket_id.company_id.currency_id')
    expected_date = fields.Date(string='Expected Back')
    note = fields.Text(string='What to Do', required=True)
    effect_text = fields.Char(compute='_compute_effect_text')

    @api.depends('mode', 'user_id', 'partner_id', 'expected_date')
    def _compute_effect_text(self):
        for w in self:
            handler = w.ticket_id.user_id.name or ''
            if w.mode == 'colleague':
                who = w.user_id.name or _('The colleague')
                w.effect_text = _('%(who)s gets it on Home and by email, sees only this request, and clicks Work '
                                  'Done to send it back to %(handler)s, who stays responsible.',
                                  who=who, handler=handler)
            else:
                w.effect_text = _('%(handler)s stays responsible. On the expected date it returns to your Home '
                                  'if the agent has not finished. The requester sees "In progress with HR".',
                                  handler=handler)

    def action_hand_over(self):
        self.ensure_one()
        self.ticket_id._do_hand_over(self.mode, self.note.strip(), user=self.user_id, partner=self.partner_id,
                                     reference=self.reference, fee=self.fee, expected=self.expected_date)
        return {'type': 'ir.actions.act_window_close'}


class KswHrTicketWorkDoneWizard(models.TransientModel):
    _name = 'ksw.hr.ticket.work.done.wizard'
    _description = 'Work Done'

    ticket_id = fields.Many2one('ksw.hr.ticket', required=True, readonly=True)
    note = fields.Text(string='What Was Done', required=True)

    def action_done(self):
        self.ensure_one()
        self.ticket_id._do_work_done(self.note.strip())
        return {'type': 'ir.actions.act_window_close'}
