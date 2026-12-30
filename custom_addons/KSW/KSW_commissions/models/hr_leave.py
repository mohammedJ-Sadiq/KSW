"""KSW Commissions — commission entries ride out on the vacation payslip.

The deductions twin (KSW_deduction's full deduction picture): a vacation
settles the employee's whole position at the request, and what he is still
owed in commissions is already recorded — as ``ksw.pay.entry`` rows in the
monthly batches. So the settlement reads them, rather than waiting for the
accountant to re-type them as ``x_commission_line_ids``:

  * the leave's Accounting page lists the entries the settlement pays;
  * the vacation payslip carries one ``KSW_COM_<entry_id>`` input per entry
    (summed by the ``KSW_COMMISSIONS`` salary rule);
  * confirming that payslip stamps each entry ``x_vacation_payslip_id``, so
    the monthly run leaves it out of its register (``ksw.pay.run``), and
    cancelling it releases them again (``hr.payslip.write`` in this module).

Which entries: the ones ``ksw_vacation_hold`` already says the settlement
paid — every approved entry up to and including the departure month that
its own pay run has not actually paid him (run marked Paid with a line for
him). An approved-but-unpaid month is taken, and confirming the payslip
takes it back out of that month's register. The months inside the vacation and
the part of the return month after he came back are not the settlement's
business, exactly as before.

Annual, unpaid and EOS requests (not extensions: no payslip). The EOS
payslip goes through the same input builder. The vacation hold does not
hold an EOS month; the per-entry stamp on confirmation is what keeps the
run from paying it again.
"""
from collections import defaultdict

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare
from odoo.tools.misc import format_date

