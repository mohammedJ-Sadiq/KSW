"""The accounting lists as worklists (Jan 2027): Invoices, Credit Notes,
Debit Notes, Bills, Refunds, Journal Entries, Entries to Review and Journal
Items.

They were Odoo's own lists with the BAS columns added: a number cut to
"INV/2026/…", the customer cut, the branch cut, a Company column on one
company, and nothing that says what is late. They are now on the report kit:
the number with its day, who it is with and the document it came from, the
branch, the amount with what it is before VAT, what is left to pay, and a
status that says how late. A row opens beside the list with its lines, its
payments and the documents around it.

One rule names the stage of a document (``_entry_stage``): the row, the
figures above the list and the tests all read it.
"""
from odoo import _, api, fields, models
from odoo.fields import Domain

INVOICE_TYPES = ('out_invoice', 'out_refund', 'out_receipt', 'in_invoice', 'in_refund', 'in_receipt')
SALE_TYPES = ('out_invoice', 'out_refund', 'out_receipt')
LINES = 8               # lines listed in an opened row

#: (key, label, tone) of a document's stage, in the order a document lives.
ENTRY_STAGES = [
    ('draft', 'Draft', 'info'),
    ('posted', 'Posted', 'ok'),
    ('to_review', 'To Review', 'warn'),
    ('not_paid', 'Not Paid', 'warn'),
    ('overdue', 'Overdue', 'bad'),
    ('partial', 'Partially Paid', 'warn'),
    ('partial_overdue', 'Partially Paid, Overdue', 'bad'),
    ('in_payment', 'In Payment', 'info'),
    ('paid', 'Paid', 'ok'),
    ('reversed', 'Reversed', 'muted'),
    ('cancel', 'Cancelled', 'muted'),
]
STAGE_TONES = {key: tone for key, _label, tone in ENTRY_STAGES}


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'ksw.report.line.mixin']

    x_ep_stage = fields.Selection(
        [(key, label) for key, label, _tone in ENTRY_STAGES], string='Stage',
        compute='_compute_entry_row')
    x_ep_stage_tone = fields.Char(string='Stage Colour', compute='_compute_entry_row')
    x_ep_stage_note = fields.Char(string='Stage Remarks', compute='_compute_entry_row')
    x_ep_when = fields.Char(string='Document Day', compute='_compute_entry_row')
    x_ep_party = fields.Char(string='With', compute='_compute_entry_row')
    x_ep_party_note = fields.Char(string='Came From', compute='_compute_entry_row')
    x_ep_branch = fields.Char(string='Branch Name', compute='_compute_entry_row')
    x_ep_branch_note = fields.Char(string='Sale Terms in Words', compute='_compute_entry_row')
    x_ep_journal = fields.Char(string='Journal Name', compute='_compute_entry_row')
    x_ep_journal_note = fields.Char(string='Document Type in Words', compute='_compute_entry_row')
    x_ep_amount_note = fields.Char(string='Before VAT, in Words', compute='_compute_entry_row')
    x_ep_due_note = fields.Char(string='Due Day', compute='_compute_entry_row')

    # ------------------------------------------------------------------
    # One rule for the stage
    # ------------------------------------------------------------------
    @api.model
    def _entry_stage(self, state, payment_state, is_invoice, overdue, checked=True):
        """The stage of a document, from what is stored on it."""
        if state in ('draft', 'cancel'):
            return state
        if payment_state == 'reversed':
            return 'reversed'
        if not is_invoice:
            return 'posted' if checked else 'to_review'
        if payment_state in ('paid', 'in_payment'):
            return payment_state
        if payment_state == 'partial':
            return 'partial_overdue' if overdue else 'partial'
        if payment_state == 'not_paid':
            return 'overdue' if overdue else 'not_paid'
        return 'posted'

    def _ep_days_late(self, today=None):
        """Days past the due day (negative: days still to go; None: no due day)."""
        self.ensure_one()
        if not self.invoice_date_due:
            return None
        return ((today or fields.Date.context_today(self)) - self.invoice_date_due).days

    @api.model
    def _ep_amount(self, number, unit=''):
        """A figure and its unit, each in its own direction."""
        return '\u2068%s\u2069 \u2068%s\u2069' % (number, unit) if unit else '\u2068%s\u2069' % number

    @api.model
    def _ep_line(self, parts):
        return ' · '.join('\u2068%s\u2069' % part for part in parts if part)

    @api.depends_context('lang', 'tz')
    @api.depends('state', 'payment_state', 'move_type', 'checked', 'invoice_date', 'date',
                 'invoice_date_due', 'partner_id', 'ref', 'invoice_origin', 'journal_id',
                 'amount_untaxed_signed', 'amount_tax_signed', 'amount_residual_signed')
    def _compute_entry_row(self):
        today = fields.Date.context_today(self)
        for move in self:
            row = move.sudo()
            invoice = row.move_type in INVOICE_TYPES
            late = row._ep_days_late(today)
            open_ = (invoice and row.state == 'posted'
                     and row.payment_state in ('not_paid', 'partial'))
            stage = self._entry_stage(
                row.state, row.payment_state, invoice, bool(open_ and late and late > 0),
                checked=row.checked)
            if stage == 'draft':
                note = _('not posted yet')
            elif stage in ('overdue', 'partial_overdue'):
                note = _('%s days late', late) if late > 1 else _('a day late')
            elif stage in ('not_paid', 'partial') and late is not None:
                note = (_('due today') if late == 0
                        else _('due in %s days', -late) if late < -1 else _('due tomorrow'))
            elif stage == 'reversed' and row.reversal_move_ids:
                note = _('by %s', row.reversal_move_ids[:1].name)
            else:
                note = False
            bas = (row.x_bas_document or '').strip()
            origin = (row.invoice_origin or '').strip() if invoice else ''
            ref = (row.ref or '').strip()
            partner = (invoice and row.invoice_partner_display_name) or row.partner_id.name or ''
            # Where it came from: the BAS document, the order, what was typed.
            # A bill is looked up by the vendor's own number; a sale by the
            # BAS document. A second source only while it is short: an
            # imported "12 delivery notes, 2026-09-01 to ..." is for the
            # opened row.
            order = (ref, bas, origin) if row.move_type in INVOICE_TYPES and row.move_type not in SALE_TYPES \
                else (bas, origin, ref if partner else '')
            sources = [part for part in order if part]
            came_from = self._ep_line(sources[:1] + [part for part in sources[1:2] if len(part) <= 20])
            terms = self._selection_label(row, 'x_sale_terms') if row.move_type in SALE_TYPES else ''
            before_vat = (
                _('before VAT %s', self._ep_amount(self._number(abs(row.amount_untaxed_signed))))
                if invoice and row.amount_tax_signed else False)
            move.x_ep_stage = stage
            move.x_ep_stage_tone = STAGE_TONES[stage]
            move.x_ep_stage_note = note or False
            move.x_ep_when = self._day(row.invoice_date or row.date) or False
            # An entry with nobody and no reference (a stock issue's): what
            # its first line says.
            move.x_ep_party = partner or ref or (
                not invoice and (row.line_ids[:1].name or '').strip()) or False
            move.x_ep_party_note = came_from or False
            move.x_ep_branch = row.x_bas_branch_id.display_name or False
            move.x_ep_branch_note = terms or False
            move.x_ep_journal = row.journal_id.name or False
            move.x_ep_journal_note = self._selection_label(row, 'x_doc_category') or False
            move.x_ep_amount_note = before_vat
            move.x_ep_due_note = (
                _('due %s', self._day(row.invoice_date_due))
                if open_ and row.invoice_date_due else False)

    def action_open_entry(self):
        """The document's own page (the number in the list is this link)."""
        self.ensure_one()
        return self._open_action(self)

    # ------------------------------------------------------------------
    # The band
    # ------------------------------------------------------------------
    @api.model
    def _ep_page(self):
        """Which list asks: 'invoices' (any invoice, bill or note) or 'entries'."""
        kind = self.env.context.get('default_move_type')
        return 'invoices' if kind in INVOICE_TYPES else 'entries'

    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            return other
        domain = Domain(domain or [])
        if self._ep_page() == 'invoices':
            return {'figures': self._ep_invoice_figures(domain), 'shortcuts': []}
        return {'figures': self._ep_entry_figures(domain), 'shortcuts': []}

    @api.model
    def _ep_sum(self, domain, fname):
        """(how many, their sum of `fname`) for the rows of `domain`."""
        [[count, total]] = self._read_group(domain, aggregates=['__count', '%s:sum' % fname])
        return count, abs(total or 0.0)

    @api.model
    def _ep_money(self, amount):
        return [{'text': self._number(amount), 'unit': self.env.company.currency_id.name}] if amount else []

    @api.model
    def _ep_count(self, number):
        return [{'text': self._number(number, digits=0)}] if number else []

    @api.model
    def _ep_invoice_figures(self, domain):
        today = fields.Date.context_today(self)
        kind = self.env.context.get('default_move_type')
        label = {
            'out_invoice': _('Invoices'), 'out_receipt': _('Invoices'), 'out_refund': _('Credit Notes'),
            'in_invoice': _('Bills'), 'in_receipt': _('Bills'), 'in_refund': _('Refunds'),
        }.get(kind, _('Documents'))
        count, total = self._ep_sum(domain & Domain('state', '=', 'posted'), 'amount_total_signed')
        everything = self.search_count(domain)
        open_domain = Domain([('state', '=', 'posted'), ('payment_state', 'in', ('not_paid', 'partial')),
                              ('move_type', '!=', 'entry')])
        open_count, open_left = self._ep_sum(domain & open_domain, 'amount_residual_signed')
        late_count, late_left = self._ep_sum(
            domain & open_domain & Domain('invoice_date_due', '<', today), 'amount_residual_signed')
        drafts = self.search_count(domain & Domain('state', '=', 'draft'))
        to_check = self.search_count(
            domain & Domain([('checked', '=', False), ('state', '!=', 'draft')]))
        documents = lambda number: _('in %s documents', self._number(number, digits=0))  # noqa: E731
        return [
            self._figure('documents', label, self._ep_count(everything)),
            self._figure('total', _('Total, Posted'), self._ep_money(total),
                         note=documents(count) if total else '', optional=True),
            self._figure('open', _('Left to Pay'), self._ep_money(open_left),
                         note=documents(open_count) if open_left else '', search='open',
                         tone='warn'),
            self._figure('late', _('Overdue'), self._ep_money(late_left),
                         note=documents(late_count) if late_left else '', search='late',
                         tone='bad', optional=True),
            self._figure('draft', _('Draft'), self._ep_count(drafts),
                         note=_('not posted yet') if drafts else '', search='draft', optional=True),
            self._figure('to_check', _('To Review'), self._ep_count(to_check),
                         search='to_check', optional=True),
        ]

    @api.model
    def _ep_entry_figures(self, domain):
        count = lambda extra: self.search_count(domain & Domain(extra))  # noqa: E731
        drafts = count([('state', '=', 'draft')])
        reversed_ = count([('payment_state', '=', 'reversed')])
        return [
            self._figure('entries', _('Entries'), self._ep_count(count([]))),
            self._figure('unposted', _('Not Posted'), self._ep_count(drafts),
                         note=_('still drafts') if drafts else '', search='unposted', tone='warn'),
            self._figure('reversed', _('Reversed'), self._ep_count(reversed_),
                         search='reversed', optional=True),
        ]

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def _ep_kind(self):
        """What the document is called, in one or two words."""
        self.ensure_one()
        return self._selection_label(self, 'x_doc_category') or self._selection_label(self, 'move_type')

    def _ep_payments(self):
        """The payments and notes set against the document: [(entry, day, amount)]."""
        self.ensure_one()
        widget = self.invoice_payments_widget or {}
        found = []
        for payment in (widget.get('content') or []):
            entry = self.browse(payment.get('move_id')).exists()
            if entry:
                found.append((entry, payment.get('date'), payment.get('amount') or 0.0,
                              bool(payment.get('is_refund'))))
        return found

    def _ep_flow(self, payments):
        """The documents around this one. Read as superuser (the row already
        names them); a step is a link only for whoever may open it."""
        self.ensure_one()
        row = self.sudo()
        flow = []
        lines = row.line_ids
        state = lambda record: self._selection_label(record, 'state')  # noqa: E731
        if 'sale_line_ids' in lines._fields:
            for order in lines.sale_line_ids.order_id[:2]:
                flow.append(self._flow_doc(order, _('Sales Order'), order.date_order, state(order)))
        if 'purchase_line_id' in lines._fields:
            for order in lines.purchase_line_id.order_id[:2]:
                flow.append(self._flow_doc(order, _('Purchase Order'), order.date_order, state(order)))
        # The stock documents behind it: what an invoice billed, and the
        # transfer a stock valuation entry was booked for.
        pickings = row.x_picking_ids if 'x_picking_ids' in row._fields else None
        if 'stock_move_ids' in row._fields:
            moved = row.stock_move_ids.picking_id
            pickings = moved if pickings is None else pickings | moved
        for picking in (pickings or [])[:2]:
            flow.append(self._flow_doc(
                picking, picking.picking_type_id.name or _('Transfer'),
                picking.date_done or picking.scheduled_date, state(picking)))
        if row.reversed_entry_id:
            first = row.reversed_entry_id
            flow.append(self._flow_doc(first, first._ep_kind(), first.invoice_date or first.date,
                                       state(first)))
        if row.origin_payment_id:
            paid = row.origin_payment_id.reconciled_invoice_ids | row.origin_payment_id.reconciled_bill_ids
            for invoice in paid[:3]:
                flow.append(self._flow_doc(invoice, invoice._ep_kind(),
                                           invoice.invoice_date or invoice.date, state(invoice)))
        flow.append(self._flow_doc(
            row, row._ep_kind(), row.invoice_date or row.date,
            self._selection_label(self, 'x_ep_stage'), current=True))
        for entry, day, amount, refund in payments[:4]:
            flow.append(self._flow_doc(
                entry, _('Credit Note') if refund else _('Payment'), day,
                self._ep_amount(self._number(amount), row.company_currency_id.name)))
        listed = {entry.id for entry, _day, _amount, _refund in payments}
        for reversal in row.reversal_move_ids.filtered(lambda m: m.id not in listed)[:2]:
            flow.append(self._flow_doc(reversal, _('Reversal'), reversal.date, state(reversal)))
        return flow if len(flow) > 1 else []

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        fact = self._fact
        invoice = row.move_type in INVOICE_TYPES
        sale = row.move_type in SALE_TYPES
        currency = row.company_currency_id.name or ''
        money = lambda amount: self._ep_amount(self._number(abs(amount)), currency) if amount else ''  # noqa: E731
        payments = row._ep_payments() if invoice and row.state == 'posted' else []
        late = row._ep_days_late()
        open_ = row.state == 'posted' and row.payment_state in ('not_paid', 'partial')
        document = [
            fact(_('Customer') if sale else _('Vendor') if invoice else _('Partner'),
                 row.partner_id.name, 'partner_id', row.partner_id),
            fact(_('Journal'), row.journal_id.name),
            fact(_('Branch'), row.x_bas_branch_id.display_name),
            fact(_('Cash / Credit'), self._selection_label(row, 'x_sale_terms') if sale else ''),
            fact(_('Salesperson'), row.invoice_user_id.name if sale else ''),
            fact(_('BAS Document'), row.x_bas_document),
            fact(_('Reference'), row.ref),
            fact(_('Source Document'), row.invoice_origin if invoice else ''),
            fact(_('Accounting Date'), self._day(row.date) if row.invoice_date != row.date else ''),
        ]
        sections = [{'title': _('Document'), 'facts': document}]
        if invoice:
            paid = abs(row.amount_total_signed) - abs(row.amount_residual_signed)
            sections.append({'title': _('Amounts'), 'facts': [
                fact(_('Before VAT'), money(row.amount_untaxed_signed)),
                fact(_('VAT'), money(row.amount_tax_signed)),
                fact(_('Total'), money(row.amount_total_signed)),
                fact(_('Paid'), money(paid) if row.state == 'posted' and paid > 0.005 else ''),
                fact(_('Left to Pay'), money(row.amount_residual_signed) if open_ else ''),
                fact(_('Due'), self._day(row.invoice_date_due) if open_ else ''),
                fact(_('Late By'), (_('%s days', late) if late > 1 else _('A day'))
                     if open_ and late and late > 0 else ''),
            ]})
            products = row.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
            lines = [{
                'key': 'line-%s' % line.id,
                'name': line.product_id.display_name or line.name or '',
                'action': False,
                'value': money(line.price_subtotal),
                'note': self._ep_line([
                    self._ep_amount(self._number(line.quantity), line.product_uom_id.name or ''),
                    _('at %s', self._number(line.price_unit))]) if line.quantity else '',
                'tone': '',
            } for line in products]
            title, empty = _('Lines'), _('No line on this document.')
        else:
            items = row.line_ids.filtered(lambda l: l.display_type not in ('line_section', 'line_note'))
            lines = [{
                'key': 'item-%s' % line.id,
                'name': line.account_id.display_name or '',
                'action': False,
                'value': self._ep_line([_('Dr') if line.debit else _('Cr'),
                                        self._number(line.debit or line.credit)]),
                'note': self._ep_line([line.partner_id.name, line.name]),
                'tone': '',
            } for line in items]
            title, empty = _('Journal Items'), _('No journal item on this entry.')
        stage = self.x_ep_stage
        return {
            'id': self.id,
            'kind': row._ep_kind() or _('Entry'),
            'chip': {'text': self._selection_label(self, 'x_ep_stage'), 'tone': STAGE_TONES.get(stage, '')},
            'title': row.name if row.name and row.name != '/' else _('Draft'),
            'date': self._ep_line([self._day(row.invoice_date or row.date), self.x_ep_stage_note]),
            'open': self._open_action(self),
            'actions': [],
            'flow': self._ep_flow(payments),
            'sections': [dict(section, facts=[f for f in section['facts'] if f['value']])
                         for section in sections],
            'lists': [{
                'key': 'lines', 'title': title, 'lines': lines[:LINES],
                'more': max(len(lines) - LINES, 0), 'empty': empty,
            }],
            'siblings': [],
        }


