import io
from calendar import monthrange
from collections import defaultdict
from datetime import date

import xlsxwriter
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

from .collection_target import READ_GROUPS

# Sales managers read sales targets too (they set them).
SALES_READ_GROUPS = READ_GROUPS + ('sales_team.group_sale_manager',)
from odoo.exceptions import AccessError


class KswSalesTarget(models.AbstractModel):
    """Sales Target vs Actual per salesperson: the month and the year so far.

    Targets are the salesperson profiles' monthly sales targets (the «هدف»
    sheet); actual sales are the commission engine's, credited to people the
    way the commission sheet credits them, without VAT — the commission
    summary («اجماليات», «فرق الهدف عن المحقق») compares the same two figures.
    A profile's "brought forward" year-to-date replaces January..that month,
    as on the sheet. Hand adjustments typed on a commission sheet are not here.
    """

    _name = 'ksw.sales.target'
    _description = 'Sales Target vs Actual'

    @api.model
    def _check_access(self):
        if not self.env.su and not any(self.env.user.has_group(g) for g in SALES_READ_GROUPS):
            raise AccessError(self.env._('Only accounting and Sales & Collection users can see sales targets.'))

    @api.model
    def _normalise(self, options):
        o = dict(options or {})
        month = fields.Date.to_date(o.get('month')) or fields.Date.context_today(self)
        return {
            'month': month.replace(day=1),
            'salesperson': o.get('salesperson') or False,
            'search': (o.get('search') or '').strip(),
            'mine': bool(o.get('mine')),
        }

    @api.model
    def _month_sales(self, start, labels):
        """{person key: {account: net sales}} and {key: name} for one month."""
        Engine = self.env['ksw.sales.commission.bas'].sudo()
        figures = Engine._period_figures(start)
        out = defaultdict(lambda: defaultdict(float))
        names, unassigned = {}, set()
        for r in figures['sales']:
            emp = r['employee']
            if emp:
                key, name = f'e{emp.id}', emp.name
            else:
                code = r.get('code') or ''
                key = f'c{code}'
                name = labels.get(code) or r.get('rep_name') or (
                    self.env._('BAS code %s', code) if code else self.env._('No salesperson'))
                unassigned.add(key)
            names[key] = name
            out[key][r['account']] += r['net']
        return out, names, unassigned, figures['cfg']

    @api.model
    def get_report(self, options=None):
        self._check_access()
        o = self._normalise(options)
        start = o['month']
        year = start.year
        labels = self.env['ksw.sales.commission.bas'].sudo()._rep_labels()
        Profile = self.env['ksw.salesperson.profile'].sudo()
        profiles = {f'e{p.employee_id.id}': p for p in Profile.search([('year', '=', year), ('active', '=', True)])}

        # Every month of the year up to the chosen one (BAS holds the current year).
        monthly = {}
        names, unassigned = {}, set()
        cfg = None
        for m in range(1, start.month + 1):
            sales, n, u, cfg = self._month_sales(date(year, m, 1), labels)
            monthly[m] = sales
            names.update(n)
            unassigned |= u
        for key, prof in profiles.items():
            names.setdefault(key, prof.employee_id.name)

        def total(m, key):
            return sum(monthly.get(m, {}).get(key, {}).values())

        def ytd(key):
            prof = profiles.get(key)
            until = prof.x_sales_ytd_opening_until if prof else False
            if until and until.year == year and until.month < start.month:
                return (prof.x_sales_ytd_opening or 0.0) + sum(
                    total(m, key) for m in range(until.month + 1, start.month + 1))
            return sum(total(m, key) for m in range(1, start.month + 1))

        # Customers' names and the last invoice per account.
        Customer = self.env['ksw.bas.customer'].sudo()
        accounts = {a for sales in monthly.values() for per in sales.values() for a in per}
        customers = {c.bas_code: c for c in Customer.search([('bas_code', 'in', list(accounts))])}
        end = start + relativedelta(months=1)
        last_invoice = {}
        if accounts:
            self.env['ksw.bas.ledger.line'].flush_model()
            self.env.cr.execute("""
                SELECT debit_account, max(date) FROM ksw_bas_ledger_line
                 WHERE debit_account = ANY(%s) AND ftype = ANY(%s) AND date < %s
                 GROUP BY debit_account
            """, (list(accounts), cfg['sales_doc_types'], end))
            last_invoice = {a: fields.Date.to_string(d) for a, d in self.env.cr.fetchall()}

        my_key = f'e{self.env.user.employee_id.id}' if self.env.user.employee_id else False
        keys = set(names)
        has_mine = my_key in keys
        query = o['search'].lower()
        people = []
        for key in keys:
            if o['mine'] and has_mine and key != my_key:
                continue
            if o['salesperson'] and key != o['salesperson']:
                continue
            prof = profiles.get(key)
            target_m = prof._monthly_sales_target(start) if prof else 0.0
            targets = [prof._monthly_sales_target(date(year, m, 1)) if prof else 0.0 for m in range(1, 13)]
            actual_m = total(start.month, key)
            ytd_actual = ytd(key)
            ytd_target = sum(targets[:start.month])
            rows = []
            month_acc = monthly.get(start.month, {}).get(key, {})
            year_acc = defaultdict(float)
            for m in range(1, start.month + 1):
                for acc, v in monthly.get(m, {}).get(key, {}).items():
                    year_acc[acc] += v
            for acc in set(month_acc) | set(year_acc):
                c = customers.get(acc)
                name = (c.name_ar or c.name_en) if c else acc
                if query and query not in f'{name} {acc}'.lower():
                    continue
                rows.append({
                    'account': acc, 'name': name,
                    'partner_id': c.partner_id.id if c and c.partner_id else False,
                    'month': month_acc.get(acc, 0.0), 'ytd': year_acc.get(acc, 0.0),
                    'share': round(month_acc.get(acc, 0.0) / actual_m * 100, 1) if actual_m > 0.005 else 0.0,
                    'last_invoice': last_invoice.get(acc, False),
                })
            if query and not rows:
                continue
            if not (target_m or actual_m or ytd_actual or ytd_target):
                continue
            rows.sort(key=lambda r: (-r['month'], -r['ytd'], r['name']))
            people.append({
                'key': key, 'name': names.get(key, key), 'no_salesperson': key in unassigned,
                'has_profile': bool(prof), 'role': prof.role if prof else False,
                'target': target_m, 'actual': actual_m,
                'pct': round(actual_m / target_m * 100, 1) if target_m > 0.005 else 0.0,
                'gap': actual_m - target_m,
                'ytd_target': ytd_target, 'ytd_actual': ytd_actual,
                'ytd_pct': round(ytd_actual / ytd_target * 100, 1) if ytd_target > 0.005 else 0.0,
                'annual_target': sum(targets),
                'trend': [{'month': m, 'target': targets[m - 1],
                           'actual': total(m, key) if m <= start.month else None} for m in range(1, 13)],
                'customers': len([r for r in rows if r['month'] > 0.005]),
                'rows': rows,
            })
        people.sort(key=lambda p: (p['no_salesperson'], not p['has_profile'], -p['target'], -p['actual']))

        # Target against the sales of the people who HAVE a target, as the
        # «فرق الهدف عن المحقق» sheet does; others' sales are shown apart.
        assigned = [p for p in people if not p['no_salesperson'] and p['annual_target'] > 0.005]
        others = [p for p in people if not p['no_salesperson'] and p['annual_target'] <= 0.005]
        tgt = sum(p['target'] for p in assigned)
        act = sum(p['actual'] for p in assigned)
        today = fields.Date.context_today(self)
        last_day = start.replace(day=monthrange(year, start.month)[1])
        days_left = (last_day - today).days + 1 if start <= today <= last_day else (0 if today > last_day else last_day.day)
        elapsed = 1.0 if days_left == 0 else ((last_day.day - days_left) / last_day.day)
        on_track = sum(1 for p in assigned if p['target'] > 0.005 and p['actual'] >= p['target'] * elapsed)
        company_trend = [{'month': m,
                          'target': sum(p['trend'][m - 1]['target'] for p in assigned),
                          'actual': (sum(p['trend'][m - 1]['actual'] or 0.0 for p in assigned) if m <= start.month else None)}
                         for m in range(1, 13)]
        self.env.cr.execute('SELECT max(date) FROM ksw_bas_ledger_line')
        data_to = self.env.cr.fetchone()[0]
        currency = self.env.company.currency_id
        return {
            'options': {**o, 'month': fields.Date.to_string(start)},
            'currency': {'digits': currency.decimal_places},
            'month_label': start.strftime('%m/%Y'),
            'people': people,
            'salespeople': sorted(({'key': k, 'name': names[k]} for k in keys), key=lambda x: x['name']),
            'my_key': my_key if has_mine else False,
            'kpi': {
                'target': tgt, 'actual': act,
                'pct': round(act / tgt * 100, 1) if tgt > 0.005 else 0.0,
                'ytd_target': sum(p['ytd_target'] for p in assigned),
                'ytd_actual': sum(p['ytd_actual'] for p in assigned),
                'annual_target': sum(p['annual_target'] for p in assigned),
                'days_left': days_left,
                # BAS bills credit customers once, at month end (002, keyed ~9
                # days later): a month still running has no sales to pace.
                'open_month': days_left > 0 or (today - last_day).days < 10,
                'per_day': max(tgt - act, 0.0) / days_left if days_left else 0.0,
                'on_track': on_track, 'with_target': sum(1 for p in assigned if p['target'] > 0.005),
                'elapsed_pct': round(elapsed * 100),
                'unassigned': sum(p['actual'] for p in people if p['no_salesperson']),
                'no_target_sales': sum(p['actual'] for p in others),
                'no_target_people': len(others),
                'all_sales': act + sum(p['actual'] for p in others) + sum(p['actual'] for p in people if p['no_salesperson']),
            },
            'company_trend': company_trend,
            'data_to': fields.Date.to_string(data_to) if data_to else False,
            'can_open_bas': self.env['ksw.collection.target']._can_open_bas(),
        }

    @api.model
    def panel_invoices(self, account, options=None):
        """The invoices of the month behind a customer's sales, without VAT
        as every figure of this page."""
        self._check_access()
        cfg = self.env['ksw.sales.commission.bas'].sudo()._config()
        return self.env['ksw.collection.target']._panel_lines(
            self.action_invoices(account, options)['domain'], cfg['vat_divisor'])

    @api.model
    def action_invoices(self, account, options=None, ytd=False):
        self._check_access()
        o = self._normalise(options)
        cfg = self.env['ksw.sales.commission.bas'].sudo()._config()
        start = o['month'].replace(month=1) if ytd else o['month']
        end = o['month'] + relativedelta(months=1) - relativedelta(days=1)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Sales %s', account),
            'res_model': 'ksw.bas.ledger.line',
            'views': [[False, 'list']],
            'domain': [('debit_account', '=', account), ('ftype', 'in', cfg['sales_doc_types']),
                       ('date', '>=', start), ('date', '<=', end)],
            'context': {'create': False},
        }

    @api.model
    def _xlsx(self, data):
        _ = self.env._
        buf = io.BytesIO()
        book = xlsxwriter.Workbook(buf, {'in_memory': True})
        sheet = book.add_worksheet(_('Sales Target')[:31])
        if (self.env.lang or '').startswith('ar'):
            sheet.right_to_left()
        num = book.add_format({'num_format': '#,##0.00'})
        pct = book.add_format({'num_format': '0.0"%"'})
        head = book.add_format({'bold': True, 'bg_color': '#EDEDED', 'bottom': 1, 'text_wrap': True})
        bold = book.add_format({'bold': True, 'bg_color': '#F5F5F5'})
        bnum = book.add_format({'bold': True, 'bg_color': '#F5F5F5', 'num_format': '#,##0.00'})
        bpct = book.add_format({'bold': True, 'bg_color': '#F5F5F5', 'num_format': '0.0"%"'})
        sheet.write(0, 0, _('Sales Target %s (without VAT)', data['month_label']), book.add_format({'bold': True, 'font_size': 14}))
        # Sheet 1: «فرق الهدف عن المحقق» — month by month per salesperson.
        months = [date(2000, m, 1).strftime('%b') for m in range(1, 13)]
        sheet.write(2, 0, _('Salesperson'), head)
        col = 1
        for m in months:
            sheet.merge_range(2, col, 2, col + 2, m, head)
            col += 3
        sheet.write(3, 0, '', head)
        for i in range(12):
            for j, h in enumerate((_('Target'), _('Actual'), _('Difference'))):
                sheet.write(3, 1 + i * 3 + j, h, head)
        row = 4
        for p in data['people']:
            sheet.write(row, 0, p['name'], bold)
            for i, t in enumerate(p['trend']):
                sheet.write_number(row, 1 + i * 3, t['target'], num)
                if t['actual'] is not None:
                    sheet.write_number(row, 2 + i * 3, t['actual'], num)
                    sheet.write_number(row, 3 + i * 3, t['actual'] - t['target'], num)
            row += 1
        sheet.set_column(0, 0, 34)
        sheet.set_column(1, 36, 12)
        sheet.freeze_panes(4, 1)
        # Sheet 2: customers per salesperson (the «مبيعات المناديب» sheet).
        cs = book.add_worksheet(_('Customers')[:31])
        if (self.env.lang or '').startswith('ar'):
            cs.right_to_left()
        heads = [_('Account'), _('Customer'), _('Sales this month'), _('Share %'), _('Sales this year'),
                 _('Last invoice'), _('Salesperson')]
        for c, h in enumerate(heads):
            cs.write(0, c, h, head)
        r = 0
        for p in data['people']:
            r += 1
            cs.write(r, 0, p['name'], bold)
            cs.write(r, 1, '', bold)
            cs.write_number(r, 2, p['actual'], bnum)
            cs.write_number(r, 3, p['pct'], bpct)
            cs.write_number(r, 4, p['ytd_actual'], bnum)
            for row_ in p['rows']:
                r += 1
                cs.write(r, 0, row_['account'])
                cs.write(r, 1, row_['name'])
                cs.write_number(r, 2, row_['month'], num)
                cs.write_number(r, 3, row_['share'], pct)
                cs.write_number(r, 4, row_['ytd'], num)
                cs.write(r, 5, row_['last_invoice'] or '')
                cs.write(r, 6, p['name'])
        cs.set_column(0, 0, 14)
        cs.set_column(1, 1, 46)
        cs.set_column(2, 6, 15)
        book.close()
        return buf.getvalue()
