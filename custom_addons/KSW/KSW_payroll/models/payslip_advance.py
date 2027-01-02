"""Salaries paid before the month ends (year end, Dec 2026).

Accounting closes the year with December already paid, so the salaries go out
some days before the 31st. The days from the posting day to the end of the
month have not happened yet: they are paid as worked, and settled afterwards
against the real attendance (``ksw.advance.review``).

How the big ERPs do it: UKG projects the punches of the days left when payroll
closes early, PeopleSoft generates payable time ahead from the schedule, SAP
rechecks a paid period in the next run once its time data changes.

One date on the pay run, *Paid in Advance From*, drives everything:

* **What is paid.** Days from that date are counted as worked, except days
  already known to be unpaid (an unpaid leave, a vacation, outside the
  contract, or marked absent on the attendance sheet). The payslip stores the
  very days it paid ahead (``x_advance_dates``): a plain field, never a
  compute, because it must keep saying what was paid after attendance moves.
* **What stays open.** A paid month is closed. Only the days paid ahead stay
  open to corrections, until their review is settled.
* **Who else pays the month.** A vacation or end of service approved after the
  early run finds its month already paid: its payslip pays the settlement
  only, and takes back the leave days that were paid ahead.
"""
from datetime import date, timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, format_date

from .hr_payslip import DAILY_HOURS, _days_in_month
from .payslip_value_lock import PAYSLIP_SYSTEM

# Worked-days line naming the days paid ahead. Information only: they are
# already counted in WORK100, and it never carries an amount.
ADV_DAYS = 'ADV_DAYS'


def _to_dates(values):
    return {fields.Date.to_date(v) for v in (values or [])}


