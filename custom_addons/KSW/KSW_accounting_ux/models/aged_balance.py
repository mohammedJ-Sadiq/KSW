import io
from datetime import timedelta

import xlsxwriter

from odoo import api, fields, models
from odoo.exceptions import UserError

# mode: (account types, sign that turns the open amount into "owed")
MODES = {
    'receivable': (('asset_receivable',), 1),
    'payable': (('liability_payable',), -1),
    'both': (('asset_receivable', 'liability_payable'), 1),
}
GROUP_BYS = ('none', 'salesperson', 'collector', 'branch', 'account')
SORT_KEYS = ('name', 'total', 'overdue', 'overdue_pct', 'credits', 'credit_limit', 'last_payment_date')
# Same definitions as the Accounting Overview dashboard (KSW_erp_dashboard), so DSO/DPO agree.
_INCOME = ('income', 'income_other')
_EXPENSE = ('expense', 'expense_depreciation', 'expense_direct_cost')
CREDITS = -1  # bucket index of an unapplied payment / credit note


class KswAgedBalance(models.AbstractModel):
    """Aged Partner Balance, one row per partner, for the interactive page.

    What was open on the as-of date follows the OCA Aged Partner Balance rule
    (open lines, plus what was reconciled only after that date put back; see
    ``_open_items``), and the tests hold the totals equal to the OCA report's.
    What this adds is the layout: partner first (BAS gives every
    customer its own receivable account, so OCA's account-first layout printed
    one block per customer), age by due or document date, unapplied credits in
    their own column, and the partner context a collector needs.
    """

    _name = 'ksw.aged.balance'
    _description = 'Aged Partner Balance'

    # ------------------------------------------------------------------
    # Options
    # ------------------------------------------------------------------

    @api.model
    def _normalise_options(self, options):
        o = dict(options or {})
        today = fields.Date.context_today(self)
        config = self.env['account.age.report.configuration']
        if o.get('config_id'):
            config = config.browse(int(o['config_id'])).exists().filtered(
                lambda c: not c.company_id or c.company_id == self.env.company)
        bucket = o.get('bucket')
        return {
            'date_at': fields.Date.to_date(o.get('date_at')) or today,
            'mode': o.get('mode') if o.get('mode') in MODES else 'receivable',
            'basis': 'invoice' if o.get('basis') == 'invoice' else 'due',
            'period': min(max(int(o.get('period') or 30), 1), 365),
            'config_id': config.id or False,
            'group_by': o.get('group_by') if o.get('group_by') in GROUP_BYS else 'none',
            'posted_only': o.get('posted_only', True) is not False,
            'partner_ids': [int(p) for p in o.get('partner_ids') or []],
            'search': (o.get('search') or '').strip(),
            'bucket': int(bucket) if bucket not in (None, '', False) else None,
            'overdue_only': bool(o.get('overdue_only')),
            'over_limit_only': bool(o.get('over_limit_only')),
            'details': bool(o.get('details')),
            'sort': o.get('sort') if o.get('sort') in SORT_KEYS else 'total',
            'sort_desc': o.get('sort_desc', True) is not False,
        }

    @api.model
    def _columns(self, o):
        """The age columns: (label, most days) from "not due" to "older".

        ``most days`` is the column's upper bound in days past the basis date;
        None for the last one. An Aged Report Intervals configuration replaces
        the period length, its lines read the way OCA reads them (each line's
        limit is the top of its range).
        """
        _ = self.env._
        first = _('Not due') if o['basis'] == 'due' else _('Current')
        if o['config_id']:
            lines = self.env['account.age.report.configuration'].browse(o['config_id']).line_ids
            limits = sorted({line.inferior_limit for line in lines if line.inferior_limit > 0})
        else:
            limits = [o['period'] * i for i in range(1, 5)]
        columns = [{'label': first, 'high': 0}]
        low = 1
        for high in limits:
            columns.append({'label': f'{low}–{high}', 'high': high})
            low = high + 1
        columns.append({'label': _('Older'), 'high': None, 'low': low})
        return columns

    @staticmethod
    def _bucket(columns, days):
        for index, column in enumerate(columns):
            if column['high'] is None or days <= column['high']:
                return index
        return len(columns) - 1

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    @api.model
    def _open_items(self, o):
        """[(partner id or 0, line, residual on the as-of date)].

        The OCA rule: today's residual, plus every partial reconcile dated after
        the as-of date put back (debit side +, credit side -). Done in one query
        because OCA's own version (``_get_account_partial_reconciled``) reads
        every later partial reconcile of the company with display names: on
        odoo_bas_native (252k partials) that is a MemoryError for any past date.
        """
        account_types, _sign = MODES[o['mode']]
        Line = self.env['account.move.line']
        # Read before the query: a cache miss after execute() would run its own
        # query on this cursor and replace the result set we are about to fetch.
        currency = self.env.company.currency_id
        currency.rounding
        Line.flush_model()
        self.env['account.partial.reconcile'].flush_model()
        self.env.cr.execute("""
            WITH later AS (
                SELECT debit_move_id AS line_id, amount FROM account_partial_reconcile
                 WHERE max_date > %(date)s AND company_id = %(company)s
                UNION ALL
                SELECT credit_move_id, -amount FROM account_partial_reconcile
                 WHERE max_date > %(date)s AND company_id = %(company)s
            ), back AS (
                SELECT line_id, sum(amount) AS amount FROM later GROUP BY line_id
            )
            SELECT l.id, COALESCE(l.partner_id, 0), l.amount_residual + COALESCE(b.amount, 0)
              FROM account_move_line l
              JOIN account_account a ON a.id = l.account_id
              LEFT JOIN back b ON b.line_id = l.id
             WHERE l.company_id = %(company)s
               AND a.account_type IN %(types)s
               AND l.parent_state IN %(states)s
               AND l.date <= %(date)s
               AND (NOT l.reconciled OR b.line_id IS NOT NULL)
               AND (%(no_partner_filter)s OR l.partner_id = ANY(%(partners)s))
        """, {
            'date': o['date_at'], 'company': self.env.company.id, 'types': account_types,
            'states': ('posted',) if o['posted_only'] else ('posted', 'draft'),
            'no_partner_filter': not o['partner_ids'], 'partners': o['partner_ids'] or [0],
        })
        rows = [(lid, pid, res) for lid, pid, res in self.env.cr.fetchall() if not currency.is_zero(res)]
        lines = Line.browse([lid for lid, _p, _r in rows])
        return [(pid, line, res) for line, (_lid, pid, res) in zip(lines, rows)]

    @api.model
    def _line_rows(self, o, columns):
        _types, sign = MODES[o['mode']]
        split_credits = o['mode'] != 'both'
        items = self._open_items(o)
        Move = self.env['account.move']
        has_bas = 'x_bas_number' in Move._fields
        has_key = 'x_bas_key' in Move._fields
        has_branch = 'x_bas_branch_id' in Move._fields
        opening = self.env.company.account_opening_move_id
        rows = []
        for partner_id, line, residual in items:
            move = line.move_id
            due = line.date_maturity or line.date
            doc_date = move.invoice_date or line.date
            residual = residual * sign
            overdue_days = (o['date_at'] - due).days
            age = overdue_days if o['basis'] == 'due' else (o['date_at'] - doc_date).days
            bucket = CREDITS if split_credits and residual < 0 else self._bucket(columns, age)
            rows.append({
                'id': line.id,
                'partner_id': partner_id,
                'move_id': move.id,
                'move': move.name,
                'bas_number': (move.x_bas_number or '') if has_bas else '',
                'ref': line.ref or move.ref or '',
                'label': line.name or '',
                'journal': line.journal_id.code,
                'account_id': line.account_id.id,
                'account': f'{line.account_id.code} {line.account_id.name}',
                'branch_id': move.x_bas_branch_id.id if has_branch else False,
                'branch': move.x_bas_branch_id.name or '' if has_branch else '',
                'date': fields.Date.to_string(doc_date),
                'due': fields.Date.to_string(due),
                'overdue_days': overdue_days,
                'age': age,
                'bucket': bucket,
                'amount': line.balance * sign,
                'residual': residual,
                'opening': move == opening or (has_key and (move.x_bas_key or '').startswith('OPENING')),
            })
        return rows

    @api.model
    def _partner_info(self, o, partner_ids):
        partners = self.env['res.partner'].with_context(active_test=False).browse(partner_ids)
        payable = o['mode'] == 'payable'
        has_grace = 'x_risk_effective_grace' in partners._fields
        # Collection Rep is KSW_commissions' field: used when it is installed.
        has_collector = 'x_collection_rep_id' in partners._fields
        last = self._last_payments(o, partner_ids)
        info = {}
        for partner in partners:
            term = partner.property_supplier_payment_term_id if payable else partner.property_payment_term_id
            info[partner.id] = {
                'id': partner.id,
                'name': partner.display_name,
                'ref': partner.ref or '',
                'phone': partner.phone or '',
                'email': partner.email or '',
                'salesperson_id': partner.user_id.id,
                'salesperson': partner.user_id.name or '',
                'collector_id': partner.x_collection_rep_id.id if has_collector else False,
                'collector': partner.x_collection_rep_id.name or '' if has_collector else '',
                'payment_term': term.name or '',
                'credit_limit': 0.0 if payable else partner.credit_limit,
                'grace_days': partner.x_risk_effective_grace if has_grace and not payable else None,
                'last_payment_date': last.get(partner.id, (False, 0.0))[0],
                'last_payment_amount': last.get(partner.id, (False, 0.0))[1],
            }
        return info

    @api.model
    def _last_payments(self, o, partner_ids):
        """{partner: (date, amount)} of the last money in (out, for payables)
        on or before the as-of date: bank and cash journal lines on the partner's
        receivable (payable) accounts. The amount sums that day's payments."""
        if not partner_ids:
            return {}
        account_type, sign = ('liability_payable', -1) if o['mode'] == 'payable' else ('asset_receivable', 1)
        self.env['account.move.line'].flush_model()
        self.env.cr.execute("""
            WITH pay AS (
                SELECT l.partner_id, l.date, -l.balance * %(sign)s AS amount
                  FROM account_move_line l
                  JOIN account_journal j ON j.id = l.journal_id
                  JOIN account_account a ON a.id = l.account_id
                 WHERE l.company_id = %(company)s AND l.parent_state = 'posted'
                   AND a.account_type = %(type)s AND j.type IN ('bank', 'cash')
                   AND l.partner_id = ANY(%(partners)s) AND l.date <= %(date)s
                   AND l.balance * %(sign)s < 0
            ), last AS (
                SELECT partner_id, max(date) AS date FROM pay GROUP BY partner_id
            )
            SELECT p.partner_id, p.date, sum(p.amount)
              FROM pay p JOIN last USING (partner_id, date)
             GROUP BY p.partner_id, p.date
        """, {'sign': sign, 'company': self.env.company.id, 'type': account_type,
              'partners': list(partner_ids), 'date': o['date_at']})
        return {pid: (fields.Date.to_string(d), amount) for pid, d, amount in self.env.cr.fetchall()}

    @api.model
    def _turnover_days(self, o, total):
        """DSO (receivable) or DPO (payable) on the 90 days to the as-of date,
        with the dashboard's formula: open balance / 90-day sales (purchases) * 90."""
        if o['mode'] == 'both':
            return None
        Line = self.env['account.move.line']
        types, sign = (_INCOME, -1) if o['mode'] == 'receivable' else (_EXPENSE, 1)
        domain = [('company_id', '=', self.env.company.id), ('parent_state', '=', 'posted'),
                  ('account_id.account_type', 'in', types),
                  ('date', '>', o['date_at'] - timedelta(days=90)), ('date', '<=', o['date_at'])]
        flow = sign * (Line._read_group(domain, [], ['balance:sum'])[0][0] or 0.0)
        return round(total / flow * 90) if flow > 0 else None

    # ------------------------------------------------------------------
    # The report
    # ------------------------------------------------------------------

    @api.model
    def get_report(self, options=None):
        """Everything the page, the PDF and the Excel export show, in one call."""
        if not self.env['account.move.line'].has_access('read'):
            raise UserError(self.env._('You do not have access to journal items.'))
        o = self._normalise_options(options)
        columns = self._columns(o)
        n = len(columns)
        rows = self._line_rows(o, columns)
        info = self._partner_info(o, {r['partner_id'] for r in rows if r['partner_id']})
        no_partner = {'id': 0, 'name': self.env._('No partner'), 'ref': '', 'phone': '', 'email': '',
                      'salesperson_id': False, 'salesperson': '', 'collector_id': False, 'collector': '',
                      'payment_term': '', 'credit_limit': 0.0,
                      'grace_days': None, 'last_payment_date': False, 'last_payment_amount': 0.0}

        def empty():
            return {'buckets': [0.0] * n, 'credits': 0.0, 'total': 0.0, 'overdue': 0.0, 'over_90': 0.0,
                    'open_items': 0.0}

        def add(acc, row):
            if row['bucket'] == CREDITS:
                acc['credits'] += row['residual']
            else:
                acc['buckets'][row['bucket']] += row['residual']
                acc['open_items'] += row['residual']
                if row['overdue_days'] > 0:
                    acc['overdue'] += row['residual']
                if row['overdue_days'] > 90:
                    acc['over_90'] += row['residual']
            acc['total'] += row['residual']

        # Partner totals over everything (the KPIs and the over-limit flag need them).
        by_partner = {}
        for row in rows:
            add(by_partner.setdefault(row['partner_id'], empty()), row)

        def over_limit(pid):
            limit = info.get(pid, no_partner)['credit_limit']
            return bool(limit and by_partner[pid]['total'] > limit)

        # Filters pick partners; a partner shown always shows all its open items.
        query = o['search'].lower()

        def keep(pid):
            p, t = info.get(pid, no_partner), by_partner[pid]
            if query and query not in f"{p['name']} {p['ref']}".lower():
                return False
            if o['overdue_only'] and t['overdue'] <= 0.005:
                return False
            if o['over_limit_only'] and not over_limit(pid):
                return False
            if o['bucket'] is not None:
                value = t['credits'] if o['bucket'] == CREDITS else (
                    t['buckets'][o['bucket']] if 0 <= o['bucket'] < n else 0.0)
                if abs(value) < 0.005:
                    return False
            return True

        kept = {pid for pid in by_partner if keep(pid)}

        def group_of(row):
            if o['group_by'] == 'salesperson':
                p = info.get(row['partner_id'], no_partner)
                return p['salesperson_id'] or 0, p['salesperson'] or self.env._('No salesperson')
            if o['group_by'] == 'collector':
                p = info.get(row['partner_id'], no_partner)
                return p['collector_id'] or 0, p['collector'] or self.env._('No collector')
            if o['group_by'] == 'branch':
                return row['branch_id'] or 0, row['branch'] or self.env._('No branch')
            if o['group_by'] == 'account':
                return row['account_id'], row['account']
            return 0, ''

        groups = {}
        for row in rows:
            if row['partner_id'] not in kept:
                continue
            gkey, gname = group_of(row)
            group = groups.setdefault(gkey, {'key': gkey, 'name': gname, 'partners': {}, **empty()})
            add(group, row)
            partner = group['partners'].get(row['partner_id'])
            if partner is None:
                partner = group['partners'][row['partner_id']] = {
                    **info.get(row['partner_id'], no_partner), **empty(),
                    'over_limit': over_limit(row['partner_id']), 'lines': []}
            add(partner, row)
            partner['lines'].append(row)

        def sort_key(p):
            value = p.get(o['sort'])
            if o['sort'] == 'name':
                return (value or '').lower()
            return value or 0

        out = []
        for group in sorted(groups.values(), key=lambda g: -g['total']):
            partners = list(group['partners'].values())
            for p in partners:
                p['overdue_pct'] = round(p['overdue'] / p['open_items'] * 100, 1) if p['open_items'] > 0 else 0.0
                p['lines'].sort(key=lambda r: (r['bucket'] == CREDITS, r['due'], r['id']))
            partners.sort(key=sort_key, reverse=o['sort_desc'])
            group['partners'] = partners
            out.append(group)

        totals = empty()
        for row in rows:
            if row['partner_id'] in kept:
                add(totals, row)

        # KPIs describe the whole ledger, whatever is filtered.
        all_ = empty()
        for row in rows:
            add(all_, row)
        partner_totals = sorted((t['total'] for t in by_partner.values()), reverse=True)
        positive = sum(t for t in partner_totals if t > 0)
        currency = self.env.company.currency_id
        return {
            'options': {**o, 'date_at': fields.Date.to_string(o['date_at'])},
            'company': self.env.company.name,
            'currency': {'symbol': currency.symbol, 'position': currency.position,
                         'digits': currency.decimal_places, 'name': currency.name},
            'columns': columns,
            'configs': self.env['account.age.report.configuration'].search_read(
                ['|', ('company_id', '=', False), ('company_id', '=', self.env.company.id)], ['name']),
            'groups': out,
            'totals': totals,
            'partner_count': len(kept),
            'kpi': {
                'total': all_['total'],
                'open_items': all_['open_items'],
                'credits': all_['credits'],
                'overdue': all_['overdue'],
                'overdue_pct': round(all_['overdue'] / all_['open_items'] * 100, 1) if all_['open_items'] > 0 else 0.0,
                'over_90': all_['over_90'],
                'buckets': all_['buckets'],
                'partners': len(by_partner),
                'top10_share': round(sum(t for t in partner_totals[:10] if t > 0) / positive * 100, 1) if positive > 0 else 0.0,
                'over_limit': sum(1 for pid in by_partner if over_limit(pid)),
                'turnover_days': self._turnover_days(o, all_['total']),
                'opening': sum(r['residual'] for r in rows if r['opening']),
            },
        }

    # ------------------------------------------------------------------
    # Drill-downs
    # ------------------------------------------------------------------

    @api.model
    def action_open_lines(self, line_ids, name=None):
        return {
            'type': 'ir.actions.act_window',
            'name': name or self.env._('Open Items'),
            'res_model': 'account.move.line',
            'views': [[False, 'list'], [False, 'form']],
            'domain': [('id', 'in', [int(i) for i in line_ids])],
            'context': {'create': False},
        }

    @api.model
    def action_open_statement(self, partner_id, options=None):
        o = self._normalise_options(options)
        account_type = {'receivable': 'asset_receivable', 'payable': 'liability_payable', 'both': 'all'}[o['mode']]
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_accounting_ux.action_ksw_activity_statement')
        action['context'] = {
            'active_model': 'res.partner', 'active_ids': [int(partner_id)],
            'default_date_end': fields.Date.to_string(o['date_at']),
            'default_account_type': account_type,
        }
        return action

    @api.model
    def action_open_ledger(self, partner_id, options=None):
        o = self._normalise_options(options)
        account_types, _sign = MODES[o['mode']]
        action = self.env['ir.actions.act_window']._for_xml_id('account.action_account_moves_ledger_partner')
        action['domain'] = [('partner_id', '=', int(partner_id)), ('parent_state', '=', 'posted'),
                            ('account_id.account_type', 'in', list(account_types))]
        action['context'] = {'search_default_group_by_partner': 0, 'create': False}
        return action

    # ------------------------------------------------------------------
    # Exports (same data as the page)
    # ------------------------------------------------------------------

    @api.model
    def _title(self, mode):
        _ = self.env._
        return {'receivable': _('Aged Receivables'), 'payable': _('Aged Payables'),
                'both': _('Aged Partner Balance')}[mode]

    @api.model
    def _export_columns(self, data, shown):
        """The optional partner columns the viewer had on, in page order."""
        _ = self.env._
        o = data['options']
        shown = {'terms': True, 'limit': True, 'last_payment': True, **(shown or {})}
        out = []
        if shown.get('salesperson'):
            out.append(('salesperson', _('Salesperson')))
        if shown.get('collector'):
            out.append(('collector', _('Collector')))
        if shown.get('terms'):
            out.append(('terms', _('Payment terms')))
        # Like the page: no column when nobody on the list has a limit.
        if shown.get('limit') and o['mode'] != 'payable' and any(
                p['credit_limit'] for g in data['groups'] for p in g['partners']):
            out.append(('limit', _('Credit limit')))
        if shown.get('last_payment'):
            out.append(('last_payment', _('Last payment')))
        return out

    @api.model
    def _subtitle(self, data):
        _ = self.env._
        o = data['options']
        basis = _('due date') if o['basis'] == 'due' else _('document date')
        date_at = fields.Date.to_date(o['date_at'])
        parts = [data['company'], _('As of %s', date_at.strftime('%d/%m/%Y')), _('Aged by %s', basis)]
        if o['group_by'] != 'none':
            parts.append(_('Grouped by %s', dict(self._group_by_labels())[o['group_by']]))
        if o['search']:
            parts.append(f"“{o['search']}”")
        if o['overdue_only']:
            parts.append(_('Overdue only'))
        if o['over_limit_only']:
            parts.append(_('Over credit limit'))
        if o['bucket'] is not None:
            parts.append(_('Unapplied') if o['bucket'] == CREDITS else data['columns'][o['bucket']]['label'])
        return ' · '.join(parts)

    @api.model
    def _group_by_labels(self):
        _ = self.env._
        return [('none', _('Partner')), ('salesperson', _('Salesperson')), ('collector', _('Collector')),
                ('branch', _('Branch')), ('account', _('Account'))]

    @api.model
    def _xlsx(self, data, shown):
        _ = self.env._
        o = data['options']
        extra = self._export_columns(data, shown)
        split = o['mode'] != 'both'
        buf = io.BytesIO()
        book = xlsxwriter.Workbook(buf, {'in_memory': True})
        sheet = book.add_worksheet(self._title(o['mode'])[:31])
        if (self.env.lang or '').startswith('ar'):
            sheet.right_to_left()
        digits = data['currency']['digits']
        num_fmt = '#,##0.' + '0' * digits if digits else '#,##0'
        f = {
            'title': book.add_format({'bold': True, 'font_size': 14}),
            'sub': book.add_format({'italic': True, 'font_color': '#666666'}),
            'head': book.add_format({'bold': True, 'bg_color': '#EDEDED', 'bottom': 1, 'text_wrap': True, 'valign': 'bottom'}),
            'num_head': book.add_format({'bold': True, 'bg_color': '#EDEDED', 'bottom': 1, 'align': 'right', 'text_wrap': True, 'valign': 'bottom'}),
            'group': book.add_format({'bold': True, 'bg_color': '#F5F5F5'}),
            'group_num': book.add_format({'bold': True, 'bg_color': '#F5F5F5', 'num_format': num_fmt}),
            'text': book.add_format({}),
            'num': book.add_format({'num_format': num_fmt}),
            'bold_num': book.add_format({'bold': True, 'num_format': num_fmt}),
            'pct': book.add_format({'num_format': '0.0"%"'}),
            'date': book.add_format({'num_format': 'dd/mm/yyyy'}),
            'line': book.add_format({'font_color': '#555555', 'indent': 1}),
            'line_num': book.add_format({'font_color': '#555555', 'num_format': num_fmt}),
            'total': book.add_format({'bold': True, 'top': 1, 'bg_color': '#EDEDED'}),
            'total_num': book.add_format({'bold': True, 'top': 1, 'bg_color': '#EDEDED', 'num_format': num_fmt}),
        }
        sheet.write(0, 0, self._title(o['mode']), f['title'])
        sheet.write(1, 0, self._subtitle(data), f['sub'])

        heads = [(_('Partner'), False), (_('Reference'), False)]
        for key, label in extra:
            if key == 'last_payment':
                heads += [(_('Last payment date'), False), (_('Last payment amount'), True)]
            else:
                heads.append((label, key == 'limit'))
        first_num = len(heads)
        heads += [(c['label'], True) for c in data['columns']]
        if split:
            heads.append((_('Unapplied'), True))
        heads += [(_('Total'), True), (_('Overdue %'), True)]
        row = 3
        for col, (label, numeric) in enumerate(heads):
            sheet.write(row, col, label, f['num_head'] if numeric else f['head'])
        sheet.freeze_panes(row + 1, 1)
        sheet.set_column(0, 0, 42)
        sheet.set_column(1, first_num - 1, 16)
        sheet.set_column(first_num, len(heads) - 1, 15)

        def amounts(row, obj, fmt, pct_fmt=None):
            col = first_num
            for value in obj['buckets']:
                sheet.write_number(row, col, value, fmt)
                col += 1
            if split:
                sheet.write_number(row, col, obj['credits'], fmt)
                col += 1
            sheet.write_number(row, col, obj['total'], fmt)
            if pct_fmt is not None:
                open_items = obj['open_items']
                sheet.write_number(row, col + 1, obj['overdue'] / open_items * 100 if open_items > 0 else 0, pct_fmt)

        grouped = o['group_by'] != 'none'
        for group in data['groups']:
            if grouped:
                row += 1
                sheet.write(row, 0, group['name'], f['group'])
                for col in range(1, first_num):
                    sheet.write_blank(row, col, None, f['group'])
                amounts(row, group, f['group_num'])
            for p in group['partners']:
                row += 1
                sheet.write(row, 0, p['name'], f['text'])
                sheet.write(row, 1, p['ref'], f['text'])
                col = 2
                for key, _label in extra:
                    if key == 'salesperson':
                        sheet.write(row, col, p['salesperson'])
                    elif key == 'collector':
                        sheet.write(row, col, p['collector'])
                    elif key == 'terms':
                        grace = f" +{p['grace_days']}" if p.get('grace_days') else ''
                        sheet.write(row, col, f"{p['payment_term']}{grace}")
                    elif key == 'limit':
                        if p['credit_limit']:
                            sheet.write_number(row, col, p['credit_limit'], f['num'])
                    elif key == 'last_payment':
                        if p['last_payment_date']:
                            sheet.write_datetime(row, col, fields.Date.to_date(p['last_payment_date']), f['date'])
                            sheet.write_number(row, col + 1, p['last_payment_amount'], f['num'])
                        col += 1
                    col += 1
                amounts(row, p, f['num'], f['pct'])
                if o['details']:
                    for line in p['lines']:
                        row += 1
                        label = ' · '.join(x for x in (
                            line['date'] and fields.Date.to_date(line['date']).strftime('%d/%m/%Y'),
                            line['move'], line['bas_number'], line['ref'] or line['label'],
                            _('due %s', fields.Date.to_date(line['due']).strftime('%d/%m/%Y')),
                            _('%s days late', line['overdue_days']) if line['overdue_days'] > 0 else '',
                            _('Opening balance') if line['opening'] else '',
                        ) if x)
                        sheet.write(row, 0, label, f['line'])
                        credits_col = first_num + len(data['columns'])
                        target = credits_col if line['bucket'] == CREDITS else first_num + line['bucket']
                        sheet.write_number(row, target, line['residual'], f['line_num'])
        row += 1
        sheet.write(row, 0, _('Total'), f['total'])
        for col in range(1, first_num):
            sheet.write_blank(row, col, None, f['total'])
        amounts(row, data['totals'], f['total_num'])
        book.close()
        return buf.getvalue()
