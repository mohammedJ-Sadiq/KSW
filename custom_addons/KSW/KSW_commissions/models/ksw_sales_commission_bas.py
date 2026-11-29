"""Sales & collection figures for one month, read from the BAS customer
ledger (``ksw.bas.ledger.line``) the way the accountant's commission
workbook builds them.

Reconciled 2026-10-21 against «عمولة بيع وتحصيل شهر مارس 2026»:

* **Sales** = month-end invoices (VOU10 FTYPE 002) debiting a customer:
  408 of 408 customers matched to the riyal.
* **Collections** = receipts (018 cash, 015 bank) crediting a customer:
  203 of 206 matched.
* **Who** = the rep BAS stamped on each document (SELLER), not the rep the
  customer has today — customers are reassigned between months.
* **Collection target** = the customer's balance at the end of the previous
  month, minus the invoices of the last ``term / 30`` months (not yet due).
  169 of 191 matched; the rest were typed by hand in the workbook.
* Everything is reported net of VAT (the workbook divides by 1.15).

Every one of those choices is a setting (Settings > KSW Commissions >
Sales & Collection from BAS), read here through :meth:`_config`, so a rule
the business changes is a setting, not a code change. Nothing here writes;
the sheet's Pull from BAS and the line target compute both read from it,
so they can never disagree.
"""
from collections import defaultdict
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

_P = 'ksw_commissions.sc_'

DEFAULTS = {
    'vat_rate': 15.0,
    # 018/015 here = a receipt voucher that DEBITS the customer: the
    # workbook lists it as a sale (Nesma Commercial Aug/Sep, Faisal Oct).
    'sales_doc_types': '002,001,018,015',
    'sales_return_doc_types': '',
    'collection_doc_types': '018,015',
    'ledger_prefixes': '120301,120303,120306,120309',
    'attribution': 'document',
    'target_owner': 'last_receipt',
    'target_method': 'due_balance',
    'term_source': 'invdays',
    'default_term_days': 30,
    # Workbook: collected = real receipts only; a debit on a receipt
    # voucher is a sale, not a negative collection.
    'collection_net_reversals': False,
    # A receipt-voucher debit that cancels an equal receipt on the same
    # account within this many days is a REVERSAL: the pair counts as
    # nothing. Any other receipt-voucher debit is a re-booked invoice
    # (International Energy Services, Sep 2026). 3 fits all four workbooks.
    'reversal_window_days': 3,
}


def _split(value):
    return [v.strip() for v in (value or '').split(',') if v.strip()]