#: (key, label, tone) of a journal item's matching.
ITEM_STAGES = [
    ('draft', 'Draft', 'info'),
    ('open', 'Not Matched', 'warn'),
    ('partial', 'Partly Matched', 'warn'),
    ('matched', 'Matched', 'ok'),
]
ITEM_TONES = {key: tone for key, _label, tone in ITEM_STAGES}


class AccountMoveLine(models.Model):
    _name = 'account.move.line'
    _inherit = ['account.move.line', 'ksw.report.line.mixin']

    x_ep_stage = fields.Selection(
        [(key, label) for key, label, _tone in ITEM_STAGES], string='Matching Status',
        compute='_compute_item_row')
    x_ep_stage_tone = fields.Char(string='Matching Colour', compute='_compute_item_row')
    x_ep_stage_note = fields.Char(string='Matching Remarks', compute='_compute_item_row')
    x_ep_when = fields.Char(string='Item Day', compute='_compute_item_row')
    x_ep_account = fields.Char(string='Account in Words', compute='_compute_item_row')
    x_ep_party = fields.Char(string='Partner or Employee', compute='_compute_item_row')
    x_ep_party_note = fields.Char(string='Department in Words', compute='_compute_item_row')
    x_ep_cost_centre = fields.Char(string='Cost Centre in Words', compute='_compute_item_row')
    x_ep_cost_centre_note = fields.Char(string='Second Cost Centre', compute='_compute_item_row')

    @api.model
    def _ep_label(self, fname):
        """A column's own heading, so a figure and the column it sums say one
        word ("Credit" is also a sale term in this module, and Arabic tells
        the two apart)."""
        return self.fields_get([fname], ['string'])[fname]['string']

    @api.model
    def _item_stage(self, parent_state, reconcilable, residual, balance, matched):
        """How far a journal item is matched ('' where matching does not apply)."""
        if parent_state == 'draft':
            return 'draft'
        if not reconcilable:
            return ''
        if not residual:
            return 'matched'
        return 'partial' if matched and abs(residual) < abs(balance) else 'open'

    @api.depends_context('lang', 'tz')
    @api.depends('parent_state', 'account_id', 'amount_residual', 'balance', 'matching_number',
                 'date', 'partner_id', 'name', 'x_cost_centre_id', 'x_employee_cost_centre_id')
    def _compute_item_row(self):
        Move = self.env['account.move']
        for line in self:
            row = line.sudo()
            stage = self._item_stage(
                row.parent_state, row.account_id.reconcile, row.amount_residual, row.balance,
                bool(row.matching_number))
            if stage in ('open', 'partial'):
                note = _('%s left', Move._ep_amount(self._number(abs(row.amount_residual))))
            elif stage == 'matched':
                note = row.matching_number or False
            else:
                note = False
            employee = row.x_employee_id if 'x_employee_id' in row._fields else False
            department = row.x_department_id if 'x_department_id' in row._fields else False
            seller = row.x_salesperson_id if 'x_salesperson_id' in row._fields else False
            party = row.partner_id.name or (employee.name if employee else '')
            centres = [centre.display_name for centre in (
                row.x_cost_centre_id, row.x_employee_cost_centre_id) if centre]
            line.x_ep_stage = stage or False
            line.x_ep_stage_tone = ITEM_TONES.get(stage) or False
            line.x_ep_stage_note = note
            line.x_ep_when = self._day(row.date) or False
            line.x_ep_account = row.account_id.display_name or False
            line.x_ep_party = party or False
            line.x_ep_party_note = Move._ep_line([
                employee.name if employee and row.partner_id else '',
                department.name if department else '',
                seller.name if seller else '']) or False
            line.x_ep_cost_centre = centres[0] if centres else False
            line.x_ep_cost_centre_note = centres[1] if len(centres) > 1 else False

    def action_open_entry(self):
        """The journal entry of the item (the number in the list is this link)."""
        self.ensure_one()
        return self._open_action(self.move_id)

    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            return other
        Move = self.env['account.move']
        domain = Domain(domain or [])
        [[count, debit, credit]] = self._read_group(
            domain, aggregates=['__count', 'debit:sum', 'credit:sum'])
        debit, credit = debit or 0.0, credit or 0.0
        balance = debit - credit
        open_count, left = 0, 0.0
        [[open_count, left]] = self._read_group(
            domain & Domain([('amount_residual', '!=', 0), ('account_id.reconcile', '=', True)]),
            aggregates=['__count', 'amount_residual:sum'])
        drafts = self.search_count(domain & Domain('parent_state', '=', 'draft'))
        rounded = self.env.company.currency_id.is_zero(balance)
        return {'figures': [
            self._figure('items', _('Journal Items'), Move._ep_count(count)),
            self._figure('debit', self._ep_label('debit'), Move._ep_money(debit)),
            self._figure('credit', self._ep_label('credit'), Move._ep_money(credit)),
            self._figure(
                'balance', _('Balance'),
                [] if rounded else [{'text': self._number(abs(balance)),
                                     'unit': _('Dr') if balance > 0 else _('Cr')}],
                note=_('debit less credit') if not rounded else '', optional=True),
            self._figure('unreconciled', _('Not Matched'), Move._ep_count(open_count),
                         note=_('%s left', Move._ep_amount(self._number(abs(left or 0.0))))
                         if open_count else '',
                         search='unreconciled', tone='warn', optional=True),
            self._figure('unposted', _('Not Posted'), Move._ep_count(drafts),
                         search='unposted', optional=True),
        ], 'shortcuts': []}

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        Move = self.env['account.move']
        fact = self._fact
        entry = row.move_id
        currency = row.company_currency_id.name or ''
        stage = self.x_ep_stage
        matched = (row.matched_debit_ids.debit_move_id | row.matched_credit_ids.credit_move_id).move_id
        flow = [self._flow_doc(entry, entry._ep_kind() or _('Entry'), entry.date,
                               self._selection_label(entry, 'state'), current=True)]
        for other in matched[:4]:
            flow.append(self._flow_doc(other, other._ep_kind() or _('Entry'), other.date,
                                       _('matched with it')))
        items = entry.line_ids.filtered(lambda l: l.display_type not in ('line_section', 'line_note'))
        lines = [{
            'key': 'item-%s' % item.id,
            'name': item.account_id.display_name or '',
            'action': False,
            'value': Move._ep_line([_('Dr') if item.debit else _('Cr'),
                                    self._number(item.debit or item.credit)]),
            'note': Move._ep_line([item.partner_id.name, item.name]),
            'tone': 'info' if item == row else '',
        } for item in items]
        return {
            'id': self.id,
            'kind': entry._ep_kind() or _('Entry'),
            'chip': ({'text': self._selection_label(self, 'x_ep_stage'), 'tone': ITEM_TONES[stage]}
                     if stage else {'text': self._selection_label(entry, 'state'), 'tone': 'ok'}),
            'title': entry.name or '',
            'date': Move._ep_line([self._day(row.date), row.journal_id.name]),
            'open': self._open_action(entry),
            'actions': [],
            'flow': flow if len(flow) > 1 else [],
            'sections': [{'title': _('This Item'), 'facts': [f for f in (
                fact(_('Account'), row.account_id.display_name, 'account_id', row.account_id),
                fact(_('Partner'), row.partner_id.name, 'partner_id', row.partner_id),
                fact(_('Label'), row.name),
                fact(self._ep_label('debit'), Move._ep_amount(self._number(row.debit), currency) if row.debit else ''),
                fact(self._ep_label('credit'), Move._ep_amount(self._number(row.credit), currency) if row.credit else ''),
                fact(_('Cost Centre'), self.x_ep_cost_centre),
                fact(_('Employee Cost Centre'), self.x_ep_cost_centre_note),
                fact(_('Matching'), row.matching_number),
                fact(_('Left to Match'), Move._ep_amount(self._number(abs(row.amount_residual)), currency)
                     if stage in ('open', 'partial') else ''),
                fact(_('Due'), self._day(row.date_maturity) if stage in ('open', 'partial') else ''),
            ) if f['value']]}],
            'lists': [{
                'key': 'items', 'title': _('The Whole Entry'), 'lines': lines[:LINES + 4],
                'more': max(len(lines) - LINES - 4, 0), 'empty': _('No journal item on this entry.'),
            }],
            'siblings': [],
        }
