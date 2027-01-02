"""Payments and Analytic Items as worklists (Jan 2027).

Payments was Odoo's own list: "Manual Payment" on every row, the amount
twice, and nothing that says which payments were never set against an
invoice. Analytic Items had one column per analytic plan, seven of them,
each row filling one or two. Both are now on the report kit like the invoice
lists (``entry_pages``): the number with its day, who and what for, the
amount, a status, figures above the list that are also its filters, and the
row opened beside the list with the documents around it.

One rule names a payment's stage (``_payment_stage``): the row, the figures
and the tests all read it.
"""
from odoo import _, api, fields, models
from odoo.fields import Domain

#: (key, label, tone) of a payment's stage, in the order a payment lives.
PAYMENT_STAGES = [
    ('draft', 'Draft', 'info'),
    ('in_process', 'In Process', 'info'),
    ('on_account', 'On Account', 'warn'),
    ('paid', 'Paid', 'ok'),
    ('rejected', 'Rejected', 'bad'),
    ('canceled', 'Cancelled', 'muted'),
]
PAYMENT_TONES = {key: tone for key, _label, tone in PAYMENT_STAGES}
#: A payment that moved money (the figures count these).
MOVED = ('in_process', 'paid')
#: Posted with an entry, and its counterpart still open: set against no
#: invoice, or not against all of it.
ON_ACCOUNT = [('state', 'in', MOVED), ('is_reconciled', '=', False), ('move_id', '!=', False)]
#: The side of a payment's entry that invoices are set against.
COUNTERPART = ('asset_receivable', 'liability_payable')


