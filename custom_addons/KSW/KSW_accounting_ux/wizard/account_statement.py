"""Statement of account for a GL account (كشف حساب).

The partner statements only cover receivables and payables, per partner; the
general ledger shows every account at once. This is the third view: pick an
account (2107010004, accrued salaries at a bank), get an opening balance, every
movement with a running balance, each row opening its document, and a PDF.

Same engine shape as the Cost Centre Statement: one account, several, or a
**code range** (compared as text with the bound cut to its length, so "2107 to
2107" covers 2107010004), shown as a statement per account or a **summary**.

Opening balance follows the account's own nature, as the general ledger does:
a balance-sheet account carries everything before the start date; an income or
expense account (``include_initial_balance`` false) only what was booked since
the start of that fiscal year.
"""
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field

#: Past this many accounts a detailed statement is unreadable; the summary is not.
_MAX_DETAILED = 200


class KswAccountStatement(models.TransientModel):
    _name = 'ksw.account.statement'
    _description = 'Account Statement'
    _transient_max_hours = 12.0

    selection_mode = fields.Selection([
        ('one', 'One account'),
        ('several', 'Chosen accounts'),
        ('range', 'A range of codes'),
    ], string='Which', required=True, default='one')
    account_id = fields.Many2one('account.account', string='Account',
                                 help='Type part of the name or the code.')
    account_ids = fields.Many2many('account.account', string='Accounts')
    code_from = fields.Char(string='From Code')
    code_to = fields.Char(string='To Code',
                          help='Codes are compared as text, so 2107 to 2107 covers 2107010004 …')
    layout = fields.Selection([
        ('detail', 'A statement per account'),
        ('summary', 'Summary: one row per account'),
    ], string='Show', required=True, default='detail')

    period_mode = fields.Selection([('period', 'A period'), ('all', 'All history')],
                                   string='Records', required=True, default='period')
    date_from = fields.Date(string='From', default=lambda s: fields.Date.context_today(s).replace(month=1, day=1))
    date_to = fields.Date(string='To', default=fields.Date.context_today)
    partner_ids = fields.Many2many('res.partner', string='Partners',
                                   help='Only the movements of these partners. Empty: every movement.')
    posted_only = fields.Boolean(string='Posted Entries Only', default=True)

    line_ids = fields.One2many('ksw.account.statement.line', 'statement_id')
    unit_count = fields.Integer(readonly=True)
    opening_balance = fields.Monetary(readonly=True)
    total_debit = fields.Monetary(readonly=True)
    total_credit = fields.Monetary(readonly=True)
    closing_balance = fields.Monetary(readonly=True)
    currency_id = fields.Many2one('res.currency', default=lambda s: s.env.company.currency_id)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        # Opened from the chart of accounts with rows selected.
        if self.env.context.get('active_model') == 'account.account':
            ids = self.env.context.get('active_ids') or []
            if len(ids) == 1:
                res.update(selection_mode='one', account_id=ids[0])
            elif ids:
                res.update(selection_mode='several', account_ids=[(6, 0, ids)])
        return res

    @api.onchange('period_mode')
    def _onchange_period_mode(self):
        if self.period_mode == 'all':
            self.date_from = self.date_to = False
        elif not self.date_from:
            today = fields.Date.context_today(self)
            self.date_from, self.date_to = today.replace(month=1, day=1), today

    # ------------------------------------------------------------------
    def _picked_accounts(self):
        Account = self.env['account.account']
        if self.selection_mode == 'one':
            if not self.account_id:
                raise at_field(UserError(_('Choose the account.')), self, 'account_id')
            return self.account_id
        if self.selection_mode == 'several':
            if not self.account_ids:
                raise at_field(UserError(_('Choose the accounts.')), self, 'account_ids')
            return self.account_ids.sorted(lambda a: a.code or '')
        low, high = (self.code_from or '').strip(), (self.code_to or '').strip()
        if not low and not high:
            raise UserError(_('Enter the range: a first code, a last code, or both.'))
        if low and high and low > high:
            raise UserError(_('The first code is after the last code.'))
        accounts = Account.search([]).filtered('code').sorted(lambda a: a.code)
        # "To 2107" must include 2107010004: compare the code cut to the bound's length.
        return accounts.filtered(lambda a: (not low or a.code >= low)
                                 and (not high or a.code[:len(high)] <= high))

    def _base_domain(self):
        domain = [('display_type', 'not in', ('line_section', 'line_note')),
                  ('company_id', 'in', self.env.companies.ids)]
        domain.append(('parent_state', '=', 'posted') if self.posted_only else ('parent_state', '!=', 'cancel'))
        if self.partner_ids:
            domain.append(('partner_id', 'in', self.partner_ids.ids))
        return domain

    def _opening(self, accounts, start):
        """{account id: balance carried into ``start``}."""
        if not start:
            return {}
        MoveLine = self.env['account.move.line']
        base = self._base_domain() + [('date', '<', start)]
        out = defaultdict(float)
        carried = accounts.filtered('include_initial_balance')
        if carried:
            for acc, bal in MoveLine._read_group(base + [('account_id', 'in', carried.ids)],
                                                 ['account_id'], ['balance:sum']):
                out[acc.id] += bal
        yearly = accounts - carried
        if yearly:
            fy_start = self.env.company.compute_fiscalyear_dates(start)['date_from']
            if fy_start < start:
                for acc, bal in MoveLine._read_group(
                        base + [('account_id', 'in', yearly.ids), ('date', '>=', fy_start)],
                        ['account_id'], ['balance:sum']):
                    out[acc.id] += bal
        return out

    def _build(self):
        self.ensure_one()
        if self.period_mode == 'period' and self.date_from and self.date_to and self.date_from > self.date_to:
            raise UserError(_('The start date is after the end date.'))
        accounts = self._picked_accounts()
        if not accounts:
            raise UserError(_('No account matches this selection.'))
        if self.layout == 'detail' and len(accounts) > _MAX_DETAILED:
            raise UserError(_(
                '%(n)s accounts match: too many for a statement each. Show the summary, '
                'or narrow the selection.', n=len(accounts)))
        start = self.date_from if self.period_mode == 'period' else False
        end = self.date_to if self.period_mode == 'period' else False
        opening = self._opening(accounts, start)

        domain = self._base_domain() + [('account_id', 'in', accounts.ids)]
        if start:
            domain.append(('date', '>=', start))
        if end:
            domain.append(('date', '<=', end))
        MoveLine = self.env['account.move.line']
        detail = self.layout == 'detail' or len(accounts) == 1
        moves = defaultdict(list)
        sums = {}
        if detail:
            for line in MoveLine.search(domain, order='date, move_name, id'):
                moves[line.account_id.id].append(line)
        else:
            sums = {acc.id: (debit, credit) for acc, debit, credit in MoveLine._read_group(
                domain, ['account_id'], ['debit:sum', 'credit:sum'])}

        cur = self.currency_id
        vals, seq = [], 0
        totals = defaultdict(float)
        for acc in accounts:
            running = opening.get(acc.id, 0.0)
            debit_sum = credit_sum = 0.0
            if detail:
                seq += 1
                vals.append({'statement_id': self.id, 'sequence': seq, 'account_id': acc.id,
                             'date': start or False, 'is_opening': True,
                             'label': _('Opening balance'), 'running_balance': cur.round(running)})
                for line in moves[acc.id]:
                    running += line.debit - line.credit
                    debit_sum += line.debit
                    credit_sum += line.credit
                    seq += 1
                    vals.append({
                        'statement_id': self.id, 'sequence': seq, 'account_id': acc.id,
                        'date': line.date, 'move_line_id': line.id, 'move_id': line.move_id.id,
                        'document': line.move_id.name, 'journal_id': line.journal_id.id,
                        'partner_id': line.partner_id.id, 'ref': line.move_id.ref or '',
                        'label': line.name or line.move_id.ref or '',
                        'debit': line.debit, 'credit': line.credit,
                        'running_balance': cur.round(running),
                    })
            else:
                debit_sum, credit_sum = sums.get(acc.id, (0.0, 0.0))
                running += debit_sum - credit_sum
                if opening.get(acc.id) or debit_sum or credit_sum:
                    seq += 1
                    vals.append({'statement_id': self.id, 'sequence': seq, 'account_id': acc.id,
                                 'is_summary': True, 'opening': cur.round(opening.get(acc.id, 0.0)),
                                 'debit': debit_sum, 'credit': credit_sum,
                                 'running_balance': cur.round(running)})
            totals['opening'] += opening.get(acc.id, 0.0)
            totals['debit'] += debit_sum
            totals['credit'] += credit_sum
        self.line_ids.unlink()
        self.env['ksw.account.statement.line'].create(vals)
        self.write({'unit_count': len(accounts), 'opening_balance': cur.round(totals['opening']),
                    'total_debit': cur.round(totals['debit']), 'total_credit': cur.round(totals['credit']),
                    'closing_balance': cur.round(totals['opening'] + totals['debit'] - totals['credit'])})

    def _title(self):
        period = (_('%(start)s to %(end)s', start=self.date_from or '…', end=self.date_to or '…')
                  if self.period_mode == 'period' else _('all history'))
        if self.selection_mode == 'one':
            what = self.account_id.display_name
        elif self.selection_mode == 'range':
            what = _('codes %(low)s to %(high)s', low=self.code_from or '…', high=self.code_to or '…')
        else:
            what = _('%(n)s accounts', n=self.unit_count)
        return _('Account Statement: %(acc)s, %(period)s', acc=what, period=period)

    def _is_summary(self):
        return self.layout == 'summary' and self.unit_count > 1

    def action_show(self):
        self._build()
        summary = self._is_summary()
        several = self.unit_count > 1
        view = 'view_account_statement_line_summary' if summary else (
            'view_account_statement_line_list_grouped' if several
            else 'view_account_statement_line_list')
        return {
            'type': 'ir.actions.act_window',
            'name': self._title(),
            'res_model': 'ksw.account.statement.line',
            'views': [(self.env.ref('KSW_accounting_ux.' + view).id, 'list'), (False, 'pivot')],
            'search_view_id': [self.env.ref('KSW_accounting_ux.view_account_statement_line_search').id, 'search'],
            'domain': [('statement_id', '=', self.id)],
            'context': {'create': False, 'edit': False, 'delete': False,
                        'group_by': ['account_id'] if several and not summary else []},
            'target': 'current',
        }

    def action_print(self):
        self._build()
        return self.env.ref('KSW_accounting_ux.action_report_account_statement').report_action(self)

    def _report_units(self):
        """[(account, lines)] in statement order, for the PDF."""
        groups = defaultdict(lambda: self.env['ksw.account.statement.line'])
        order = []
        for line in self.line_ids:
            if line.account_id not in groups:
                order.append(line.account_id)
            groups[line.account_id] |= line
        return [(acc, groups[acc]) for acc in order]


