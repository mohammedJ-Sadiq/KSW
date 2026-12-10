from collections import defaultdict
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import AccessError


class KswFixedAssetOverview(models.AbstractModel):
    """Figures for the Fixed Assets Overview page, read from the register.

    The roll-forward follows the IAS 16 §73(e) reconciliation (Dynamics 365's
    roll-forward report, SAP's asset history sheet): per class, cost and
    accumulated depreciation at the start of the period, additions,
    disposals, depreciation of the period, and the closing balance.

    It reads the general ledger, not the register: the register's start date
    is a depreciation date, so land and migrated assets would read as
    additions. Each class owns one account prefix (its profile's cost and
    accumulated accounts, e.g. 1902 / 2402), and closing = the GL balance.
    """

    _name = 'ksw.fixed.asset.overview'
    _description = 'Fixed Assets Overview'

    @api.model
    def _check(self):
        if not self.env.su and not self.env.user.has_group('account.group_account_readonly'):
            raise AccessError(self.env._('Only accounting users can see the fixed assets overview.'))

    @api.model
    def _gl_roll_forward(self, classes, d_from, d_to):
        """Fill the roll-forward keys of ``classes`` from posted GL lines.

        Accumulated depreciation debits are not all disposals: correcting
        entries reverse depreciation too. A debit counts as a disposal only
        when its entry also credits a fixed-asset cost account; every other
        movement nets into the period's depreciation.
        """
        Profile = self.env['account.asset.profile']
        prefixes = {}
        for pid in classes:
            prof = Profile.browse(pid)
            cost, acc = prof.account_asset_id.code, prof.account_depreciation_id.code
            if cost and acc:
                prefixes[pid] = (cost[:4], acc[:4])
        if not prefixes:
            return
        self.env.flush_all()
        self.env.cr.execute("""
            WITH fa AS (
                SELECT l.move_id, l.date, l.debit, l.credit, l.balance,
                       left(a.code_store->>%(cid)s, 4) AS prefix
                  FROM account_move_line l
                  JOIN account_move m ON m.id = l.move_id
                  JOIN account_account a ON a.id = l.account_id
                 WHERE m.state = 'posted' AND l.company_id = %(cid_int)s
                   AND l.date <= %(d_to)s
                   AND left(a.code_store->>%(cid)s, 4) = ANY(%(prefixes)s)
            ), disposal_moves AS (
                SELECT DISTINCT fa.move_id FROM fa
                 WHERE fa.prefix = ANY(%(cost)s) AND fa.credit > 0
                   AND fa.date >= %(d_from)s
            )
            SELECT fa.prefix,
                   COALESCE(SUM(fa.balance) FILTER (WHERE fa.date < %(d_from)s), 0),
                   COALESCE(SUM(fa.debit) FILTER (WHERE fa.date >= %(d_from)s AND d.move_id IS NULL), 0),
                   COALESCE(SUM(fa.credit) FILTER (WHERE fa.date >= %(d_from)s AND d.move_id IS NULL), 0),
                   COALESCE(SUM(fa.debit) FILTER (WHERE fa.date >= %(d_from)s AND d.move_id IS NOT NULL), 0),
                   COALESCE(SUM(fa.credit) FILTER (WHERE fa.date >= %(d_from)s AND d.move_id IS NOT NULL), 0)
              FROM fa LEFT JOIN disposal_moves d ON d.move_id = fa.move_id
             GROUP BY fa.prefix
        """, {
            'cid': str(self.env.company.root_id.id), 'cid_int': self.env.company.id,
            'd_from': d_from, 'd_to': d_to,
            'prefixes': [p for pair in prefixes.values() for p in pair],
            'cost': [c for c, _a in prefixes.values()],
        })
        gl = {r[0]: r[1:] for r in self.env.cr.fetchall()}
        for pid, (cost, acc) in prefixes.items():
            c = classes[pid]
            o, dr, cr, d_dr, d_cr = gl.get(cost, (0, 0, 0, 0, 0))
            c['open_cost'] = o
            # Cost: other debits are additions; credits outside a disposal
            # are corrections of an addition, so they net against it.
            c['additions'] = dr - cr + d_dr
            c['disposals_cost'] = d_cr
            c['close_cost'] = o + dr - cr + d_dr - d_cr
            o, dr, cr, d_dr, d_cr = gl.get(acc, (0, 0, 0, 0, 0))
            # Accumulated depreciation is a credit balance: show it positive.
            c['open_accum'] = -o
            c['charge'] = cr - dr + d_cr
            c['disposals_accum'] = d_dr
            c['close_accum'] = -o + cr - dr + d_cr - d_dr

    @api.model
    def get_data(self, options=None):
        self._check()
        o = dict(options or {})
        today = fields.Date.context_today(self)
        d_from = fields.Date.to_date(o.get('date_from')) or date(today.year, 1, 1)
        d_to = fields.Date.to_date(o.get('date_to')) or today
        year = d_to.year
        Asset = self.env['account.asset'].with_context(active_test=False)
        assets = Asset.search([('company_id', '=', self.env.company.id), ('active', '=', True)])
        Line = self.env['account.asset.line']
        lines = Line.search_read(
            [('asset_id', 'in', assets.ids), ('type', 'in', ('depreciate', 'remove'))],
            ['asset_id', 'type', 'amount', 'line_date', 'init_entry', 'move_check'])
        by_asset = defaultdict(list)
        for ln in lines:
            by_asset[ln['asset_id'][0]].append(ln)

        classes = {}
        status = defaultdict(lambda: {'count': 0, 'nbv': 0.0})
        monthly_posted = [0.0] * 12
        monthly_planned = [0.0] * 12
        totals = defaultdict(float)
        for a in assets:
            key = a.profile_id.id
            c = classes.setdefault(key, {
                'id': key, 'name': (a.profile_id.name or '').replace('BAS ', ''),
                'count': 0, 'cost': 0.0, 'accum': 0.0, 'nbv': 0.0,
                'open_cost': 0.0, 'additions': 0.0, 'disposals_cost': 0.0, 'close_cost': 0.0,
                'open_accum': 0.0, 'charge': 0.0, 'disposals_accum': 0.0, 'close_accum': 0.0,
            })
            if a.state != 'draft':
                c['count'] += 1
                c['cost'] += a.purchase_value
                c['accum'] += a.value_depreciated
                c['nbv'] += a.x_book_value
                status[a.x_status]['count'] += 1
                status[a.x_status]['nbv'] += a.x_book_value
            else:
                status['draft']['count'] += 1
            for ln in by_asset[a.id]:
                if ln['type'] != 'depreciate' or ln['init_entry'] or ln['line_date'].year != year:
                    continue
                if ln['move_check']:
                    monthly_posted[ln['line_date'].month - 1] += ln['amount']
                elif a.state == 'open':
                    monthly_planned[ln['line_date'].month - 1] += ln['amount']

        self._gl_roll_forward(classes, d_from, d_to)
        for c in classes.values():
            for k in ('cost', 'accum', 'nbv', 'open_cost', 'additions', 'disposals_cost', 'close_cost',
                      'open_accum', 'charge', 'disposals_accum', 'close_accum'):
                totals[k] += c[k]
            totals['count'] += c['count']
        posted_lines = [ln for ln in lines if ln['move_check'] and ln['type'] == 'depreciate']
        last_posted = max((ln['line_date'] for ln in posted_lines), default=False)
        due = [ln for ln in lines if ln['type'] == 'depreciate' and not ln['init_entry'] and not ln['move_check']
               and ln['line_date'] <= today]
        currency = self.env.company.currency_id
        # Asset-to-GL reconciliation (SAP ABST, Dynamics' FA/GL reconciliation):
        # the register is today's, so compare only when the period ends today
        # or later. A difference is a ledger fact to investigate, not hidden.
        gl_diff = False
        if d_to >= today:
            gl_diff = {'cost': totals['cost'] - totals['close_cost'],
                       'accum': totals['accum'] - totals['close_accum']}
            if currency.is_zero(gl_diff['cost']) and currency.is_zero(gl_diff['accum']):
                gl_diff = {'cost': 0.0, 'accum': 0.0, 'ok': True}
        return {
            'gl_diff': gl_diff,
            'options': {'date_from': fields.Date.to_string(d_from), 'date_to': fields.Date.to_string(d_to)},
            'currency': {'digits': currency.decimal_places},
            'year': year,
            'totals': dict(totals),
            'classes': sorted(classes.values(), key=lambda c: -c['nbv']),
            'status': {k: dict(v) for k, v in status.items()},
            'months': [{'month': m + 1, 'posted': monthly_posted[m], 'planned': monthly_planned[m]} for m in range(12)],
            'posted_year': sum(monthly_posted),
            'planned_year': sum(monthly_planned),
            'last_posted': fields.Date.to_string(last_posted) if last_posted else False,
            'due_lines': len(due), 'due_amount': sum(ln['amount'] for ln in due),
        }