from .ksw_vacation_hold import entry_blocked, vacation_holds


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    # No model-level groups=: read through sudo(), and referenced in
    # invisible= on elements every approver sees (gotcha #31). An Html
    # render rather than a relational field on purpose: an approver has no
    # read on ksw.pay.entry, and a m2m to it would kill the form's web_read.
    x_commission_entries_applies = fields.Boolean(
        compute='_compute_commission_entries', compute_sudo=True)
    x_commission_entries_settled = fields.Boolean(
        compute='_compute_commission_entries', compute_sudo=True,
        help='The entries shown were paid on the confirmed vacation payslip '
             '(rather than being the ones it is about to pay).')
    x_commission_entries_count = fields.Integer(
        compute='_compute_commission_entries', compute_sudo=True)
    x_commission_entries_total = fields.Float(
        string='Commissions from Pay Entries', digits=(16, 2),
        compute='_compute_commission_entries', compute_sudo=True,
        help='Commission and allowance entries recorded for this employee '
             'in the Commissions app that the vacation payslip settles.')
    x_commission_entries_html = fields.Html(
        string='Commission Entries', sanitize=False,
        compute='_compute_commission_entries', compute_sudo=True)
    x_commission_pending_count = fields.Integer(
        compute='_compute_commission_entries', compute_sudo=True)
    x_commission_pending_total = fields.Float(
        string='Awaiting GM Approval', digits=(16, 2),
        compute='_compute_commission_entries', compute_sudo=True)
    x_commission_pending_html = fields.Html(
        string='Commission Entries Awaiting Approval', sanitize=False,
        compute='_compute_commission_entries', compute_sudo=True)
    x_commission_live_changed = fields.Boolean(
        compute='_compute_commission_entries', compute_sudo=True,
        help='The Commissions app no longer matches what was latched on this '
             'request.')
    x_commission_live_total = fields.Float(
        string='Commissions App Now', digits=(16, 2),
        compute='_compute_commission_entries', compute_sudo=True)
    x_can_refresh_commissions = fields.Boolean(
        compute='_compute_commission_entries', compute_sudo=True)
    # The latch itself. Stored, set only by _latch_commission_entries.
    x_commission_snapshot_ids = fields.One2many(
        'ksw.leave.commission.entry', 'leave_id', copy=False, readonly=True)
    x_commission_latched_date = fields.Datetime(
        string='Commissions Captured On', copy=False, readonly=True)
    x_commission_latched_by = fields.Many2one(
        'res.users', string='Commissions Captured By', copy=False,
        readonly=True)
    x_commission_manual_duplicate = fields.Boolean(
        compute='_compute_commission_entries', compute_sudo=True,
        help='Commission lines were typed by hand on this request while the '
             'payslip also pays the recorded entries.')

    # ------------------------------------------------------------------
    # Which entries
    # ------------------------------------------------------------------
    @staticmethod
    def _settles_commission_entries(leave):
        """Does this request's payslip pay the recorded commission entries?"""
        leave_type = leave.holiday_status_id
        # Extension (KSW_leave_extension): it has no payslip at all.
        if not leave_type or getattr(leave, 'x_is_leave_extension', False):
            return False
        # EOS: the terminal payslip is his last chance to be paid. The hold
        # does not hold an EOS month, but it does not need to: confirming
        # the payslip stamps each entry, which takes it out of the run (and
        # out of an approved register), and a month the run has since paid
        # refuses the confirmation — none of that reads the leave type.
        return bool(leave_type.is_annual_leave or leave_type.is_unpaid_leave
                    or getattr(leave_type, 'is_eos_leave', False))

    def _commission_entries_to_settle(self):
        """The entries the settlement of this request would pay today.

        Only what the General Manager has approved — per row: with its
        whole department, or early in a sub-batch, which is how a supervisor
        gets an employee's month so far approved before he leaves. A row
        still being typed, or submitted but not yet signed off, is not a
        figure anyone has agreed to pay — see
        _commission_entries_awaiting_approval.
        """
        return self._commission_entries_outstanding().filtered(
            lambda e: e.state == 'approved')

    def _commission_entries_awaiting_approval(self):
        """Outstanding entries the settlement does NOT pay: not approved yet.

        Listed on the leave so the accountant knows they exist; once the GM
        approves them, the accountant's Refresh at Step 4 takes them in (or,
        after the leave is closed, a Vacation Release lets the run pay them).
        """
        return self._commission_entries_outstanding().filtered(
            lambda e: e.state != 'approved')

    def _commission_entries_outstanding(self):
        """Every entry still owed for the months this settlement covers."""
        self.ensure_one()
        Entry = self.env['ksw.pay.entry'].sudo()
        leave = self._origin or self
        if (not leave.employee_id or not leave.request_date_from
                or not self._settles_commission_entries(leave)):
            return Entry
        entries = Entry.search([
            ('employee_id', '=', leave.employee_id.id),
            ('period', '<=', leave.request_date_from.replace(day=1)),
            ('x_vacation_payslip_id', '=', False),
            ('amount', '!=', 0.0),
        ], order='period, component_id, date, id')
        if not entries:
            return entries
        # Only a month its run actually paid him is done with. An approved
        # month is still waiting for its bank transfer (around a month
        # later); the settlement pays it now and takes it out of that
        # register when the payslip is confirmed (_resync_vacation_line).
        entries = entries - entries._paid_by_run()
        # Another vacation may already speak for one of these months (back
        # to back requests): what that one holds was not earned, and is
        # not this settlement's to pay.
        blocked = Entry
        by_period = defaultdict(lambda: Entry)
        for entry in entries:
            by_period[entry.period] |= entry
        for period, rows in by_period.items():
            hold = vacation_holds(
                self.env, leave.employee_id, period, settling=leave,
            ).get(leave.employee_id.id)
            if not hold:
                continue
            if hold.leave == leave:
                # His own request: what is left to respect is another unpaid
                # leave's days and what its payslip is about to pay.
                hold = hold._replace(kind='away')
            blocked |= rows.filtered(lambda e, h=hold: entry_blocked(h, e))
        return entries - blocked

    def _commission_entries_paid_elsewhere(self, entries):
        """The part of ``entries`` paid by something other than this
        request: another vacation payslip, or a monthly run marked Paid
        with a line for him (``ksw.pay.entry._paid_by_run``)."""
        self.ensure_one()
        leave = self._origin or self
        entries = entries.sudo().exists()
        if not entries:
            return entries
        elsewhere = entries.filtered(
            lambda e: e.x_vacation_payslip_id
            and e.x_vacation_payslip_id.x_leave_id != leave)
        return elsewhere | entries.filtered(
            lambda e: not e.x_vacation_payslip_id)._paid_by_run()

    def _commission_entries_settled(self):
        """The entries a confirmed payslip of this request already paid."""
        self.ensure_one()
        leave = self._origin or self
        if not leave.id:
            return self.env['ksw.pay.entry'].sudo()
        return self.env['ksw.pay.entry'].sudo().search([
            ('x_vacation_payslip_id.x_leave_id', '=', leave.id),
        ], order='period, component_id, date, id')

    # ------------------------------------------------------------------
    # The latch: what Accounting reviewed is what the request keeps
    # ------------------------------------------------------------------
    # The request is a record of a decision. Read live, the table would
    # show whatever the Commissions app says today — a month the GM
    # approved after the vacation was calculated would simply appear on a
    # request that never paid it (dev leave 47147, Sep 2026). So the
    # entries are copied onto the request the first time it reaches the
    # accountant (Step 4), and only the accountant's Refresh button, at
    # that step, copies them again. A return to Step 4 does not refresh by
    # itself: the accountant decides.
    _COMMISSION_PAST_ACC = (
        'pending_gm_final', 'pending_employee_signature', 'approved')

    def _latch_commission_entries(self):
        """Copy what the settlement would pay now onto the request."""
        Snapshot = self.env['ksw.leave.commission.entry'].sudo()
        for leave in self:
            leave.sudo().x_commission_snapshot_ids.unlink()
            vals = []
            if self._settles_commission_entries(leave):
                for included, entries in (
                        (True, leave._commission_entries_to_settle()),
                        (False, leave._commission_entries_awaiting_approval())):
                    vals += [
                        Snapshot._vals_from_entry(leave, entry, included)
                        for entry in entries]
            Snapshot.create(vals)
            leave.sudo().write({
                'x_commission_latched_date': fields.Datetime.now(),
                'x_commission_latched_by': self.env.uid,
            })

    def write(self, vals):
        if vals.get('x_annual_approval_state') in (
                'pending_employee_signature', 'approved'):
            # GM final approval. Checked on the transition, not on the
            # button: unpaid leave approves through a method of its own.
            self.filtered(
                lambda l: l.x_annual_approval_state == 'pending_gm_final'
            )._check_counted_commissions_payable()
        res = super().write(vals)
        if vals.get('x_annual_approval_state') == 'pending_acc':
            first_time = self.filtered(
                lambda l: not l.x_commission_latched_date
                and self._settles_commission_entries(l))
            if first_time:
                first_time._latch_commission_entries()
        return res

    def _check_counted_commissions_payable(self):
        """Refuse GM final approval when the payslip would leave out a
        commission Accounting counted at Step 4.

        KSWCO leave 5449 (Dec 2026): Accounting checked 2,775; reopening
        November took the approval off 945 of it, and the settlement went
        out on 1,830 with only a note on the page. Asked through
        ``_commission_entries_for_payslip``, so this and the payslip cannot
        disagree. What another payment has paid since is rightly left out
        and does not stop anything; nor does a commission approved after
        Accounting's check, which the monthly run pays.

        Not exempt under ``env.su``: a wrong total is as wrong from there.
        """
        for leave in self:
            counted = leave.sudo().x_commission_snapshot_ids.filtered(
                'included')
            if not counted:
                continue
            fine = (leave._commission_entries_for_payslip(leave)
                    | leave._commission_entries_paid_elsewhere(
                        counted.entry_id))
            missing = counted.filtered(lambda l, ok=fine: l.entry_id not in ok)
            if not missing:
                continue
            rows, unapproved = [], False
            for line in missing:
                entry = line.entry_id
                if not entry:
                    why = _('deleted since')
                elif entry.state != 'approved':
                    why = _('no longer approved')
                    unapproved = True
                elif float_compare(entry.amount, line.amount,
                                   precision_digits=2) != 0:
                    why = _('now %(amount)s',
                            amount='{:,.2f}'.format(entry.amount))
                else:
                    why = _('no longer payable on this request')
                rows.append('\u2022 %s, %s: %s (%s)' % (
                    line.pay_type or '',
                    format_date(self.env, line.period, date_format='MMMM y')
                    if line.period else '',
                    '{:,.2f}'.format(line.amount), why))
            way_out = _(
                "Approve it again in Commissions, or use Return to Approver "
                "to send the request back to Accounting to recalculate."
            ) if unapproved else _(
                "Use Return to Approver to send the request back to "
                "Accounting to recalculate.")
            raise UserError(_(
                "%(employee)s's settlement no longer matches what Accounting "
                "checked. These commissions were counted and would now be "
                "left out:\n%(rows)s\n\n%(way_out)s",
                employee=(leave.employee_id.sudo().name or '').strip(),
                rows='\n'.join(rows), way_out=way_out))

    def action_refresh_commission_entries(self):
        """Step 4 only, this request's accountant only: fetch again."""
        self.ensure_one()
        if self.x_annual_approval_state != 'pending_acc':
            raise UserError(_(
                "Commissions can only be refreshed while the request is with "
                "Accounting (Step 4). Return it to Accounting first."))
        self._check_department_accountant(self)
        before = sum(self.sudo().x_commission_snapshot_ids.filtered(
            'included').mapped('amount'))
        self._latch_commission_entries()
        after = sum(self.sudo().x_commission_snapshot_ids.filtered(
            'included').mapped('amount'))
        self.sudo().message_post(
            body=Markup(
                '<strong>%(title)s</strong><br/>'
                '<b>%(l_before)s</b> %(before).2f<br/>'
                '<b>%(l_after)s</b> %(after).2f<br/>'
                '<b>%(l_by)s</b> %(user)s'
            ) % {
                'title': _('Commissions refreshed from the Commissions app'),
                'l_before': _('Before:'), 'before': before,
                'l_after': _('After:'), 'after': after,
                'l_by': _('By:'), 'user': self.env.user.name,
            },
            subtype_xmlid='mail.mt_note',
        )
        return True

    def _commission_rows_for_display(self):
        """``(included, awaiting)`` rows for the table — latched if the
        request has been latched, live only before it reached Accounting."""
        self.ensure_one()
        leave = self._origin or self
        if leave.x_commission_latched_date:
            lines = leave.sudo().x_commission_snapshot_ids
            # What was agreed stays on the request — except a row something
            # else has paid since (its run was marked Paid, or another
            # payslip paid it): that one drops off at once, instead
            # of reading as part of this settlement. A row whose figure
            # merely changed stays; the Refresh banner deals with it.
            paid_elsewhere = leave._commission_entries_paid_elsewhere(
                lines.filtered('included').entry_id)
            return (
                [l._as_row() for l in lines
                 if l.included and l.entry_id not in paid_elsewhere],
                [l._as_row() for l in lines if not l.included])
        Snapshot = self.env['ksw.leave.commission.entry']
        settled = leave._commission_entries_settled()
        if settled:
            # Unlatched but paid: what the payslip paid is the record.
            return [Snapshot._row_from_entry(e) for e in settled], []
        if leave.x_annual_approval_state in self._COMMISSION_PAST_ACC:
            # Past Step 4 without a latch (a request already there when this
            # was installed): nothing was agreed, so nothing is shown.
            return [], []
        return (
            [Snapshot._row_from_entry(e)
             for e in leave._commission_entries_to_settle()],
            [Snapshot._row_from_entry(e)
             for e in leave._commission_entries_awaiting_approval()])

    @api.model
    def _group_commission_rows(self, rows):
        """Rows summed per month and pay type (the option folded in: Meals,
        not Meals — Lunch), each group keeping its own rows. One grouping
        for the form and the prints, so the two never disagree."""
        groups = {}
        for row in rows:
            key = (row['period'], row['component'] or row['what'])
            group = groups.setdefault(key, {
                'period': key[0], 'what': key[1], 'count': 0, 'amount': 0.0,
                'rows': []})
            group['count'] += 1
            group['amount'] += row['amount']
            group['rows'].append(row)
        no_date = fields.Date.to_date('1900-01-01')
        for group in groups.values():
            group['rows'].sort(key=lambda r: r['date'] or no_date)
        return sorted(groups.values(), key=lambda g: (
            g['period'] or no_date, g['what']))

    def _commission_rows_summary(self):
        """The paid rows summed per month and pay type, for the prints.

        The form opens a group to its entries; a printed request lists
        Meals once a month with its count and total rather than every meal
        and every overtime day.
        """
        self.ensure_one()
        return self._group_commission_rows(
            self._commission_rows_for_display()[0])

    # uid: the batch links and the Refresh button depend on who is looking;
    # lang: the month names and headings are rendered in the reader's.
    @api.depends_context('uid', 'lang')
    @api.depends('employee_id', 'request_date_from', 'holiday_status_id',
                 'x_annual_approval_state', 'x_commission_latched_date',
                 'x_commission_snapshot_ids.amount',
                 'x_commission_line_ids.amount')
    def _compute_commission_entries(self):
        for leave in self:
            applies = self._settles_commission_entries(leave)
            included, pending = (
                leave._commission_rows_for_display() if applies else ([], []))
            settled = (leave._commission_entries_settled() if applies
                       else self.env['ksw.pay.entry'])
            leave.x_commission_entries_applies = applies
            leave.x_commission_entries_settled = bool(settled)
            leave.x_commission_entries_count = len(included)
            leave.x_commission_entries_total = sum(
                r['amount'] for r in included)
            leave.x_commission_entries_html = (
                self._render_commission_rows(included) if included else False)
            leave.x_commission_manual_duplicate = bool(
                included and leave.x_commission_line_ids)
            leave.x_commission_pending_count = len(pending)
            leave.x_commission_pending_total = sum(
                r['amount'] for r in pending)
            leave.x_commission_pending_html = (
                self._render_commission_rows(pending) if pending else False)

            # Has the Commissions app moved since the latch? Compared on what
            # is still to be paid: the live set excludes what this request's
            # payslip already paid, so drop those from the latched side too.
            # A request past Step 4 that was never latched agreed to nothing,
            # so anything payable now is a change too.
            changed, live_total = False, 0.0
            if applies and (
                    leave.x_commission_latched_date
                    or leave.x_annual_approval_state in self._COMMISSION_PAST_ACC):
                live = leave._commission_entries_to_settle()
                live_total = sum(live.mapped('amount'))
                latched = {
                    l.entry_id.id: l.amount
                    for l in leave.sudo().x_commission_snapshot_ids
                    if l.included and l.entry_id not in settled}
                changed = latched != {e.id: e.amount for e in live}
            leave.x_commission_live_changed = changed
            leave.x_commission_live_total = live_total
            leave.x_can_refresh_commissions = bool(
                applies and leave.x_annual_approval_state == 'pending_acc'
                and (self.env.user.has_group('base.group_system')
                     or self.env.user in leave._department_accountant_users(
                         leave)))

    def _render_commission_rows(self, rows):
        """One line per month and pay type (record kit ``o_ksw_groups``),
        opening to its entries: the request states the figures, the entries
        are there for whoever reviews them."""
        # The batch number links to the batch for review — but only for a
        # viewer who can open it. The compute runs as sudo(), so the question
        # is asked as the real user; an approver outside the Commissions
        # roles gets the number as text rather than a link to an access
        # error.
        batches = self.env['ksw.pay.batch'].browse(
            [r['batch'].id for r in rows if r['batch']]).exists()
        readable = batches.with_env(
            self.env(su=False))._filtered_access('read')

        def money(amount):
            return '{:,.2f}'.format(amount)

        def entry_row(row):
            batch = row['batch']
            if batch and batch in readable:
                batch_ref = Markup(
                    '<a href="/odoo/ksw.pay.batch/%(id)s" target="_blank" '
                    'title="%(title)s">%(name)s</a>'
                ) % {'id': batch.id, 'name': row['batch_name'] or '',
                     'title': _('Open the component')}
            else:
                batch_ref = row['batch_name'] or ''
            return Markup(
                '<tr><td>%(date)s</td><td>%(what)s</td>'
                '<td>%(batch)s <span class="o_ksw_plan_muted">(%(state)s)</span></td>'
                '<td class="text-end">%(amount)s</td></tr>'
            ) % {
                'date': format_date(self.env, row['date']) if row['date'] else '',
                'what': row['what'],
                'batch': batch_ref,
                'state': row['state'],
                'amount': money(row['amount']),
            }

        body = Markup()
        for group in self._group_commission_rows(rows):
            body += Markup(
                '<details class="o_ksw_group"><summary>'
                '<span class="o_ksw_group_chev is_closed fa fa-chevron-right" aria-hidden="true"></span>'
                '<span class="o_ksw_group_chev is_open fa fa-chevron-down" aria-hidden="true"></span>'
                '<span>%(month)s</span><span class="o_ksw_group_what">%(what)s</span>'
                '<span class="is_num">%(count)s</span>'
                '<span class="is_num">%(amount)s</span></summary>'
                '<table class="o_ksw_plan"><thead><tr><th>%(h_date)s</th>'
                '<th>%(h_what)s</th><th>%(h_batch)s</th>'
                '<th class="text-end">%(h_amount)s</th></tr></thead>'
                '<tbody>%(rows)s</tbody></table></details>'
            ) % {
                'month': format_date(self.env, group['period'],
                                     date_format='MMMM y')
                if group['period'] else '',
                'what': group['what'],
                'count': group['count'],
                'amount': money(group['amount']),
                'h_date': _('Date'), 'h_what': _('Pay Type'),
                'h_batch': _('Component'), 'h_amount': _('Amount'),
                'rows': Markup().join(entry_row(r) for r in group['rows']),
            }
        return Markup(
            '<div class="o_ksw_groups">'
            '<div class="o_ksw_groups_head"><span></span><span>%(h_month)s</span>'
            '<span>%(h_what)s</span><span class="is_num">%(h_count)s</span>'
            '<span class="is_num">%(h_amount)s</span></div>'
            '%(groups)s'
            '<div class="o_ksw_groups_total"><span></span><span>%(h_total)s</span>'
            '<span></span><span class="is_num">%(count)s</span>'
            '<span class="is_num">%(total)s</span></div></div>'
        ) % {
            'h_month': _('Month'), 'h_what': _('Pay Type'),
            'h_count': _('Records'), 'h_amount': _('Amount'),
            'h_total': _('Total'),
            'groups': body,
            'count': len(rows),
            'total': money(sum(r['amount'] for r in rows)),
        }

    # ------------------------------------------------------------------
    # The payslip
    # ------------------------------------------------------------------
    def _commission_entries_for_payslip(self, leave):
        """What the payslip pays: the latch, never the live app.

        A latched line is paid only if its entry still says exactly what was
        latched and is still payable — approved, unpaid, in an open month.
        Anything that moved since is left out rather than swapped for the
        live figure; the request then shows it as changed, and the
        accountant's Refresh is the way to take the new figure in.
        """
        Entry = self.env['ksw.pay.entry'].sudo()
        if leave.x_commission_latched_date:
            payable = leave._commission_entries_to_settle()
            entries = Entry
            for line in leave.sudo().x_commission_snapshot_ids.filtered(
                    'included'):
                entry = line.entry_id
                if (entry and entry in payable
                        and float_compare(entry.amount, line.amount,
                                          precision_digits=2) == 0):
                    entries |= entry
            return entries
        if leave.x_annual_approval_state in self._COMMISSION_PAST_ACC:
            return Entry
        # Before Step 4 (a provisional calculation): nothing latched yet.
        return leave._commission_entries_to_settle()

    def _build_vacation_input_lines(self, leave, employee, payslip):
        vals_list = super()._build_vacation_input_lines(
            leave, employee, payslip)
        if not self._settles_commission_entries(leave):
            return vals_list
        version_id = payslip.version_id.id
        seq = 30
        for entry in self._commission_entries_for_payslip(leave):
            label = '%s — %s' % (
                entry.option_id.name or entry.component_id.name or '',
                entry.period.strftime('%m/%Y'))
            if entry.date:
                label += ' (%s)' % format_date(self.env, entry.date)
            vals_list.append({
                'payslip_id': payslip.id,
                'version_id': version_id,
                'name': label,
                'code': 'KSW_COM_%d' % entry.id,
                'amount': entry.amount,
                'sequence': seq,
            })
            seq += 1
        return vals_list