class AccountPayment(models.Model):
    _name = 'account.payment'
    _inherit = ['account.payment', 'ksw.report.line.mixin']

    x_pp_stage = fields.Selection(
        [(key, label) for key, label, _tone in PAYMENT_STAGES], string='Stage',
        compute='_compute_payment_row')
    x_pp_stage_tone = fields.Char(string='Stage Colour', compute='_compute_payment_row')
    x_pp_stage_note = fields.Char(string='Stage Remarks', compute='_compute_payment_row')
    x_pp_when = fields.Char(string='Payment Day', compute='_compute_payment_row')
    x_pp_party = fields.Char(string='With', compute='_compute_payment_row')
    x_pp_party_note = fields.Char(string='Came From', compute='_compute_payment_row')
    x_pp_journal = fields.Char(string='Journal Name', compute='_compute_payment_row')
    x_pp_journal_note = fields.Char(string='Method in Words', compute='_compute_payment_row')
    x_pp_amount_note = fields.Char(string='Direction in Words', compute='_compute_payment_row')

    # ------------------------------------------------------------------
    # One rule for the stage
    # ------------------------------------------------------------------
    @api.model
    def _payment_stage(self, state, has_entry, reconciled):
        """The stage of a payment, from what is stored on it. On account: the
        money moved and no invoice (or not enough of one) was set against it.
        A payment with no entry of its own has nothing to match."""
        if state in MOVED and has_entry and not reconciled:
            return 'on_account'
        return state

    def _pp_left(self):
        """What of the payment is still on account: the part of its
        receivable (or payable) line no invoice was set against."""
        self.ensure_one()
        lines = self.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type in COUNTERPART)
        return abs(sum(lines.mapped('amount_residual')))

    def _pp_invoices(self):
        """The invoices and bills this payment was set against."""
        self.ensure_one()
        return self.reconciled_invoice_ids | self.reconciled_bill_ids

    @api.model
    def _pp_both_ways(self):
        """True on the page that lists money in and money out together."""
        return not self.env.context.get('default_payment_type')

    @api.depends_context('lang', 'tz', 'default_payment_type')
    @api.depends('state', 'is_reconciled', 'move_id', 'date', 'partner_id', 'memo', 'journal_id',
                 'payment_method_line_id', 'payment_type')
    def _compute_payment_row(self):
        Move = self.env['account.move']
        both = self._pp_both_ways()
        for payment in self:
            row = payment.sudo()
            stage = self._payment_stage(row.state, bool(row.move_id), row.is_reconciled)
            if stage == 'draft':
                note = _('not posted yet')
            elif stage == 'on_account':
                left = row._pp_left()
                note = (_('%s left', Move._ep_amount(self._number(left))) if left and row._pp_invoices()
                        else _('no invoice against it'))
            elif stage in MOVED:
                invoices = row._pp_invoices()
                note = (invoices.name if len(invoices) == 1
                        else _('%s invoices', len(invoices)) if invoices else False)
            else:
                note = False
            bas = (row.x_bas_document or '').strip() if 'x_bas_document' in row._fields else ''
            memo = (row.memo or '').strip()
            sources = [part for part in dict.fromkeys((bas, memo)) if part]
            method = row.payment_method_line_id
            payment.x_pp_stage = stage
            payment.x_pp_stage_tone = PAYMENT_TONES[stage]
            payment.x_pp_stage_note = note or False
            payment.x_pp_when = self._day(row.date) or False
            payment.x_pp_party = row.partner_id.name or memo or False
            payment.x_pp_party_note = Move._ep_line(
                sources[:1] + [part for part in sources[1:2] if len(part) <= 20]
            ) if row.partner_id else (bas if bas != memo else False) or False
            payment.x_pp_journal = row.journal_id.name or False
            # "Manual Payment" is every payment's method until a bank file or
            # a cheque is used: said only when it says something.
            payment.x_pp_journal_note = (
                method.name if method and method.payment_method_id.code != 'manual' else False)
            payment.x_pp_amount_note = (
                (_('received') if row.payment_type == 'inbound' else _('paid out'))
                if both and row.state != 'draft' else False)

    def action_open_payment(self):
        """The payment's own page (the number in the list is this link)."""
        self.ensure_one()
        return self._open_action(self)

    # ------------------------------------------------------------------
    # The band
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            return other
        Move = self.env['account.move']
        domain = Domain(domain or [])
        way = self.env.context.get('default_payment_type')

        def total(extra):
            [[count, amount]] = self._read_group(
                domain & Domain(extra), aggregates=['__count', 'amount_company_currency_signed:sum'])
            return count, abs(amount or 0.0)

        payments = lambda number: _('in %s payments', self._number(number, digits=0))  # noqa: E731
        figures = [self._figure('payments', _('Payments'), Move._ep_count(self.search_count(domain)))]
        if way != 'outbound':
            count, amount = total([('state', 'in', MOVED), ('payment_type', '=', 'inbound')])
            figures.append(self._figure(
                'received', _('Received'), Move._ep_money(amount),
                note=payments(count) if amount else '', optional=bool(way is None and not amount)))
        if way != 'inbound':
            count, amount = total([('state', 'in', MOVED), ('payment_type', '=', 'outbound')])
            figures.append(self._figure(
                'paid_out', _('Paid Out'), Move._ep_money(amount),
                note=payments(count) if amount else '', optional=bool(way is None and not amount)))
        # On account: what is left of those payments, not their whole amount.
        # Money in and money out are open on opposite sides: each is summed
        # on its own, or a refund would hide a receipt.
        count = self.search_count(domain & Domain(ON_ACCOUNT))
        left = 0.0
        for direction in (('inbound', 'outbound') if count else ()):
            [[residual]] = self.env['account.move.line']._read_group([
                ('payment_id', 'any', list(
                    domain & Domain(ON_ACCOUNT) & Domain('payment_type', '=', direction))),
                ('account_id.account_type', 'in', COUNTERPART), ('reconciled', '=', False),
            ], aggregates=['amount_residual:sum'])
            left += abs(residual or 0.0)
        figures.append(self._figure(
            'on_account', _('On Account'), Move._ep_money(left),
            note=payments(count) if left else '', search='ksw_on_account', tone='warn',
            title=_('What is left of the payments that no invoice was set against, '
                    'or not for their whole amount.')))
        waiting = self.search_count(domain & Domain('state', '=', 'in_process'))
        drafts = self.search_count(domain & Domain('state', '=', 'draft'))
        figures += [
            self._figure('in_process', _('In Process'), Move._ep_count(waiting),
                         search='state_in_process', optional=True),
            self._figure('draft', _('Draft'), Move._ep_count(drafts),
                         note=_('not posted yet') if drafts else '', search='state_draft',
                         optional=True),
        ]
        return {'figures': figures, 'shortcuts': []}

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def _pp_kind(self):
        self.ensure_one()
        if self.partner_type == 'supplier':
            return _('Vendor Payment') if self.payment_type == 'outbound' else _('Vendor Refund')
        return _('Customer Payment') if self.payment_type == 'inbound' else _('Customer Refund')

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        Move = self.env['account.move']
        fact = self._fact
        currency = row.company_currency_id.name or ''
        money = lambda amount: Move._ep_amount(self._number(abs(amount)), currency) if amount else ''  # noqa: E731
        stage = self.x_pp_stage
        invoices = row._pp_invoices()
        state = lambda record: self._selection_label(record, 'state')  # noqa: E731
        flow = [self._flow_doc(invoice, invoice._ep_kind(), invoice.invoice_date or invoice.date,
                               self._selection_label(invoice, 'x_ep_stage'))
                for invoice in invoices[:4]]
        flow.append(self._flow_doc(row, row._pp_kind(), row.date,
                                   self._selection_label(self, 'x_pp_stage'), current=True))
        if row.move_id:
            flow.append(self._flow_doc(row.move_id, _('Journal Entry'), row.move_id.date,
                                       state(row.move_id)))
        foreign = row.currency_id and row.currency_id != row.company_currency_id
        method = row.payment_method_line_id
        lines = [{
            'key': 'invoice-%s' % invoice.id,
            'name': invoice.name or '',
            'action': self._open_action(invoice),
            'value': money(invoice.amount_total_signed),
            'note': Move._ep_line([self._day(invoice.invoice_date or invoice.date),
                                   self._selection_label(invoice, 'x_ep_stage')]),
            'tone': '',
        } for invoice in invoices]
        return {
            'id': self.id,
            'kind': row._pp_kind(),
            'chip': {'text': self._selection_label(self, 'x_pp_stage'),
                     'tone': PAYMENT_TONES.get(stage, '')},
            'title': row.name if row.name and row.name != '/' else _('Draft'),
            'date': Move._ep_line([self._day(row.date), row.journal_id.name]),
            'open': self._open_action(self),
            'actions': [],
            'flow': flow if len(flow) > 1 else [],
            'sections': [{'title': _('Payment'), 'facts': [f for f in (
                fact(_('Vendor') if row.partner_type == 'supplier' else _('Customer'),
                     row.partner_id.name, 'partner_id', row.partner_id),
                fact(_('Amount'), money(row.amount_company_currency_signed)),
                fact(_('Left on Account'), money(row._pp_left()) if stage == 'on_account' else ''),
                fact(_('In Its Currency'),
                     Move._ep_amount(self._number(row.amount), row.currency_id.name) if foreign else ''),
                fact(_('Journal'), row.journal_id.name, 'journal_id', row.journal_id),
                fact(_('Method'), method.name if method.payment_method_id.code != 'manual' else ''),
                fact(_('Bank Account'), row.partner_bank_id.display_name),
                fact(_('Memo'), row.memo),
                fact(_('BAS Document'),
                     row.x_bas_document if 'x_bas_document' in row._fields
                     and row.x_bas_document != row.memo else ''),
            ) if f['value']]}],
            'lists': [{
                'key': 'invoices', 'title': _('Set Against'), 'lines': lines[:8],
                'more': max(len(lines) - 8, 0),
                'empty': (_('No invoice was set against this payment yet.')
                          if stage == 'on_account' else _('No invoice on this payment.')),
            }],
            'siblings': [],
        }