class KswSalesCommissionBas(models.AbstractModel):
    _name = 'ksw.sales.commission.bas'
    _description = 'Sales & Collection figures from the BAS ledger'

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    @api.model
    def _config(self):
        get = self.env['ir.config_parameter'].sudo().get_param
        cfg = {}
        for key, default in DEFAULTS.items():
            raw = get(_P + key)
            if raw in (None, False, ''):
                cfg[key] = default
            elif isinstance(default, bool):
                cfg[key] = str(raw).lower() in ('1', 'true', 'yes')
            elif isinstance(default, float):
                cfg[key] = float(raw)
            elif isinstance(default, int):
                cfg[key] = int(float(raw))
            else:
                cfg[key] = raw
        for key in ('sales_doc_types', 'sales_return_doc_types',
                    'collection_doc_types', 'ledger_prefixes'):
            cfg[key] = _split(cfg[key])
        if cfg['ledger_prefixes'] == ['*']:
            cfg['ledger_prefixes'] = []
        cfg['vat_divisor'] = 1.0 + (cfg['vat_rate'] or 0.0) / 100.0
        return cfg

    @staticmethod
    def _in_scope(account, cfg):
        prefixes = cfg['ledger_prefixes']
        return bool(account) and (
            not prefixes or any(account.startswith(p) for p in prefixes))

    # ------------------------------------------------------------------
    # Who
    # ------------------------------------------------------------------
    @api.model
    def _resolver(self, cfg, year, snap=None):
        """Return ``resolve(customer, kind, doc_code) -> (code, employee,
        blocked)``.

        Priority: a manual rep on the customer's contact (the Salesperson's employee /
        x_collection_rep_id) > the rep code (on the document, or on the
        customer when attribution is 'customer') mapped through BAS Sales
        Reps. A No Commission code resolves to no employee.

        **The rep's role decides what he can be credited with**, as in the
        workbook (Salesman / Collector / Salesman & Collector, from the
        salesperson profile of that year). A receipt stamped with a
        salesman's code — he carried the cheque in — belongs to the
        customer's collector. If that one cannot take it either, nobody is
        credited and ``blocked`` is True. Sales are never moved: a
        collector's sales are shown on his line, and his role keeps them
        out of his commission. An employee
        without a profile takes anything.
        """
        Rep = self.env['ksw.bas.sales.rep']
        by_code = Rep._employee_by_code()
        house = Rep._house_codes()
        Employee = self.env['hr.employee']
        roles = {
            p.employee_id.id: p.role
            for p in self.env['ksw.salesperson.profile'].sudo().search([
                ('year', '=', year), ('active', '=', True)])
        }
        allowed = {'sales': ('sales', 'both'),
                   'collection': ('collect', 'both')}

        def takes(employee, kind):
            # Only collections are restricted: the workbook still SHOWS a
            # collector's sales (it just pays him no sales commission, which
            # the line's role already decides), but never credits a
            # salesman with a collection.
            if kind == 'sales':
                return True
            role = roles.get(employee.id)
            return not role or role in allowed[kind]

        snap = snap or {}

        def own_code(customer, kind):
            if not customer:
                return ''
            recorded = snap.get(customer.bas_code, ('', '', 0))[
                0 if kind == 'sales' else 1]
            if recorded:
                return recorded
            return (customer.seller_code if kind == 'sales'
                    else customer.collector_code) or ''

        def by(code):
            if code in house:
                return Employee
            return by_code.get(code, Employee)

        def resolve(customer, kind, doc_code):
            # The month's recorded assignment (Customer Rep by Month) is the
            # authority for that month — before a contact's Salesperson,
            # which is today's preference, not that month's fact. The rep
            # stamped on a document, and then today's BAS assignment, only
            # stand in where none exists. An empty code in that record means
            # "not known", not "nobody".
            recorded = bool(customer) and bool(snap.get(
                customer.bas_code, ('', '', 0))[0 if kind == 'sales' else 1])
            if recorded:
                doc_code = own_code(customer, kind)
            if customer and customer.partner_id and not recorded:
                override = (customer.partner_id._ksw_sales_rep_employee()
                            if kind == 'sales'
                            else customer.partner_id.x_collection_rep_id)
                if override:
                    return doc_code or own_code(customer, kind), override, False
            if cfg['attribution'] == 'customer' or not doc_code:
                doc_code = own_code(customer, kind)
            code = doc_code or ''
            employee = by(code)
            if not employee or takes(employee, kind):
                return code, employee, False
            # Not his role: the customer's own rep for this kind.
            fallback = own_code(customer, kind)
            if fallback and fallback != code:
                employee = by(fallback)
                if not employee or takes(employee, kind):
                    return fallback, employee, False
                code = fallback
            return code, Employee, True

        return resolve

    # ------------------------------------------------------------------
    # The month
    # ------------------------------------------------------------------
    @api.model
    def _period_bounds(self, period):
        start = fields.Date.to_date(period).replace(day=1)
        return start, start + relativedelta(months=1)

    @api.model
    def _period_figures(self, period):
        """Everything one month needs, per customer and rep.

        Returns ``{'sales': [...], 'collections': [...], 'targets': [...],
        'cfg': cfg}``; each row is a dict with ``account``, ``customer``
        (ksw.bas.customer or empty), ``code``, ``rep_name``, ``employee``,
        ``gross``, ``net`` (and for targets ``balance``, ``not_due``,
        ``term_days``).
        """
        self = self.sudo()
        cfg = self._config()
        start, end = self._period_bounds(period)
        Customer = self.env['ksw.bas.customer']
        customers = {c.bas_code: c for c in Customer.search([])}
        snap = self.env['ksw.bas.customer.month']._for_month(start)
        resolve = self._resolver(cfg, start.year, snap)
        labels = self._rep_labels()
        div = cfg['vat_divisor']
        cr = self.env.cr

        # The workbook is a snapshot of BAS on the day it is prepared: a
        # receipt keyed after that day is not in it (reconciled Mar, Aug,
        # Sep, Oct 2026 — 204/206, 231/232, 246/247, 248/248 customers).
        # Sales are not cut: month-end invoices are keyed ~9 days late and
        # the workbook still has them.
        receipts_as_of = self.env.context.get('ksw_receipts_as_of')
        # The figures are read with SQL: write pending ORM changes first.
        for model in ('ksw.bas.ledger.line', 'ksw.bas.customer',
                      'ksw.bas.customer.month'):
            self.env[model].flush_model()

        transfers = self._transfer_vouchers(cfg)

        def rows_for(doc_types, side, as_of=None, only_transfers=False):
            if not doc_types:
                return []
            acc_col = 'debit_account' if side == 'debit' else 'credit_account'
            cut = ''
            args = [doc_types, start, end]
            if as_of:
                cut = 'AND (entered_date IS NULL OR entered_date <= %s)'
                args.append(as_of)
            other = 'credit_account' if side == 'debit' else 'debit_account'
            args.append(cfg['collection_doc_types'] or [''])
            args.append(cfg['collection_doc_types'] or [''])
            args.append(cfg['reversal_window_days'])
            # A pure transfer voucher (customer credits = customer debits)
            # re-allocates an invoice between customer accounts: its credit
            # is not a receipt.
            tkey = ("(l.ftype || '/' || COALESCE(l.ftype2, 0) || '/' || "
                    "COALESCE(l.branch_code, '') || '/' || "
                    "COALESCE(l.number, ''))")
            if only_transfers:
                tcond = f'AND {tkey} = ANY(%s)'
            elif side == 'credit':
                tcond = f'AND NOT ({tkey} = ANY(%s))'
            else:   # a transfer's debits are the re-allocated sales
                tcond = 'AND %s IS NOT NULL'
            args.append(list(transfers) or [''])
            cr.execute(f"""
                SELECT l.{acc_col}, l.seller_code, MAX(l.seller_name),
                       SUM(l.amount), COUNT(*)
                  FROM ksw_bas_ledger_line l
                 WHERE l.ftype = ANY(%s) AND l.date >= %s AND l.date < %s
                   AND COALESCE(l.{acc_col}, '') != '' {cut.replace('entered_date', 'l.entered_date')}
                   AND NOT (l.ftype = ANY(%s) AND EXISTS (
                        SELECT 1 FROM ksw_bas_ledger_line p
                         WHERE p.{other} = l.{acc_col}
                           AND p.ftype = ANY(%s)
                           AND ABS(p.amount - l.amount) < 0.01
                           AND ABS(p.date - l.date) <= %s))
                   {tcond}
              GROUP BY 1, 2
            """, args)
            return cr.fetchall()

        def build(kind, signed_rows):
            agg = defaultdict(lambda: [0.0, 0, ''])
            for account, code, name, amount, count, sign in signed_rows:
                if not self._in_scope(account, cfg):
                    continue
                key = (account, code or '')
                agg[key][0] += sign * (amount or 0.0)
                agg[key][1] += count
                agg[key][2] = agg[key][2] or (name or '')
            out = []
            for (account, doc_code), (gross, count, name) in agg.items():
                if abs(gross) < 0.005:
                    continue
                customer = customers.get(account, Customer)
                code, employee, blocked = resolve(customer, kind, doc_code)
                if code != doc_code:
                    name = labels.get(code, '')
                excluded = bool(customer) and (
                    customer.x_no_sales_commission if kind == 'sales'
                    else customer.x_no_collection_commission)
                if excluded:
                    employee = self.env['hr.employee']
                out.append({
                    'account': account, 'customer': customer,
                    'code': code, 'rep_name': name, 'employee': employee,
                    'blocked': blocked, 'excluded': excluded,
                    'gross': gross, 'net': gross / div, 'count': count,
                })
            return out

        sales = build('sales', [
            r + (1,) for r in rows_for(cfg['sales_doc_types'], 'debit')
        ] + [
            r + (-1,) for r in rows_for(cfg['collection_doc_types'], 'credit',
                                        only_transfers=True)
        ] + [
            r + (-1,) for r in rows_for(cfg['sales_return_doc_types'],
                                        'credit')
        ])
        # Receipts credit the customer; a reversed receipt debits it back.
        collections = build('collection', [
            r + (1,) for r in rows_for(cfg['collection_doc_types'], 'credit',
                                       receipts_as_of)
        ] + ([
            r + (-1,) for r in rows_for(cfg['collection_doc_types'], 'debit',
                                        receipts_as_of)
        ] if cfg['collection_net_reversals'] else []))
        targets = self._period_targets(start, cfg, customers, resolve)
        collections = self._cap_upfront_collections(
            collections, targets, customers)
        targets = self._payment_as_target(targets, collections, customers)
        self._stamp_types(sales, collections, targets, customers, resolve)
        return {
            'cfg': cfg, 'start': start, 'end': end,
            'sales': sales, 'collections': collections, 'targets': targets,
        }

    @api.model
    def _transfer_vouchers(self, cfg):
        """Keys of receipt vouchers whose customer credits equal their
        customer debits: an invoice re-allocated between customer accounts
        (International Energy Services, voucher 26009266, Sep 2026), not a
        receipt and not a new sale."""
        self.env.cr.execute("""
            SELECT ftype || '/' || COALESCE(ftype2, 0) || '/'
                   || COALESCE(branch_code, '') || '/' || COALESCE(number, '')
              FROM ksw_bas_ledger_line
             WHERE ftype = ANY(%s) AND COALESCE(number, '') != ''
          GROUP BY ftype, ftype2, branch_code, number
            HAVING SUM(CASE WHEN COALESCE(credit_account, '') != ''
                            THEN amount ELSE 0 END) > 0
               AND ABS(SUM(CASE WHEN COALESCE(credit_account, '') != ''
                                THEN amount ELSE 0 END)
                       - SUM(CASE WHEN COALESCE(debit_account, '') != ''
                                  THEN amount ELSE 0 END)) < 0.01
        """, (cfg['collection_doc_types'] or [''],))
        return {r[0] for r in self.env.cr.fetchall()}

    @api.model
    def _payment_as_target(self, targets, collections, customers):
        """Nothing was due, yet the customer paid: the workbook makes that
        payment the customer's target (Miftah's cash customers, Desouky's
        Maramer, CPI Sep). Raises reps' customer matches every month
        (Mar 64→66, Aug 79→81, Sep 77→83, Oct 81→85) and worsens the
        Company collector's list, so it is switched per BAS rep. Not when
        the payment is exactly the balance not yet due (an invoice paid
        early): then the target stays 0
        (ksw.bas.sales.rep.x_target_from_payment)."""
        flagged = {r.code for r in self.env['ksw.bas.sales.rep'].sudo().search(
            [('x_target_from_payment', '=', True)])}
        paid = defaultdict(float)
        payer = {}
        for r in collections:
            if r['employee'] and not r.get('excluded'):
                paid[r['account']] += r['gross']
                payer.setdefault(r['account'], r)
        by_acc = defaultdict(list)
        for t in targets:
            by_acc[t['account']].append(t)
        Customer = self.env['ksw.bas.customer']
        div = self._config()['vat_divisor']
        for acc, amount in paid.items():
            if amount < 0.005:
                continue
            rows = by_acc.get(acc)
            if rows and sum(t['gross'] for t in rows) >= 0.5:
                continue
            src = payer[acc]
            if src['code'] not in flagged:
                continue
            if rows:
                row = rows[0]
                if row.get('excluded') or not row['employee']:
                    continue
                # The payment cleared a balance that was not yet due, and that
                # balance was a real part of it (an invoice settled early):
                # the target stays 0. A part-payment, or a payment against a
                # negligible balance, is the target. Fits every case in the
                # Mar/Aug/Sep/Oct 2026 workbooks.
                balance = sum(t['balance'] for t in rows)
                if balance > 0.5 and amount >= balance - 1.0 \
                        and balance >= amount / 2.0:
                    continue
                row.update(gross=amount, net=amount / div,
                           paid_as_target=True)
            else:
                targets.append({
                    'account': acc, 'customer': customers.get(acc, Customer),
                    'code': src['code'], 'rep_name': src['rep_name'],
                    'employee': src['employee'], 'blocked': False,
                    'excluded': False, 'balance': 0.0, 'not_due': 0.0,
                    'term_days': 0, 'gross': amount, 'net': amount / div,
                    'paid_as_target': True})
        return targets

    @api.model
    def _cap_upfront_collections(self, collections, targets, customers):
        """A customer who pays upfront (no grace period) only counts as
        collection what it owed at the start of the month — its target. A
        payment for the month's own goods is not collecting a debt (CPI
        Arabia, Aug 2026: owed nothing, paid 7,360 upfront, not on the
        collection list; Sep: owed 42,320, paid it, counted). The rest stays
        visible as an excluded row."""
        upfront = {a for a, c in customers.items() if c.x_no_grace_period}
        if not upfront:
            return collections
        owed = defaultdict(float)
        for t in targets:
            owed[t['account']] += t['gross']
        out = []
        by_acc = defaultdict(list)
        for r in collections:
            (by_acc[r['account']] if r['account'] in upfront
             else out).append(r)
        for acc, rows in by_acc.items():
            paid = sum(r['gross'] for r in rows)
            allowed = max(0.0, min(paid, owed.get(acc, 0.0)))
            factor = allowed / paid if paid else 0.0
            for r in rows:
                if factor > 0:
                    out.append(dict(r, gross=r['gross'] * factor,
                                    net=r['net'] * factor))
                rest = r['gross'] * (1 - factor)
                if abs(rest) >= 0.005:
                    out.append(dict(
                        r, gross=rest, net=r['net'] * (1 - factor),
                        employee=self.env['hr.employee'], excluded=True))
        return out

    @api.model
    def _stamp_types(self, sales, collections, targets, customers, resolve):
        """Give every row its commission type, as the workbook does:

        * **both** (Salesman & Collector) — the same employee sold to the
          customer this month and collects from him;
        * **sales** (Salesman) — he sold, somebody else collects;
        * **collect** (Collector) — he collects, somebody else sold.

        The salesman of a customer for the month is whoever its invoices
        were credited to (else the customer's own salesman in BAS); its
        collector is whoever its receipts / target were credited to (else
        the customer's own collector). A person can therefore sit on two or
        three types in one month, each with its own customers and rule.
        """
        Customer = self.env['ksw.bas.customer']

        def main(rows):
            best = {}
            for r in rows:
                acc = r['account']
                if r['employee'] and (acc not in best
                                      or abs(r['net']) > best[acc][0]):
                    best[acc] = (abs(r['net']), r['employee'])
            return {a: e for a, (_n, e) in best.items()}

        seller = main(sales)
        collector = main(collections)
        for acc, emp in main(targets).items():
            collector.setdefault(acc, emp)

        def fallback(acc, kind):
            customer = customers.get(acc, Customer)
            return resolve(customer, kind, '')[1]

        for r in sales:
            acc = r['account']
            coll = collector.get(acc) or fallback(acc, 'collection')
            r['ctype'] = ('both' if r['employee'] and coll == r['employee']
                          else 'sales')
        for r in collections + targets:
            acc = r['account']
            sold = seller.get(acc) or fallback(acc, 'sales')
            r['ctype'] = ('both' if r['employee'] and sold == r['employee']
                          else 'collect')

    # ------------------------------------------------------------------
    # Collection target
    # ------------------------------------------------------------------
    @api.model
    def _term_months(self, customer, cfg, recorded_days=0):
        if customer and customer.x_no_grace_period:
            # Pays upfront: no invoice is ever "not yet due".
            return 0, 0
        days = recorded_days or 0
        if customer and not days:
            days = (customer.invoice_term_days
                    if cfg['term_source'] == 'invdays'
                    else customer.credit_term_days)
        days = days or cfg['default_term_days'] or 30
        return days, max(1, round(days / 30.0))

    @api.model
    def _period_targets(self, start, cfg, customers, resolve):
        labels = self._rep_labels()
        return self._period_targets_rows(start, cfg, customers, resolve,
                                         labels)

    @api.model
    def _rep_labels(self):
        return {r.code: r.bas_name or ''
                for r in self.env['ksw.bas.sales.rep'].sudo().search([])}

    @api.model
    def _period_targets_rows(self, start, cfg, customers, resolve, labels):
        """Per customer: what is due to be collected in the month starting
        ``start`` — balance at the end of the previous month less the
        invoices of the last ``term/30`` months, never below zero.
        """
        # The month's own payment term (Customer Rep by Month) before
        # today's BAS term: BAS changes terms too.
        month_terms = {
            code: rec[2] for code, rec in self.env[
                'ksw.bas.customer.month']._for_month(start).items()
            if len(rec) > 2 and rec[2]}
        if cfg['target_method'] != 'due_balance':
            return []
        cr = self.env.cr
        # Balance movements before the month, per account.
        cr.execute("""
            SELECT account, SUM(amt) FROM (
                SELECT debit_account AS account, amount AS amt
                  FROM ksw_bas_ledger_line
                 WHERE date < %(s)s AND COALESCE(debit_account, '') != ''
                UNION ALL
                SELECT credit_account, -amount
                  FROM ksw_bas_ledger_line
                 WHERE date < %(s)s AND COALESCE(credit_account, '') != ''
            ) m GROUP BY account
        """, {'s': start})
        moved = dict(cr.fetchall())
        # Invoices per account and month, for the not-yet-due part.
        # Every sale-type debit is an invoice here, re-booked invoices on a
        # receipt voucher included; only a reversal pair is not.
        cr.execute("""
            SELECT l.debit_account, date_trunc('month', l.date)::date,
                   SUM(l.amount)
              FROM ksw_bas_ledger_line l
             WHERE l.ftype = ANY(%s) AND l.date < %s
               AND COALESCE(l.debit_account, '') != ''
               AND NOT (l.ftype = ANY(%s) AND EXISTS (
                    SELECT 1 FROM ksw_bas_ledger_line p
                     WHERE p.credit_account = l.debit_account
                       AND p.ftype = ANY(%s)
                       AND ABS(p.amount - l.amount) < 0.01
                       AND ABS(p.date - l.date) <= %s))
          GROUP BY 1, 2
        """, (cfg['sales_doc_types'] or [''], start,
              cfg['collection_doc_types'] or [''],
              cfg['collection_doc_types'] or [''],
              cfg['reversal_window_days']))
        invoiced = defaultdict(dict)
        for account, month, amount in cr.fetchall():
            invoiced[account][month] = amount or 0.0
        transfers = list(self._transfer_vouchers(cfg)) or ['']
        cr.execute("""
            SELECT credit_account, date_trunc('month', date)::date, SUM(amount)
              FROM ksw_bas_ledger_line
             WHERE date < %s AND COALESCE(credit_account, '') != ''
               AND (ftype || '/' || COALESCE(ftype2, 0) || '/'
                    || COALESCE(branch_code, '') || '/'
                    || COALESCE(number, '')) = ANY(%s)
          GROUP BY 1, 2
        """, (start, transfers))
        for account, month, amount in cr.fetchall():
            invoiced[account][month] = (invoiced[account].get(month, 0.0)
                                        - (amount or 0.0))
        # Who collected it last (on or before the end of the month).
        last_collector = {}
        if cfg['target_owner'] == 'last_receipt' and cfg['collection_doc_types']:
            cr.execute("""
                SELECT DISTINCT ON (credit_account) credit_account, seller_code
                  FROM ksw_bas_ledger_line
                 WHERE ftype = ANY(%s) AND date < %s
                   AND COALESCE(credit_account, '') != ''
                   AND COALESCE(seller_code, '') != ''
              ORDER BY credit_account, date DESC, id DESC
            """, (cfg['collection_doc_types'],
                  start + relativedelta(months=1)))
            last_collector = dict(cr.fetchall())

        div = cfg['vat_divisor']
        Customer = self.env['ksw.bas.customer']
        out = []
        accounts = set(moved) | {
            a for a, c in customers.items() if c.opening_balance}
        for account in accounts:
            if not self._in_scope(account, cfg):
                continue
            customer = customers.get(account, Customer)
            balance = (customer.opening_balance if customer else 0.0) \
                + (moved.get(account) or 0.0)
            term_days, months = self._term_months(
                customer, cfg, month_terms.get(account, 0))
            cut = start - relativedelta(months=months)
            not_due = sum(amt for m, amt in invoiced[account].items()
                          if m >= cut)
            target = max(0.0, balance - not_due)
            if target < 0.005 and abs(balance) < 0.005:
                continue
            code, employee, blocked = resolve(
                customer, 'collection', last_collector.get(account, ''))
            excluded = bool(customer) and customer.x_no_collection_commission
            if excluded:
                employee = self.env['hr.employee']
            out.append({
                'account': account, 'customer': customer, 'code': code,
                'rep_name': labels.get(code, ''), 'employee': employee,
                'blocked': blocked, 'excluded': excluded,
                'balance': balance, 'not_due': not_due,
                'term_days': term_days,
                'gross': target, 'net': target / div,
            })
        return out

    @api.model
    def _employee_collection_target(self, employee, period, ctype=None):
        """Net collection target for one employee and month — of one
        commission type when ``ctype`` is given."""
        figures = self._period_figures(period)
        return sum(t['net'] for t in figures['targets']
                   if t['employee'] == employee
                   and (ctype is None or t.get('ctype') == ctype))