def _each_day(first, last):
    while first <= last:
        yield first
        first += timedelta(days=1)


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    x_advance_from = fields.Date(
        string='Paid in Advance From', readonly=True, copy=False,
        help='Set by the pay run: days from this date were paid as worked before they happened.')
    x_advance_dates = fields.Json(
        string='Days Paid in Advance', readonly=True, copy=False,
        help='The days this payslip paid as worked before they happened.')
    x_advance_line_ids = fields.One2many(
        'ksw.advance.review.line', 'slip_id', string='Review of Days Paid in Advance')
    x_month_paid_slip_id = fields.Many2one(
        'hr.payslip', string='Month Already Paid By', readonly=True, copy=False, index='btree_not_null',
        ondelete='set null',
        help='The regular payslip that had already paid this month when the vacation or end of '
             'service was approved. This payslip then pays the settlement only.')
    x_advance_taken_dates = fields.Json(
        string='Advance Days Taken Back', readonly=True, copy=False,
        help='Leave days the regular payslip had paid in advance, taken back on this payslip.')

    # ------------------------------------------------------------------
    # The snapshot
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        Run = self.env['hr.payslip.run'].sudo()
        for vals in vals_list:
            if not vals.get('payslip_run_id') or vals.get('x_leave_id') or vals.get('x_is_revision'):
                continue
            advance_from = Run.browse(vals['payslip_run_id']).x_advance_from
            if advance_from:
                vals['x_advance_from'] = advance_from
                # The wizard's worked days read the coming days as absent;
                # compute_sheet builds them again with the days paid ahead.
                vals.pop('worked_days_line_ids', None)
        return super().create(vals_list)

    def _ksw_advance_date_set(self):
        self.ensure_one()
        return _to_dates(self.x_advance_dates)

    def _ksw_advance_days(self, date_from, date_to):
        """The days of [date_from, date_to] this payslip pays as worked
        before knowing them."""
        self.ensure_one()
        if self.x_is_revision:
            # Until the review is settled the days stay assumed: it charges
            # them, so a revision of the same month must not do it as well.
            origin = self.x_revised_payslip_id
            days = origin._ksw_advance_date_set() if origin._ksw_advance_is_open() else set()
            return {d for d in days if date_from <= d <= date_to}
        if not self.x_advance_from or self.x_advance_from > date_to:
            return set()
        employee = self.employee_id.sudo()
        first = self._ksw_advance_window_start(employee, max(self.x_advance_from, date_from), date_from)
        if employee.x_is_attendance_sheet:
            # The supervisor's sheet: every day he did not mark absent. A
            # sheet not sent pays nothing, ahead or not.
            sheet_lines = self.env['ksw.attendance.sheet.line'].sudo().search([
                ('sheet_id.employee_id', '=', employee.id), ('sheet_id.state', '=', 'confirmed'),
                ('date', '>=', first), ('date', '<=', date_to), ('is_attended', '=', True)])
            return set(sheet_lines.mapped('date'))
        days = set(_each_day(first, date_to))
        days -= self._dates_outside_contract(employee, first, date_to)
        days -= self._ksw_unpaid_leave_dates(employee, first, date_to)
        # A rest day before the date is assumed only while nothing says
        # otherwise; once granted it is a recorded day like any other.
        before = {d for d in days if d < self.x_advance_from}
        if before:
            known = self.env['hr.attendance'].sudo().search([
                ('employee_id', '=', employee.id),
                ('check_in', '>=', fields.Datetime.to_datetime(min(before))),
                ('check_in', '<', fields.Datetime.to_datetime(self.x_advance_from))])
            days -= {a.check_in.date() for a in known}
        return days

    @api.model
    def _ksw_advance_window_start(self, employee, first, floor):
        """``first``, moved back over the rest days just before it.

        Friday is paid when Thursday or Saturday was worked. Paid on a
        Saturday, that Friday hangs on a day not worked yet, so it belongs to
        the days to review as well."""
        Sheet = self.env['ksw.attendance.sheet'].sudo()
        day = first
        # Three days at most: an employee with no schedule has no workday.
        floor = max(floor, first - timedelta(days=3))
        while day > floor and not Sheet._is_workday(employee, day - timedelta(days=1)):
            day -= timedelta(days=1)
        return day

    @api.model
    def _ksw_unpaid_leave_dates(self, employee, date_from, date_to):
        """Days inside an approved full-day leave the payslip does not pay:
        unpaid leave, annual vacation (paid by its own payslip), end of
        service. The complement of ``_paid_leave_dates``."""
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', '=', employee.id), ('state', '=', 'validate'),
            ('request_date_from', '<=', date_to), ('request_date_to', '>=', date_from),
            ('request_unit_hours', '=', False), ('request_unit_half', '=', False),
            ('holiday_status_id.is_attendance_issue', '!=', True)])
        days = set()
        for leave in leaves:
            days |= set(_each_day(max(date_from, leave.request_date_from), min(date_to, leave.request_date_to)))
        return days - self._paid_leave_dates(employee, date_from, date_to)

    def _ksw_note_advance_days(self, wd_vals, version, days):
        """Store the days and say them on the payslip."""
        self.ensure_one()
        self.sudo().x_advance_dates = sorted(fields.Date.to_string(d) for d in days) or False
        if not days:
            return
        wd_vals.append({
            'name': _('Paid in Advance: %(first)s to %(last)s, settled with the next payslip against '
                      'the real attendance',
                      first=format_date(self.env, min(days), date_format='d MMM'),
                      last=format_date(self.env, max(days), date_format='d MMM')),
            'sequence': 4,
            'code': ADV_DAYS,
            'number_of_days': len(days),
            'number_of_hours': len(days) * DAILY_HOURS,
            'amount': 0.0,
            'version_id': version.id,
        })

    # ------------------------------------------------------------------
    # Open until settled
    # ------------------------------------------------------------------
    def _ksw_advance_is_open(self):
        """True while the days this payslip paid ahead are not settled."""
        self.ensure_one()
        slip = self.sudo()
        return bool(slip.x_advance_dates) and not slip.x_is_revision and slip.state != 'cancel' \
            and not slip.x_advance_line_ids.filtered(lambda l: l.state == 'settled')

    def _ksw_advance_line(self):
        self.ensure_one()
        return self.sudo().x_advance_line_ids[:1]

    def _ksw_advance_open_on(self, day):
        """True when ``day`` may still be corrected although it is paid."""
        self.ensure_one()
        return self._ksw_advance_is_open() and day >= min(self._ksw_advance_date_set())

    def _ksw_lapse_held_missing_punches(self):
        """Days paid ahead are not decided yet, so their missing punches are
        not closed with the payment: the review closes them."""
        advance = self.filtered(lambda s: s._ksw_advance_is_open())
        super(HrPayslip, self - advance)._ksw_lapse_held_missing_punches()
        for slip in advance:
            slip._ksw_lapse_missing_punches_between(
                slip.date_from, min(slip._ksw_advance_date_set()) - timedelta(days=1))

    def _ksw_lapse_missing_punches_between(self, first, last):
        self.ensure_one()
        held = self.env['hr.attendance'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('x_is_missing_held', '=', True),
            ('check_in', '>=', fields.Datetime.to_datetime(first)),
            ('check_in', '<', fields.Datetime.to_datetime(last + timedelta(days=1)))])
        if held:
            held.with_context(ksw_attendance_system=True).write({'x_missing_decision': 'lapsed'})

    def write(self, vals):
        entering_done = self.filtered(lambda s: s.state != 'done') if vals.get('state') == 'done' \
            else self.browse()
        res = super().write(vals)
        if entering_done:
            self.env['ksw.advance.review'].sudo()._open_for_slips(
                entering_done.sudo().filtered(lambda s: s.x_advance_dates and not s.x_is_revision))
        if vals.get('state') and vals['state'] != 'done':
            # Taken back from "paid": its days are no longer paid ahead.
            self.sudo().x_advance_line_ids.filtered(lambda l: l.state != 'settled').unlink()
        return res

    # ------------------------------------------------------------------
    # A vacation or end of service whose month is already paid
    # ------------------------------------------------------------------
    def _ksw_find_month_paid_slip(self):
        """The regular payslip that already paid this settlement's month:
        confirmed, or with the bank (its money left either way)."""
        self.ensure_one()
        if not self.x_leave_id or self.x_is_revision or not self.employee_id:
            return self.browse()
        slips = self.sudo().search(
            self._overlapping_slips_domain(states=('draft', 'verify', 'done'))
            + [('x_leave_id', '=', False), ('x_is_revision', '=', False), ('credit_note', '=', False)],
            order='state desc, id')
        return slips.filtered(
            lambda s: s.state == 'done' or (
                s._ksw_is_bank_frozen() and float_compare(s._ksw_net_amount(), 0.0, precision_digits=2) > 0))[:1]

    def _ksw_set_month_paid_by(self):
        """Refresh ``x_month_paid_slip_id`` and what it takes back."""
        self.ensure_one()
        slip = self.sudo().with_context(ksw_payslip_system=PAYSLIP_SYSTEM)
        if slip.x_is_revision:
            # Revising a settlement: its month stays paid by the same payslip.
            slip.x_month_paid_slip_id = slip.x_revised_payslip_id.x_month_paid_slip_id
            return slip.x_month_paid_slip_id
        paid = slip._ksw_find_month_paid_slip()
        taken = slip._ksw_leave_days_paid_ahead(paid) if paid else set()
        slip.write({'x_month_paid_slip_id': paid.id,
                    'x_advance_taken_dates': sorted(fields.Date.to_string(d) for d in taken) or False})
        slip.input_line_ids.filtered(lambda i: i.code == 'PRIOR_NET').unlink()
        if taken:
            rate = paid._ksw_advance_daily_rate()
            self.env['hr.payslip.input'].sudo().create({
                'payslip_id': slip.id,
                'version_id': slip.version_id.id or slip.employee_id.current_version_id.id,
                'name': _('Already paid in advance on %(slip)s: %(n)s days from %(first)s',
                          slip=paid.number or paid.name, n=len(taken),
                          first=format_date(self.env, min(taken), date_format='d MMM')),
                'code': 'PRIOR_NET',
                'amount': round(rate * len(taken)),
                'sequence': 190,
            })
        return paid

    def _ksw_leave_days_paid_ahead(self, paid):
        """Days of this leave that ``paid`` had paid as worked. An end of
        service has no return, so it runs to the end of the month."""
        self.ensure_one()
        if not paid._ksw_advance_is_open():
            return set()
        leave = self.sudo().x_leave_id
        first, last = leave.request_date_from, leave.request_date_to or leave.request_date_from
        if 'x_is_eos_leave' in leave._fields and leave.x_is_eos_leave:
            first, last = leave._ksw_first_day_away(), self.date_to
        return {d for d in paid._ksw_advance_date_set() if first <= d <= last}

    def _ksw_advance_daily_rate(self):
        """One day of this payslip, on the terms it was paid on."""
        self.ensure_one()
        version = self.sudo().version_id or self.sudo().employee_id.current_version_id
        base = sum((version.wage, version.travel_allowance, version.mobile_allowance,
                    version.collection_commission_allowance, version.other_allowance))
        return base / _days_in_month(self.date_from)

    def _ksw_off_period_reason(self):
        paid = self.sudo().x_month_paid_slip_id
        if paid:
            return _('already paid on %(slip)s', slip=paid.number or paid.name)
        return super()._ksw_off_period_reason()

    def _ksw_advance_recovered(self):
        """What was already taken back for this payslip's days paid ahead:
        by the review, or by a vacation / end of service payslip. A later
        revision reads the real attendance, so it must not take it twice."""
        self.ensure_one()
        slip = self.sudo()
        lines = slip.x_advance_line_ids.filtered(lambda l: l.state == 'settled')
        total = sum(lines.filtered(lambda l: l._ksw_is_charged()).mapped('amount'))
        for other in self.sudo().search([
                ('x_month_paid_slip_id', '=', slip.id), ('state', '=', 'done'), ('x_is_revision', '=', False)]):
            total += other._ksw_taken_back()
        return total

    def _ksw_taken_back(self):
        """Leave days paid ahead that this settlement took back."""
        self.ensure_one()
        if not self.x_advance_taken_dates:
            return 0.0
        return sum(self.sudo().input_line_ids.filtered(lambda i: i.code == 'PRIOR_NET').mapped('amount'))

    def _ksw_prior_net_adjustment(self):
        """Added to "already paid" when this payslip is revised: less what was
        recovered for its days paid ahead, plus what it took back itself (a
        revision starts from the days, so that must be subtracted again)."""
        self.ensure_one()
        return self._ksw_taken_back() - self._ksw_advance_recovered()


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    x_advance_from = fields.Date(
        string='Paid in Advance From', copy=False,
        help='For salaries paid before the month ends: days from this date (included) to the end of the '
             'period are paid as worked. After the month they are compared with the real attendance and '
             'the difference is deducted from the next payslip. Leave empty for a normal month.')
    x_sheets_due = fields.Date(
        string='Attendance Sheets Due By', copy=False,
        help='The last day supervisors may send the attendance sheets of this month. They are reminded '
             'automatically two days before and on the day. Empty: the day the salaries are paid in advance from.')
    x_advance_review_ids = fields.One2many('ksw.advance.review', 'run_id', string='Reviews of Days Paid in Advance')
    x_advance_review_count = fields.Integer(compute='_compute_advance_review_count', compute_sudo=True)
    x_advance_can_edit = fields.Boolean(compute='_compute_advance_can_edit')
    x_advance_unsent_sheets = fields.Integer(
        string='Attendance Sheets Not Sent', compute='_compute_advance_checks', compute_sudo=True)
    x_advance_unsent_supervisors = fields.Integer(
        string='Supervisors Holding Them', compute='_compute_advance_checks', compute_sudo=True)
    x_advance_missing_punches = fields.Integer(
        string='Missing Punches Undecided', compute='_compute_advance_checks', compute_sudo=True)

    @api.constrains('x_sheets_due', 'date_start', 'date_end')
    def _check_sheets_due(self):
        for run in self:
            if run.x_sheets_due and not run.date_start < run.x_sheets_due <= run.date_end:
                raise ValidationError(_('Attendance Sheets Due By must be a day of this period.'))

    @api.constrains('x_advance_from', 'date_start', 'date_end')
    def _check_advance_from(self):
        for run in self:
            if run.x_advance_from and not run.date_start < run.x_advance_from <= run.date_end:
                raise ValidationError(_(
                    'Paid in Advance From must be a day after %(first)s and not later than %(last)s: '
                    'it is the first day of this period that is paid before it is worked.',
                    first=run.date_start, last=run.date_end))

    @api.depends('x_advance_review_ids')
    def _compute_advance_review_count(self):
        for run in self:
            run.x_advance_review_count = len(run.x_advance_review_ids)

    @api.depends('state', 'slip_ids.state', 'slip_ids.x_bank_exported_date')
    def _compute_advance_can_edit(self):
        for run in self:
            run.x_advance_can_edit = not run._ksw_advance_locked()

    def _ksw_advance_locked(self):
        """Money already left on these terms."""
        self.ensure_one()
        return self.state != 'draft' or any(
            s.state == 'done' or (s.state == 'draft' and s.x_bank_exported_date) for s in self.sudo().slip_ids)

    def write(self, vals):
        moved = self.browse()
        if 'x_advance_from' in vals:
            new = fields.Date.to_date(vals['x_advance_from'] or False)
            moved = self.filtered(lambda r: r.x_advance_from != new)
            for run in moved:
                if run._ksw_advance_locked():
                    raise UserError(_(
                        'Payslips of this batch are already with the bank or confirmed, so the days paid '
                        'in advance can no longer change.'))
        res = super().write(vals)
        moved._ksw_apply_advance_from()
        return res

    def _ksw_apply_advance_from(self):
        """Rebuild the payslips already generated on the new date."""
        for run in self:
            slips = run.sudo().slip_ids.filtered(
                lambda s: s.state == 'draft' and not s.x_leave_id and not s.x_is_revision)
            if not slips:
                continue
            slips = slips.with_context(ksw_payslip_system=PAYSLIP_SYSTEM)
            slips.write({'x_advance_from': run.x_advance_from, 'x_advance_dates': False})
            slips.worked_days_line_ids.unlink()
            slips.compute_sheet()
            run._refresh_bank_totals()

    # ------------------------------------------------------------------
    # Before paying early
    # ------------------------------------------------------------------
    def _ksw_advance_unsent(self):
        """Attendance sheets of this month still with their supervisors, of
        employees this batch is to pay."""
        self.ensure_one()
        sheets = self.env['ksw.attendance.sheet'].sudo().search([
            ('month', '=', str(self.date_start.month)), ('year', '=', self.date_start.year),
            ('state', '=', 'draft'), ('employee_id.active', '=', True),
            ('employee_id.x_exclude_from_payroll', '=', False)])
        if not sheets:
            return sheets
        paid = self.env['hr.payslip'].sudo().search([
            ('employee_id', 'in', sheets.employee_id.ids), ('state', '=', 'done'),
            ('date_from', '<=', self.date_end), ('date_to', '>=', self.date_start)]).employee_id
        # Still away on the due day: payroll leaves them out, sent or not.
        due = self._ksw_sheets_due() or self.date_end
        away = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', sheets.employee_id.ids), ('state', '=', 'validate'),
            ('x_return_state', '=', 'on_vacation'), ('request_date_from', '<', due),
            ('request_date_to', '>=', due)]).employee_id
        return sheets.filtered(lambda s: s.employee_id not in paid | away)

    @api.depends('x_advance_from', 'x_sheets_due', 'date_start', 'date_end', 'state')
    def _compute_advance_checks(self):
        for run in self:
            run.x_advance_unsent_sheets = run.x_advance_unsent_supervisors = run.x_advance_missing_punches = 0
            if not run.x_advance_from or run.state != 'draft' or not run.date_start or not run.date_end:
                continue
            sheets = run._ksw_advance_unsent()
            run.x_advance_unsent_sheets = len(sheets)
            run.x_advance_unsent_supervisors = len(sheets.manager_id)
            run.x_advance_missing_punches = self.env['hr.attendance'].search_count([
                ('x_is_missing_held', '=', True),
                ('check_in', '>=', fields.Datetime.to_datetime(run.date_start)),
                ('check_in', '<', fields.Datetime.to_datetime(run.x_advance_from))])

    def _ksw_sheets_due(self):
        """The last day the attendance sheets of this early run are accepted."""
        self.ensure_one()
        return self.x_sheets_due or self.x_advance_from

    def _ksw_remind_sheets_due(self):
        """Ask every supervisor, in their own language, for the sheets they
        still hold. Returns ``(supervisors told, what to say about it)``.

        A supervisor never sends their own sheet, so it is not asked of them,
        unless the employee record lets them (x_self_confirm)."""
        self.ensure_one()
        sheets = self._ksw_advance_unsent()
        Sheet = self.env['ksw.attendance.sheet'].sudo()
        others = sheets.filtered(
            lambda s: s.manager_id.user_id and (s.x_self_confirm or (
                s.manager_id != s.employee_id and s.employee_id.user_id != s.manager_id.user_id)))
        link = '%s/odoo/action-KSW_attendance_sheet.action_ksw_attendance_sheet_waiting' % self.get_base_url()
        for manager in others.manager_id:
            user = manager.user_id
            env = self.with_context(lang=user.lang).env
            mine = others.filtered(lambda s: s.manager_id == manager).with_context(lang=user.lang)
            due = format_date(env, self._ksw_sheets_due(), date_format='EEEE d MMMM')
            body = Markup('<p>%s</p><p>%s</p><ol><li>%s</li><li>%s</li><li>%s</li></ol><p>%s</p>') % (
                env._('Salaries of %(month)s are paid early. Send the attendance sheets of your team to payroll by '
                      '%(due)s: that is the last day they are accepted, not the last day of the month.',
                      month=format_date(env, self.date_start, date_format='MMMM y'), due=due),
                env._('Sheets you still have to send: %(n)s', n=len(mine)),
                env._('Mark the days each employee was absent, up to the day you send the sheet.'),
                env._('Leave the remaining days of the month as present. They are paid as worked, and you review '
                      'them after the month ends.'),
                env._('Press Confirm and Send to Payroll. On the list, it sends your whole team at once.'),
                env._('A sheet that is not sent is paid as zero attendance.'))
            stuck = [(sheet, sheet._confirmation_blockers()) for sheet in mine]
            rows = Markup('').join(
                Markup('<li><b>%s</b>: %s</li>') % ((sheet.employee_id.name or '').strip(), ' '.join(why[0].split()))
                for sheet, why in stuck if why)
            if rows:
                body += Markup('<p>%s</p><ul>%s</ul>') % (
                    env._('These need something fixed before they can be sent:'), rows)
            body += Markup('<p><a href="%s">%s</a></p>') % (link, env._('Open my attendance sheets'))
            Sheet._notify_partners(
                user.partner_id, env._('Attendance sheets due by %(due)s: %(n)s employees', due=due, n=len(mine)), body)
        told, left = len(others.manager_id), len(sheets - others)
        message = _('%(n)s supervisors were reminded.', n=told)
        if left:
            message += ' ' + _("%(n)s sheets wait for the Sheet Manager: a supervisor's own, or no supervisor with a "
                               'login.', n=left)
        self.sudo().message_post(body=message, subtype_xmlid='mail.mt_note')
        return told, message

    def action_advance_remind_supervisors(self):
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group('om_hr_payroll.group_hr_payroll_user'):
            raise UserError(_('Only the payroll team may remind the supervisors.'))
        if not self.x_advance_from:
            raise UserError(_('Set Paid in Advance From first.'))
        _told, message = self._ksw_remind_sheets_due()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': _('Reminder Sent'), 'message': message, 'type': 'success', 'sticky': False}}

    def action_open_advance_review(self):
        self.ensure_one()
        reviews = self.x_advance_review_ids
        action = {'type': 'ir.actions.act_window', 'res_model': 'ksw.advance.review',
                  'name': _('Days Paid in Advance'), 'view_mode': 'list,form', 'domain': [('id', 'in', reviews.ids)]}
        if len(reviews) == 1:
            action.update(view_mode='form', res_id=reviews.id)
        return action

    # ------------------------------------------------------------------
    # The next month waits for the review
    # ------------------------------------------------------------------
    def _ksw_open_advance_reviews(self):
        """Earlier reviews not settled yet that concern this batch's people."""
        self.ensure_one()
        Review = self.env['ksw.advance.review'].sudo()
        if not self.date_start:
            return Review
        regular = self.sudo().slip_ids.filtered(
            lambda s: s.state != 'cancel' and not s.x_leave_id and not s.x_is_revision)
        return Review.search([('state', '=', 'open'), ('date_to', '<', self.date_start)]).filtered(
            lambda r: r.line_ids.employee_id & regular.employee_id)

    def _ksw_run_check_text(self):
        reviews = self._ksw_open_advance_reviews()
        if reviews:
            return _('Settle %(review)s first: its deductions belong on these payslips. %(who)s',
                     review=reviews[0].name, who=reviews[0].x_waiting_on or '')
        return super()._ksw_run_check_text()

    def _ksw_check_advance_settled(self):
        for run in self:
            reviews = run._ksw_open_advance_reviews()
            if reviews:
                raise UserError(_(
                    '%(review)s is not settled yet, and what it finds is deducted from these payslips. '
                    'Settle it, then export the bank file.\n\n%(who)s',
                    review=reviews[0].name, who=reviews[0].x_waiting_on or ''))


