"""The BAS Mirror lists as worklists (Jan 2027): BAS Customers, BAS Accounts
(Loans & Advances) and the BAS Customer Ledger.

They were the synced tables as they come: the name twice (Arabic and
English, the same text for most), the representative twice, two ticks nobody
could read the heading of, a document type as "002". They are now on the
report kit: the account with its name once, who sells and who collects, a
status that says what is to do (a customer with no contact), figures above
the list that are also its filters, and the row opened beside the list.

These models belong to ``KSW_ext_sync``, which stands below the report kit's
users; the pages are added here, in the Accounting app that shows them. BAS
data stays finance-only: nothing here widens who reads it.
"""
from odoo import _, api, fields, models
from odoo.fields import Domain

#: (key, label, tone) of a BAS customer's link to an Odoo contact.
CUSTOMER_STAGES = [
    ('unlinked', 'No Contact', 'warn'),
    ('stopped', 'Stopped in BAS', 'muted'),
    ('new', 'New Contact', 'info'),
    ('linked', 'Linked', 'ok'),
]
CUSTOMER_TONES = {key: tone for key, _label, tone in CUSTOMER_STAGES}

#: (key, label, tone) of which way a BAS account stands.
BALANCE_STAGES = [
    # Not "Debit" / "Credit" alone: "Credit" is also a sale term in this
    # module, and Arabic tells the two apart.
    ('debit', 'Debit Balance', 'warn'),
    ('credit', 'Credit Balance', 'info'),
    ('settled', 'Settled', 'muted'),
]
BALANCE_TONES = {key: tone for key, _label, tone in BALANCE_STAGES}


def _two_names(arabic, english):
    """(the name, the other name where it says something else)."""
    arabic, english = (arabic or '').strip(), (english or '').strip()
    name = arabic or english
    return name or False, (english if english and english != name else False)


