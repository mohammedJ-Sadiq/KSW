import logging
from collections import defaultdict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# BAS keeps a fully depreciated asset on the books at 1 SAR (163 of 164 in
# COD10, Dec 2026): a symbolic value, so the asset stays in the register
# until it is disposed of. Depreciation stops there.
SYMBOLIC_VALUE = 1.0
RETAINED_EARNINGS = '2302010001'   # ارباح مبقاة - الفترة السابقة
GAIN_ACCOUNT = '4201020003'        # ارباح وخسائر بيع الاصول الثابتة (other income)
LOSS_ACCOUNT = '3202050002'        # مصروفات خسائر بيع اصول ثابتة


class KswBasGlImport(models.Model):
    _inherit = 'ksw.bas.gl.import'

    # ------------------------------------------------------------------
    # Fixed assets back in line with BAS (Dec 2026)
    # ------------------------------------------------------------------
    # The 2026 opening was taken from an older snapshot of BAS's chart. BAS
    # has since re-coded fixed-asset accounts in its own opening balances
    # (trailers 190602xx -> 190607xx / 240618xx, the "transferred from
    # investment" land and buildings to new codes, wells and camp equipment
    # moved), so 78 of Odoo's 19xx/24xx opening balances sit on the old codes:
    # separate BAS assets were merged into one register asset with one start
    # date and life. BAS also edited 140,994.99 of opening accumulated
    # depreciation without a counter-entry (its own opening does not balance by
    # that amount); here it goes to retained earnings, a prior-period
    # correction (IAS 8).
    @api.model
    def action_resync_fixed_assets(self, post_to='2026-09-30', company=None, opening_only=False):
        """Re-file the fixed-asset opening on BAS's current codes, rebuild the
        register assets that changed, apply BAS's 1 SAR symbolic value, and
        re-post their depreciation up to ``post_to`` (never later).

        Run it inside a shell transaction: nothing is committed here.
        ``opening_only``: re-file the opening and stop -- for a database whose
        register is not posted (odoo_dev computes depreciation live from BAS).
        """
        company = company or self.env.company
        post_to = fields.Date.to_date(post_to)
        fy_start = date(post_to.year, 1, 1)
        opening_date = fy_start - timedelta(days=1)
        stats = {}
        stats['chart'] = self.action_import_chart(company)
        Account = self.env['account.account']
        accounts = {a.x_bas_code: a for a in Account.search([('x_bas_code', '!=', False)])}

        # 1. Opening balances on BAS's codes ---------------------------------
        conn = self._bas_connect()
        cur = conn.cursor(as_dict=True)
        cur.execute("""SELECT RTRIM(DCODE1) code, DOLDACC FROM COD10
                       WHERE DLEVEL = 5 AND (LEFT(RTRIM(DCODE1), 2) IN ('19', '24'))""")
        bas_open = {r['code'].strip(): -round(float(r['DOLDACC'] or 0.0), 2) for r in cur.fetchall()}
        conn.close()
        self.env['account.move.line'].flush_model()
        self.env.cr.execute("""
            SELECT a.x_bas_code, SUM(l.balance) FROM account_move_line l
              JOIN account_account a ON a.id = l.account_id
             WHERE l.parent_state = 'posted' AND l.date <= %s AND l.company_id = %s
               AND (a.x_bas_code LIKE '19%%' OR a.x_bas_code LIKE '24%%')
             GROUP BY 1""", (opening_date, company.id))
        odoo_open = {c: round(float(b), 2) for c, b in self.env.cr.fetchall()}
        diffs = {c: round(bas_open.get(c, 0.0) - odoo_open.get(c, 0.0), 2)
                 for c in set(bas_open) | set(odoo_open)}
        diffs = {c: d for c, d in diffs.items() if abs(d) >= 0.01}
        stats['opening_accounts_refiled'] = len(diffs)
        if diffs:
            lines = []
            for code, d in sorted(diffs.items()):
                acc = accounts[code]
                lines.append((0, 0, {'account_id': acc.id, 'name': _('Opening re-filed on BAS code %s', code),
                                     'debit': max(d, 0.0), 'credit': max(-d, 0.0)}))
            net = round(sum(diffs.values()), 2)
            if net:
                lines.append((0, 0, {
                    'account_id': accounts[RETAINED_EARNINGS].id,
                    'name': _('BAS opening accumulated depreciation corrected without a counter-entry (prior period, IAS 8)'),
                    'debit': max(-net, 0.0), 'credit': max(net, 0.0)}))
            stats['opening_net_to_retained_earnings'] = net
            exception = self.env['account.lock_exception'].create({
                'company_id': company.id, 'user_id': self.env.user.id,
                'lock_date_field': 'fiscalyear_lock_date', 'lock_date': False,
                'end_datetime': fields.Datetime.now() + timedelta(hours=1),
                'reason': _('Fixed-asset opening re-filed on BAS current account codes'),
            }) if company.fiscalyear_lock_date and company.fiscalyear_lock_date >= opening_date else None
            try:
                move = self.env['account.move'].with_context(check_move_validity=False).create({
                    'move_type': 'entry', 'journal_id': self._journal('OPEN', company).id,
                    'date': opening_date, 'company_id': company.id,
                    'ref': _('Fixed-asset opening re-filed on BAS codes'),
                    'x_bas_key': f'OPENING/{fy_start.year}/FA-RESYNC',
                    'line_ids': lines,
                })
                move._post(soft=False)
            finally:
                if exception:
                    exception.action_revoke()
            stats['opening_move'] = move.name

        if opening_only:
            return stats

        # 2. Which register assets change ------------------------------------
        Asset = self.env['account.asset'].with_context(active_test=False)
        cfg = self._bas_depreciation_config()
        pairs = self._bas_asset_account_map()
        accum_open = self._opening_accumulated(pairs, opening_date, company)
        self.env.cr.execute("""
            SELECT a.x_bas_code, SUM(l.balance) FROM account_move_line l
              JOIN account_account a ON a.id = l.account_id
             WHERE l.parent_state = 'posted' AND l.company_id = %s AND l.date <= %s
               AND a.x_bas_code LIKE '19%%' GROUP BY 1""", (company.id, post_to))
        cost_now = {c: round(float(b), 2) for c, b in self.env.cr.fetchall()}
        assets = {a.code: a for a in Asset.search([('company_id', '=', company.id), ('code', '!=', False)])}
        touched = {c for c in diffs if c.startswith('19')}
        touched |= {a for a, (acc, _dep) in pairs.items() if acc in diffs}
        # Assets that 2026 depreciation took below BAS's 1 SAR
        for code, asset in assets.items():
            if asset.method_number and asset.state in ('open', 'close'):
                posted = asset.depreciation_line_ids.filtered(
                    lambda l: l.type == 'depreciate' and l.move_check and l.line_date >= fy_start)
                if posted and asset.purchase_value - asset.value_depreciated < SYMBOLIC_VALUE - 0.005:
                    touched.add(code)
        stats['assets_rebuilt'] = len(touched)

        # 3. Profiles: BAS's accounts, reversal allowed, 1 SAR symbolic value
        for prof in self.env['account.asset.profile'].search([('company_id', '=', company.id), ('name', '=like', 'BAS %')]):
            sample = Asset.search([('profile_id', '=', prof.id), ('x_bas_expense_account_id', '!=', False)], limit=1)
            vals = {'allow_reversal': True}
            if prof.method_number:
                vals.update({'salvage_type': 'fixed', 'salvage_value': SYMBOLIC_VALUE})
            if sample:
                vals['account_expense_depreciation_id'] = sample.x_bas_expense_account_id.id
            if GAIN_ACCOUNT in accounts:
                vals['account_plus_value_id'] = accounts[GAIN_ACCOUNT].id
            if LOSS_ACCOUNT in accounts:
                vals['account_min_value_id'] = accounts[LOSS_ACCOUNT].id
            prof.write(vals)

        # 4. Reverse the touched assets' depreciation, dated in its own month
        reversed_lines = 0
        for code in touched:
            if assets.get(code):
                reversed_lines += self._reverse_asset_postings(assets[code])
        stats['depreciation_lines_reversed'] = reversed_lines

        # 5. Rebuild touched assets, create missing ones, 1 SAR everywhere ----
        profiles = {g: self.env['account.asset.profile'].search(
            [('name', '=', 'BAS ' + n), ('company_id', '=', company.id)], limit=1)
            for g, n in self._ASSET_GROUPS.items()}
        created = archived = 0
        for code in sorted(touched | {c for c in cost_now if c not in assets and cost_now[c] > 0.005}):
            cost = cost_now.get(code, 0.0)
            asset = assets.get(code)
            if cost <= 0.005:
                if asset:
                    asset.write({'state': 'draft'})
                    asset.depreciation_line_ids.filtered(lambda l: not l.move_id and l.type == 'depreciate').unlink()
                    asset.active = False
                    archived += 1
                continue
            if not asset:
                prof = profiles.get(code[:4])
                if not prof:
                    continue
                asset = Asset.create({
                    'name': accounts[code].with_context(lang='ar_001').name or code, 'code': code,
                    'profile_id': prof.id, 'purchase_value': cost, 'date_start': fy_start,
                    'company_id': company.id})
                assets[code] = asset
                created += 1
            else:
                asset.write({'state': 'draft', 'purchase_value': cost, 'active': True})
            self._schedule_bas_asset(asset, cfg.get(code), accounts, accum_open, pairs, fy_start)
        stats['assets_created'] = created
        stats['assets_archived'] = archived

        # The rest: 1 SAR symbolic value on every depreciable asset.
        symbolic = 0
        for code, asset in assets.items():
            if code in touched or not asset.active or not asset.method_number:
                continue
            if abs(asset.salvage_value - SYMBOLIC_VALUE) < 0.005:
                continue
            closed = asset.state == 'close'
            # Recomputing refreshes the running totals on posted lines too; the
            # posted amounts themselves do not change (OCA's own flag for it).
            asset = asset.with_context(allow_asset_line_update=True)
            asset.write({'state': 'draft', 'salvage_value': SYMBOLIC_VALUE})
            asset.depreciation_line_ids.filtered(lambda l: not l.move_id and l.type == 'depreciate').unlink()
            asset.compute_depreciation_board()
            asset.validate()
            symbolic += 1 if closed else 0
        stats['closed_assets_back_to_1_sar'] = symbolic

        # 6. Register history = the GL opening, to the halala. The board derives
        # history in whole months, so it missed the GL by 240,078 (abs) across
        # 683 assets; a disposal through the register would then leave that
        # behind on the 24xx account. One opening line per asset closes it; the
        # posted monthly charges (BAS's rate) stay as they are, the last month
        # absorbs the difference, and the asset still stops at 1 SAR.
        accum_open = self._opening_accumulated(pairs, opening_date, company)
        aligned = 0
        for code, asset in assets.items():
            if not asset.active or not asset.method_number or asset.state == 'draft':
                continue
            # Never past cost - 1 SAR: where BAS's opening went below the
            # symbolic value, action_cap_at_symbolic_value corrects the GL.
            target = round(min(accum_open.get(code, 0.0), asset.purchase_value - asset.salvage_value), 2)
            init = round(sum(asset.depreciation_line_ids.filtered(
                lambda l: l.type == 'depreciate' and l.init_entry).mapped('amount')), 2)
            if abs(init - target) <= 0.05:
                continue
            try:
                with self.env.cr.savepoint():
                    self._align_asset_history(asset, target, opening_date)
            except UserError:
                self.env.invalidate_all()
                # GL opening + 2026 postings exceed cost - 1 SAR (over-
                # depreciated): reverse its 2026 postings, align, re-post below.
                reversed_lines += self._reverse_asset_postings(asset)
                self._align_asset_history(asset, target, opening_date)
                touched.add(code)
            aligned += 1
        stats['history_aligned_with_gl'] = aligned
        stats['depreciation_lines_reversed'] = reversed_lines

        # 7. Post the rebuilt assets' depreciation up to post_to, no further --
        # Everything up to post_to was posted before this ran, so every unposted
        # line up to it now is one this repair made (rebuilt assets, final 1 SAR
        # months).
        lines = self.env['account.asset.line'].search([
            ('asset_id.company_id', '=', company.id), ('asset_id.state', 'in', ('open', 'close')),
            ('type', '=', 'depreciate'), ('init_entry', '=', False), ('move_check', '=', False),
            ('line_date', '<=', post_to)], order='line_date')
        lines.create_move()
        stats['depreciation_lines_posted'] = len(lines)
        stats['depreciation_reposted_amount'] = round(sum(lines.mapped('amount')), 2)
        stats.update(self.action_regenerate_future_schedule(company))
        stats.update(self.action_cap_at_symbolic_value(fy_start, company))
        _logger.info('Fixed assets re-synced with BAS: %s', stats)
        return stats

    @api.model
    def _opening_accumulated(self, pairs, opening_date, company):
        """{19xx code: accumulated depreciation at the opening date}, read from
        the paired 24xx account BAS names (ACCUMULATECODE)."""
        self.env['account.move.line'].flush_model()
        self.env.cr.execute("""
            SELECT a.x_bas_code, SUM(l.credit - l.debit) FROM account_move_line l
              JOIN account_account a ON a.id = l.account_id
             WHERE l.parent_state = 'posted' AND l.date <= %s AND l.company_id = %s
               AND a.x_bas_code LIKE '24%%' GROUP BY 1""", (opening_date, company.id))
        bal = {c: float(b) for c, b in self.env.cr.fetchall()}
        return {asset: bal.get(acc, 0.0) for asset, (acc, _dep) in pairs.items() if bal.get(acc)}

    @api.model
    def _schedule_bas_asset(self, asset, c, accounts, accum_open, pairs, fy_start):
        """BAS's rate, life and accounts on one register asset; history derived
        from the opening accumulated depreciation; stops at 1 SAR."""
        cost = asset.purchase_value
        acc_code, dep_code = pairs.get(asset.code, ('', ''))
        vals = {
            'x_bas_expense_account_id': accounts[dep_code].id if dep_code in accounts else False,
            'x_bas_depreciation_account_id': accounts[acc_code].id if acc_code in accounts else False,
        }
        if not c or not c['pct'] or asset.code.startswith('1901'):
            # Land, or no rate in BAS: in the register, not depreciated.
            vals.update({'method_number': 0, 'salvage_value': 0.0})
            asset.write(vals)
            asset.depreciation_line_ids.filtered(lambda l: not l.move_id and l.type == 'depreciate').unlink()
            asset.validate()
            return
        months_total = int(round(1200.0 / c['pct']))
        monthly = cost / months_total
        start = c['start']
        if start and start > fy_start:
            date_start = start
        else:
            accum = min(max(accum_open.get(asset.code, 0.0), 0.0), cost)
            elapsed = max(0, min(int(round(accum / monthly)) if monthly else 0, months_total))
            date_start = fy_start - relativedelta(months=elapsed)
        vals.update({
            'method': 'linear', 'method_time': 'number', 'method_period': 'month',
            'method_number': months_total, 'date_start': date_start, 'prorata': True,
            'salvage_value': SYMBOLIC_VALUE if cost > SYMBOLIC_VALUE else 0.0,
            'x_bas_annual_rate': c['pct'],
        })
        asset.write(vals)
        asset.depreciation_line_ids.filtered(
            lambda l: l.type == 'depreciate' and not l.move_id).unlink()
        asset.compute_depreciation_board()
        asset.validate()

    @api.model
    def _reverse_asset_postings(self, asset):
        """Reverse every posted depreciation line of ``asset``, each on its own
        date, and free the line. Odoo's reversal: the OCA wizard posts the
        reversal a second time on Odoo 19 and fails."""
        n = 0
        for line in asset.depreciation_line_ids.filtered(
                lambda l: l.type == 'depreciate' and l.move_check and l.move_id).sorted('line_date', reverse=True):
            reversal = line.move_id._reverse_moves([{
                'date': line.line_date,
                'ref': _('Reversal of %(move)s: asset rebuilt on BAS codes (Dec 2026)', move=line.move_id.name),
            }])
            if reversal.state == 'draft':
                reversal._post(soft=False)
            line.with_context(unlink_from_asset=True).update_asset_line_after_unlink_move()
            n += 1
        return n

    @api.model
    def _align_asset_history(self, asset, target, opening_date):
        """Register history (init lines) = ``target``, the GL opening accumulated
        depreciation. The board is computed once; the difference goes onto the
        last history line and comes out of the last UNPOSTED months, so posted
        months keep BAS's monthly charge and the asset still ends at 1 SAR.
        Raises UserError when the unposted months cannot absorb it (posted
        2026 lines already went past it): the caller reverses and retries."""
        Line = self.env['account.asset.line'].with_context(allow_asset_line_update=True)
        asset = asset.with_context(allow_asset_line_update=True)
        asset.write({'state': 'draft'})
        asset.depreciation_line_ids.filtered(lambda l: not l.move_id and l.type == 'depreciate').unlink()
        asset.compute_depreciation_board()
        lines = asset.depreciation_line_ids.filtered(lambda l: l.type == 'depreciate')
        init = lines.filtered('init_entry').sorted('line_date')
        adj = round(target - sum(init.mapped('amount')), 2)
        if abs(adj) >= 0.01:
            if init:
                last = Line.browse(init[-1].id)
                last.amount = round(last.amount + adj, 2)
            else:
                Line.create({'asset_id': asset.id, 'type': 'depreciate', 'init_entry': True,
                             'line_date': opening_date, 'amount': adj,
                             'name': _('Opening history aligned with the GL')})
            future = Line.browse(lines.filtered(
                lambda l: not l.init_entry and not l.move_id).sorted('line_date', reverse=True).ids)
            rest = adj
            for line in future:
                if rest <= 0.005:
                    break
                cut = min(rest, line.amount)
                rest = round(rest - cut, 2)
                if line.amount - cut < 0.005:
                    line.unlink()
                else:
                    line.amount = round(line.amount - cut, 2)
            if rest < -0.005:
                if future:
                    future[0].amount = round(future[0].amount - rest, 2)
                else:
                    # BAS's opening still has more than 1 SAR on an asset whose
                    # computed life had ended: BAS charges it, so one final
                    # month does too.
                    Line.create({'asset_id': asset.id, 'type': 'depreciate', 'init_entry': False,
                                 'line_date': opening_date + relativedelta(months=1),
                                 'amount': -rest, 'name': _('Remaining depreciation down to 1 SAR')})
                rest = 0.0
            if rest > 0.005:
                raise UserError(_('Posted months already exceed the depreciable amount by %s', rest))
        asset.validate()

    @api.model
    def action_cap_at_symbolic_value(self, entry_date='2026-01-01', company=None):
        """Bring every depreciable asset whose book value went below 1 SAR back
        to exactly 1 SAR, in the GL and in the register.

        BAS's last month takes the rounding remainder, so some assets closed
        at 0.84, 0.13 or 0.00 (four on the 2026 opening, 2.11 SAR in all). The
        policy is a 1 SAR carrying amount (IAS 16 §55: depreciation stops at
        the residual value), not BAS's figure. The excess accumulated
        depreciation is a prior-period error, immaterial, so it is corrected in
        the current period (IAS 8 §41): one entry, debit each asset's
        accumulated depreciation, credit retained earnings. Idempotent: an
        asset already at 1 SAR has no excess.
        """
        company = company or self.env.company
        entry_date = fields.Date.to_date(entry_date)
        assets = self.env['account.asset'].search([
            ('company_id', '=', company.id), ('state', 'in', ('open', 'close')),
            ('method_number', '>', 0), ('purchase_value', '>', SYMBOLIC_VALUE),
            ('x_bas_depreciation_account_id', '!=', False)])
        self.env['account.move.line'].flush_model()
        self.env.cr.execute("""
            SELECT account_id, SUM(credit - debit) FROM account_move_line
             WHERE parent_state = 'posted' AND company_id = %s AND account_id = ANY(%s)
             GROUP BY 1""", (company.id, assets.x_bas_depreciation_account_id.ids))
        accum = {a: float(b) for a, b in self.env.cr.fetchall()}
        excess = {}
        for asset in assets:
            over = round(accum.get(asset.x_bas_depreciation_account_id.id, 0.0)
                         - (asset.purchase_value - SYMBOLIC_VALUE), 2)
            if over >= 0.01:
                excess[asset] = over
        if not excess:
            return {'assets_capped_at_1_sar': 0}
        retained = self.env['account.account'].search(
            [('x_bas_code', '=', RETAINED_EARNINGS)], limit=1)
        lines = [(0, 0, {
            'account_id': asset.x_bas_depreciation_account_id.id, 'debit': over,
            'name': _('%(code)s: book value back to 1 SAR (BAS depreciated %(over)s past it)',
                      code=asset.code, over=over),
        }) for asset, over in excess.items()]
        total = round(sum(excess.values()), 2)
        lines.append((0, 0, {
            'account_id': retained.id, 'credit': total,
            'name': _('Excess depreciation before %(year)s reversed (prior period, IAS 8)', year=entry_date.year),
        }))
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self._journal('OPEN', company).id,
            'date': entry_date, 'company_id': company.id,
            'ref': _('Fixed assets back to their 1 SAR symbolic value'),
            'x_bas_key': f'FA-SYMBOLIC/{entry_date.year}/{fields.Date.today()}',
            'line_ids': lines,
        })
        move._post(soft=False)
        Line = self.env['account.asset.line'].with_context(allow_asset_line_update=True)
        for asset in excess:
            # Register history follows, by the REGISTER's own excess: the GL and
            # the register can disagree by halalas on an old closed asset
            # (1903010023: register 1.00, GL 0.96), so never subtract the GL's.
            hist = asset.depreciation_line_ids.filtered(
                lambda l: l.type == 'depreciate' and l.init_entry).sorted('line_date')
            reg_over = round(sum(hist.mapped('amount')) - (asset.purchase_value - SYMBOLIC_VALUE), 2)
            if reg_over >= 0.01:
                if not hist:
                    raise UserError(_('%s: no history line to correct; posted months are never edited.', asset.code))
                last = Line.browse(hist[-1].id)
                last.amount = round(last.amount - reg_over, 2)
            asset.with_context(allow_asset_line_update=True).write({'salvage_value': SYMBOLIC_VALUE})
        return {'assets_capped_at_1_sar': len(excess), 'symbolic_value_move': move.name,
                'symbolic_value_amount': total}

    @api.model
    def action_regenerate_future_schedule(self, company=None):
        """Rebuild the UNPOSTED months of every running asset at BAS's monthly
        charge (cost x rate / 1200; else the last posted month), from the month
        after the last posted or history line, until the book value reaches its
        symbolic value; the last month takes the remainder.

        OCA's compute_depreciation_board puts any gap between the posted months
        and its own table into the next month (a "catch-up"): after the history
        alignment that gave October 21.2M on 511 assets. Posted months, history
        and book values are not touched.
        """
        company = company or self.env.company
        Line = self.env['account.asset.line'].with_context(allow_asset_line_update=True)
        done = 0
        for asset in self.env['account.asset'].search([('company_id', '=', company.id), ('state', '=', 'open')]):
            lines = asset.depreciation_line_ids.filtered(lambda l: l.type == 'depreciate')
            kept = lines.filtered(lambda l: l.move_id or l.init_entry).sorted('line_date')
            posted = kept.filtered('move_id')
            if asset.x_bas_annual_rate:
                monthly = round(asset.purchase_value * asset.x_bas_annual_rate / 1200.0, 2)
            elif posted:
                monthly = posted[-1].amount
            else:
                continue
            remaining = round(asset.depreciation_base - sum(kept.mapped('amount')), 2)
            (lines - kept).unlink()
            if monthly <= 0 or remaining <= 0.005:
                asset.validate()
                done += 1
                continue
            previous = kept[-1:] if kept else Line
            day = (kept[-1].line_date if kept else asset.date_start)
            while remaining > 0.005:
                day = (day + relativedelta(days=1)) + relativedelta(day=31)
                amount = min(monthly, remaining)
                previous = Line.create({
                    'asset_id': asset.id, 'type': 'depreciate', 'init_entry': False, 'line_date': day, 'amount': amount,
                    'name': asset.name, 'previous_id': previous.id or False})
                remaining = round(remaining - amount, 2)
            done += 1
        return {'future_schedules_rebuilt': done}