class KswAccountStatementLine(models.TransientModel):
    _name = 'ksw.account.statement.line'
    _description = 'Account Statement Line'
    _order = 'sequence, id'
    _transient_max_hours = 12.0

    statement_id = fields.Many2one('ksw.account.statement', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer()
    account_id = fields.Many2one('account.account', string='Account')
    is_opening = fields.Boolean()
    is_summary = fields.Boolean()
    date = fields.Date()
    move_line_id = fields.Many2one('account.move.line', string='Journal Item')
    move_id = fields.Many2one('account.move', string='Entry')
    document = fields.Char(string='Document')
    ref = fields.Char(string='Reference')
    journal_id = fields.Many2one('account.journal', string='Journal')
    partner_id = fields.Many2one('res.partner', string='Partner')
    label = fields.Char(string='Description')
    opening = fields.Monetary(string='Opening', aggregator='sum')
    debit = fields.Monetary(aggregator='sum')
    credit = fields.Monetary(aggregator='sum')
    running_balance = fields.Monetary(string='Balance', aggregator=False)
    currency_id = fields.Many2one(related='statement_id.currency_id')

    def action_open_document(self):
        self.ensure_one()
        if not self.move_id:
            return False
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move',
                'res_id': self.move_id.id, 'view_mode': 'form', 'target': 'current'}

    def action_open_account_statement(self):
        """From a summary row to that account's own statement, same period."""
        self.ensure_one()
        one = self.statement_id.copy({'selection_mode': 'one', 'account_id': self.account_id.id,
                                      'layout': 'detail'})
        return one.action_show()
