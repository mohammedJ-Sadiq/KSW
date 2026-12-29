# -*- coding: utf-8 -*-
import uuid

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools.misc import format_date, format_datetime
from odoo.tools.safe_eval import safe_eval

# hr.attendance is written by the system (device download, leave approval,
# weekend / holiday grants, attendance sheets), all through sudo(). A person
# changes it only through the Correct Attendance dialog: a reason, the old
# values kept, never their own attendance, never a paid month (exploit probe,
# Dec 2026: Administrators edited their own days, deleted absences and made
# paid days, with nothing recorded).
ATT_PERSON_WRITABLE = frozenset({'overtime_status', 'validated_overtime_hours'})   # core overtime approval
ATT_BOOKKEEPING = frozenset({
    'message_follower_ids', 'message_ids', 'message_main_attachment_id',
    'activity_ids', 'website_message_ids'})


# One word for the day, the way a timecard shows it (SAP / Oracle exception
# statuses). A single punch (check-in == check-out) is a missing punch, not
# 8 hours of lateness: it is shown as the exception it is.
ATT_DAY_STATUS = [
    ('present', 'Present'),
    ('late', 'Late'),
    ('early', 'Left early'),
    ('late_early', 'Late and left early'),
    ('missing', 'Missing punch'),
    ('absent', 'Absent'),
    ('covered', 'On time off'),
    ('excused', 'Late/early excused'),
    ('rest', 'Rest day (paid)'),
    ('rest_unpaid', 'Rest day (not paid)'),
    ('holiday', 'Public holiday'),
]
ATT_EXCEPTIONS = ('late', 'early', 'late_early', 'missing', 'absent')
# The exceptions a time off request answers. A missing punch is not one: the
# Attendance Administrator corrects the times or deducts it.
ATT_TIME_OFF_STATUSES = ('late', 'early', 'late_early', 'absent')