class KswBasCustomer(models.Model):
    _name = 'ksw.bas.customer'
    _inherit = ['ksw.bas.customer', 'ksw.report.line.mixin']

    x_mp_stage = fields.Selection(
        [(key, label) for key, label, _tone in CUSTOMER_STAGES], string='Contact Status',
        compute='_compute_mirror_row')
    x_mp_stage_tone = fields.Char(string='Status Colour', compute='_compute_mirror_row')
    x_mp_stage_note = fields.Char(string='Status Remarks', compute='_compute_mirror_row')
    x_mp_name = fields.Char(string='Customer Name', compute='_compute_mirror_row')
    x_mp_name_note = fields.Char(string='Other Name', compute='_compute_mirror_row')
    x_mp_rep = fields.Char(string='Sales Rep in Words', compute='_compute_mirror_row')
    x_mp_rep_note = fields.Char(string='Collection Rep in Words', compute='_compute_mirror_row')
    x_mp_terms = fields.Char(string='Terms in Words', compute='_compute_mirror_row')

    @api.model
    def _customer_stage(self, has_contact, stopped, created):
        """What is to do about a BAS customer: a contact first, then whether
        BAS still deals with it."""
        if not has_contact:
            return 'unlinked'
        if stopped:
            return 'stopped'
        return 'new' if created else 'linked'

    @api.depends_context('lang')
    @api.depends('name_ar', 'name_en', 'seller_name', 'collector_name', 'invoice_term_days',
                 'partner_id', 'partner_created', 'is_stopped')
    def _compute_mirror_row(self):
        for customer in self:
            row = customer.sudo()
            stage = self._customer_stage(bool(row.partner_id), row.is_stopped, row.partner_created)
            name, other = _two_names(row.name_ar, row.name_en)
            contact = row.partner_id.name
            seller, collector = (row.seller_name or '').strip(), (row.collector_name or '').strip()
            days = row.invoice_term_days
            customer.x_mp_stage = stage
            customer.x_mp_stage_tone = CUSTOMER_TONES[stage]
            # The contact's name only where it is not the BAS name again.
            customer.x_mp_stage_note = (
                _('stopped in BAS') if stage == 'unlinked' and row.is_stopped
                else contact if contact and contact not in (name, other) else False)
            customer.x_mp_name = name
            customer.x_mp_name_note = other
            customer.x_mp_rep = seller or collector or False
            customer.x_mp_rep_note = (
                _('collects: %s', collector) if collector and seller and collector != seller else False)
            customer.x_mp_terms = (
                _('%s days', days) if days and days > 1 else _('A day') if days == 1 else _('Cash'))

    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            return other
        domain = Domain(domain or [])
        count = lambda extra: self.search_count(domain & Domain(extra))  # noqa: E731
        number = lambda value: [{'text': self._number(value, digits=0)}] if value else []  # noqa: E731
        unlinked = count([('partner_id', '=', False)])
        return {'figures': [
            self._figure('customers', _('BAS Customers'), number(count([]))),
            self._figure('unlinked', _('No Contact'), number(unlinked),
                         note=_('to match or create') if unlinked else '', search='unlinked',
                         tone='warn'),
            self._figure('stopped', _('Stopped in BAS'), number(count([('is_stopped', '=', True)])),
                         search='stopped', optional=True),
        ], 'shortcuts': []}

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        fact = self._fact
        stage = self.x_mp_stage
        days = lambda value: (_('%s days', value) if value and value > 1  # noqa: E731
                              else _('A day') if value == 1 else '')
        coded = lambda name, code: ' · '.join(part for part in (name, code) if part)  # noqa: E731
        flow = []
        if row.partner_id:
            flow = [
                self._flow_doc(row, _('BAS Customer'), False, '', current=True),
                self._flow_doc(row.partner_id, _('Contact'), False,
                               _('created from BAS') if row.partner_created else ''),
            ]
        return {
            'id': self.id,
            'kind': _('BAS Customer'),
            'chip': {'text': self._selection_label(self, 'x_mp_stage'), 'tone': CUSTOMER_TONES[stage]},
            'title': row.bas_code or '',
            'date': self.x_mp_name or '',
            'open': self._open_action(row.partner_id),
            'actions': [],
            'flow': flow,
            'sections': [{'title': _('In BAS'), 'facts': [f for f in (
                fact(_('Name (Arabic)'), row.name_ar),
                fact(_('Name (English)'), row.name_en if row.name_en != row.name_ar else ''),
                fact(_('Sales Rep'), coded(row.seller_name, row.seller_code)),
                fact(_('Collection Rep'), coded(row.collector_name, row.collector_code)),
                fact(_('Invoice Term'), days(row.invoice_term_days)),
                fact(_('Credit Term'), days(row.credit_term_days)),
                fact(_('Opening Balance'), self._number(row.opening_balance) if row.opening_balance else ''),
                fact(_('Last Synced'), self._day(row.last_synced)),
            ) if f['value']]}],
            'lists': [],
            'siblings': [],
        }