class HrAttendance(models.Model):
    _inherit = 'hr.attendance'

    def _ksw_locked_reason(self):
        """A day paid ahead stays open to corrections until it is settled."""
        reason = super()._ksw_locked_reason()
        if not reason or not self.check_in or not self.employee_id:
            return reason
        day = fields.Datetime.context_timestamp(self, self.check_in).date()
        slips = self.env['hr.payslip'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', '=', 'done'), ('x_advance_from', '!=', False),
            ('date_from', '<=', day), ('date_to', '>=', day)])
        return '' if any(s._ksw_advance_open_on(day) for s in slips) else reason


class KswAttendanceSheet(models.Model):
    _inherit = 'ksw.attendance.sheet'

    @api.model
    def _cron_month_end_confirmation_reminder(self, force=False):
        """A month paid early is chased for its own due day: two days before,
        and on the day. The last day of the month would be too late, and says
        nothing true once the salaries are out."""
        today = fields.Date.context_today(self)
        runs = self.env['hr.payslip.run'].sudo().search([
            ('x_advance_from', '!=', False), ('date_start', '<=', today), ('date_end', '>=', today)])
        if force or not runs:
            return super()._cron_month_end_confirmation_reminder(force=force)
        run = runs.filtered(lambda r: r.state == 'draft').sorted(lambda r: r._ksw_sheets_due())[:1]
        if not run or today not in (run._ksw_sheets_due() - timedelta(days=2), run._ksw_sheets_due()):
            return 0
        return run._ksw_remind_sheets_due()[0]

    def _ksw_advance_slip(self):
        """The payslip that paid this month ahead, while it is not settled."""
        self.ensure_one()
        first, last = self._period_bounds()
        return self.env['hr.payslip'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', 'in', ('draft', 'done')),
            ('x_advance_from', '!=', False), ('x_is_revision', '=', False),
            ('date_from', '<=', last), ('date_to', '>=', first),
        ]).filtered(lambda s: (s.state == 'done' or s.x_bank_exported_date) and s._ksw_advance_is_open())[:1]

    def _reopen_for_change(self, reason):
        """A sheet already paid ahead is not withdrawn when a day changes.

        Withdrawn, it would read as zero attendance and ask the supervisor to
        send a month that is paid. The change is picked up by the review."""
        kept = self.filtered(lambda s: s.state == 'confirmed' and s._ksw_advance_slip())
        if not self.env.context.get('ksw_advance_review'):
            for sheet in kept:
                sheet.sudo().message_post(
                    body=_('%(reason)s. This month is already paid, so the sheet stays sent: the change is '
                           'settled with the days paid in advance.', reason=reason.rstrip('.')),
                    subtype_xmlid='mail.mt_note')
        return super(KswAttendanceSheet, self - kept)._reopen_for_change(reason)
