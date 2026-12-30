"""Commission bank files and what became of each transfer (Dec 2026).

Every bank-file export is recorded as a ``ksw.pay.bank.file``: the file
itself, who exported it, and one line per employee it carried, with the
amount it carried. Each line then follows the transfer:

* ``sent``     — in the file, not yet marked paid;
* ``paid``     — the accountant marked it paid (Mark Paid);
* ``returned`` — paid, then sent back by the bank (Returned Transfers);
* ``replaced`` — a later file carried the same employee before this one
  was marked paid (a re-export), so this one is history;
* ``postponed`` — the accountant postponed his payment after this file
  was made, so this file is not the one that pays him.

A postponed payment (Dec 2026) is the accountant's "not with this
transfer": the employee is left out of every bank file and of Mark Paid
until he is taken off the list in Export Bank File. Nothing about his
right changes — the register line stays, unpaid, and the month stays
Approved until he is paid too.

A returned transfer is a real reversal, not a note: the register line is
no longer paid, so ``_months_paid_to`` stops counting the month for him,
the month goes back to Approved, the next bank file carries him again, and
the BAS transfer is reversed on a voucher of its own (the settlement
engine posts the difference: his ``payment:<line>`` item is no longer
wanted). Who is paid is still decided in one place — Mark Paid.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

ACCOUNTANT = 'KSW_commissions.group_commission_accountant'

FILE_LINE_STATES = [
    ('sent', 'In Bank File'),
    ('paid', 'Paid'),
    ('returned', 'Returned by Bank'),
    ('replaced', 'Replaced by a Later File'),
    ('postponed', 'Postponed Before Payment'),
]

PAYMENT_STATUSES = [
    ('not_sent', 'Not in a Bank File'),
    ('in_bank_file', 'In Bank File'),
    ('paid', 'Paid'),
    ('returned', 'Returned: Awaiting a New File'),
    ('postponed', 'Postponed'),
]

PAYMENT_PROGRESS = [
    ('unpaid', 'Not Paid Yet'),
    ('partly', 'Partly Paid'),
    ('paid', 'Paid'),
]


class KswPayBankFile(models.Model):
    _name = 'ksw.pay.bank.file'
    _description = 'Commission Bank File'
    _order = 'id desc'

    name = fields.Char(string='Reference', required=True, readonly=True,
                       copy=False, default=lambda s: _('New'))
    run_id = fields.Many2one('ksw.pay.run', string='Commission Month',
                             required=True, readonly=True, index=True,
                             ondelete='cascade')
    period = fields.Date(related='run_id.period', store=True)
    currency_id = fields.Many2one(related='run_id.currency_id')
    attachment_id = fields.Many2one('ir.attachment', string='File',
                                    readonly=True, ondelete='set null')
    file_name = fields.Char(related='attachment_id.name', string='File Name')
    export_mode = fields.Char(string='Exported As', readonly=True)
    value_date = fields.Date(readonly=True)
    is_reissue = fields.Boolean(
        string='Reissue', readonly=True,
        help='Carries at least one transfer the bank returned.')
    line_ids = fields.One2many('ksw.pay.bank.file.line', 'file_id',
                               string='Transfers', readonly=True)
    bank_account_ids = fields.Many2many(
        'res.partner.bank', string='Paying Accounts',
        compute='_compute_follow_up', store=True)
    line_count = fields.Integer(string='Employees',
                                compute='_compute_follow_up', store=True)
    total_amount = fields.Monetary(string='Total in File',
                                   compute='_compute_follow_up', store=True)
    paid_count = fields.Integer(string='Paid', compute='_compute_follow_up',
                                store=True)
    paid_amount = fields.Monetary(string='Paid Amount',
                                  compute='_compute_follow_up', store=True)
    sent_count = fields.Integer(string='Awaiting Payment',
                                compute='_compute_follow_up', store=True)
    returned_count = fields.Integer(string='Returned',
                                    compute='_compute_follow_up', store=True)
    returned_amount = fields.Monetary(string='Returned Amount',
                                      compute='_compute_follow_up', store=True)
    follow_state = fields.Selection(
        [('sent', 'Awaiting Payment'), ('partial', 'Partly Paid'),
         ('paid', 'Paid'), ('returned', 'Has Returned Transfers'),
         ('replaced', 'Replaced by a Later File')],
        string='Payment', compute='_compute_follow_up', store=True)

    @api.model_create_multi
    def create(self, vals_list):
        Seq = self.env['ir.sequence'].sudo()
        for vals in vals_list:
            if not vals.get('name') or vals['name'] == _('New'):
                vals['name'] = Seq.next_by_code('ksw.pay.bank.file') or '/'
        return super().create(vals_list)

    @api.depends('line_ids.state', 'line_ids.amount',
                 'line_ids.bank_account_id')
    def _compute_follow_up(self):
        for rec in self:
            lines = rec.line_ids

            def of(state):
                return lines.filtered(lambda l, s=state: l.state == s)

            sent, paid, returned = of('sent'), of('paid'), of('returned')
            rec.bank_account_ids = lines.bank_account_id
            rec.line_count = len(lines)
            rec.total_amount = sum(lines.mapped('amount'))
            rec.paid_count = len(paid)
            rec.paid_amount = sum(paid.mapped('amount'))
            rec.sent_count = len(sent)
            rec.returned_count = len(returned)
            rec.returned_amount = sum(returned.mapped('amount'))
            # Neither is a transfer this file still makes.
            inert = of('replaced') | of('postponed')
            if not lines or len(inert) == len(lines):
                rec.follow_state = 'replaced' if lines else 'sent'
            elif sent and not paid:
                rec.follow_state = 'sent'
            elif sent:
                rec.follow_state = 'partial'
            elif returned:
                rec.follow_state = 'returned'
            else:
                rec.follow_state = 'paid'

    def action_download(self):
        self.ensure_one()
        if not self.attachment_id:
            raise UserError(_('The file of %s is no longer stored.', self.name))
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % self.attachment_id.id,
            'target': 'new',
        }

    def action_open_run(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'ksw.pay.run',
            'res_id': self.run_id.id,
            'view_mode': 'form',
        }


class KswPayBankFileLine(models.Model):
    _name = 'ksw.pay.bank.file.line'
    _description = 'Commission Bank File: Transfer'
    _order = 'file_id desc, bank_account_id, employee_id'

    @api.depends('file_id', 'employee_id')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.file_id.display_name,
                rec.employee_id.name,
            ])) or str(rec.id)

    file_id = fields.Many2one('ksw.pay.bank.file', required=True,
                              ondelete='cascade', index=True)
    run_line_id = fields.Many2one('ksw.pay.run.line', string='Register Line',
                                  index=True, ondelete='set null')
    run_id = fields.Many2one(related='file_id.run_id', store=True)
    employee_id = fields.Many2one('hr.employee', readonly=True)
    bank_account_id = fields.Many2one('res.partner.bank',
                                      string='Paying Account', readonly=True)
    currency_id = fields.Many2one(related='file_id.currency_id')
    amount = fields.Monetary(readonly=True,
                             help='What this file transferred to him.')
    state = fields.Selection(FILE_LINE_STATES, default='sent', required=True,
                             readonly=True)
    paid_date = fields.Datetime(string='Paid On', readonly=True)
    returned_date = fields.Date(string='Returned On', readonly=True)
    return_reason = fields.Char(readonly=True)


class KswPayRunLine(models.Model):
    _inherit = 'ksw.pay.run.line'

    x_awaiting_reissue = fields.Boolean(
        string='Returned, Awaiting a New File', readonly=True, copy=False,
        help='The bank returned his transfer and no bank file has carried '
             'him since.')
    x_returned_date = fields.Date(string='Returned On', readonly=True,
                                  copy=False)
    x_returned_by = fields.Many2one('res.users', string='Return Recorded By',
                                    readonly=True, copy=False)
    x_return_reason = fields.Char(string='Return Reason', readonly=True,
                                  copy=False)
    x_return_count = fields.Integer(string='Times Returned', readonly=True,
                                    copy=False)
    x_bank_file_line_ids = fields.One2many(
        'ksw.pay.bank.file.line', 'run_line_id', string='Bank Files')
    x_payment_status = fields.Selection(
        PAYMENT_STATUSES, string='Payment',
        compute='_compute_payment_status', compute_sudo=True)

    @api.depends('x_paid', 'x_awaiting_reissue', 'x_payment_postponed',
                 'x_bank_file_line_ids.state')
    def _compute_payment_status(self):
        for line in self:
            last = line.x_bank_file_line_ids.sorted('id')[-1:]
            if line.x_paid:
                line.x_payment_status = 'paid'
            elif line.x_payment_postponed:
                line.x_payment_status = 'postponed'
            elif line.x_awaiting_reissue:
                line.x_payment_status = 'returned'
            elif last.state == 'sent':
                line.x_payment_status = 'in_bank_file'
            else:
                line.x_payment_status = 'not_sent'


class KswPayRun(models.Model):
    _inherit = 'ksw.pay.run'

    x_bank_file_ids = fields.One2many('ksw.pay.bank.file', 'run_id',
                                      string='Bank Files')
    x_bank_file_count = fields.Integer(compute='_compute_bank_follow_up')
    x_paid_line_count = fields.Integer(compute='_compute_bank_follow_up')
    x_returned_count = fields.Integer(
        string='Returned Transfers', compute='_compute_bank_follow_up')
    x_postponed_count = fields.Integer(
        string='Postponed Payments', compute='_compute_bank_follow_up')
    # The month is one state (Approved) from the GM's signature to the last
    # transfer; this says how far the paying has got.
    x_payment_progress = fields.Selection(
        PAYMENT_PROGRESS, string='Payment Progress',
        compute='_compute_bank_follow_up')
    # Same audience as the month's totals (TOTALS_GROUPS): GM, accountant,
    # commission Administrator, Settings administrator. Only read inside
    # a view element carrying exactly those groups (Odoo 19 Pitfalls #31).
    x_bank_totals_html = fields.Html(
        string='To Pay by Bank Account', compute='_compute_bank_totals_html',
        sanitize=False,
        groups='KSW_commissions.group_commission_gm,'
               'KSW_commissions.group_commission_accountant,'
               'KSW_commissions.group_commission_officer,base.group_system')

    # Home ▸ Waiting for you: an approved month has transfers left for the
    # accountant to export and mark paid — returned ones included.
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action')

    def _compute_bank_follow_up(self):
        for rec in self:
            lines = rec.sudo().line_ids
            rec.x_bank_file_count = len(rec.sudo().x_bank_file_ids)
            paid = lines.filtered('x_paid')
            rec.x_paid_line_count = len(paid)
            rec.x_returned_count = len(lines.filtered('x_awaiting_reissue'))
            rec.x_postponed_count = len(
                (lines - paid).filtered('x_payment_postponed'))
            if rec.state == 'paid':
                rec.x_payment_progress = 'paid'
            elif rec.state == 'approved':
                rec.x_payment_progress = 'partly' if paid else 'unpaid'
            else:
                rec.x_payment_progress = False

    def _compute_bank_totals_html(self):
        for rec in self:
            rec.x_bank_totals_html = rec.sudo()._bank_totals_table()

    def _bank_totals_table(self):
        """The per-account table on the month, like the payslip batch's
        NET Totals by Bank Account: what each transfer must carry and how
        much of it is paid."""
        self.ensure_one()
        groups = self._group_lines_by_bank_account()
        if not groups:
            return False
        cur = self.currency_id

        def money(amount):
            return Markup('%s') % '{:,.2f}'.format(amount or 0.0)

        head = Markup(
            '<table class="table table-sm o_list_table table-striped mb-0">'
            '<thead><tr>'
            '<th>%s</th><th class="text-end">%s</th>'
            '<th class="text-end">%s</th><th class="text-end">%s</th>'
            '<th class="text-end">%s</th><th class="text-end">%s</th>'
            '<th class="text-end">%s</th>'
            '<th>%s</th></tr></thead><tbody>'
        ) % (_('Account'), _('Employees'), _('Total to Pay'), _('Paid'),
             _('Still to Pay'), _('Of Which Postponed'), _('Returned'),
             _('Last Bank File'))
        body = Markup('')
        totals = [0, 0.0, 0.0, 0.0, 0, 0.0]
        rows = sorted(groups.items(),
                      key=lambda kv: -sum(kv[1].mapped('net_payable')))
        for bank, lines in rows:
            payable = lines.filtered(lambda l: l.net_payable > 0)
            total = sum(payable.mapped('net_payable'))
            paid = sum(payable.filtered('x_paid').mapped('net_payable'))
            postponed = sum(payable.filtered(
                lambda l: l.x_payment_postponed and not l.x_paid
            ).mapped('net_payable'))
            returned = len(lines.filtered('x_awaiting_reissue'))
            last = self.env['ksw.pay.bank.file.line'].search(
                [('run_line_id', 'in', lines.ids)], order='id desc', limit=1)
            totals = [totals[0] + len(payable), totals[1] + total,
                      totals[2] + paid, totals[3] + total - paid,
                      totals[4] + returned, totals[5] + postponed]
            left = total - paid
            body += Markup(
                '<tr><td>%s</td><td class="text-end">%s</td>'
                '<td class="text-end fw-bold">%s</td>'
                '<td class="text-end text-success">%s</td>'
                '<td class="text-end %s">%s</td>'
                '<td class="text-end text-muted">%s</td>'
                '<td class="text-end %s">%s</td><td>%s</td></tr>'
            ) % (bank.display_name or _('No bank account'), len(payable),
                 money(total), money(paid),
                 'text-warning fw-bold' if left > 0.005 else '', money(left),
                 money(postponed) if postponed else '',
                 'text-danger fw-bold' if returned else '', returned or '',
                 ('%s · %s' % (last.file_id.name, fields.Date.to_string(
                     fields.Datetime.context_timestamp(
                         self, last.file_id.create_date).date())))
                 if last else _('Not exported yet'))
        foot = Markup(
            '</tbody><tfoot><tr class="fw-bold"><td>%s</td>'
            '<td class="text-end">%s</td><td class="text-end">%s</td>'
            '<td class="text-end">%s</td><td class="text-end">%s</td>'
            '<td class="text-end">%s</td>'
            '<td class="text-end">%s</td><td>%s</td></tr></tfoot></table>'
        ) % (_('Total'), totals[0], money(totals[1]), money(totals[2]),
             money(totals[3]), money(totals[5]) if totals[5] else '',
             totals[4] or '', cur.name or '')
        return head + body + foot

    # -- Home ▸ Waiting for you ------------------------------------------
    # Two people's steps: the accountant's (an approved month to pay) and
    # the GM's (every department confirmed and approved, only Finalise
    # left — Dec 2026; it was on nobody's Home and months sat open).
    @api.model
    def _pending_domain(self):
        domain = [('state', '=', 'approved')] \
            if self.env.user.has_group(ACCOUNTANT) else [('id', '=', 0)]
        ready = self._ready_to_finalise_ids()
        if ready:
            domain = ['|'] + domain + [('id', 'in', ready)]
        return domain

    @api.depends_context('uid')
    @api.depends('state')
    def _compute_is_pending_my_action(self):
        mine = self.search([('id', 'in', self.ids)]
                           + self._pending_domain()) if self.ids else self
        for rec in self:
            rec.x_is_pending_my_action = rec in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if positive else ['!'] + domain

    # -- Payment follow-up -----------------------------------------------
    def _mark_lines_paid(self, lines, *args, **kwargs):
        to_pay = self._payable_now(lines)
        res = super()._mark_lines_paid(lines, *args, **kwargs)
        paid = to_pay.filtered('x_paid')
        if paid:
            self.env['ksw.pay.bank.file.line'].sudo().search([
                ('run_line_id', 'in', paid.ids), ('state', '=', 'sent'),
            ]).write({'state': 'paid', 'paid_date': fields.Datetime.now()})
            paid.sudo().write({'x_awaiting_reissue': False})
        return res

    def _return_lines(self, lines, reason, return_date=None,
                      journal_number=''):
        """The bank sent these transfers back: they are not paid.

        Un-pays the register lines (the month returns to Approved, so the
        next bank file carries them and Mark Paid pays them again), marks
        the bank-file transfers returned, and posts the reversal of their
        BAS transfer at once, as Mark Paid posted it. Returns the voucher
        (empty when BAS never held the transfer).
        """
        self.ensure_one()
        self._check_group(ACCOUNTANT, _(
            'Only the Commission Accountant can record a returned transfer.'))
        if self.state not in ('approved', 'paid'):
            raise UserError(_(
                'Only a transfer of an approved or paid month can be '
                'returned.'))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Say why the bank returned the transfer.'))
        lines = lines & self.line_ids
        if not lines:
            raise UserError(_('Select the employees whose transfer came back.'))
        unpaid = lines.filtered(lambda l: not l.x_paid)
        if unpaid:
            raise UserError(_(
                'Only a paid transfer can be returned. Not paid: %s',
                ', '.join(unpaid.employee_id.sudo().mapped('name'))))
        Settlement = self.env['ksw.pay.settlement']
        Settlement._check_writer()
        if not (journal_number or '').strip():
            raise UserError(_(
                'Enter the BAS journal number of the reversal.'))
        return_date = return_date or fields.Date.context_today(self)
        amounts = {l.id: l.net_payable for l in lines}
        for line in lines.sudo():
            line.write({
                'x_paid': False, 'x_paid_date': False, 'x_paid_by': False,
                'x_awaiting_reissue': True,
                'x_returned_date': return_date,
                'x_returned_by': self.env.uid,
                'x_return_reason': reason,
                'x_return_count': line.x_return_count + 1,
            })
        self.env['ksw.pay.bank.file.line'].sudo().search([
            ('run_line_id', 'in', lines.ids), ('state', '=', 'paid'),
        ]).write({'state': 'returned', 'returned_date': return_date,
                  'return_reason': reason})
        if self.state == 'paid':
            self.sudo().write({'state': 'approved'})
        try:
            voucher = Settlement._post_for_run(
                self, 'return', journal_number=journal_number,
                date=return_date, employees=lines.employee_id)
        except UserError as exc:
            raise UserError(_(
                'Return NOT recorded: the reversal could not be posted to '
                'BAS.\n\n%(reason)s',
                reason=exc.args[0] if exc.args else str(exc))) from exc
        body = Markup('<strong>%(t)s</strong><br/><b>%(l_by)s</b> %(by)s<br/>'
                      '<b>%(l_why)s</b> %(why)s<br/>') % {
            't': _('↩️ Transfers returned by the bank'),
            'l_by': _('Recorded by:'), 'by': self.env.user.name,
            'l_why': _('Reason:'), 'why': reason,
        }
        for line in lines:
            body += Markup('• %(name)s: %(amount).2f<br/>') % {
                'name': line.employee_id.sudo().name,
                'amount': amounts[line.id],
            }
        if voucher:
            body += Markup('🧾 %(l)s %(v)s<br/>') % {
                'l': _('BAS reversal posted on voucher'), 'v': voucher.name}
        body += Markup('<i>%s</i>') % _(
            'They are unpaid again: export a bank file (it carries only the '
            'unpaid employees), then Mark Paid.')
        self.sudo().message_post(body=body, subtype_xmlid='mail.mt_note')
        return voucher

    # -- Postponed payments ----------------------------------------------
    def _postponed_lines(self):
        """The payments of this month the accountant is holding back."""
        self.ensure_one()
        return self.sudo().line_ids.filtered(
            lambda l: l.x_payment_postponed and not l.x_paid)

    def _postpone_lines(self, lines, reason):
        """Leave these employees out of the payment for now.

        Not a refusal and not a return: nothing about the right changes.
        The line stays on the register, unpaid, with the deductions it
        already carries; ``_months_paid_to`` does not count the month for
        him; the month stays Approved until he is paid too. Bank files and
        Mark Paid both read ``_payable_now``, which skips him until
        ``_resume_lines``.

        A bank file already made that carries him is no longer the one to
        send: his transfer in it is marked postponed and the note says so.
        """
        self.ensure_one()
        self._check_group(ACCOUNTANT, _(
            'Only the Commission Accountant can postpone a payment.'))
        lines = (lines & self.line_ids).filtered(
            lambda l: not l.x_payment_postponed)
        if not lines:
            return lines
        if self.state != 'approved':
            raise UserError(_(
                'A payment can only be postponed on an approved month that '
                'is not fully paid yet.'))
        paid = lines.filtered('x_paid')
        if paid:
            raise UserError(_(
                'Already paid, so it cannot be postponed: %s. If the bank '
                'sent the transfer back, use Returned Transfers.',
                ', '.join(paid.employee_id.sudo().mapped('name'))))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Say why the payment is postponed.'))
        lines.sudo().write({
            'x_payment_postponed': True,
            'x_postpone_reason': reason,
            'x_postponed_by': self.env.uid,
            'x_postponed_date': fields.Datetime.now(),
        })
        in_file = self.env['ksw.pay.bank.file.line'].sudo().search([
            ('run_line_id', 'in', lines.ids), ('state', '=', 'sent')])
        files = in_file.file_id
        in_file.write({'state': 'postponed'})
        body = Markup('<strong>%(t)s</strong><br/><b>%(l_by)s</b> %(by)s<br/>'
                      '<b>%(l_why)s</b> %(why)s<br/>') % {
            't': _('⏸ Payments postponed'),
            'l_by': _('By:'), 'by': self.env.user.name,
            'l_why': _('Reason:'), 'why': reason,
        }
        for line in lines.sudo():
            body += Markup('• %(name)s: %(amount).2f<br/>') % {
                'name': line.employee_id.name, 'amount': line.net_payable,
            }
        if files:
            body += Markup('<strong>⚠ %(msg)s</strong><br/>') % {
                'msg': _('Already in bank file %(files)s: do not send that '
                         'file as it stands, export a new one.',
                         files=', '.join(files.mapped('name'))),
            }
        body += Markup('<i>%s</i>') % _(
            'They stay owed and the month stays open until they are paid. '
            'Bank files and Mark Paid leave them out. To pay them, take '
            'them off Postponed Payments in Export Bank File.')
        self.sudo().message_post(body=body, subtype_xmlid='mail.mt_note')
        return lines

    def _resume_lines(self, lines):
        """Take the postponement off: the next bank file carries them."""
        self.ensure_one()
        self._check_group(ACCOUNTANT, _(
            'Only the Commission Accountant can resume a postponed payment.'))
        lines = (lines & self.line_ids).filtered('x_payment_postponed')
        if not lines:
            return lines
        lines.sudo().write({
            'x_payment_postponed': False,
            'x_postpone_reason': False,
            'x_postponed_by': False,
            'x_postponed_date': False,
        })
        body = Markup('<strong>%(t)s</strong><br/><b>%(l_by)s</b> %(by)s<br/>') % {
            't': _('▶ Postponed payments resumed'),
            'l_by': _('By:'), 'by': self.env.user.name,
        }
        for line in lines.sudo():
            body += Markup('• %(name)s: %(amount).2f<br/>') % {
                'name': line.employee_id.name, 'amount': line.net_payable,
            }
        body += Markup('<i>%s</i>') % _(
            'They are in the next bank file; Mark Paid once it has gone out.')
        self.sudo().message_post(body=body, subtype_xmlid='mail.mt_note')
        return lines

    def action_open_return_wizard(self):
        self.ensure_one()
        self._check_group(ACCOUNTANT, _(
            'Only the Commission Accountant can record a returned transfer.'))
        if not self.sudo().line_ids.filtered('x_paid'):
            raise UserError(_('No transfer of this month is marked paid.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Returned Transfers'),
            'res_model': 'ksw.pay.run.return.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_run_id': self.id},
        }

    def action_open_bank_files(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Bank Files'),
            'res_model': 'ksw.pay.bank.file',
            'view_mode': 'list,form',
            'domain': [('run_id', '=', self.id)],
            'context': {'default_run_id': self.id},
        }