class KswBasAccount(models.Model):
    _name = 'ksw.bas.account'
    _inherit = ['ksw.bas.account', 'ksw.report.line.mixin']

    x_mp_stage = fields.Selection(
        [(key, label) for key, label, _tone in BALANCE_STAGES], string='Balance Side',
        compute='_compute_mirror_row')
    x_mp_stage_tone = fields.Char(string='Balance Colour', compute='_compute_mirror_row')
    x_mp_name = fields.Char(string='Account Name', compute='_compute_mirror_row')
    x_mp_name_note = fields.Char(string='Other Name', compute='_compute_mirror_row')
    x_mp_category = fields.Char(string='Category in Words', compute='_compute_mirror_row')

    @api.depends_context('lang')
    @api.depends('name_ar', 'name_en', 'category', 'balance')
    def _compute_mirror_row(self):
        for account in self:
            row = account.sudo()
            stage = 'debit' if row.balance > 0 else 'credit' if row.balance < 0 else 'settled'
            account.x_mp_stage = stage
            account.x_mp_stage_tone = BALANCE_TONES[stage]
            account.x_mp_name, account.x_mp_name_note = _two_names(row.name_ar, row.name_en)
            account.x_mp_category = self._selection_label(row, 'category') or False

    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            return other
        domain = Domain(domain or [])
        currency = self.env.company.currency_id.name

        def total(extra):
            [[count, balance]] = self._read_group(
                domain & Domain(extra), aggregates=['__count', 'balance:sum'])
            return count, balance or 0.0

        money = lambda amount: [{'text': self._number(amount), 'unit': currency}] if amount else []  # noqa: E731
        accounts = lambda number: _('in %s accounts', self._number(number, digits=0))  # noqa: E731
        everything, _balance = total([])
        advance_count, advances = total([('category', '=', 'advance')])
        loan_count, loans = total([('category', '=', 'loan')])
        open_count, _open = total([('balance', '!=', 0)])
        return {'figures': [
            self._figure('accounts', _('BAS Accounts'),
                         [{'text': self._number(everything, digits=0)}] if everything else []),
            self._figure('advances', _('Employee Advances'), money(advances),
                         note=accounts(advance_count) if advances else '', search='advances'),
            self._figure('loans', _('Bank Loans'), money(loans),
                         note=accounts(loan_count) if loans else '', search='loans'),
            self._figure('nonzero', _('With a Balance'),
                         [{'text': self._number(open_count, digits=0)}] if open_count else [],
                         search='nonzero', optional=True),
        ], 'shortcuts': []}

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        fact = self._fact
        stage = self.x_mp_stage
        amount = lambda value: self._number(value) if value else ''  # noqa: E731
        return {
            'id': self.id,
            'kind': self.x_mp_category or _('BAS Account'),
            'chip': {'text': self._selection_label(self, 'x_mp_stage'), 'tone': BALANCE_TONES[stage]},
            'title': row.bas_code or '',
            'date': self.x_mp_name or '',
            'open': False,
            'actions': [],
            'flow': [],
            'sections': [{'title': _('In BAS'), 'facts': [f for f in (
                fact(_('Name (Arabic)'), row.name_ar),
                fact(_('Name (English)'), row.name_en if row.name_en != row.name_ar else ''),
                fact(_('Opening Balance'), amount(row.opening_balance)),
                fact(self._mp_label('current_debit'), amount(row.current_debit)),
                fact(self._mp_label('current_credit'), amount(row.current_credit)),
                fact(_('Balance'), self._number(row.balance)),
                fact(_('Last Synced'), self._day(row.last_synced)),
            ) if f['value']]}],
            'lists': [],
            'siblings': [],
        }

    @api.model
    def _mp_label(self, fname):
        return self.fields_get([fname], ['string'])[fname]['string']


