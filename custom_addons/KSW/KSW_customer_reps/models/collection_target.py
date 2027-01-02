import io
from calendar import monthrange
from collections import defaultdict

import xlsxwriter

from odoo import api, fields, models
from odoo.exceptions import AccessError

READ_GROUPS = ('account.group_account_readonly', 'KSW_commissions.group_entry_sales')
STATUSES = ('not_started', 'partial', 'done', 'extra')
# The documents listed beside the table for one customer before "and N more".
PANEL_LINES = 40


class KswSalesCommissionBas(models.AbstractModel):
    _inherit = 'ksw.sales.commission.bas'

    def _config(self):
        cfg = super()._config()
        # The collection page may look at every customer ledger, not only the
        # ones commissions are paid on (Isuzu, camps, Al-Hayat, transport).
        if self.env.context.get('ksw_ct_all_ledgers'):
            cfg['ledger_prefixes'] = []
        return cfg


class KswCollectionTarget(models.AbstractModel):
    """Collection Target: what each collector has to collect this month,
    what came in, and what is left, customer by customer.

    The figures are the commission engine's (``ksw.sales.commission.bas``):
    target = balance at the end of last month less the invoices still inside
    their payment term, collected = BAS receipts of the month, each credited
    to its collector the way the commission sheet credits it. So the page,
    the Sales & Collection commission sheet and the accountants' workbook
    agree (Oct 2026 on 8072: Hassan, Abu Sadeq, Desouky, Miftah, Azouni exact).
    """

    _name = 'ksw.collection.target'
    _description = 'Collection Target'

    # ------------------------------------------------------------------
    # Options
    # ------------------------------------------------------------------

    @api.model
    def _check_access(self):
        if not self.env.su and not any(self.env.user.has_group(g) for g in READ_GROUPS):
            raise AccessError(self.env._('Only accounting and Sales & Collection users can see collection targets.'))

    @api.model
    def _normalise(self, options):
        o = dict(options or {})
        today = fields.Date.context_today(self)
        month = fields.Date.to_date(o.get('month')) or today
        collector = o.get('collector')
        return {
            'month': month.replace(day=1),
            'amounts': 'net' if o.get('amounts') == 'net' else 'gross',
            'scope': 'commission' if o.get('scope') == 'commission' else 'all',
            'collector': collector if collector not in (None, '', False) else False,
            'status': o.get('status') if o.get('status') in STATUSES else False,
            'search': (o.get('search') or '').strip(),
            'mine': bool(o.get('mine')),
        }

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    @api.model
    def _last_receipts(self, accounts, before, doc_types):
        """{account: (date, amount)} of the last receipt before ``before``."""
        if not accounts or not doc_types:
            return {}
        self.env['ksw.bas.ledger.line'].flush_model()
        self.env.cr.execute("""
            WITH r AS (
                SELECT credit_account AS account, date, amount
                  FROM ksw_bas_ledger_line
                 WHERE credit_account = ANY(%s) AND ftype = ANY(%s) AND date < %s
            ), last AS (SELECT account, max(date) AS date FROM r GROUP BY account)
            SELECT r.account, r.date, sum(r.amount) FROM r JOIN last USING (account, date)
             GROUP BY r.account, r.date
        """, (list(accounts), list(doc_types), before))
        return {a: (fields.Date.to_string(d), amt) for a, d, amt in self.env.cr.fetchall()}

    @api.model
    def _collector_key(self, row, labels):
        emp = row['employee']
        if emp:
            return f'e{emp.id}', emp.name, False
        code = row.get('code') or ''
        name = labels.get(code) or row.get('rep_name') or ''
        if not name:
            name = self.env._('BAS code %s', code) if code else self.env._('No collector')
        return f'c{code}', name, True

    @api.model
    def get_report(self, options=None):
        self._check_access()
        o = self._normalise(options)
        Engine = self.env['ksw.sales.commission.bas'].sudo().with_context(
            ksw_ct_all_ledgers=o['scope'] == 'all')
        figures = Engine._period_figures(o['month'])
        cfg = figures['cfg']
        labels = Engine._rep_labels()
        house = self.env['ksw.bas.sales.rep'].sudo()._house_codes()
        amt = o['amounts']

        rows = {}

        def row_for(r):
            key, cname, unassigned = self._collector_key(r, labels)
            rkey = (key, r['account'])
            if rkey not in rows:
                customer = r['customer']
                partner = customer.partner_id if customer else self.env['res.partner']
                rows[rkey] = {
                    'collector_key': key, 'collector': cname,
                    'no_collector': unassigned, 'house': (r.get('code') or '') in house,
                    'account': r['account'],
                    'name': (customer.name_ar or customer.name_en or partner.name or r['account']) if customer
                    else (partner.name or r['account']),
                    'partner_id': partner.id or False, 'phone': partner.phone or '',
                    'excluded': bool(r.get('excluded')),
                    'balance': 0.0, 'not_due': 0.0, 'term_days': 0,
                    'target': 0.0, 'collected': 0.0,
                }
            return rows[rkey]

        div = cfg['vat_divisor'] if amt == 'net' else 1.0
        for t in figures['targets']:
            row = row_for(t)
            row['target'] += t['gross'] / div
            row['balance'] += t['balance'] / div
            row['not_due'] += t['not_due'] / div
            row['term_days'] = t['term_days']
        for c in figures['collections']:
            row_for(c)['collected'] += c['gross'] / div

        start, end = figures['start'], figures['end']
        last = self._last_receipts({r['account'] for r in rows.values()}, end, cfg['collection_doc_types'])
        for r in rows.values():
            r['remaining'] = max(r['target'] - r['collected'], 0.0)
            r['pct'] = round(r['collected'] / r['target'] * 100, 1) if r['target'] > 0.005 else 0.0
            if r['target'] <= 0.005:
                r['status'] = 'extra' if r['collected'] > 0.005 else 'done'
            elif r['collected'] >= r['target'] - 0.5:
                r['status'] = 'done'
            elif r['collected'] > 0.005:
                r['status'] = 'partial'
            else:
                r['status'] = 'not_started'
            d, a = last.get(r['account'], (False, 0.0))
            r['last_receipt_date'], r['last_receipt_amount'] = d, a / div

        # "My collection list": the logged-in user's own customers.
        my_key = f'e{self.env.user.employee_id.id}' if self.env.user.employee_id else False
        has_mine = any(r['collector_key'] == my_key for r in rows.values())

        def keep(r):
            if o['mine'] and has_mine and r['collector_key'] != my_key:
                return False
            if o['collector'] and r['collector_key'] != o['collector']:
                return False
            if o['status'] and r['status'] != o['status']:
                return False
            if o['search'] and o['search'].lower() not in f"{r['name']} {r['account']}".lower():
                return False
            return abs(r['target']) > 0.005 or abs(r['collected']) > 0.005

        def empty():
            return {'target': 0.0, 'collected': 0.0, 'remaining': 0.0, 'customers': 0,
                    'not_started': 0, 'partial': 0, 'done': 0, 'extra': 0}

        def add(acc, r):
            acc['target'] += r['target']
            acc['collected'] += r['collected']
            acc['remaining'] += r['remaining']
            acc['customers'] += 1
            acc[r['status']] += 1

        groups = {}
        assigned, unassigned = empty(), empty()
        for r in rows.values():
            if abs(r['target']) <= 0.005 and abs(r['collected']) <= 0.005:
                continue  # nothing due and nothing paid: not on anyone's list
            add(unassigned if (r['no_collector'] or r['house']) else assigned, r)
            if not keep(r):
                continue
            g = groups.setdefault(r['collector_key'], {
                'key': r['collector_key'], 'name': r['collector'],
                'no_collector': r['no_collector'] or r['house'], 'house': r['house'],
                'customers_rows': [], **empty()})
            add(g, r)
            g['customers_rows'].append(r)
        out = []
        for g in groups.values():
            g['pct'] = round(g['collected'] / g['target'] * 100, 1) if g['target'] > 0.005 else 0.0
            g['customers_rows'].sort(key=lambda r: (-r['remaining'], -r['target'], r['name']))
            out.append(g)
        out.sort(key=lambda g: (g['no_collector'], -g['target']))

        today = fields.Date.context_today(self)
        last_day = start.replace(day=monthrange(start.year, start.month)[1])
        days_left = (last_day - today).days + 1 if start <= today <= last_day else (0 if today > last_day else (last_day - start).days + 1)
        self.env.cr.execute('SELECT max(date) FROM ksw_bas_ledger_line')
        data_to = self.env.cr.fetchone()[0]
        currency = self.env.company.currency_id
        collectors = sorted({(g['key'], g['name']) for g in out} | {
            (r['collector_key'], r['collector']) for r in rows.values()}, key=lambda c: c[1])
        return {
            'options': {**o, 'month': fields.Date.to_string(o['month'])},
            'currency': {'symbol': currency.symbol, 'digits': currency.decimal_places},
            'month_label': start.strftime('%m/%Y'),
            'groups': out,
            'collectors': [{'key': k, 'name': n} for k, n in collectors],
            'my_key': my_key if has_mine else False,
            'kpi': {
                **assigned,
                'pct': round(assigned['collected'] / assigned['target'] * 100, 1) if assigned['target'] > 0.005 else 0.0,
                'days_left': days_left,
                'per_day': assigned['remaining'] / days_left if days_left else 0.0,
                'unassigned_target': unassigned['target'],
                'unassigned_collected': unassigned['collected'],
                'unassigned_customers': unassigned['customers'],
            },
            'data_to': fields.Date.to_string(data_to) if data_to else False,
            'vat_rate': cfg['vat_rate'],
            'can_open_bas': self._can_open_bas(),
        }

    @api.model
    def _can_open_bas(self):
        """BAS lines are finance's (KSW_ext_sync): only who reads them is
        offered the BAS list itself. Everyone else on this page gets the
        documents of a customer listed beside the table (``panel_*``)."""
        return self.env['ksw.bas.ledger.line'].has_access('read')

    @api.model
    def _panel_lines(self, domain, divisor=1.0, limit=PANEL_LINES):
        """The BAS documents behind a figure of this page, newest first, for
        the customer opened beside the table. A document BAS keeps as several
        lines (an invoice of three items) is one document here, with their
        sum. Read as superuser on purpose: the caller already checked that
        this user reads the page, and the page already shows him the sum of
        these lines."""
        documents = {}
        lines = self.env['ksw.bas.ledger.line'].sudo().search(domain, order='date desc, id desc')
        for line in lines:
            document = documents.setdefault((line.ftype, line.branch_code, line.number, line.date), {
                'id': line.id,
                'number': line.number or '',
                'date': fields.Date.to_string(line.date) if line.date else False,
                'amount': 0.0,
                'description': '',
            })
            document['amount'] += line.amount / divisor
            # Whichever of its lines says what the document is.
            document['description'] = document['description'] or line.description or ''
        documents = list(documents.values())
        return {'lines': documents[:limit], 'more': max(0, len(documents) - limit)}

    @api.model
    def panel_receipts(self, account, options=None):
        """The receipts of the month behind a customer's Collected."""
        self._check_access()
        o = self._normalise(options)
        cfg = self.env['ksw.sales.commission.bas'].sudo()._config()
        divisor = cfg['vat_divisor'] if o['amounts'] == 'net' else 1.0
        return self._panel_lines(self.action_receipts(account, options)['domain'], divisor)

    # ------------------------------------------------------------------
    # Drill-downs
    # ------------------------------------------------------------------

    @api.model
    def action_receipts(self, account, options=None):
        self._check_access()
        o = self._normalise(options)
        cfg = self.env['ksw.sales.commission.bas'].sudo()._config()
        start = o['month']
        end = start.replace(day=monthrange(start.year, start.month)[1])
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Receipts %(account)s %(month)s', account=account, month=start.strftime('%m/%Y')),
            'res_model': 'ksw.bas.ledger.line',
            'views': [[False, 'list']],
            'domain': [('credit_account', '=', account), ('ftype', 'in', cfg['collection_doc_types']),
                       ('date', '>=', start), ('date', '<=', end)],
            'context': {'create': False},
        }

    @api.model
    def action_ledger(self, account, options=None):
        """Every BAS line of the account up to the end of the month: the
        balance the target starts from."""
        self._check_access()
        o = self._normalise(options)
        start = o['month']
        end = start.replace(day=monthrange(start.year, start.month)[1])
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('BAS ledger %s', account),
            'res_model': 'ksw.bas.ledger.line',
            'views': [[False, 'list']],
            'domain': ['|', ('debit_account', '=', account), ('credit_account', '=', account),
                       ('date', '<=', end)],
            'context': {'create': False},
        }

    @api.model
    def action_statement(self, partner_id, options=None):
        self._check_access()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_accounting_ux.action_ksw_activity_statement') \
            if self.env.ref('KSW_accounting_ux.action_ksw_activity_statement', raise_if_not_found=False) else None
        if not action:
            return False
        action['context'] = {'active_model': 'res.partner', 'active_ids': [int(partner_id)],
                             'default_account_type': 'asset_receivable'}
        return action

    # ------------------------------------------------------------------
    # Excel: the workbook's «التحصيل» sheet, per collector
    # ------------------------------------------------------------------

    @api.model
    def _xlsx(self, data):
        _ = self.env._
        buf = io.BytesIO()
        book = xlsxwriter.Workbook(buf, {'in_memory': True})
        sheet = book.add_worksheet(_('Collection Target')[:31])
        if (self.env.lang or '').startswith('ar'):
            sheet.right_to_left()
        num = '#,##0.00'
        f = {
            'title': book.add_format({'bold': True, 'font_size': 14}),
            'sub': book.add_format({'italic': True, 'font_color': '#666666'}),
            'head': book.add_format({'bold': True, 'bg_color': '#EDEDED', 'bottom': 1, 'text_wrap': True}),
            'group': book.add_format({'bold': True, 'bg_color': '#F5F5F5'}),
            'gnum': book.add_format({'bold': True, 'bg_color': '#F5F5F5', 'num_format': num}),
            'num': book.add_format({'num_format': num}),
            'pct': book.add_format({'num_format': '0.0"%"'}),
            'total': book.add_format({'bold': True, 'top': 1}),
            'tnum': book.add_format({'bold': True, 'top': 1, 'num_format': num}),
        }
        o = data['options']
        sheet.write(0, 0, _('Collection Target %s', data['month_label']), f['title'])
        sheet.write(1, 0, (_('Excluding VAT') if o['amounts'] == 'net' else _('Including VAT'))
                    + ' · ' + (_('All customer ledgers') if o['scope'] == 'all' else _('Commission ledgers')), f['sub'])
        heads = [_('Account'), _('Customer'), _('Balance'), _('Term (days)'), _('Not yet due'), _('Target'),
                 _('Collected'), _('Remaining'), _('Collected %'), _('Last receipt'), _('Collector')]
        for col, h in enumerate(heads):
            sheet.write(3, col, h, f['head'])
        sheet.set_column(0, 0, 12)
        sheet.set_column(1, 1, 44)
        sheet.set_column(2, 10, 14)
        sheet.freeze_panes(4, 2)
        row = 3
        for g in data['groups']:
            row += 1
            sheet.write(row, 0, g['name'], f['group'])
            sheet.write(row, 1, _('%s customers', g['customers']), f['group'])
            for col, key in ((5, 'target'), (6, 'collected'), (7, 'remaining')):
                sheet.write_number(row, col, g[key], f['gnum'])
            sheet.write_number(row, 8, g['pct'], f['pct'])
            for r in g['customers_rows']:
                row += 1
                sheet.write(row, 0, r['account'])
                sheet.write(row, 1, r['name'])
                for col, key in ((2, 'balance'), (4, 'not_due'), (5, 'target'), (6, 'collected'), (7, 'remaining')):
                    sheet.write_number(row, col, r[key], f['num'])
                sheet.write_number(row, 3, r['term_days'])
                sheet.write_number(row, 8, r['pct'], f['pct'])
                sheet.write(row, 9, r['last_receipt_date'] or '')
                sheet.write(row, 10, g['name'])
        k = data['kpi']
        row += 2
        sheet.write(row, 1, _('Total (with a collector)'), f['total'])
        for col, key in ((5, 'target'), (6, 'collected'), (7, 'remaining')):
            sheet.write_number(row, col, k[key], f['tnum'])
        book.close()
        return buf.getvalue()