class HrAttendance(models.Model):
    _inherit = 'hr.attendance'

    # Every correction leaves its trace in the chatter.
    check_in = fields.Datetime(tracking=True)
    check_out = fields.Datetime(tracking=True)
    x_can_correct = fields.Boolean(compute='_compute_can_correct')
    x_leave_count = fields.Integer(string='Time Off', compute='_compute_leave_count')
    x_can_request_time_off = fields.Boolean(compute='_compute_can_request_time_off')
    # A single punch is held, not deducted, until an Attendance Administrator
    # corrects the times or deducts it as recorded (Dec 2026: ~380 single-punch
    # days a month were charged as hours of lateness; SAP and Oracle hold an
    # open exception instead). Confirming the month's payslip closes the ones
    # nobody decided, unpaid-for: payroll never charges an unchecked punch.
    x_missing_decision = fields.Selection([
        ('deduct', 'Deducted as recorded'),
        ('lapsed', 'Paid without deduction'),
    ], string='Missing Punch', copy=False, readonly=True, tracking=True)
    x_is_missing_held = fields.Boolean(
        string='Missing Punch to Decide', compute='_compute_missing_held', store=True, index=True)
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action', search='_search_is_pending_my_action')
    x_day_status = fields.Selection(
        ATT_DAY_STATUS, string='Status', compute='_compute_day_status', store=True, index=True,
        help='Present, late, left early, missing punch, absent, on time off, excused, rest day (paid or not) or public holiday.')
    x_in_label = fields.Char(string='In', compute='_compute_time_labels')
    x_out_label = fields.Char(string='Out', compute='_compute_time_labels')
    x_day_label = fields.Char(string='Day', compute='_compute_time_labels')
    x_is_exception = fields.Boolean(
        string='Needs a Look', compute='_compute_day_status', store=True,
        help='Late, left early, missing punch or absent without time off.')

    @api.depends('check_in', 'check_out', 'employee_id', 'x_day_status')
    @api.depends_context('lang')
    def _compute_time_labels(self):
        """Punch times in the employee's time zone (HH:MM) and the day as words."""
        for att in self:
            tz = att.employee_id.sudo().resource_calendar_id.tz or att.employee_id.sudo().tz or 'UTC'
            shown = att.x_day_status not in ('absent', 'covered', 'rest', 'rest_unpaid', 'holiday')
            fmt = lambda d: format_datetime(self.env, d, tz=tz, dt_format='HH:mm') if d and shown else ''
            att.x_in_label = fmt(att.check_in)
            # A single punch has no out time, missing or check-in only.
            single = att.check_in and att.check_in == att.check_out
            att.x_out_label = '' if single else fmt(att.check_out)
            day = att.date or (att.check_in and att.check_in.date())
            att.x_day_label = format_date(self.env, day, date_format='EEEE d MMM y') if day else ''

    @api.depends('check_in', 'check_out', 'x_is_absent', 'x_is_weekend', 'x_public_holiday_id', 'x_is_covered',
                 'x_net_is_absent', 'x_net_late_minutes', 'x_net_early_leave_minutes', 'x_late_minutes',
                 'x_early_leave_minutes', 'employee_id.x_check_in_only')
    def _compute_day_status(self):
        unpaid_rest = self.filtered('x_is_weekend')._ksw_unpaid_rest_days()
        for att in self:
            late, early = att.x_net_late_minutes > 0, att.x_net_early_leave_minutes > 0
            # Every late or early minute of the day is covered by an approved
            # excuse; a partly excused day keeps the status of what is left.
            fully_excused = bool(att.x_is_covered and not late and not early
                                 and (att.x_late_minutes or att.x_early_leave_minutes))
            if att.x_public_holiday_id:
                status = 'holiday'
            elif att.x_is_weekend:
                status = 'rest_unpaid' if att in unpaid_rest else 'rest'
            elif att.x_is_absent:
                status = 'covered' if (att.x_is_covered or not att.x_net_is_absent) else 'absent'
            elif (att.check_in and att.check_out and att.check_in == att.check_out
                    and not fully_excused and not att.employee_id.sudo().x_check_in_only):
                # A check-in-only employee's day is one punch by design: judged
                # on lateness like anyone else, never a missing punch. Nor is a
                # single punch whose missing time is all excused: nothing is
                # left to correct or deduct (KSWCO request 5488, Dec 2026).
                status = 'missing'
            elif late and early:
                status = 'late_early'
            elif late:
                status = 'late'
            elif early:
                status = 'early'
            else:
                status = 'excused' if fully_excused else 'present'
            att.x_day_status = status
            att.x_is_exception = status in ATT_EXCEPTIONS

    def _ksw_unpaid_rest_days(self):
        """The granted rest days of ``self`` that no payslip pays. The grant only
        looks at the workdays around; payroll knows the rest (KSW_payroll)."""
        return self.browse()

    x_leave_ids = fields.Many2many(
        'hr.leave',
        'hr_leave_attendance_rel',
        'attendance_id',
        'leave_id',
        string='Related Leaves',
    )

    x_public_holiday_id = fields.Many2one(
        'resource.calendar.leaves',
        string='Public Holiday',
        ondelete='set null',
        index='btree_not_null',
        readonly=True,
        help='Set on the full scheduled day written to grant this public '
             'holiday.  Cleared when a real punch lands on that day.',
    )

    x_is_covered = fields.Boolean(
        string='Covered by Time Off',
        compute='_compute_is_covered',
        store=True,
        help="Indicates whether this attendance issue has been covered "
             "by an approved time-off request.",
    )

    # ── Net fields: raw value minus accepted time-off minutes ──

    x_net_late_minutes = fields.Float(
        string='Late Minutes',
        compute='_compute_net_minutes',
        store=True,
        help='Late minutes remaining after deducting approved time-off.',
    )

    x_net_early_leave_minutes = fields.Float(
        string='Early Leave Minutes',
        compute='_compute_net_minutes',
        store=True,
        help='Early leave minutes remaining after deducting approved time-off.',
    )

    x_net_is_absent = fields.Boolean(
        string='Is Absent',
        compute='_compute_net_minutes',
        store=True,
        help='True if the employee is absent and not fully covered by an approved time-off.',
    )

    x_net_worked_hours = fields.Float(
        string='Worked Hours',
        compute='_compute_net_minutes',
        store=True,
        help='Worked hours including time covered by approved time-off.',
    )

    @api.depends('x_leave_ids', 'x_leave_ids.state',
                 'x_leave_ids.holiday_status_id')
    def _compute_is_covered(self):
        for att in self:
            validated = att.x_leave_ids.filtered(
                lambda l: l.state == 'validate')
            # "Covered" means the day is excused *and paid*.  An unpaid leave
            # is linked to the absence too — that is how the day is explained —
            # but it must stay absent so ATTDED deducts it.
            att.x_is_covered = bool(validated._excuses_absence())

    @api.depends(
        'x_late_minutes', 'x_early_leave_minutes', 'x_is_absent', 'worked_hours',
        'employee_id.x_check_in_only',
        'x_leave_ids.state',
        'x_leave_ids.holiday_status_id',
        'x_leave_ids.x_attendance_line_ids.accepted_minutes',
        'x_leave_ids.x_attendance_line_ids.issue_type',
        'x_leave_ids.x_attendance_line_ids.attendance_id',
    )
    def _compute_net_minutes(self):
        for att in self:
            # Sum accepted minutes from approved leaves for this attendance
            accepted_late = 0.0
            accepted_early = 0.0
            absent_covered = False
            covering_leave = None

            approved_leaves = att.x_leave_ids.filtered(
                lambda l: l.state == 'validate'
            )
            # Only a *paid* leave turns an absent day into a worked one.
            excusing_leaves = approved_leaves._excuses_absence()
            for leave in approved_leaves:
                # Check if this leave covers absence
                if (att.x_is_absent and not absent_covered
                        and leave in excusing_leaves):
                    if leave.x_attendance_ids and att.id in leave.x_attendance_ids.ids:
                        absent_covered = True
                        covering_leave = leave

                # Sum accepted minutes per issue type for THIS attendance record
                for line in leave.x_attendance_line_ids:
                    if line.attendance_id.id == att.id:
                        if line.issue_type == 'late':
                            accepted_late += line.accepted_minutes
                        elif line.issue_type == 'early_leave':
                            accepted_early += line.accepted_minutes

            att.x_net_late_minutes = max(0.0, att.x_late_minutes - accepted_late)
            if att.employee_id.x_check_in_only:
                att.x_net_early_leave_minutes = 0.0
            else:
                att.x_net_early_leave_minutes = max(0.0, att.x_early_leave_minutes - accepted_early)
            att.x_net_is_absent = att.x_is_absent and not absent_covered
            # Net worked hours = raw worked hours + accepted time-off hours
            # (never more than was missing: a later punch may show the employee
            # worked part of the excused time).
            total_accepted_hours = (
                min(accepted_late, att.x_late_minutes or 0.0)
                + min(accepted_early, att.x_early_leave_minutes or 0.0)) / 60.0
            # For absent days covered by leave, add full scheduled hours
            absent_covered_hours = 0.0
            if absent_covered and covering_leave:
                check_date = att.check_in.date() if att.check_in else None
                absent_covered_hours = covering_leave._get_daily_work_hours(
                    att.employee_id, check_date
                ) or 8.0
            att.x_net_worked_hours = (att.worked_hours or 0.0) + total_accepted_hours + absent_covered_hours

    @api.constrains('check_in', 'check_out', 'employee_id')
    def _check_validity(self):
        """Absence rows are dated markers, not time slices: exempt them.

        The absence cron stamps check_in == check_out == 00:00 UTC of the
        missed day. A night shift ending after 00:00 UTC (03:00 Riyadh) on
        the evening before still "contains" that instant, so core refused the
        marker with "already checked in" and the cron moved on. The day kept
        no row at all, a leave covering it had nothing to link to, and payroll
        charged it as an unpresented day (KSWCO employee 9909: sick leave on
        20 Oct and 28 Nov 2026, both deducted).
        """
        return super(HrAttendance, self.filtered(
            lambda a: not a.x_is_absent))._check_validity()

    # ------------------------------------------------------------------
    # Who may change attendance
    # ------------------------------------------------------------------
    def _ksw_system_write(self):
        return self.env.su or self.env.context.get('ksw_attendance_system')

    def _ksw_locked_reason(self):
        """Why this row may not change any more ('' when it may). Hook:
        KSW_payroll locks a month whose payslip is paid."""
        self.ensure_one()
        return ''

    def _ksw_change_denial(self, user=None):
        """Why the current user may not correct these rows ('' when they may)."""
        user = user or self.env.user
        if not user.has_group('hr_attendance.group_hr_attendance_manager'):
            return _('Only an Attendance Administrator corrects attendance.')
        for rec in self:
            if rec.employee_id.sudo().user_id == user:
                return _('This is your own attendance: another Attendance Administrator corrects it.')
            locked = rec._ksw_locked_reason()
            if locked:
                return locked
        return ''

    @api.depends_context('uid')
    @api.depends('employee_id', 'check_in')
    def _compute_can_correct(self):
        for rec in self:
            rec.x_can_correct = bool(rec.id) and not rec._ksw_change_denial()

    @api.depends('x_day_status', 'x_missing_decision')
    def _compute_missing_held(self):
        for att in self:
            att.x_is_missing_held = att.x_day_status == 'missing' and not att.x_missing_decision

    @api.model
    def _ksw_pending_domain(self):
        """An Attendance Administrator's step: a held missing punch, never on
        their own attendance."""
        if not self.env.user.has_group('hr_attendance.group_hr_attendance_manager'):
            return Domain.FALSE
        return Domain([('x_is_missing_held', '=', True), ('employee_id.user_id', '!=', self.env.uid)])

    @api.depends_context('uid')
    @api.depends('x_is_missing_held', 'employee_id')
    def _compute_is_pending_my_action(self):
        is_admin = self.env.user.has_group('hr_attendance.group_hr_attendance_manager')
        for att in self:
            att.x_is_pending_my_action = bool(
                is_admin and att.x_is_missing_held and att.employee_id.sudo().user_id != self.env.user)

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._ksw_pending_domain()
        return domain if positive else ~domain

    def action_missing_deduct(self):
        """Deduct held missing punches as recorded (the employee left no second
        punch and was not there to correct it)."""
        held = self.filtered('x_is_missing_held')
        if not held:
            raise UserError(_('None of these days is a missing punch waiting for a decision.'))
        denial = held._ksw_change_denial()
        if denial:
            raise UserError(denial)
        held.sudo().with_context(ksw_attendance_system=True).write({'x_missing_decision': 'deduct'})
        held._recompute_deductions()
        for att in held:
            att.sudo().message_post(body=_('Missing punch deducted as recorded by %(user)s.', user=self.env.user.name),
                                    subtype_xmlid='mail.mt_note')
        return True

    @api.model
    def _ksw_excuse_leave_type(self):
        """The hour-based attendance-issue type (KSWCO: Early/Late Minutes,
        made by hand, so found by its flags rather than an xml id)."""
        return self.env['hr.leave.type'].sudo().search(
            [('is_attendance_issue', '=', True), ('request_unit', '=', 'hour')], limit=1)

    @api.depends_context('uid')
    @api.depends('x_day_status', 'employee_id', 'x_leave_ids.state')
    def _compute_can_request_time_off(self):
        """Late, early or absent with no live request yet, in a month not yet
        paid, and the user may request time off for this employee: the same
        rule as the time off form's employee picker (the employee, their
        manager, a Manager Assistant for them, HR)."""
        candidates = self.filtered(lambda a: a.id and a.x_day_status in ATT_TIME_OFF_STATUSES)
        allowed = set()
        if candidates:
            domain = self.env['hr.leave']._get_employee_domain()
            allowed = set(self.env['hr.employee'].sudo().search(
                Domain(domain) & Domain('id', 'in', candidates.employee_id.ids)).ids)
        for att in self:
            att.x_can_request_time_off = bool(
                att in candidates and att.employee_id.id in allowed
                and not att.sudo().x_leave_ids.filtered(lambda l: l.state not in ('refuse', 'cancel'))
                and not att._ksw_locked_reason())

    def action_request_time_off(self):
        """The Time Off dashboard, its New Time Off dialog opened on this day:
        late or early with the excuse type and this day picked (its minutes
        follow); an absence with the day, the type left to the employee. The
        employee's own dashboard for themselves, the employee's dashboard
        (as from the employee form) for a manager or HR."""
        self.ensure_one()
        if not self.x_can_request_time_off:
            raise UserError(_('A time off request cannot be raised for this day: it is not late, early or '
                              'absent, a request already covers it, its month is paid, or you may not '
                              'request time off for %(employee)s.', employee=self.employee_id.sudo().name))
        employee = self.employee_id
        day = self.date or self.check_in.date()
        defaults = {
            'default_employee_id': employee.id,
            'default_request_date_from': fields.Date.to_string(day),
            'default_request_date_to': fields.Date.to_string(day),
        }
        leave_type = self.x_day_status != 'absent' and self._ksw_excuse_leave_type()
        if leave_type:
            defaults.update(default_holiday_status_id=leave_type.id,
                            default_x_attendance_ids=[(6, 0, self.ids)])
        if employee.sudo().user_id == self.env.user:
            action = self.env['ir.actions.act_window']._for_xml_id('hr_holidays.hr_leave_action_new_request')
        else:
            action = employee.sudo().action_time_off_dashboard()
        context = action.get('context') or {}
        if isinstance(context, str):
            context = safe_eval(context, {'uid': self.env.uid})
        action['context'] = dict(
            context, initial_date=fields.Datetime.to_string(fields.Datetime.to_datetime(day)),
            ksw_new_time_off={'token': '%s-%s' % (self.id, uuid.uuid4().hex), 'defaults': defaults})
        return action

    @api.depends('x_leave_ids')
    def _compute_leave_count(self):
        for att in self:
            att.x_leave_count = len(att.x_leave_ids)

    def action_open_time_off(self):
        """The time off request(s) covering this day."""
        self.ensure_one()
        leaves = self.x_leave_ids
        action = {'type': 'ir.actions.act_window', 'res_model': 'hr.leave', 'name': _('Time Off')}
        if len(leaves) == 1:
            return dict(action, view_mode='form', views=[(False, 'form')], res_id=leaves.id)
        return dict(action, view_mode='list,form', views=[(False, 'list'), (False, 'form')],
                    domain=[('id', 'in', leaves.ids)])

    def _ksw_use_dialog(self):
        return UserError(_(
            'Attendance is recorded by the system. To change it, use Correct Attendance: '
            'it asks for the reason and keeps the old times.'))

    def _ksw_apply_times(self, check_in, check_out):
        """Set new times and recompute what the device download computes
        (worked hours, late / early minutes, absence), then the net columns
        and the deduction. The download's own merge keeps the earliest
        check-in, so a correction cannot reuse it."""
        self.ensure_one()
        emp = self.employee_id
        data = self.env['biometric.schedule.helper'].calculate_worked_time(check_in, check_out, emp)
        late, early = data['late_minutes'], data['early_leave_minutes']
        if emp.resource_calendar_id.x_skip_attendance_issues:
            late = early = 0.0
        self.sudo().with_context(ksw_attendance_system=True).write({
            'check_in': check_in, 'check_out': check_out,
            'worked_hours': data['worked_hours'],
            'x_late_minutes': late, 'x_early_leave_minutes': early,
            'overtime_hours': data.get('overtime_hours', 0.0),
            'x_is_absent': data.get('is_absent', False),
            'x_public_holiday_id': False,
        })
        self._recompute_deductions()

    def _ksw_summary(self):
        """'07:58 → 16:00 · late 0 · early 0 · deduction 0.00' in the reader's time zone."""
        self.ensure_one()
        rec = self.sudo()
        if rec.x_is_absent:
            times = _('absent')
        else:
            fmt = lambda d: format_datetime(self.env, d, tz=rec.employee_id.tz, dt_format='HH:mm') if d else '—'
            times = '%s → %s' % (fmt(rec.check_in), fmt(rec.check_out))
        ded = getattr(rec, 'x_deduction_amount', 0.0) or 0.0
        return _('%(times)s · late %(late)s min · early %(early)s min · deduction %(ded)s',
                 times=times, late=int(rec.x_net_late_minutes or 0), early=int(rec.x_net_early_leave_minutes or 0),
                 ded='{:,.2f}'.format(ded))

    def write(self, vals):
        if not self._ksw_system_write():
            business = set(vals) - ATT_BOOKKEEPING
            if business - ATT_PERSON_WRITABLE:
                raise self._ksw_use_dialog()
            if business:   # approving overtime: not on your own day, not in a paid month
                for rec in self:
                    if rec.employee_id.sudo().user_id == self.env.user:
                        raise UserError(_('This is your own attendance: another Attendance Administrator approves it.'))
                    locked = rec._ksw_locked_reason()
                    if locked:
                        raise UserError(locked)
        return self._ksw_write(vals)

    def unlink(self):
        if not self._ksw_system_write():
            raise self._ksw_use_dialog()
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        if not self._ksw_system_write():
            raise self._ksw_use_dialog()
        records = super().create(vals_list)
        absent_new = records.filtered(lambda a: a.x_is_absent and a.check_in and a.employee_id)
        if absent_new:
            absent_new._auto_link_regular_leave_coverage()
        real_new = records.filtered(
            lambda a: a.check_in and a.employee_id and not a.x_is_absent)
        if real_new:
            real_new._relink_attendance_issue_lines()
            real_new._notify_worked_day_leaves()
        return records

    def _ksw_write(self, vals):
        res = super().write(vals)
        if {'check_in', 'check_out', 'x_is_absent'} & set(vals):
            self._notify_worked_day_leaves()
        return res

    def _notify_worked_day_leaves(self):
        """A full-day time off filed before the day, then a punch came in.

        Creating such a request on a day already worked is refused
        (hr.leave._check_not_on_worked_day); this is the other order. The
        employee is told on the request, once per punch.
        """
        Leave = self.env['hr.leave'].sudo()
        for att in self.filtered(lambda a: a.employee_id and a.check_in and a.check_out):
            day = Leave._ksw_local_date(att.employee_id, att.check_in)
            leaves = Leave.search([
                ('employee_id', '=', att.employee_id.id),
                ('state', 'not in', ['cancel', 'refuse']),
                ('request_date_from', '<=', day),
                ('request_date_to', '>=', day),
            ])
            for leave, punches in leaves._worked_day_attendances().items():
                if att in punches:
                    leave._notify_worked_day(att)

    def _relink_attendance_issue_lines(self):
        """Re-attach orphaned late/early-leave excuse lines to a re-downloaded punch.

        Deleting hr.attendance to clear-and-redownload a period cascades the
        hr_leave_attendance_rel row (an ordinary m2m junction, always
        ON DELETE CASCADE), and only sets hr.leave.attendance.line.attendance_id
        to NULL (see that model: ondelete='set null') so the accepted_minutes
        an HR user already approved is not destroyed along with it. The
        re-downloaded punch gets a brand-new id, so without this nothing
        re-attaches the still-validated leave to it — the excuse silently
        stops applying and its deduction reappears. Matched on employee + the
        line's stored `date` (survives the cascade because it's set by a raw
        DB-level FK action, not an ORM write, so the compute never re-runs).
        """
        Line = self.env['hr.leave.attendance.line'].sudo()
        for att in self:
            orphans = Line.search([
                ('attendance_id', '=', False),
                ('date', '=', att.check_in.date()),
                ('leave_id.employee_id', '=', att.employee_id.id),
                ('leave_id.state', '=', 'validate'),
            ])
            if not orphans:
                continue
            orphans.write({'attendance_id': att.id})
            orphans.leave_id.sudo().write({'x_attendance_ids': [(4, att.id)]})

    def _auto_link_regular_leave_coverage(self):
        """Link new absence records to any validated regular leave already covering the date.

        Called from create() so that biometric-sync absences that arrive while
        a regular leave (sick, business trip, etc.) is already approved get
        their x_leave_ids populated immediately — without waiting for the user
        to manually re-open the leave form.

        Absence check_in is at midnight UTC; leave.date_from is work-start UTC.
        We compare by expanding leave bounds to full UTC days.
        """
        HrLeave = self.env['hr.leave'].sudo()
        from datetime import timedelta

        emp_atts = {}
        for att in self:
            emp_atts.setdefault(att.employee_id.id, []).append(att)

        for emp_id, atts in emp_atts.items():
            check_ins = [a.check_in for a in atts]
            max_ci = max(check_ins).replace(hour=23, minute=59, second=59)
            min_ci = min(check_ins).replace(hour=0, minute=0, second=0)
            leaves = HrLeave.search([
                ('employee_id', '=', emp_id),
                ('state', '=', 'validate'),
                ('holiday_status_id.is_attendance_issue', '=', False),
                ('date_from', '<=', max_ci),
                ('date_to', '>=', min_ci),
            ])
            if not leaves:
                continue
            for att in atts:
                att_sod = att.check_in.replace(hour=0, minute=0, second=0)
                att_eod = att.check_in.replace(hour=23, minute=59, second=59)
                covering = leaves.filtered(
                    lambda l: l.date_from <= att_eod and l.date_to >= att_sod
                )
                if covering:
                    covering[0].with_context(tracking_disable=True).write({
                        'x_attendance_ids': [(4, att.id)]
                    })

    def _recompute_deductions(self):
        """Force-recompute coverage and net-minute fields on these records.

        Called explicitly after leave approval / refusal / reset-to-draft so
        that x_deduction_amount (defined in KSW_payroll) is guaranteed to be
        current in the DB before the next payslip run.

        The standard ORM trigger chain (x_leave_ids.state →
        _compute_net_minutes) is registered correctly but can be deferred past
        the transaction that generates a payslip — particularly when the leave
        state is written through complex multi-step approval chains.  This
        explicit call provides a synchronous guarantee inside the same
        transaction as the state change.

        sudo() is required: the approving user (DM, HR Manager) typically lacks
        "Attendances/Administrator" write access, but updating these stored
        computed fields is an internal system operation — auth is already
        enforced at the leave-approval level before this method is called.
        """
        if not self:
            return
        sudo_self = self.sudo()
        sudo_self._compute_is_covered()
        sudo_self._compute_net_minutes()
        # Notify the ORM that these stored fields changed so that downstream
        # fields (x_deduction_amount in KSW_payroll) are queued and flushed
        # to the DB within this same transaction.
        sudo_self.modified([
            'x_is_covered',
            'x_net_late_minutes',
            'x_net_early_leave_minutes',
            'x_net_is_absent',
            'x_net_worked_hours',
        ])

    def _compute_display_name(self):
        for rec in self:
            date_str = rec.check_in.strftime('%Y-%m-%d') if rec.check_in else 'No Date'
            issues = []
            details = []

            if rec.x_public_holiday_id:
                issues.append(f'Public Holiday ({rec.x_public_holiday_id.name})')
            elif rec.x_net_is_absent:
                issues.append('Absent')
                details.append('Full Day')
            elif rec.x_is_absent and not rec.x_net_is_absent:
                issues.append('Absent (Covered)')
                details.append('Full Day')
            elif rec.x_day_status == 'missing':
                # The row an Attendance Administrator opens from "Missing
                # punches to decide" must not be titled "No Issue".
                issues.append('Missing Punch')

            if rec.x_late_minutes > 0:
                if rec.x_net_late_minutes > 0:
                    issues.append('Late')
                    details.append(f'{rec.x_net_late_minutes:.0f}/{rec.x_late_minutes:.0f} min')
                else:
                    issues.append('Late (Covered)')
                    details.append(f'0/{rec.x_late_minutes:.0f} min')

            if rec.x_early_leave_minutes > 0:
                if rec.x_net_early_leave_minutes > 0:
                    issues.append('Early Leave')
                    details.append(f'{rec.x_net_early_leave_minutes:.0f}/{rec.x_early_leave_minutes:.0f} min')
                else:
                    issues.append('Early Leave (Covered)')
                    details.append(f'0/{rec.x_early_leave_minutes:.0f} min')

            issue_str = ', '.join(issues) if issues else 'No Issue'
            detail_str = ', '.join(details) if details else ''

            rec.display_name = f"{date_str} - {issue_str} - {detail_str}" if detail_str else f"{date_str} - {issue_str}"