class KswBasLedgerLine(models.Model):
    _name = 'ksw.bas.ledger.line'
    _inherit = ['ksw.bas.ledger.line', 'ksw.report.line.mixin']

    x_mp_document = fields.Char(string='Document in Words', compute='_compute_mirror_row')
    x_mp_when = fields.Char(string='Document Day', compute='_compute_mirror_row')
    x_mp_account = fields.Char(string='Customer Account', compute='_compute_mirror_row')
    x_mp_side = fields.Char(string='Side in Words', compute='_compute_mirror_row')
    x_mp_rep_note = fields.Char(string='Rep Code in Words', compute='_compute_mirror_row')
    x_mp_entered = fields.Char(string='Entered Day', compute='_compute_mirror_row')

    @api.model
    def _mp_document_types(self):
        """{(FTYPE, FTYPE2): the name BAS prints} (an empty dict where the
        reader may not read the types: the code is shown then)."""
        Type = self.env['ksw.bas.document.type'].sudo()
        return {(kind.ftype, kind.ftype2): kind.name for kind in Type.search([])}

    def _mp_document(self, types=None):
        self.ensure_one()
        types = self._mp_document_types() if types is None else types
        name = types.get((self.ftype, self.ftype2 or 0)) or types.get((self.ftype, 0)) or self.ftype
        return ' '.join(part for part in (name, self.number) if part)

    @api.depends_context('lang', 'tz')
    @api.depends('ftype', 'ftype2', 'number', 'date', 'debit_account', 'credit_account',
                 'seller_code', 'entered_date')
    def _compute_mirror_row(self):
        types = self._mp_document_types()
        for line in self:
            row = line.sudo()
            line.x_mp_document = row._mp_document(types) or False
            line.x_mp_when = self._day(row.date) or False
            line.x_mp_account = row.debit_account or row.credit_account or False
            line.x_mp_side = (_('debit') if row.debit_account else _('credit')
                              if row.credit_account else False)
            line.x_mp_rep_note = row.seller_code or False
            line.x_mp_entered = self._day(row.entered_date) or False

    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            return other
        domain = Domain(domain or [])
        currency = self.env.company.currency_id.name

        def total(extra):
            [[count, amount]] = self._read_group(
                domain & Domain(extra), aggregates=['__count', 'amount:sum'])
            return count, amount or 0.0

        money = lambda amount: [{'text': self._number(amount), 'unit': currency}] if amount else []  # noqa: E731
        lines = lambda number: _('in %s lines', self._number(number, digits=0))  # noqa: E731
        everything, _amount = total([])
        sale_count, sales = total([('ftype', '=', '002')])
        receipt_count, receipts = total([('ftype', 'in', ('018', '015'))])
        return {'figures': [
            self._figure('lines', _('Ledger Lines'),
                         [{'text': self._number(everything, digits=0)}] if everything else []),
            self._figure('sales', _('Credit Sales'), money(sales),
                         note=lines(sale_count) if sales else '', search='sales'),
            self._figure('receipts', _('Receipts'), money(receipts),
                         note=lines(receipt_count) if receipts else '', search='receipts'),
        ], 'shortcuts': []}

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        fact = self._fact
        types = self._mp_document_types()
        currency = self.env.company.currency_id.name or ''
        money = lambda value: '\u2068%s\u2069 \u2068%s\u2069' % (self._number(value), currency)  # noqa: E731
        # The other lines BAS wrote under the same document.
        together = row.search([
            ('ftype', '=', row.ftype), ('ftype2', '=', row.ftype2), ('number', '=', row.number),
            ('branch_code', '=', row.branch_code), ('date', '=', row.date),
        ], limit=13)
        lines = [{
            'key': 'line-%s' % line.id,
            'name': line.description or line.debit_account or line.credit_account or '',
            'action': False,
            'value': money(line.amount),
            'note': ' · '.join(part for part in (
                line.debit_account or line.credit_account,
                _('debit') if line.debit_account else _('credit') if line.credit_account else ''
            ) if part),
            'tone': 'info' if line == row else '',
        } for line in together]
        debit = bool(row.debit_account)
        return {
            'id': self.id,
            'kind': _('BAS Ledger Line'),
            'chip': {'text': _('Debit Line') if debit else _('Credit Line'),
                     'tone': 'warn' if debit else 'ok'},
            'title': row._mp_document(types),
            'date': self._day(row.date),
            'open': False,
            'actions': [],
            'flow': [],
            'sections': [{'title': _('In BAS'), 'facts': [f for f in (
                fact(_('Customer'), row.description, 'description', False),
                fact(_('Account'), row.debit_account or row.credit_account),
                fact(_('Amount'), money(row.amount)),
                fact(_('VAT'), money(row.tax_amount) if row.tax_amount else ''),
                fact(_('Branch'), row.branch_code),
                fact(_('Sales Rep'), ' · '.join(
                    part for part in (row.seller_name, row.seller_code) if part)),
                fact(_('Term'), _('%s days', row.term_days) if row.term_days else ''),
                fact(_('Entered in BAS'), self._day(row.entered_date)),
                fact(_('Last Edited in BAS'), self._day(row.edited_date)
                     if row.edited_date and row.edited_date != row.entered_date else ''),
            ) if f['value']]}],
            'lists': [{
                'key': 'document', 'title': _('The Whole Document'), 'lines': lines[:12],
                'more': max(len(lines) - 12, 0), 'empty': '',
            }] if len(lines) > 1 else [],
            'siblings': [],
        }