class AccountAnalyticLine(models.Model):
    _name = 'account.analytic.line'
    _inherit = ['account.analytic.line', 'ksw.report.line.mixin']

    x_ap_entry = fields.Char(string='Entry Number', compute='_compute_analytic_row')
    x_ap_when = fields.Char(string='Item Day', compute='_compute_analytic_row')
    x_ap_account = fields.Char(string='Account in Words', compute='_compute_analytic_row')
    x_ap_centre = fields.Char(string='Cost Centre in Words', compute='_compute_analytic_row')
    x_ap_centre_note = fields.Char(string='Second Cost Centre', compute='_compute_analytic_row')
    x_ap_party = fields.Char(string='Partner Name', compute='_compute_analytic_row')

    def _ap_centres(self):
        """[(plan name, analytic account, field)] of the plans this item fills."""
        self.ensure_one()
        found = []
        for fname in self._get_plan_fnames():
            account = self[fname]
            if account:
                found.append((account.root_plan_id.name or account.plan_id.name, account, fname))
        return found

    @api.depends_context('lang', 'tz')
    @api.depends(lambda self: ['date', 'name', 'ref', 'partner_id'] + self._get_plan_fnames())
    def _compute_analytic_row(self):
        for item in self:
            row = item.sudo()
            entry = row.move_line_id.move_id
            centres = [account.display_name for _plan, account, _fname in row._ap_centres()]
            item.x_ap_entry = entry.name or row.ref or False
            item.x_ap_when = self._day(row.date) or False
            item.x_ap_account = row.general_account_id.display_name or False
            item.x_ap_centre = centres[0] if centres else False
            item.x_ap_centre_note = ' · '.join(centres[1:3]) or False
            item.x_ap_party = row.partner_id.name or False

    def action_open_entry(self):
        """The journal entry the item was booked by (the number in the list is
        this link); the item's own page where it has none."""
        self.ensure_one()
        entry = self.sudo().move_line_id.move_id
        return self._open_action(entry) if entry else self._open_action(self)

    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            return other
        Move = self.env['account.move']
        domain = Domain(domain or [])

        def total(extra):
            [[count, amount]] = self._read_group(
                domain & Domain(extra), aggregates=['__count', 'amount:sum'])
            return count, amount or 0.0

        everything, net = total([])
        earned_count, earned = total([('amount', '>', 0)])
        cost_count, cost = total([('amount', '<', 0)])
        items = lambda number: _('in %s items', self._number(number, digits=0))  # noqa: E731
        unit = lambda text: [{'text': text, 'unit': self.env.company.currency_id.name}]  # noqa: E731
        return {'figures': [
            self._figure('items', _('Analytic Items'), Move._ep_count(everything)),
            self._figure('revenue', _('Revenue'), Move._ep_money(earned),
                         note=items(earned_count) if earned else '', search='ksw_revenue'),
            self._figure('costs', _('Costs'), Move._ep_money(abs(cost)),
                         note=items(cost_count) if cost else '', search='ksw_costs'),
            self._figure('net', _('Net'), unit(self._number(net)) if net else [],
                         note=_('revenue less costs'), optional=True),
        ], 'shortcuts': []}

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        Move = self.env['account.move']
        fact = self._fact
        currency = (row.currency_id or row.company_id.currency_id).name or ''
        entry = row.move_line_id.move_id
        account = row.general_account_id
        product = row.product_id
        flow = []
        if entry:
            flow = [
                self._flow_doc(entry, entry._ep_kind() or _('Entry'), entry.invoice_date or entry.date,
                               self._selection_label(entry, 'x_ep_stage')),
                self._flow_doc(row, _('Analytic Item'), row.date, '', current=True),
            ]
        earned = row.amount > 0
        centres = [fact(plan, account_.display_name, fname, account_)
                   for plan, account_, fname in row._ap_centres()]
        quantity = (Move._ep_amount(self._number(row.unit_amount), row.product_uom_id.name or '')
                    if row.unit_amount else '')
        return {
            'id': self.id,
            'kind': _('Analytic Item'),
            'chip': ({'text': _('Revenue'), 'tone': 'ok'} if earned
                     else {'text': _('Cost'), 'tone': 'warn'} if row.amount else
                     {'text': _('Nothing'), 'tone': 'muted'}),
            'title': entry.name or row.ref or row.name or '',
            'date': self._day(row.date),
            'open': self._open_action(entry) if entry else self._open_action(self),
            'actions': [],
            'flow': flow,
            'sections': [
                {'title': _('Charged To'), 'facts': centres},
                {'title': _('This Item'), 'facts': [f for f in (
                    fact(_('Description'), row.name),
                    fact(_('Amount'), Move._ep_amount(self._number(row.amount), currency)),
                    fact(_('Account'), account.display_name, 'general_account_id', account),
                    fact(_('Partner'), row.partner_id.name, 'partner_id', row.partner_id),
                    fact(_('Item'), product.display_name, 'product_id', product),
                    fact(_('Quantity'), quantity),
                    fact(_('Reference'), row.ref if entry and row.ref != entry.name else ''),
                ) if f['value']]},
            ],
            'lists': [],
            'siblings': [],
        }
