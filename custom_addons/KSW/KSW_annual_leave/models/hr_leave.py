import calendar as _cal
import re
from datetime import timedelta

from lxml import etree
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import float_round
from odoo.tools.misc import format_date
from odoo.osv import expression as odoo_expr
from odoo.addons.KSW_form_guide import at_field

# Reversing a finalised request (refuse / back to approval / reset to draft /
# cancel / delete) is reserved for this group alone — see
# HrLeave._check_final_reversal_rights.
SETTINGS_ADMIN_GROUP = 'base.group_system'

# Each step's stamp, written by that step's button and cleared by a return
# (exploit probe, Dec 2026: HR at its step forged the GM's stamp and jumped
# the request to GM final).
LEAVE_STEP_STAMPS = frozenset({
    'x_dm_approved_by', 'x_dm_approved_date', 'x_hr_approved_by', 'x_hr_approved_date',
    'x_gm_initial_approved_by', 'x_gm_initial_approved_date', 'x_acc_approved_by', 'x_acc_approved_date',
    'x_gm_final_approved_by', 'x_gm_final_approved_date', 'x_employee_signed_by', 'x_employee_signed_date',
})
# What the request asks for. Past the manager's step only the decider (the
# department GM, at his step) changes it; HR and Accounting return it with a
# note (same rule as loans, Design Principles 7).
LEAVE_REQUEST_TERMS = frozenset({
    'employee_id', 'holiday_status_id', 'request_date_from', 'request_date_to', 'date_from', 'date_to',
    'request_unit_half', 'request_unit_hours', 'request_date_from_period', 'request_hour_from', 'request_hour_to',
})

# Set only by the chain's own methods. An object, not True: a client can put any
# JSON value in the context over RPC (call_kw applies it as sent), never this.
LEAVE_STEP = object()

ANNUAL_MULTI_STATES = [
    ('pending_dm', 'Pending DM Approval'),
    ('pending_hr', 'Pending HR Approval'),
    ('pending_gm_initial', 'Pending GM Initial'),
    ('pending_acc', 'Pending Accounting'),
    ('pending_gm_final', 'Pending GM Final'),
    ('pending_employee_signature', 'Approved, Form to File'),
    ('approved', 'Approved'),
]


class HrLeave(models.Model):
    _inherit = ['hr.leave', 'ksw.unit.steps.mixin']

    # ------------------------------------------------------------------
    # Employee picker domain
    # ------------------------------------------------------------------
    # Odoo's stock `_get_employee_domain` (hr_holidays/models/hr_leave.py)
    # restricts non-Officer users to `user_id == uid OR leave_manager_id
    # == uid`. KSW Leaves uses the `hr.employee.parent_id` chain
    # (matching KSW_deduction) traversed recursively via `child_of`.
    #
    # IMPORTANT: the picker scope follows the **Create** tier only —
    # not the union of all four CRUD tiers. The picker's job is to
    # answer "for whom can the user submit a new leave?". View tier
    # widens visibility of existing leaves but does NOT widen the
    # creation scope, and showing employees the user can SEE but not
    # CREATE for in the picker would let them pick a subordinate and
    # then hit a "create access denied" wall on save. Driving the
    # picker by the Create tier keeps the four privileges orthogonal
    # AND keeps the UX honest:
    #   * Create=Officer  -> all employees
    #   * Create=Supervisor -> own + parent_id descendants
    #   * Create=Self    -> own only
    #
    # The Manager Assistant delegation is ADDITIVE on top of whichever
    # tier the user holds, because an assistant very often has a tier of
    # their own as well. It is also a Create tier — the assistant may
    # file for the delegated team — so the invariant above still holds.
    #
    # NOTE this method is a security boundary, not just UX: an assistant
    # with no hr.employee ACL row has their queries answered by
    # hr.employee.public, whose only rule is multi-company. So this
    # domain is the only thing restricting the picker. The create record
    # rule in security.xml is the backstop; the two must always be
    # changed together.
    def _get_employee_domain(self):
        domain = [
            ('active', '=', True),
            ('company_id', 'in', self.env.companies.ids),
        ]
        user = self.env.user
        if user.has_group('KSW_annual_leave.group_leave_officer'):
            return domain
        if user.has_group('KSW_annual_leave.group_leave_supervisor'):
            # `child_of` on hr.employee traverses _parent_name (= parent_id)
            # and includes the anchor itself, so this returns the user's
            # own employee record + every descendant in the org chart.
            scope = [
                '|',
                ('user_id', '=', user.id),
                ('id', 'child_of', user.employee_ids.ids),
            ]
        else:
            scope = [('user_id', '=', user.id)]
        # Direct reports of every manager who nominated this user as their
        # assistant. Empty list (the undelegated case) leaves scope alone.
        manager_ids = user._ksw_assisted_manager_ids()
        if manager_ids:
            scope = odoo_expr.OR([scope, [
                '|',
                ('parent_id.user_id', 'in', manager_ids),
                ('leave_manager_id', 'in', manager_ids),
            ]])
        return domain + scope

    def _check_assistant_employee_scope(self, employee):
        """Block a Manager Assistant from targeting an employee outside
        their delegation.

        Record rules are evaluated on the PRE-write values only (there is
        no post-write re-check in BaseModel.write), so the scope-gated
        write rule cannot by itself stop an assistant re-pointing an
        in-scope request at an out-of-scope employee. Reusing
        `_get_employee_domain()` keeps this guard and the picker
        provably identical.

        Also called from create() so the assistant gets a readable
        UserError instead of a bare AccessError.
        """
        user = self.env.user
        if self.env.su:
            return
        if not user.has_group('KSW_base_security.group_manager_assistant'):
            return
        if user.has_group('KSW_annual_leave.group_leave_officer'):
            return
        if not employee:
            return
        allowed = self.env['hr.employee'].sudo().search_count(
            self._get_employee_domain() + [('id', '=', employee.id)])
        if not allowed:
            raise UserError(_(
                'You may only prepare requests for the direct reports of '
                'the managers you assist.'))

    # ------------------------------------------------------------------
    # Override `validation_type` to be readonly to prevent propagating
    # writes back to hr.leave.type. The upstream definition declares it
    # `related='holiday_status_id.leave_validation_type', readonly=False`,
    # which causes the form's save payload to write the value back to
    # the related type record. Because hr.leave.type only allows write
    # to the Administrator group (`hr_holidays.group_hr_holidays_manager`),
    # any non-admin user submitting a leave hits an AccessError on the
    # type record even though they aren't actually trying to change the
    # validation policy. Making this field readonly here breaks that
    # propagation while keeping the value accessible everywhere it is
    # only **read** in core code (e.g. _action_validate, activity_update).
    # ------------------------------------------------------------------
    validation_type = fields.Selection(
        related='holiday_status_id.leave_validation_type',
        readonly=True,
    )



    # ------------------------------------------------------------------
    # Annual-leave duration: calendar days (including weekends/holidays)
    # per Saudi labor law.  Only applies to leave types flagged with
    # is_annual_leave = True.
    # ------------------------------------------------------------------

    def _is_annual_leave(self, leave):
        """Check if the leave type is flagged as annual leave."""
        return (
            leave.holiday_status_id
            and leave.holiday_status_id.is_annual_leave
        )

    def _settles_annual_balance(self):
        """Leaves in ``self`` that are paid out of the annual leave balance.

        Their end (or confirmed return) is a legitimate accrual restart
        point: taking them consumes the entitlement. Read by
        ``ksw.annual.leave._check_opening_reset_is_a_settlement``.
        """
        return self.filtered(self._is_annual_leave)

    def _blocks_annual_reset(self):
        """Leaves in ``self`` that must NEVER be used as a restart point.

        Empty here: this module knows no leave type that gets mistaken for a
        settlement. KSW_unpaid_leave adds the unpaid ones — an unpaid leave
        pays the employee nothing, so it cannot have consumed a balance.

        Kept separate from ``_settles_annual_balance`` on purpose: most leave
        types (a missed punch, an early-leave excuse) are neither, and a
        restart date that merely lands on one of those days is nobody's
        business to block.
        """
        return self.browse()

    def _is_annual_multi(self, leave):
        """Check if the leave type uses multi-step approval."""
        return (
            leave.holiday_status_id
            and leave.holiday_status_id.leave_validation_type == 'annual_multi'
        )

    # Validation types whose approval progress lives in
    # ``x_annual_approval_state`` rather than in the stock ``state`` field.
    # This module only owns 'annual_multi'; sibling chain modules extend the
    # set through _multi_step_validation_types() so KSW_annual_leave never
    # has to name a validation type it doesn't own.
    _KSW_MULTI_STEP_TYPES = frozenset({'annual_multi'})

    def _multi_step_validation_types(self):
        """Return the leave_validation_type values driven by the KSW chain."""
        return set(self._KSW_MULTI_STEP_TYPES)

    def _uses_multi_step_chain(self, leave):
        """True when this leave's type is driven by x_annual_approval_state."""
        return bool(
            leave.holiday_status_id
            and leave.holiday_status_id.leave_validation_type
            in self._multi_step_validation_types()
        )

    # Two kinds of request reach HR (Dec 2026): a vacation (annual, unpaid,
    # extension, end of service: the multi-step chain, where HR checks the
    # penalty and the iqama renewal) and every other time off (sick, excuses,
    # business trips: one HR approval). The HR Manager approved vacations
    # like the others from one list (KSWCO: 23 HR reviews, no figure ever
    # entered), so Home, the lists and the filters keep them apart.
    x_request_kind = fields.Selection(
        [('vacation', 'Vacation'), ('time_off', 'Other Time Off')],
        string='Kind', compute='_compute_request_kind', store=True, index=True)

    @api.depends('holiday_status_id', 'holiday_status_id.leave_validation_type')
    def _compute_request_kind(self):
        # The type, not x_annual_approval_state: 29 older chain-type requests
        # on KSWCO carry no chain state.
        for leave in self:
            leave.x_request_kind = ('vacation' if self._uses_multi_step_chain(leave)
                                    else 'time_off')

    # The chain's status values and the business unit step behind each (Dec
    # 2026): a unit may switch off the manager's and the GM's first approval.
    _KSW_UNIT_CHAIN = [
        ('pending_dm', 'manager'), ('pending_hr', 'hr'), ('pending_gm_initial', 'gm'),
        ('pending_acc', 'acc'), ('pending_gm_final', 'gm_final'),
        ('pending_employee_signature', 'file'), ('approved', False),
    ]

    def _ksw_chain_process(self):
        """The business unit process of this request's chain."""
        return 'annual_leave'

    def _ksw_unit_chain(self):
        if self._uses_multi_step_chain(self):
            return self._ksw_chain_process(), self._KSW_UNIT_CHAIN
        return super()._ksw_unit_chain()

    def _annual_cal_days(self, leave):
        """Return (days, hours) using calendar-day counting for annual leave."""
        if leave.request_date_from and leave.request_date_to:
            cal_days = (leave.request_date_to - leave.request_date_from).days + 1
            daily_hours = (
                self._get_daily_work_hours(leave.employee_id)
                if leave.employee_id else 8.0
            )
            return (cal_days, cal_days * daily_hours)
        return (0, 0)

    def _get_remaining_balance(self, leave, as_of_date=None):
        """Get the remaining annual leave balance for an employee.

        When as_of_date is supplied, accrual is computed up to that date
        instead of today — used for EOS and full-clearance payslips to
        pin the vacation balance to the leave's request_date_from so that
        recomputing on a later day doesn't change the payout figure.
        """
        if not leave.employee_id or not leave.holiday_status_id:
            return 0.0
        ksw_rec = self.env['ksw.annual.leave'].sudo().search([
            ('employee_id', '=', leave.employee_id.id),
        ], limit=1)
        if not ksw_rec:
            return 0.0
        # Available to THIS request: what the other approved annual leaves
        # take, never this one. So an approved request reads the same
        # balance it was split from, with no add-back, whether or not
        # Odoo already counts it (see ksw.annual.leave._annual_days_taken).
        taken = ksw_rec._annual_days_taken(exclude_leave_ids=leave._origin.ids)
        if as_of_date:
            accrued = ksw_rec._compute_accrued_as_of(as_of_date)
            return max(round(accrued - taken, 4), 0.0)
        return round(ksw_rec.total_accrued_days - taken, 4)

    # ------------------------------------------------------------------
    # View helper fields (stored for reliable invisible expressions)
    # ------------------------------------------------------------------

    x_is_annual_leave_type = fields.Boolean(
        string='Is Annual Leave Type',
        related='holiday_status_id.is_annual_leave',
        store=True,
        help='Stored related field for reliable use in view invisible expressions.',
    )
    x_exceeds_annual_balance = fields.Boolean(
        string='Exceeds Annual Balance',
        default=False, store=True, copy=False,
        help='True when the requested calendar days exceed the '
             'remaining annual leave balance.  Set by _compute_duration.',
    )
    x_balance_at_request = fields.Float(
        string='Balance at Request',
        compute='_compute_balance_at_request',
        digits=(10, 2),
        help='Annual leave balance available when this request was made: '
             'the figure its annual / unpaid split was made from.',
    )
    # What the split was made from, kept as it was: "when requested" is a
    # fact, not today's balance (leave 5436 read 48.19 for a 24.62 balance).
    # Set on create and when the dates or the options change before approval.
    x_balance_snapshot = fields.Float(
        string='Balance When Requested', digits=(10, 4),
        copy=False, readonly=True)

    def _shows_annual_balance(self, leave):
        """True when the balance panel is meaningful for this leave.

        An annual request is judged against the balance it consumes.
        KSW_eos_leave widens this to EOS requests, which consume no balance
        but settle all of it in cash on the terminal payslip — so the figure
        is what the approver is actually signing off on.
        """
        return self._is_annual_leave(leave)

    def _ksw_first_day_away(self):
        """First day the employee is no longer at work: salary, attendance and
        service run up to the day before. The request's own first day, except
        an end of service, whose date is the last day worked (KSW_eos_leave)."""
        self.ensure_one()
        return self.request_date_from

    def _balance_panel_as_of(self, leave):
        """Date the panel's balance figure is accrued up to (None = today).

        An ordinary request is judged on today's accrual. KSW_eos_leave pins
        it to the last working day so the panel shows the same figure
        ``_build_vacation_input_lines`` settles as VACATION_BAL, rather than
        drifting upward every day the request sits in the chain.
        """
        return None

    @api.depends('employee_id', 'holiday_status_id', 'state', 'number_of_days',
                 'request_date_from', 'x_balance_snapshot')
    def _compute_balance_at_request(self):
        for leave in self:
            if not leave.employee_id or not self._shows_annual_balance(leave):
                leave.x_balance_at_request = 0.0
                continue
            if leave.x_balance_snapshot and self._is_annual_leave(leave):
                leave.x_balance_at_request = leave.x_balance_snapshot
                continue
            # No snapshot (older requests, EOS): the balance available to
            # this request, which already leaves the request itself out.
            leave.x_balance_at_request = self._get_remaining_balance(
                leave, self._balance_panel_as_of(leave))

    _BALANCE_SNAPSHOT_KEYS = frozenset({
        'employee_id', 'holiday_status_id',
        'request_date_from', 'request_date_to', 'date_from', 'date_to',
        'x_excess_days_accepted', 'x_is_full_clearance',
        'x_is_custom_consumption', 'x_custom_consumption_days',
    })

    def _stamp_balance_snapshot(self):
        """Keep the balance the split is made from, while it can still
        change (before approval); an approved request keeps its figure."""
        for leave in self:
            if leave.state == 'validate' or not self._is_annual_leave(leave):
                continue
            leave.sudo().write({
                'x_balance_snapshot': self._get_remaining_balance(leave)})

    # ------------------------------------------------------------------
    # Requested calendar days (as opposed to the balance-paid duration)
    # ------------------------------------------------------------------
    # `number_of_days` — and therefore the core `duration_display` shown in
    # parentheses next to the picked dates — carries the duration Odoo
    # deducts from the allocation.  For combined leaves that is only the
    # annual portion and for full-clearance leaves only the balance
    # consumed, so a reviewer sees the same figure twice (next to the dates
    # AND as "Balance at Request") and cannot tell how long the employee
    # actually asked to be away.  These two fields always report the full
    # requested span.
    # ------------------------------------------------------------------

    x_requested_days = fields.Float(
        string='Total Days Requested',
        compute='_compute_requested_days',
        digits=(10, 2),
        help='Total calendar days covered by the request dates, whether or '
             'not the annual leave balance pays for all of them.  On '
             'combined and full-clearance leaves this is larger than the '
             'duration deducted from the allocation.',
    )
    x_requested_days_display = fields.Char(
        string='Requested',
        compute='_compute_requested_days',
        help='Human-readable form of Total Days Requested, used next to the '
             'request dates in place of the core Requested duration.',
    )

    @api.depends('holiday_status_id', 'request_date_from', 'request_date_to', 'employee_id')
    def _compute_duration_display(self):
        """Lists and cards read duration_display: on an annual leave it says how
        long the employee is away ("13 days"), never the balance it draws
        ("0.81 days" for a 13-day vacation with a short balance). The balance
        figures stay on the request's balance card."""
        super()._compute_duration_display()
        for leave in self.filtered(self._is_annual_leave):
            cal_days, _hours = self._annual_cal_days(leave)
            if cal_days:
                leave.duration_display = '%g %s' % (float_round(cal_days, precision_digits=2), _('days'))

    @api.depends('holiday_status_id', 'request_date_from', 'request_date_to',
                 'employee_id', 'duration_display')
    def _compute_requested_days(self):
        for leave in self:
            if not self._is_annual_leave(leave):
                # Non-annual leaves keep the core figure verbatim.
                leave.x_requested_days = 0.0
                leave.x_requested_days_display = leave.duration_display
                continue
            cal_days, _hours = self._annual_cal_days(leave)
            leave.x_requested_days = cal_days
            leave.x_requested_days_display = '%g %s' % (
                float_round(cal_days, precision_digits=2), _('days'))

    # ------------------------------------------------------------------
    # Service reference dates (shown next to the balance from step 1)
    # ------------------------------------------------------------------

    x_joining_date = fields.Date(
        string='Joining Date',
        compute='_compute_service_reference_dates',
        help='The employee joining date — the earliest contract start date '
             'across all of the employee versions.',
    )
    x_last_return_date = fields.Date(
        string='Last Return Date',
        compute='_compute_service_reference_dates',
        help='Return date of the employee most recent annual vacation whose '
             'return was confirmed.  When there is no previous confirmed '
             'return, the annual-leave effective start date is shown instead '
             '(the opening reset date if one is set, otherwise the joining '
             'date).',
    )

    def _get_ksw_annual_rec(self, employee):
        """Return the employee's ksw.annual.leave record — sudo, may be empty.

        sudo() because `ksw.annual.leave` only grants read to the KSW Leaves
        tier groups (self / supervisor / cascading / officer) and write to
        officers alone; `group_annual_leave_hr` has no ACL row at all.  Every
        balance figure surfaced on the leave form must therefore be read with
        elevated rights and exposed through ungated computed fields.
        """
        if not employee:
            return self.env['ksw.annual.leave']
        return self.env['ksw.annual.leave'].sudo().search(
            [('employee_id', '=', employee.id)], limit=1)

    @api.depends('employee_id')
    def _compute_service_reference_dates(self):
        # sudo(): hr.version.contract_date_start is gated behind
        # hr.group_hr_manager, and the panel must be readable by the
        # requesting employee from the moment the request is created.
        Leave = self.env['hr.leave'].sudo()
        for leave in self:
            leave.x_joining_date = False
            leave.x_last_return_date = False
            employee = leave.employee_id
            if not employee:
                continue

            ksw_rec = self._get_ksw_annual_rec(employee)

            joining = ksw_rec.joining_date if ksw_rec else False
            if not joining:
                starts = employee.sudo().version_ids.filtered(
                    'contract_date_start'
                ).mapped('contract_date_start')
                joining = min(starts) if starts else False
            leave.x_joining_date = joining

            domain = [
                ('employee_id', '=', employee.id),
                ('holiday_status_id.is_annual_leave', '=', True),
                ('x_return_state', '=', 'hr_confirmed'),
                ('x_return_date', '!=', False),
            ]
            # _origin.id is 0 for a record still being created in the form.
            if leave._origin.id:
                domain.append(('id', '!=', leave._origin.id))
            previous = Leave.search(
                domain, order='x_return_date desc', limit=1)

            leave.x_last_return_date = (
                previous.x_return_date
                or (ksw_rec.x_effective_start_date if ksw_rec else False)
                or joining
            )

    # ------------------------------------------------------------------
    # Balance calculation breakdown (audit panel)
    # ------------------------------------------------------------------
    # Mirrors the derivation held on `ksw.annual.leave` so a reviewer can
    # audit the balance without leaving the request.  All read-only.
    #
    # NOTE none of these carry a model-level `groups=`.  The tab has no
    # `groups=` either, and its elements reference these fields in
    # `invisible=` expressions — a model gate would drop them from
    # `fields_get()` for outside users and crash the form with the OWL
    # "field is undefined" error (Odoo 19 pitfall #31).  The protection is
    # the `sudo()` inside `_get_ksw_annual_rec`, matching the approach used
    # for `x_gross_salary` on `ksw.deduction`.
    # ------------------------------------------------------------------

    x_bal_opening_reset_date = fields.Date(
        string='Opening Reset Date',
        compute='_compute_balance_breakdown',
        help='Go-live baseline. When set, accrual is counted from this date '
             'instead of the joining date.',
    )
    x_bal_effective_start_date = fields.Date(
        string='Effective Start Date',
        compute='_compute_balance_breakdown',
        help='The date accrual actually starts from — the opening reset date '
             'when one is set, otherwise the joining date.',
    )
    x_bal_daily_rate = fields.Float(
        string='Daily Accrual Rate', digits=(10, 6),
        compute='_compute_balance_breakdown',
        help='21/365 for the first five years of service, 30/365 after that '
             '(Saudi Labour Law Art. 109).',
    )
    x_bal_accrued_since_start = fields.Float(
        string='Accrued since Effective Start', digits=(10, 4),
        compute='_compute_balance_breakdown',
        help='Days earned by daily accrual since the effective start date, '
             'excluding any manual opening adjustment.',
    )
    x_bal_opening_extra_days = fields.Float(
        string='Opening Extra Days', digits=(10, 4),
        compute='_compute_balance_breakdown',
        help='One-time manual adjustment applied at the opening reset date '
             '(carry-over from a prior system, or a negative correction).',
    )
    x_bal_total_accrued = fields.Float(
        string='Total Accrued', digits=(10, 4),
        compute='_compute_balance_breakdown',
        help='Accrued since effective start plus the opening extra days. '
             'Gross entitlement — leaves taken are not deducted here.',
    )
    x_bal_leaves_taken = fields.Float(
        string='Leaves Taken', digits=(10, 4),
        compute='_compute_balance_breakdown',
        help='Approved annual leave days already consumed, from the linked '
             'allocation.',
    )
    x_bal_remaining = fields.Float(
        string='Remaining Balance', digits=(10, 4),
        compute='_compute_balance_breakdown',
        help='Total accrued minus leaves taken.',
    )
    x_can_open_balance_record = fields.Boolean(
        string='Can Open Balance Record',
        compute='_compute_balance_breakdown',
        help='True when the current user may read the underlying annual '
             'leave balance record.',
    )
    x_can_refresh_balance = fields.Boolean(
        string='Can Refresh Balance',
        compute='_compute_balance_breakdown',
        help='True for HR approvers and Leave Officers, who may re-run the '
             'accrual for this employee.',
    )

    @api.depends_context('uid')
    @api.depends('employee_id')
    def _compute_balance_breakdown(self):
        may_refresh = self.env.su or (
            self.env.user.has_group('KSW_annual_leave.group_leave_officer')
            or self.env.user.has_group('KSW_annual_leave.group_annual_leave_hr')
        )
        for leave in self:
            ksw_rec = self._get_ksw_annual_rec(leave.employee_id)

            leave.x_can_refresh_balance = bool(may_refresh and ksw_rec)
            # has_access() answers with the *real* user's rights even though
            # ksw_rec itself was fetched sudo, so the jump button is hidden
            # rather than raising AccessError when it is clicked.
            leave.x_can_open_balance_record = bool(
                ksw_rec
                and ksw_rec.with_user(self.env.user).has_access('read')
            )

            if not ksw_rec:
                leave.x_bal_opening_reset_date = False
                leave.x_bal_effective_start_date = False
                leave.x_bal_daily_rate = 0.0
                leave.x_bal_accrued_since_start = 0.0
                leave.x_bal_opening_extra_days = 0.0
                leave.x_bal_total_accrued = 0.0
                leave.x_bal_leaves_taken = 0.0
                leave.x_bal_remaining = 0.0
                continue

            extra = ksw_rec.x_opening_extra_days or 0.0
            total = ksw_rec.total_accrued_days or 0.0

            leave.x_bal_opening_reset_date = ksw_rec.x_opening_reset_date
            leave.x_bal_effective_start_date = ksw_rec.x_effective_start_date
            leave.x_bal_daily_rate = ksw_rec.daily_rate
            # total_accrued_days already folds the opening extra days in
            # (see ksw.annual.leave._compute_leave_data), so the pure
            # accrual component has to be derived by subtraction.
            leave.x_bal_accrued_since_start = round(total - extra, 4)
            leave.x_bal_opening_extra_days = extra
            leave.x_bal_total_accrued = total
            leave.x_bal_leaves_taken = ksw_rec.leaves_taken
            leave.x_bal_remaining = ksw_rec.remaining_balance

    def action_open_balance_record(self):
        """Open the employee's ksw.annual.leave record for review."""
        self.ensure_one()
        ksw_rec = self._get_ksw_annual_rec(self.employee_id)
        if not ksw_rec:
            raise UserError(
                'No annual leave balance record exists for %s yet.'
                % (self.employee_id.name or 'this employee'))
        if not ksw_rec.with_user(self.env.user).has_access('read'):
            raise UserError(
                'You are not allowed to open the annual leave balance '
                'record of %s.' % self.employee_id.name)
        return {
            'type': 'ir.actions.act_window',
            'name': 'Annual Leave Balance',
            'res_model': 'ksw.annual.leave',
            'view_mode': 'form',
            'res_id': ksw_rec.id,
            'target': 'current',
        }

    def action_refresh_annual_balance(self):
        """Re-run the accrual for this employee and reload the form.

        Useful when a contract date or wage was corrected after the request
        was filed, leaving the displayed balance stale.
        """
        self.ensure_one()
        if not self.env.su and not (
            self.env.user.has_group('KSW_annual_leave.group_leave_officer')
            or self.env.user.has_group('KSW_annual_leave.group_annual_leave_hr')
        ):
            raise UserError(
                'Only HR Approvers and Leave Officers can refresh the '
                'annual leave balance.')
        ksw_rec = self._get_ksw_annual_rec(self.employee_id)
        if not ksw_rec:
            raise UserError(
                'No annual leave balance record exists for %s yet.'
                % (self.employee_id.name or 'this employee'))
        # sudo(): authorisation was checked above; HR approvers hold no ACL
        # on ksw.annual.leave, and _refresh_accrual writes the allocation.
        ksw_rec.sudo()._refresh_accrual()
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    # ------------------------------------------------------------------
    # Full Balance Clearance
    # ------------------------------------------------------------------

    x_is_full_clearance = fields.Boolean(
        string='Full Balance Clearance',
        default=False, copy=False, tracking=True,
        help='When checked, this leave consumes the entire remaining '
             'annual leave balance instead of only the requested days.',
    )
    x_actual_vacation_days = fields.Float(
        string='Actual Vacation Days',
        digits=(10, 4), readonly=True, copy=False,
        help='The real number of calendar days the employee is on vacation '
             '(from request dates). Shown when Full Balance Clearance is used.',
    )
    x_clearance_balance = fields.Float(
        string='Balance Consumed',
        digits=(10, 4), readonly=True, copy=False,
        help='The full remaining balance consumed by this clearance leave.',
    )

    # ------------------------------------------------------------------
    # Custom Balance Consumption (System Administrator only)
    # ------------------------------------------------------------------
    # The two options above are the ends of a range: consume the days
    # requested, or consume the whole balance. This one picks any figure
    # in between and is charged exactly like Full Balance Clearance
    # (number_of_days = the figure, the vacation payslip settles it, the
    # employee is still away only the requested dates).

    x_is_custom_consumption = fields.Boolean(
        string='Custom Balance Consumption',
        default=False, copy=False, tracking=True,
        help='System Administrator only. When checked, this leave consumes '
             'the number of days entered in Days to Consume, from the days '
             'requested up to the whole remaining balance.',
    )
    x_custom_consumption_days = fields.Float(
        string='Days to Consume',
        digits=(10, 4), copy=False, tracking=True,
        help='Days charged to the annual leave balance and settled on the '
             'vacation payslip. At least the days requested, at most the '
             'remaining balance.',
    )

    # ------------------------------------------------------------------
    # Excess Days (Combined Annual + Unpaid)
    # ------------------------------------------------------------------

    x_excess_days_accepted = fields.Boolean(
        string='Accept Excess as Unpaid',
        default=False, copy=False, tracking=True,
        help='When checked, the days exceeding the annual leave balance '
             'are treated as unpaid leave within this same request.',
    )
    x_annual_portion_days = fields.Float(
        string='Annual Portion (Days)',
        digits=(10, 4), readonly=True, copy=False,
        help='Number of days covered by the annual leave balance.',
    )
    x_unpaid_portion_days = fields.Float(
        string='Unpaid Portion (Days)',
        digits=(10, 4), readonly=True, copy=False,
        help='Number of excess days treated as unpaid leave.',
    )

    # ==================================================================
    # Multi-Step Approval Fields
    # ==================================================================

    x_annual_approval_state = fields.Selection(
        ANNUAL_MULTI_STATES,
        string='Approval Progress',
        copy=False, tracking=True, store=True,
        help='Tracks the multi-step annual leave approval chain.',
    )

    # --- Worklist and object page (Dec 2026 UI revision) ---
    x_stage = fields.Selection([
        ('draft', 'Draft'),
        ('manager', 'With the manager'),
        ('hr', 'With HR'),
        ('gm', 'With the GM'),
        ('acc', 'With Accounting'),
        ('gm_final', 'With the GM (final)'),
        ('file', 'Signed form to file'),
        ('approved', 'Approved'),
        ('refused', 'Refused'),
        ('cancelled', 'Cancelled'),
    ], string='Approval Step', compute='_compute_stage', store=True, index=True)
    x_step_since = fields.Datetime(string='At This Step Since', copy=False, readonly=True,
                                   help='When the request reached its current step.')
    x_step_days = fields.Integer(string='Days at Step', compute='_compute_waiting_on')
    x_waiting_on = fields.Char(string='Waiting On', compute='_compute_waiting_on')
    x_todo = fields.Char(string='To Do', compute='_compute_waiting_on')
    x_steps_html = fields.Html(string='Approvals', compute='_compute_steps_html', sanitize=False)
    x_next_html = fields.Html(string='Next', compute='_compute_next_html', sanitize=False)
    x_summary_html = fields.Html(string='Summary', compute='_compute_summary_html', sanitize=False)
    x_balance_html = fields.Html(string='Balance', compute='_compute_balance_html', sanitize=False)

    # --- HR-filled fields (penalty & iqama renewal) ---
    x_penalty_amount = fields.Float(
        string='Penalty Amount', digits=(16, 2), copy=False, tracking=True,
        help='Penalty amount to deduct from the vacation payslip (filled by HR).',
    )
    x_penalty_description = fields.Text(
        string='Penalty Description', copy=False,
    )
    x_iqama_renewal_amount = fields.Float(
        string='Iqama Renewal Amount', digits=(16, 2), copy=False, tracking=True,
        help='Iqama renewal cost to deduct from the vacation payslip (filled by HR).',
    )
    x_iqama_renewal_description = fields.Text(
        string='Iqama Renewal Description', copy=False,
    )

    # --- HR-filled fields (flight ticket) ---
    x_flight_ticket_amount = fields.Float(
        string='Flight Ticket Amount', digits=(16, 2), copy=False, tracking=True,
        help='Flight ticket allowance to add to the vacation payslip (filled by HR).',
    )
    x_flight_ticket_description = fields.Text(
        string='Flight Ticket Description', copy=False,
    )
    x_commission_line_ids = fields.One2many(
        'hr.leave.commission.line', 'leave_id',
        string='Commission Lines', copy=False,
        help='Individual monthly commission entries (filled by Accounting).',
    )
    x_additional_commissions = fields.Float(
        string='Total Additional Commissions', digits=(16, 2),
        compute='_compute_additional_commissions', store=True,
        tracking=True,
        help='Sum of all commission lines. Automatically computed.',
    )
    x_remaining_loans = fields.Float(
        string='Remaining Loans', digits=(16, 2), copy=False, tracking=True,
        help='Remaining loan amount to deduct from the vacation payslip (filled by Accounting).',
    )
    x_remaining_loans_description = fields.Text(
        string='Remaining Loans Description', copy=False,
    )
    x_deduction_line_ids = fields.One2many(
        'hr.leave.deduction.line', 'leave_id',
        string='Other Deduction Lines', copy=False,
        help='Individual other-deduction entries (filled by Accounting).',
    )
    x_other_deductions = fields.Float(
        string='Other Deductions', digits=(16, 2),
        compute='_compute_other_deductions', store=True,
        tracking=True,
        help='Sum of all other-deduction lines. Automatically computed. '
             'Deducted from the vacation payslip.',
    )

    # --- End-of-Service support data (read-only reference for HR/Accounting) ---
    x_eos_service_years = fields.Float(
        string='Service Years', compute='_compute_eos_fields', digits=(5, 2),
    )
    x_eos_last_wage = fields.Float(
        string='Last Wage (SAR)', compute='_compute_eos_fields', digits=(16, 2),
    )
    x_eos_termination_amount = fields.Float(
        string='EOS — Termination (Art. 84)', compute='_compute_eos_fields', digits=(16, 2),
    )
    x_eos_resignation_amount = fields.Float(
        string='EOS — Resignation (Art. 85)', compute='_compute_eos_fields', digits=(16, 2),
    )

    x_attachment_ids = fields.Many2many(
        'ir.attachment', 'hr_leave_attachment_rel',
        'leave_id', 'attachment_id',
        string='Attachments', copy=False,
        help='Supporting documents (penalty notices, flight tickets, '
             'accounting documents, etc.).',
    )

    @api.depends('x_commission_line_ids.amount')
    def _compute_additional_commissions(self):
        for leave in self:
            leave.x_additional_commissions = sum(
                leave.x_commission_line_ids.mapped('amount'))

    @api.depends('x_deduction_line_ids.amount')
    def _compute_other_deductions(self):
        for leave in self:
            leave.x_other_deductions = sum(
                leave.x_deduction_line_ids.mapped('amount'))

    @api.depends(
        'employee_id',
        'employee_id.version_ids.contract_date_start',
        'employee_id.version_ids.active',
        'employee_id.current_version_id.wage',
    )
    def _compute_eos_fields(self):
        today = fields.Date.context_today(self)
        for leave in self:
            wage = 0.0
            years = 0.0
            if leave.employee_id:
                emp = leave.employee_id.sudo()
                wage = emp.current_version_id.wage or 0.0
                versions = emp.version_ids.filtered(lambda v: v.contract_date_start)
                if versions:
                    joining = min(versions.mapped('contract_date_start'))
                    years = max((today - joining).days, 0) / 365.25
            leave.x_eos_service_years = years
            leave.x_eos_last_wage = wage
            first = min(years, 5.0)
            extra = max(years - 5.0, 0.0)
            term = 0.5 * wage * first + 1.0 * wage * extra
            leave.x_eos_termination_amount = term
            if years < 2.0:
                resig = 0.0
            elif years < 5.0:
                resig = term / 3.0
            elif years < 10.0:
                resig = term * 2.0 / 3.0
            else:
                resig = term
            leave.x_eos_resignation_amount = resig

    # --- Approver tracking ---
    x_dm_approved_by = fields.Many2one(
        'hr.employee', string='DM Approved By', readonly=True, copy=False,
    )
    x_dm_approved_date = fields.Datetime(
        string='DM Approved On', readonly=True, copy=False,
    )
    x_hr_approved_by = fields.Many2one(
        'hr.employee', string='HR Approved By', readonly=True, copy=False,
    )
    x_hr_approved_date = fields.Datetime(
        string='HR Approved On', readonly=True, copy=False,
    )
    x_gm_initial_approved_by = fields.Many2one(
        'hr.employee', string='GM Initial Approved By', readonly=True, copy=False,
    )
    x_gm_initial_approved_date = fields.Datetime(
        string='GM Initial Approved On', readonly=True, copy=False,
    )
    x_acc_approved_by = fields.Many2one(
        'hr.employee', string='ACC Approved By', readonly=True, copy=False,
    )
    x_acc_approved_date = fields.Datetime(
        string='ACC Approved On', readonly=True, copy=False,
    )
    x_gm_final_approved_by = fields.Many2one(
        'hr.employee', string='GM Final Approved By', readonly=True, copy=False,
    )
    x_gm_final_approved_date = fields.Datetime(
        string='GM Final Approved On', readonly=True, copy=False,
    )

    # --- Employee signature step ---
    x_employee_signed_by = fields.Many2one(
        'hr.employee', string='Signature Confirmed By', readonly=True, copy=False,
    )
    x_employee_signed_date = fields.Datetime(
        string='Signature Confirmed On', readonly=True, copy=False,
    )
    x_can_dm_approve = fields.Boolean(
        compute='_compute_can_dm_approve',
        help='True when the current user may perform the DM approval step.',
    )
    x_can_sign = fields.Boolean(
        compute='_compute_can_sign',
        help='True when the current user may confirm the employee signature step.',
    )
    # Role-gate fields: computed per-user so invisible= expressions
    # hide buttons and lock fields without relying on groups= in the view.
    x_can_hr_approve = fields.Boolean(compute='_compute_approval_role_gates')
    x_can_gm_initial_approve = fields.Boolean(compute='_compute_approval_role_gates')
    x_can_acc_approve = fields.Boolean(compute='_compute_approval_role_gates')
    x_can_gm_final_approve = fields.Boolean(compute='_compute_approval_role_gates')
    x_can_gm_return = fields.Boolean(compute='_compute_approval_role_gates')
    # Whoever holds the current step (HR, accounting or the GM) may send the
    # request back to a step it already passed. Read by the button's
    # invisible=, so no model-level groups= (gotcha #31).
    x_can_step_return = fields.Boolean(compute='_compute_approval_role_gates')
    # No model-level groups= on purpose: it is read by an invisible=
    # expression on a button every user can see (gotcha #31).
    x_can_admin_return = fields.Boolean(
        compute='_compute_approval_role_gates',
        help='True for the Settings Administrator, who may return a request '
             'to any approval step at any time.',
    )
    x_is_hr_approver = fields.Boolean(compute='_compute_approval_role_gates')
    x_is_acc_approver = fields.Boolean(compute='_compute_approval_role_gates')

    # Searchable field: True when the current user is the designated approver
    # for the leave's current step. Used by the "Waiting For Me" search filter
    # so each role only sees leaves that are actually pending their action.
    x_is_pending_my_action = fields.Boolean(
        compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action',
        string='Pending My Action',
    )

    @api.depends_context('uid')
    @api.depends('x_annual_approval_state', 'employee_id', 'state', 'x_return_state', 'request_date_to',
                 'employee_id.leave_manager_id',
                 'employee_id.department_id.x_effective_gm_id',
                 'employee_id.department_id.x_effective_gm_signer_ids',
                 'employee_id.department_id.x_effective_accountant_ids')
    def _compute_is_pending_my_action(self):
        user = self.env.user
        uid = user.id
        is_hr = user.has_group('KSW_annual_leave.group_annual_leave_hr')
        for leave in self:
            s = leave.x_annual_approval_state
            if not leave.id or leave.employee_id.sudo().user_id == user:
                leave.x_is_pending_my_action = False
                continue
            # The manager's step after the leave: confirm the return
            # (Dec 2026: 16 KSWCO vacations ended with no return confirmed,
            # each one a salary on hold, and nothing on the manager's Home).
            if leave._ksw_return_due() and leave.employee_id.leave_manager_id.id == uid:
                leave.x_is_pending_my_action = True
                continue
            leave.x_is_pending_my_action = leave._ksw_chain_pending(user, is_hr)

    def _ksw_chain_pending(self, user, is_hr):
        """Is `user` the approver of this request's current chain step?"""
        self.ensure_one()
        s = self.x_annual_approval_state
        if not s or self.employee_id.sudo().user_id == user:
            return False
        if s == 'pending_dm':
            dm = self._ksw_dm_user()
            return bool(dm == user if dm else is_hr)
        if s == 'pending_hr':
            return is_hr and not self._ksw_signed_manager_step()
        if s in ('pending_gm_initial', 'pending_gm_final'):
            return self._ksw_is_gm_signer(self, user)
        if s == 'pending_acc':
            return user in self._department_accountant_users(self)
        if s == 'pending_employee_signature':
            return is_hr
        return False

    @api.model
    def _ksw_pending_chain_ids(self, user, is_hr):
        """Ids of requests whose manager or GM step is `user`'s."""
        uid = user.id
        Leave = self.sudo().with_context(active_test=False)
        gm_states = ['pending_gm_initial', 'pending_gm_final']
        signer = ('employee_id.department_id.x_effective_gm_signer_ids.user_id', '=', uid)
        gm_reach = Domain.OR([
            Domain([signer]),
            Domain([('employee_id', 'in', user._ksw_gm_escalation_employee_ids())]),
            Domain([('employee_id.department_id', '=', False)]),
        ])
        if is_hr:
            gm_reach |= Domain([('employee_id', 'in', self.env['hr.employee']._ksw_on_paper_employee_ids())])
        candidates = Leave.search(Domain.OR([
            Domain([('x_annual_approval_state', '=', 'pending_dm')])
            & Domain.OR([Domain([('employee_id.leave_manager_id', '=', uid)]), Domain([signer])]),
            Domain([('x_annual_approval_state', 'in', gm_states)]) & gm_reach,
        ]))
        return candidates.filtered(lambda l: l._ksw_chain_pending(user, is_hr)).ids

    @api.model
    def _ksw_hr_step_domain(self, user):
        """Requests whose HR step is `user`'s (an HR approver): the search
        side of _ksw_signed_manager_step; override the two together."""
        return [('x_annual_approval_state', '=', 'pending_hr'),
                ('x_dm_approved_by.user_id', '!=', user.id)]

    @api.model
    def _ksw_return_due_domain(self):
        """Approved leave whose last day has passed and whose return nobody
        has confirmed: the manager's step."""
        return [('state', '=', 'validate'), ('x_return_state', '=', 'on_vacation'),
                ('request_date_to', '<', fields.Date.context_today(self))]

    def _ksw_return_due(self):
        self.ensure_one()
        return (self.state == 'validate' and self.x_return_state == 'on_vacation'
                and bool(self.request_date_to) and self.request_date_to < fields.Date.context_today(self))

    def _search_is_pending_my_action(self, operator, value):
        """Build the ORM domain for the "Waiting For Me" filter.

        Returns records where the current user is the active approver for
        the leave's current KSW multi-step state.

        Odoo 19 rewrites boolean conditions to 'in'/'not in' with a
        collection value before calling search= methods (see
        odoo.orm.domains._operator_equal_as_in), so both forms must be
        handled — a bare '='/'!=' guard would never match and silently
        return a match-all domain.
        """
        if operator in ('in', 'not in'):
            positive_wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive_wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        user = self.env.user
        uid = user.id
        is_hr = user.has_group('KSW_annual_leave.group_annual_leave_hr')

        parts = [
            # Manager and GM steps (Dec 2026, business units): the manager
            # step moves to the GM when the manager is the one signing for
            # him, a signer's own request goes to the others and a GM's own
            # to the Group Head, and HR records the Group Head's paper
            # approval. Rules a join cannot express, so the candidates are
            # narrowed in SQL and decided by the same predicate the buttons
            # use (_ksw_chain_pending): the list and the buttons cannot
            # disagree.
            [('id', 'in', self._ksw_pending_chain_ids(user, is_hr))],
            # Accounting step: same shape, same reasoning.
            [('x_annual_approval_state', '=', 'pending_acc'),
             ('employee_id.department_id.x_effective_accountant_ids.user_id',
              '=', uid)],
            # An employee with no department resolves to the company
            # default accountant, and there is no department row to join
            # through — so it needs its own branch or the fallback is
            # invisible in "Waiting For Me" while the button is live.
            [('x_annual_approval_state', '=', 'pending_acc'),
             ('employee_id.department_id', '=', False),
             ('company_id.x_default_accountant_ids.user_id', '=', uid)],
            # The manager confirms the return once the leave has ended.
            self._ksw_return_due_domain() + [('employee_id.leave_manager_id', '=', uid)],
        ]
        if is_hr:
            parts.extend([
                # HR as DM fallback when no manager is configured
                [('x_annual_approval_state', '=', 'pending_dm'),
                 ('employee_id.leave_manager_id', '=', False)],
                self._ksw_hr_step_domain(user),
                [('x_annual_approval_state', '=', 'pending_employee_signature')],
            ])

        positive = odoo_expr.AND([odoo_expr.OR(parts), [('employee_id.user_id', '!=', uid)]])
        if positive_wanted:
            return positive
        matching_ids = self.with_context(active_test=False).search(positive).ids
        return [('id', 'not in', matching_ids)]

    @api.depends_context('uid')
    @api.depends('x_annual_approval_state', 'state', 'holiday_status_id',
                 'employee_id',
                 'employee_id.department_id.x_effective_gm_id',
                 'employee_id.department_id.x_effective_gm_signer_ids',
                 'employee_id.department_id.x_effective_accountant_ids')
    def _compute_approval_role_gates(self):
        user = self.env.user
        is_hr = user.has_group('KSW_annual_leave.group_annual_leave_hr')
        is_admin = self.env.su or user.has_group(SETTINGS_ADMIN_GROUP)
        wizard = self.env['ksw.gm.return.approver.wizard']
        for leave in self:
            s = leave.x_annual_approval_state
            has_id = bool(leave.id)
            # The administrator may return a request from *any* state, on
            # every leave type — but only where there is somewhere earlier to
            # send it back to. A request still sitting at the first step has
            # no return target, so the button stays hidden.
            leave.x_can_admin_return = bool(
                is_admin and has_id and wizard._allowed_targets(leave))
            # Per record, not per user: whether this caller is a GM at all is
            # the wrong question — the only one that matters is whether he is
            # the GM of THIS employee's department.
            is_gm = has_id and self._ksw_is_gm_signer(leave, user)
            # Same question for accounting: not "is he an accountant" but
            # "is he THIS department's accountant". x_is_acc_approver gates
            # the readonly= on the accounting fields, so it has to narrow
            # with the button or a stranger can still type in the figures.
            is_acc = has_id and user in self._department_accountant_users(leave)
            leave.x_can_hr_approve = (is_hr and s == 'pending_hr' and has_id
                                      and not leave._ksw_signed_manager_step())
            leave.x_can_gm_initial_approve = is_gm and s == 'pending_gm_initial' and has_id
            leave.x_can_acc_approve = is_acc and s == 'pending_acc' and has_id
            leave.x_can_gm_final_approve = is_gm and s == 'pending_gm_final' and has_id
            leave.x_can_gm_return = (
                is_gm
                and s in ('pending_gm_initial', 'pending_gm_final')
                and has_id
            )
            leave.x_can_step_return = bool(
                has_id and wizard._holds_current_step(leave)
                and wizard._allowed_targets(leave))
            leave.x_is_hr_approver = is_hr
            leave.x_is_acc_approver = is_acc

    @api.depends_context('uid')
    @api.depends('x_annual_approval_state', 'employee_id',
                 'employee_id.leave_manager_id')
    def _compute_can_dm_approve(self):
        user = self.env.user
        is_hr = user.has_group('KSW_annual_leave.group_annual_leave_hr')
        for leave in self:
            if leave.x_annual_approval_state != 'pending_dm' or not leave.id:
                leave.x_can_dm_approve = False
                continue
            dm = leave._ksw_dm_user()
            if not dm:
                # No DM configured: HR approvers act as fallback
                leave.x_can_dm_approve = is_hr
            else:
                leave.x_can_dm_approve = (dm == user)

    @api.depends_context('uid')
    @api.depends('x_annual_approval_state')
    def _compute_can_sign(self):
        user = self.env.user
        is_hr = user.has_group('KSW_annual_leave.group_annual_leave_hr')
        for leave in self:
            if leave.x_annual_approval_state != 'pending_employee_signature' or not leave.id:
                leave.x_can_sign = False
                continue
            leave.x_can_sign = is_hr

    # --- Link to vacation payslip ---
    # x_vacation_payslip_id lives in KSW_payroll (depends on om_hr_payroll).

    # ==================================================================
    # Duration computation (annual-leave calendar-day counting)
    # ==================================================================

    @api.depends('holiday_status_id', 'x_is_full_clearance', 'x_excess_days_accepted',
                 'x_is_custom_consumption', 'x_custom_consumption_days',
                 'request_date_from', 'request_date_to',
                 'date_from', 'date_to',
                 'employee_id', 'resource_calendar_id')
    def _compute_duration(self):
        annual = self.filtered(self._is_annual_leave)
        remaining = self - annual

        if remaining:
            super(HrLeave, remaining)._compute_duration()
            # Ensure new fields are set for non-annual leaves and
            # clear stale toggles if leave type changed from annual
            for leave in remaining:
                leave.x_exceeds_annual_balance = False
                if leave.x_is_full_clearance:
                    leave.with_context(_skip_toggle_validity=True).x_is_full_clearance = False
                if leave.x_excess_days_accepted:
                    leave.with_context(_skip_toggle_validity=True).x_excess_days_accepted = False
                if leave.x_is_custom_consumption:
                    leave.with_context(_skip_toggle_validity=True).x_is_custom_consumption = False

        for leave in annual:
            cal_days, cal_hours = self._annual_cal_days(leave)
            daily_hours = cal_hours / cal_days if cal_days else 8.0

            # Compute whether days exceed the remaining balance
            balance = self._get_remaining_balance(leave)
            exceeds = bool(cal_days > 0 and balance > 0 and cal_days > balance)
            leave.x_exceeds_annual_balance = exceeds

            # Auto-clear excess toggle when days no longer exceed balance
            if not exceeds and leave.x_excess_days_accepted:
                leave.with_context(_skip_toggle_validity=True).x_excess_days_accepted = False

            # Auto-clear full clearance when days exceed balance —
            # full clearance only makes sense when vacation days ≤ balance.
            # When days > balance the user must use "Accept Excess as Unpaid".
            if exceeds and leave.x_is_full_clearance:
                leave.with_context(_skip_toggle_validity=True).x_is_full_clearance = False
            # Same for a custom figure: its range (requested days up to the
            # balance) is empty once the request exceeds the balance.
            if exceeds and leave.x_is_custom_consumption:
                leave.with_context(_skip_toggle_validity=True).x_is_custom_consumption = False

            if leave.x_is_full_clearance and cal_days > 0:
                if balance > 0:
                    leave.number_of_days = balance
                    leave.number_of_hours = balance * daily_hours
                    leave.x_actual_vacation_days = cal_days
                    leave.x_clearance_balance = balance
                else:
                    leave.number_of_days = cal_days
                    leave.number_of_hours = cal_hours
                    leave.x_actual_vacation_days = cal_days
                    leave.x_clearance_balance = 0
                # Clear excess fields when full clearance
                leave.x_annual_portion_days = 0
                leave.x_unpaid_portion_days = 0

            elif leave.x_is_custom_consumption and cal_days > 0:
                # Charged like a full clearance, only the figure is the
                # administrator's. _check_custom_consumption keeps it within
                # [cal_days, balance].
                days = leave.x_custom_consumption_days or cal_days
                leave.number_of_days = days
                leave.number_of_hours = days * daily_hours
                leave.x_actual_vacation_days = cal_days
                leave.x_clearance_balance = 0
                leave.x_annual_portion_days = 0
                leave.x_unpaid_portion_days = 0

            elif leave.x_excess_days_accepted and cal_days > 0:
                if balance > 0 and cal_days > balance:
                    # Combined leave: annual portion + unpaid excess
                    leave.number_of_days = balance
                    leave.number_of_hours = balance * daily_hours
                    leave.x_actual_vacation_days = cal_days
                    leave.x_annual_portion_days = balance
                    leave.x_unpaid_portion_days = cal_days - balance
                else:
                    # Balance covers all days — no excess
                    leave.number_of_days = cal_days
                    leave.number_of_hours = cal_hours
                    leave.x_actual_vacation_days = cal_days
                    leave.x_annual_portion_days = cal_days
                    leave.x_unpaid_portion_days = 0
                leave.x_clearance_balance = 0

            else:
                leave.number_of_days = cal_days
                leave.number_of_hours = cal_hours
                leave.x_actual_vacation_days = 0
                leave.x_clearance_balance = 0
                leave.x_annual_portion_days = 0
                leave.x_unpaid_portion_days = 0

    def _get_durations(self, check_leave_type=True, resource_calendar=None):
        annual = self.filtered(self._is_annual_leave)
        remaining = self - annual

        result = {}
        if remaining:
            result.update(super(HrLeave, remaining)._get_durations(
                check_leave_type=check_leave_type,
                resource_calendar=resource_calendar,
            ))

        for leave in annual:
            daily_hours = (
                self._get_daily_work_hours(leave.employee_id)
                if leave.employee_id else 8.0
            )
            if leave.x_is_full_clearance and leave.x_clearance_balance > 0:
                result[leave.id] = (leave.x_clearance_balance,
                                    leave.x_clearance_balance * daily_hours)
            elif (leave.x_is_custom_consumption
                  and leave.x_custom_consumption_days > 0):
                result[leave.id] = (leave.x_custom_consumption_days,
                                    leave.x_custom_consumption_days * daily_hours)
            elif leave.x_excess_days_accepted and leave.x_annual_portion_days > 0:
                result[leave.id] = (leave.x_annual_portion_days,
                                    leave.x_annual_portion_days * daily_hours)
            else:
                result[leave.id] = self._annual_cal_days(leave)

        return result

    def _get_number_of_days(self, date_from, date_to, employee_id):
        if self and self._is_annual_leave(self):
            if date_from and date_to:
                start = date_from.date() if hasattr(date_from, 'date') else date_from
                end = date_to.date() if hasattr(date_to, 'date') else date_to
                cal_days = (end - start).days + 1
                employee = self.env['hr.employee'].browse(employee_id)
                daily_hours = (
                    self._get_daily_work_hours(employee)
                    if employee_id else 8.0
                )
                if self.x_is_full_clearance:
                    balance = self._get_remaining_balance(self)
                    if balance > 0:
                        return {'days': balance, 'hours': balance * daily_hours}
                elif (self.x_is_custom_consumption
                      and self.x_custom_consumption_days > 0):
                    days = self.x_custom_consumption_days
                    return {'days': days, 'hours': days * daily_hours}
                elif self.x_excess_days_accepted:
                    balance = self._get_remaining_balance(self)
                    if balance > 0 and cal_days > balance:
                        return {'days': balance, 'hours': balance * daily_hours}
                return {'days': cal_days, 'hours': cal_days * daily_hours}
            return {'days': 0, 'hours': 0}
        return super()._get_number_of_days(date_from, date_to, employee_id)

    # ==================================================================
    # Vacation Return Confirmation
    # ==================================================================

    x_return_date = fields.Date(
        string='Return Date',
        tracking=True,
        help='The actual date the employee returned from annual vacation.',
    )
    x_return_state = fields.Selection([
        ('not_applicable', 'N/A'),
        ('on_vacation', 'On Vacation'),
        ('hr_confirmed', 'Return Confirmed'),
    ], string='Return Status', default='not_applicable',
        tracking=True, copy=False,
    )
    x_manager_return_confirmed_by = fields.Many2one(
        'hr.employee', string='Manager Confirmed By',
        readonly=True, copy=False,
    )
    x_manager_return_date = fields.Datetime(
        string='Manager Confirmed On',
        readonly=True, copy=False,
    )
    x_hr_return_confirmed_by = fields.Many2one(
        'hr.employee', string='HR Confirmed By',
        readonly=True, copy=False,
    )
    x_hr_return_date = fields.Datetime(
        string='HR Confirmed On',
        readonly=True, copy=False,
    )
    x_is_on_vacation = fields.Boolean(
        string='Currently On Vacation',
        compute='_compute_is_on_vacation',
        store=True,
    )
    x_can_confirm_return_manager = fields.Boolean(
        compute='_compute_return_permissions',
    )
    x_can_confirm_return_hr = fields.Boolean(
        compute='_compute_return_permissions',
    )
    x_can_edit_return_date = fields.Boolean(
        string='Can Amend Return Date',
        compute='_compute_return_permissions',
        help='True for the employee leave manager, who may correct the '
             'return date even after the return has been confirmed.',
    )
    x_return_punch_notified_on = fields.Datetime(
        string='Employee Notified of Unconfirmed Return',
        readonly=True, copy=False,
        help='When the employee was told that they had punched in while '
             'this vacation was still open. Stamped once per leave so a '
             'bulk device sync cannot send the same alert repeatedly.',
    )

    # The return dialog (static/src/return_prompt): asked of the leave manager
    # each time he opens the request, from the day the return is due (his
    # Home item and the "Your step" line use the same rule) until he
    # confirms it. Not while the employee is still away.
    x_prompt_return = fields.Boolean(compute='_compute_prompt_return')

    @api.depends_context('uid')
    @api.depends('state', 'x_return_state', 'request_date_to', 'employee_id')
    def _compute_prompt_return(self):
        for leave in self:
            leave.x_prompt_return = bool(
                leave.id and leave._ksw_return_due()
                and leave.sudo().employee_id.leave_manager_id.id == self.env.uid)

    @api.depends('state', 'x_return_state')
    def _compute_is_on_vacation(self):
        # 'confirm' is in the list because a KSW chain stays there through
        # pending_employee_signature — the employee is already away.
        for leave in self:
            leave.x_is_on_vacation = (
                leave.state in ('confirm', 'validate')
                and leave.x_return_state == 'on_vacation'
            )

    @api.depends_context('uid')
    @api.depends('state', 'x_return_state', 'x_return_date', 'employee_id.leave_manager_id')
    def _compute_return_permissions(self):
        uid = self.env.uid
        for leave in self:
            leave.x_can_confirm_return_manager = (
                leave.state == 'validate'
                and leave.x_return_state == 'on_vacation'
                and leave.x_return_date
                and leave.employee_id.leave_manager_id.id == uid
            )
            # HR cannot confirm returns — only the leave's direct manager
            leave.x_can_confirm_return_hr = False
            # The same manager may also correct the date afterwards.
            leave.x_can_edit_return_date = (
                leave.x_return_state in ('on_vacation', 'hr_confirmed')
                and leave.employee_id.leave_manager_id.id == uid
            )

    _RETURN_TRACKING_FIELDS = {
        'x_return_state': 'not_applicable',
        'x_return_date': False,
        'x_manager_return_confirmed_by': False,
        'x_manager_return_date': False,
        'x_hr_return_confirmed_by': False,
        'x_hr_return_date': False,
        'x_return_punch_notified_on': False,
    }

    def _reset_return_tracking(self):
        """Clear the return-confirmation stamps on these leaves.

        The leave is no longer a granted absence (refused, sent back, reset),
        so there is no return to confirm and nothing should be blocking the
        employee's payslip.  Extracted from the two call sites below because
        KSW_unpaid_leave now stamps the same fields — one dict, or the two
        modules drift apart the first time a field is added here.
        """
        stamped = self.filtered(
            lambda l: l.x_return_state != 'not_applicable')
        if stamped:
            stamped.write(dict(self._RETURN_TRACKING_FIELDS))

    def _is_past_gm_final(self):
        """True while GM final approval stands on this request.

        This — not the Odoo ``state`` — is the moment the employee actually
        leaves: on the KSW chains the request sits in ``state == 'confirm'``
        all the way through ``pending_employee_signature`` while HR files the
        signed form, which can take days.  Leave types with no KSW chain have
        no such gap, so for them the finish line is still ``validate``.

        The three backwards states are named first because
        ``x_annual_approval_state`` is *not* cleared by every route out —
        a cancelled request keeps ``'approved'`` — so asking the chain alone
        would report a terminated request as still running.
        """
        self.ensure_one()
        if self.state in ('refuse', 'cancel', 'draft'):
            return False
        if self._uses_multi_step_chain(self):
            return self.x_annual_approval_state in self._REFUSE_LOCKED_STATES
        return self.state == 'validate'

    def _sync_gm_final_state(self):
        """Re-derive everything that begins at GM final approval.

        Written as one desired-vs-actual rule rather than a stamp bolted onto
        each step, because a finalised request has more than one way out
        (refuse, cancel, back to approval, reset to draft, and the GM's
        return-to-approver wizard) and remembering to undo the stamp on each
        of them is exactly the bookkeeping that goes stale — gotcha #37.
        Every one of those routes calls this instead, and asks the same
        question again.

        Here that means the vacation return: 'On Vacation' opens at GM final
        approval and closes when the direct manager confirms the return.
        KSW_eos_leave extends it with the employee archive, which starts at
        the same point.

        A return the manager has already confirmed is never re-opened.
        """
        moved = self.browse()
        for leave in self.filtered(self._is_annual_leave):
            if leave.x_return_state == 'hr_confirmed':
                continue
            was_away = leave.x_return_state == 'on_vacation'
            if leave._is_past_gm_final():
                if leave.x_return_state != 'on_vacation':
                    leave.write({'x_return_state': 'on_vacation'})
            else:
                leave._reset_return_tracking()
            if was_away != (leave.x_return_state == 'on_vacation'):
                moved |= leave
        # 'On Vacation' is what exempts a still-'confirm' request from a
        # public holiday, so its start and end re-open that decision too.
        if moved:
            moved._recheck_public_holidays()

    @api.model
    def _public_holiday_exempt_domain(self):
        # The employee leaves at GM final approval, while the KSW chain is
        # still state == 'confirm' (gotcha #48).
        return super()._public_holiday_exempt_domain() | Domain([
            ('state', '=', 'confirm'),
            ('x_return_state', '=', 'on_vacation'),
        ])

    def _notify_return_confirmation_due(self):
        """Tell the direct manager, once, that this return is theirs to close.

        Not a chase — the daily manager reminder was deleted in Aug 2026
        precisely because nagging the party who is already not acting achieves
        nothing.  What was missing is telling them at the moment the leave is
        granted: what they will have to do, and that payroll skips the
        employee entirely until they do it.  After that the enforcement is
        structural (the batch skip, and the employee's own punch alert), not
        a reminder.
        """
        for leave in self:
            dm_user = leave.employee_id.leave_manager_id
            partner = dm_user.partner_id if dm_user else False
            if not partner:
                continue
            leave.sudo().message_post(
                body=Markup(
                    '<strong>&#9203; Action Required — Confirm the Return'
                    '</strong><br/>'
                    '<b>Employee:</b> %(employee)s<br/>'
                    '<b>Leave Type:</b> %(leave_type)s<br/>'
                    '<b>Period:</b> %(date_from)s &#8594; %(date_to)s<br/>'
                    '<br/>'
                    'When %(employee)s is back at work, open this request, '
                    'set the <b>Return Date</b> to the day they actually '
                    'returned and press <b>Confirm Return</b>.<br/>'
                    '<i>Until you do, payroll cannot produce a payslip for '
                    'this employee at all — they are skipped from the '
                    'monthly batch.</i>'
                ) % {
                    'employee': leave.employee_id.name or '',
                    'leave_type': leave.holiday_status_id.display_name or '',
                    'date_from': leave.request_date_from,
                    'date_to': leave.request_date_to,
                },
                partner_ids=[partner.id],
                subtype_xmlid='mail.mt_comment',
            )

    def _check_can_edit_return_date(self):
        """Only the leave manager may amend an already-confirmed return date."""
        self.ensure_one()
        manager = self.employee_id.leave_manager_id
        if not manager or manager != self.env.user:
            raise UserError(
                'Only %s (the leave manager) can change the return date '
                'after the return has been confirmed.' % (
                    manager.name if manager else 'the leave manager'
                )
            )

    # Figures that represent money already paid out. They are restored
    # verbatim after the request period is corrected — see
    # _shorten_to_confirmed_return.
    _PAID_DURATION_FIELDS = (
        'number_of_days', 'number_of_hours', 'x_annual_portion_days',
        'x_unpaid_portion_days', 'x_clearance_balance',
    )

    def _shorten_to_confirmed_return(self):
        """End the vacation on the day the employee actually came back.

        The employee is paid up front for every day requested, so an early
        return refunds nothing — **the money figures are not recomputed**.
        What does change is the period the request *covers*: from the
        confirmed return date the employee is attending and is paid as
        attended, not as on vacation.

        It also has to change, or the balance can never recover: a request
        that still covers those days keeps consuming the restarted
        allocation, pinning the remaining balance at zero (KSWCO leave 4787
        would have read 0 for ~14 months).

        Writing `request_date_to` re-runs `_compute_duration`, which
        re-derives the charged days from *today's* already-depleted balance
        (measured on 4787: 46.7671 → 0.8028 days). So the paid figures are
        captured first and written straight back afterwards.

        Returns the previous end date when it shortened, else False.
        """
        self.ensure_one()
        if not (self.x_return_date and self.request_date_from
                and self.request_date_to):
            return False
        if not self._is_annual_leave(self):
            return False

        new_end = self.x_return_date - timedelta(days=1)
        if new_end >= self.request_date_to:
            # Returned on or after the planned end — nothing to shorten, and
            # a late return is not a vacation extension.
            return False
        if new_end < self.request_date_from:
            # Returned before the vacation started; too odd to fix silently.
            return False

        old_end = self.request_date_to
        # _skip_toggle_validity: suppress the _check_validity re-run this
        # module's own write() does on a date change.  That check asks "does
        # this request fit the employee's allocation", which is a question
        # for a new or edited *request* — not for recording that the employee
        # came back early.  It cannot pass here anyway: once the balance has
        # been settled at the planned return, the allocation starts *after*
        # the vacation began (true for 8 of 9 KSWCO records), so any write
        # touching these dates raises "You do not have any allocation for
        # this time off type" for reasons that predate the correction.
        # Shortening the covered period can only reduce what the leave
        # consumes, and the charged days are restored verbatim below.
        leave = self.sudo().with_context(_skip_toggle_validity=True)
        paid = {f: leave[f] for f in self._PAID_DURATION_FIELDS}

        leave.write({'request_date_to': new_end})
        leave.env.flush_all()

        restore = dict(paid)
        restore['x_actual_vacation_days'] = (
            new_end - self.request_date_from).days + 1
        leave.write(restore)
        return old_end

    def _apply_confirmed_return(self):
        """Make the whole record agree with the date the manager confirmed.

        Order matters: the request period is corrected first (it needs the
        pre-restart allocation to still cover the leave), then the accrual is
        restarted on the return date.
        """
        self.ensure_one()
        old_end = self._shorten_to_confirmed_return()
        if old_end:
            self.sudo().message_post(
                body=Markup(
                    '<strong>✂️ Vacation Period Shortened to the Actual '
                    'Return</strong><br/>'
                    '<b>Ends:</b> %(old_end)s → %(new_end)s<br/>'
                    '<b>Days on vacation:</b> %(actual).0f<br/>'
                    '<i>Paid days are unchanged (%(paid).4f charged to the '
                    'balance): the employee was paid up front for the days '
                    'requested, and an early return refunds nothing. From '
                    '%(return_date)s the employee is recorded as attending, '
                    'so the request no longer covers those days.</i>'
                ) % {
                    'old_end': old_end,
                    'new_end': self.request_date_to,
                    'actual': self.x_actual_vacation_days,
                    'paid': self.number_of_days,
                    'return_date': self.x_return_date,
                },
                subtype_xmlid='mail.mt_note',
            )
        # Compare against the period as requested, not as just shortened:
        # otherwise the reset this very call is about to write looks like a
        # "more recent" one and the guard below rejects it.
        self._sync_opening_reset_to_return(period_end=old_end or None)

    def _sync_opening_reset_to_return(self, period_end=None):
        """Move the employee's accrual restart date onto the confirmed return.

        HR sets ``ksw.annual.leave.x_opening_reset_date`` when it settles a
        vacation, using the *planned* return (``request_date_to + 1``).  When
        the manager confirms a different actual return date, the accrual would
        otherwise keep restarting on the planned date — an employee who came
        back early loses those days of accrual (and one who came back late
        gains them).

        Accrual restarts on the confirmed return date, and whatever the
        vacation did not spend is carried into `x_opening_extra_days` — see
        `_unspent_balance_at_return`.  Only a Full Balance Clearance or an
        Accept-Excess-as-Unpaid request consumes the whole balance.

        This used to clear the carry-over unconditionally, on the theory that
        a vacation settles the entitlement.  It does not: a plain request
        charges only its own days.  KSWCO leave 5099 took 10 days against
        ~32.5 and the restart wiped the other ~22.5 (and leave 5007, 5 days
        against ~24.6, lost ~19.6).

        The single exception is a reset dated *after* this vacation — it
        belongs to a more recent settlement, and letting an old leave (or a
        late amendment to one) rewrite it would corrupt the newer return date
        rather than protect an old balance.

        `x_opening_is_locked` does not block the write.  That lock guards
        against accidental manual edits to the go-live figures; a restart onto
        a date the manager explicitly confirmed is not one, and 75% of the
        balance records are locked.  The override is named in the note.
        """
        self.ensure_one()
        if not (self.x_return_date
                and self.request_date_from
                and self.request_date_to):
            return
        if not self._is_annual_leave(self):
            return

        ksw_rec = self._get_ksw_annual_rec(self.employee_id)
        if not ksw_rec:
            return

        current = ksw_rec.x_opening_reset_date
        # ``period_end`` is the vacation's end *as requested*; the caller
        # passes it when the period has just been shortened to the return.
        planned_return = (period_end or self.request_date_to) + timedelta(days=1)
        if current and current == self.x_return_date:
            # Already aligned — nothing to do and nothing to report.
            return

        if current and current > planned_return:
            # A later settlement already governs the balance — never let an
            # older vacation (or a late amendment to one) walk it back.
            self.sudo().message_post(
                body=Markup(
                    '<strong>ℹ️ Balance Restart Date Unchanged</strong><br/>'
                    '<b>Accrual restarts on:</b> %(current)s<br/>'
                    '<b>Confirmed return date:</b> %(return_date)s<br/>'
                    '<i>The restart date is later than this vacation, so it '
                    'belongs to a more recent return and was left '
                    'untouched.</i>'
                ) % {
                    'current': current,
                    'return_date': self.x_return_date,
                },
                subtype_xmlid='mail.mt_note',
            )
            return

        was_locked = ksw_rec.x_opening_is_locked
        old_extra = ksw_rec.x_opening_extra_days or 0.0
        carry = self._unspent_balance_at_return(ksw_rec, planned_return)
        dropped = old_extra if old_extra > 0 and not carry else 0.0

        # This write() triggers _refresh_accrual(), which resyncs
        # x_effective_start_date, total_accrued_days and the allocation.
        # The context key lets it through the opening-data lock — see the
        # docstring for why that is the right call here.
        ksw_rec.sudo().with_context(
            ksw_allow_locked_opening_write=True,
        ).write({
            'x_opening_reset_date': self.x_return_date,
            'x_opening_extra_days': carry,
        })

        body = Markup(
            '<strong>🔄 Accrual Restarted on the Confirmed Return</strong><br/>'
            '<b>Was:</b> %(old)s<br/>'
            '<b>Now:</b> %(new)s<br/>'
            '<b>Unused days carried forward:</b> %(carry).4f<br/>'
            '<b>Remaining balance:</b> %(balance).4f days<br/>'
            '<i>The annual leave balance now accrues from the confirmed '
            'return date, on top of the days this vacation did not use.'
            '</i><br/>'
        ) % {
            'old': current or _('not set'),
            'new': self.x_return_date,
            'carry': carry,
            'balance': ksw_rec.remaining_balance or 0.0,
        }
        if dropped:
            body += Markup(
                '<i>⚠️ %(dropped).4f carry-over day(s) were cleared by the '
                'restart.</i><br/>'
            ) % {'dropped': dropped}
        if was_locked:
            body += Markup(
                '<i>⚠️ The balance record was locked; the restart date was '
                'updated anyway because the direct manager confirmed this '
                'return date.</i>'
            )
        self.sudo().message_post(body=body, subtype_xmlid='mail.mt_note')

    def _unspent_balance_at_return(self, ksw_rec, planned_return):
        """Days of entitlement this vacation leaves behind, carried across the restart.

        Two shapes of baseline exist:

        - HR already settled *this* vacation (its reset date is on or after
          the vacation start, usually the planned return).  Its carry-over is
          already net of the vacation, so it is kept as it is — moving the
          restart date only shifts accrual by the early/late days.
        - The baseline predates the vacation (go-live date, an older return).
          Nothing has settled this vacation yet: carry the balance accrued up
          to the return, minus the annual leave taken since that baseline.
          Accrual is capped at the planned return so a late return earns
          nothing for days not worked.

        A Full Balance Clearance or an Accept-Excess-as-Unpaid request charged
        the whole balance by design, so nothing is left to carry.  Never
        negative: an overdraft is not carried into the new period.
        """
        self.ensure_one()
        if self.x_is_full_clearance or self.x_excess_days_accepted:
            return 0.0
        current = ksw_rec.x_opening_reset_date
        if current and current >= self.request_date_from:
            return ksw_rec.x_opening_extra_days or 0.0

        as_of = min(self.x_return_date, planned_return)
        accrued = ksw_rec._compute_accrued_as_of(as_of)
        baseline = ksw_rec.x_effective_start_date or ksw_rec.joining_date
        taken_domain = [
            ('employee_id', '=', self.employee_id.id),
            ('holiday_status_id.is_annual_leave', '=', True),
            ('request_date_from', '<', self.x_return_date),
            '|', ('state', '=', 'validate'), ('id', '=', self.id),
        ]
        if baseline:
            taken_domain.append(('request_date_from', '>=', baseline))
        taken = sum(self.sudo().search(taken_domain).mapped('number_of_days'))
        return max(round(accrued - taken, 4), 0.0)

    def action_confirm_return_manager(self):
        for leave in self:
            if leave.x_return_state != 'on_vacation':
                raise UserError('This leave is not in "On Vacation" status.')
            if not leave.x_return_date:
                raise at_field(UserError(
                    'Please set the Return Date before confirming.'), leave, 'x_return_date')
            if not self.env.su:
                is_manager = (
                    leave.employee_id.leave_manager_id
                    and leave.employee_id.leave_manager_id == self.env.user
                )
                if not is_manager:
                    raise UserError(
                        'Only %s (the leave manager) can confirm the '
                        'return.' % (
                            leave.employee_id.leave_manager_id.name
                            if leave.employee_id.leave_manager_id
                            else 'the leave manager'
                        )
                    )
            leave.write({
                'x_return_state': 'hr_confirmed',
                'x_manager_return_confirmed_by':
                    self.env.user.employee_id.id,
                'x_manager_return_date': fields.Datetime.now(),
            })
            leave.message_post(
                body=Markup(
                    '<strong>✅ Return Confirmed</strong><br/>'
                    '<b>Employee:</b> %(employee)s<br/>'
                    '<b>Return Date:</b> %(return_date)s<br/>'
                    '<b>Confirmed by:</b> %(confirmer)s'
                ) % {
                    'employee': leave.employee_id.name,
                    'return_date': leave.x_return_date,
                    'confirmer': self.env.user.name,
                },
                subtype_xmlid='mail.mt_note',
            )
            # Shorten first, then restart the accrual: while the request
            # still covers the days after the return it consumes the new
            # allocation, and the shortening itself needs the old allocation
            # to still cover the leave.
            leave._apply_confirmed_return()

    # ------------------------------------------------------------------
    # The employee punched in while the vacation is still open
    # ------------------------------------------------------------------

    def _notify_unconfirmed_return_punch(self, attendance):
        """Tell the EMPLOYEE their return has not been confirmed.

        The punch is the evidence: the employee is physically back, but the
        record still says they are away, and the payslip stays blocked until
        the direct manager confirms the return date. Chasing the manager was
        the old design and it failed for the obvious reason — the manager is
        the party already not acting. The employee has the incentive, so the
        employee gets told.

        Sent once per leave, stamped by x_return_punch_notified_on, so a
        bulk historical device sync cannot fire the same alert repeatedly.
        """
        self.ensure_one()
        if self.x_return_punch_notified_on:
            return False

        employee = self.employee_id
        partner = employee.sudo().user_id.partner_id
        manager = employee.sudo().leave_manager_id
        punch_date = attendance.check_in.date() if attendance.check_in else None

        body = Markup(
            '<strong>\u23f0 Your Return Has Not Been Confirmed</strong><br/>'
            '<b>Attendance recorded:</b> %(punch)s<br/>'
            '<b>Your vacation:</b> %(date_from)s \u2192 %(date_to)s<br/>'
            '<i>The system still shows you as on vacation. Your direct '
            'manager, %(manager)s, has to confirm the date you actually '
            'returned. Until they do, your monthly payslip cannot be '
            'processed \u2014 please ask them to open this request and '
            'press <b>Confirm Return</b>.</i>'
        ) % {
            'punch': punch_date or '',
            'date_from': self.request_date_from,
            'date_to': self.request_date_to,
            'manager': manager.name if manager else _('your direct manager'),
        }

        notified = False
        if partner:
            # Inbox item on the leave itself, so the employee can open it.
            self.sudo().message_notify(
                partner_ids=partner.ids,
                subject=_('Your return from vacation is not confirmed'),
                body=body,
            )
            notified = True

        # message_notify delivers to inbox OR email depending on the
        # recipient's notification_type, so the email is sent separately to
        # reach an employee who never signs in to Odoo.
        notified = self._send_return_punch_email(punch_date) or notified

        if notified:
            self.sudo().write({
                'x_return_punch_notified_on': fields.Datetime.now(),
            })
        return notified

    def _send_return_punch_email(self, punch_date):
        """Email the employee's work address. False when there is none."""
        self.ensure_one()
        if not self.employee_id.sudo().work_email:
            return False
        template = self.env.ref(
            'KSW_annual_leave.mail_template_return_punch_unconfirmed',
            raise_if_not_found=False,
        )
        if not template:
            return False
        template.sudo().with_context(
            ksw_punch_date=punch_date,
        ).send_mail(self.id, force_send=False)
        return True

    # ==================================================================
    # Multi-Step Approval: can_approve / can_validate overrides
    # ==================================================================

    @api.depends('state', 'employee_id', 'department_id', 'holiday_status_id')
    def _compute_can_approve(self):
        """Hide the standard 'Approve' button for annual_multi leaves."""
        annual_multi = self.filtered(self._is_annual_multi)
        remaining = self - annual_multi
        if remaining:
            super(HrLeave, remaining)._compute_can_approve()
        for leave in annual_multi:
            leave.can_approve = False

    @api.depends('state', 'employee_id', 'department_id', 'holiday_status_id')
    def _compute_can_validate(self):
        """Hide the standard 'Validate' button for annual_multi leaves."""
        annual_multi = self.filtered(self._is_annual_multi)
        remaining = self - annual_multi
        if remaining:
            super(HrLeave, remaining)._compute_can_validate()
        for leave in annual_multi:
            leave.can_validate = False

    # Once the GM has given final approval, the decision is locked in —
    # only the HR confirmation step and the return-date confirmation flow
    # remain. Refuse no longer applies from here on.
    _REFUSE_LOCKED_STATES = frozenset({'pending_employee_signature', 'approved'})

    @api.depends_context('uid')
    @api.depends('state', 'employee_id', 'department_id',
                 'x_annual_approval_state', 'holiday_status_id')
    def _compute_can_refuse(self):
        """Hide 'Refuse' once an annual_multi leave has cleared GM final approval.

        Refuse remains available through pending_gm_final so an approver can
        still reject the request outright instead of advancing it. Once GM
        final approval is done (pending_employee_signature or approved),
        refusing no longer makes sense.

        The Settings Administrator keeps the button — they are the only role
        allowed to undo a finalised request (_check_final_reversal_rights).
        """
        is_admin = self.env.su or self.env.user.has_group(SETTINGS_ADMIN_GROUP)
        annual_multi_done = self.env['hr.leave'] if is_admin else self.filtered(
            lambda l: self._is_annual_multi(l)
            and l.x_annual_approval_state in self._REFUSE_LOCKED_STATES
        )
        remaining = self - annual_multi_done
        if remaining:
            super(HrLeave, remaining)._compute_can_refuse()
        for leave in annual_multi_done:
            leave.can_refuse = False

    @api.depends_context('uid')
    @api.depends('state', 'employee_id', 'x_annual_approval_state',
                 'holiday_status_id', 'first_approver_id', 'second_approver_id')
    def _compute_can_cancel(self):
        """Hide 'Cancel' once anybody has approved the request.

        Odoo lets an employee cancel their own *approved* leave through the
        Cancel wizard. KSW policy is the opposite: the request stops being
        the employee's the moment an approver acts on it, and once it is
        finalised only the Settings Administrator may undo it.
        """
        super()._compute_can_cancel()
        if self.env.su or self.env.user.has_group(SETTINGS_ADMIN_GROUP):
            # The mirror case: core only offers Cancel on the user's **own**
            # leave (`is_own_leave` in _get_next_states_by_state), so without
            # this the administrator we just made the sole owner of the
            # reversal routes cannot cancel anybody else's request.
            for leave in self:
                if not leave.can_cancel and leave.state in (
                        'validate1', 'validate', 'refuse'):
                    leave.can_cancel = True
            return
        for leave in self:
            if leave.can_cancel and (
                    leave._is_finalised() or leave._has_approver_action()):
                leave.can_cancel = False

    @api.depends_context('uid')
    @api.depends('state', 'employee_id', 'department_id')
    def _compute_can_back_to_approve(self):
        """'Back to Approval' only exists on a validated leave — i.e. always
        on a finalised one — so it is Settings-Administrator only."""
        super()._compute_can_back_to_approve()
        if self.env.su or self.env.user.has_group(SETTINGS_ADMIN_GROUP):
            return
        for leave in self:
            if leave.can_back_to_approve and leave._is_finalised():
                leave.can_back_to_approve = False

    # ==================================================================
    # Finalised requests: reversal restricted to the Settings Administrator
    # ==================================================================

    # Every ``state`` transition that walks a request *backwards*. Guarded in
    # write() so RPC callers cannot sidestep the action methods below.
    _REVERSAL_STATES = frozenset({'refuse', 'cancel', 'confirm', 'draft'})

    def _is_finalised(self):
        """True once the request may no longer be undone by a normal user.

        Two independent finish lines, because the KSW chains do not use the
        stock ``state`` field to record their progress:

        * ``state == 'validate'`` — covers every ordinary leave type
          (sick, business trip, umrah, the stock 1/2-step flows);
        * a KSW multi-step chain (annual / unpaid / EOS) that cleared **GM
          final approval** — those sit in ``state == 'confirm'`` right up
          until HR confirms the signed form, so ``state`` alone sees nothing.

        KSW_payroll and KSW_eos_leave extend this with "the leave already has
        a confirmed (done) payslip".
        """
        self.ensure_one()
        if self.state == 'validate':
            return True
        return bool(
            self._uses_multi_step_chain(self)
            and self.x_annual_approval_state in self._REFUSE_LOCKED_STATES
        )

    def _has_confirmed_payslip(self):
        """True when a **confirmed (done)** payslip hangs off this request.

        Overridden in KSW_payroll (vacation payslip) and KSW_eos_leave (EOS
        payslip), exactly like `_is_finalised`. Split out from it because the
        admin return needs to refuse *only* this case: reversing a request
        whose slip is already paid would strand a paid payslip on a
        mid-chain request, and cancelling it re-collects its installments
        next month (KSWCO SLIP/11307).
        """
        self.ensure_one()
        return False

    def _release_payslips_for_reversal(self, what):
        """Hook: clear a confirmed settlement payslip out of a reversal's way.

        Base is a no-op — without payroll installed there is no payslip to
        release. KSW_payroll (vacation) and KSW_eos_leave (EOS) override it
        to **cancel an auto-confirmed settlement**, which puts its loan and
        deduction installments back to pending so a later payroll run
        collects them, and to **refuse outright** when a payroll officer
        confirmed the slip by hand — that is a person asserting the money
        was paid, and releasing those installments would re-collect them
        from an employee who already paid (KSWCO SLIP/11307).

        :param what: what the caller is doing, for the error message.
        """
        return

    def _has_approver_action(self):
        """True once any approver has confirmed a step on this request.

        Used for the employee's own delete/cancel window: it closes as soon
        as somebody in the chain has acted, not only at final approval.
        """
        self.ensure_one()
        if self._uses_multi_step_chain(self):
            # The chain starts at 'pending_dm'; anything beyond it means a
            # step was signed off. A GM return-to-approver that lands back on
            # 'pending_dm' clears every stamp, so it reopens the window too.
            return self.x_annual_approval_state not in (False, 'pending_dm')
        return bool(
            self.state in ('validate1', 'validate')
            or self.first_approver_id
            or self.second_approver_id
        )

    def _check_final_reversal_rights(self, what):
        """Guard every route that undoes a finalised time off request.

        Same rationale as ``hr.payslip._check_payroll_manager``: view-level
        ``invisible=`` / ``can_refuse`` is cosmetic, this is the check that
        holds over RPC. ``self.env.su`` stays exempt so internal flows
        (payslip cancellation, employee archiving, crons) keep working —
        ``sudo()`` is not reachable from the web client.
        """
        if self.env.su or self.env.user.has_group(SETTINGS_ADMIN_GROUP):
            return
        if any(leave._is_finalised() for leave in self):
            raise UserError(_(
                'This time off request is already approved and can no longer '
                'be %s. Only the system administrator can do that.'
            ) % what)

    def _action_user_cancel(self, reason=None):
        """The Cancel wizard is another way out of an approved request.

        ``_force_cancel`` writes the state through ``sudo()``, so the write()
        guard never sees it — check here instead.
        """
        self._check_final_reversal_rights(_('cancelled'))
        is_admin = self.env.su or self.env.user.has_group(SETTINGS_ADMIN_GROUP)
        if not (is_admin or self.env.user.has_group(
                'KSW_annual_leave.group_leave_officer')):
            if any(leave._has_approver_action() for leave in self):
                raise UserError(_(
                    'This time off request has already been approved by one '
                    'of the approvers and can no longer be cancelled. Ask HR '
                    'to refuse it instead.'))
        if is_admin and not self.env.su:
            # Cancelling posts to the chatter, and mail.message create is
            # gated on access to the document. The administrator's leave
            # scope depends on which HR tier they hold; this action must not
            # (auth was settled above — gotcha #11).
            result = super(HrLeave, self.sudo())._action_user_cancel(reason)
        else:
            result = super()._action_user_cancel(reason)
        # A cancelled request keeps its x_annual_approval_state ('approved'),
        # so only the state change says GM final no longer stands — which is
        # precisely what _is_past_gm_final reads first.  sudo() for the same
        # reason as above: _force_cancel already ran elevated.
        self.sudo()._sync_gm_final_state()
        return result

    # ==================================================================
    # Write override — re-check allocation validity on toggle changes
    # ==================================================================

    # Fields that only the HR Approver role may set to meaningful values
    _HR_ONLY_FIELDS = frozenset({
        'x_penalty_amount', 'x_penalty_description',
        'x_iqama_renewal_amount', 'x_iqama_renewal_description',
    })
    # Fields that only the Accounting Approver role may set to meaningful values
    _ACC_ONLY_FIELDS = frozenset({
        'x_remaining_loans', 'x_remaining_loans_description',
        'x_flight_ticket_amount', 'x_flight_ticket_description',
    })
    # Fields that only the System Administrator may set to meaningful
    # values. Clearing them stays open to everyone, like the role fields
    # above: _compute_duration and _reset_annual_multi_fields clear them.
    _ADMIN_ONLY_FIELDS = frozenset({
        'x_is_custom_consumption', 'x_custom_consumption_days',
    })

    def _check_custom_consumption_rights(self, vals):
        if self.env.su or self.env.user.has_group(SETTINGS_ADMIN_GROUP):
            return
        if any(vals[k] for k in self._ADMIN_ONLY_FIELDS & set(vals)):
            raise UserError(_(
                'Only the System Administrator can set a custom number of '
                'days to consume from the annual leave balance.'))

    @api.constrains('x_is_custom_consumption', 'x_custom_consumption_days',
                    'x_is_full_clearance', 'x_excess_days_accepted',
                    'request_date_from', 'request_date_to', 'holiday_status_id')
    def _check_custom_consumption(self):
        for leave in self.filtered('x_is_custom_consumption'):
            # Settle the duration first: _compute_duration clears the flag
            # when the request no longer fits the balance or is no longer
            # annual, exactly as it clears Full Balance Clearance.
            leave.number_of_days
            if not leave.x_is_custom_consumption:
                continue
            if not self._is_annual_leave(leave):
                raise ValidationError(_(
                    'A custom balance consumption is only possible on an '
                    'annual leave request.'))
            if leave.x_is_full_clearance or leave.x_excess_days_accepted:
                raise ValidationError(_(
                    'Custom Balance Consumption cannot be combined with Full '
                    'Balance Clearance or Accept Excess as Unpaid. Choose one.'))
            requested = self._annual_cal_days(leave)[0]
            # Leaves this request out, approved or not.
            balance = self._get_remaining_balance(leave)
            days = leave.x_custom_consumption_days
            # 4 dp, the precision the balance is accrued in.
            if (float_round(days - requested, 4) < 0
                    or float_round(days - balance, 4) > 0):
                raise ValidationError(_(
                    'Days to Consume must be between the days requested '
                    '(%(requested)s) and the remaining balance (%(balance)s). '
                    'You entered %(days)s.',
                    requested='%g' % requested,
                    balance='%.2f' % balance,
                    days='%g' % days))

    @api.onchange('x_is_custom_consumption')
    def _onchange_custom_consumption(self):
        # Start from the days requested: the lower end of the range.
        for leave in self:
            if leave.x_is_custom_consumption and not leave.x_custom_consumption_days:
                leave.x_custom_consumption_days = self._annual_cal_days(leave)[0]

    # ── The employee's own request, once somebody has signed it ─────────
    # What the approvers put their names to. After the first approval the
    # employee may no longer change it (KSW chains stay in state 'confirm'
    # all the way to HR's Step 6, so the record rule alone let them edit
    # dates after GM final approval).
    _OWNER_FROZEN_FIELDS = frozenset({
        'employee_id', 'holiday_status_id',
        'request_date_from', 'request_date_to', 'date_from', 'date_to',
        'request_unit_half', 'request_unit_hours', 'request_date_from_period',
        'request_hour_from', 'request_hour_to',
        'x_is_full_clearance', 'x_excess_days_accepted',
        'x_is_custom_consumption', 'x_custom_consumption_days',
    })
    # Figures the system derives. Never the employee's to set, at any step.
    _DERIVED_FIELDS = frozenset({
        'number_of_days', 'number_of_hours',
        'x_annual_portion_days', 'x_unpaid_portion_days',
        'x_actual_vacation_days', 'x_clearance_balance',
        'x_balance_snapshot',
    })
    # Filled by an approver role. The role guard below stops anyone else
    # *setting* them; the employee may not clear them either.
    _OWNER_UNTOUCHABLE_FIELDS = frozenset({
        'x_financial_consideration_excess',
        'x_financial_consideration_excess_description',
        'x_eos_unpaid_days', 'x_eos_termination_reason',
        'x_eos_previous_payments', 'x_eos_notice_pay',
    })

    def _owned_by_current_user(self):
        user = self.env.user
        return self.sudo().filtered(
            lambda l: l.employee_id.user_id == user).with_env(self.env)

    def _left_owners_hands(self):
        """True once any approver has signed this request."""
        self.ensure_one()
        leave = self.sudo()
        if self._uses_multi_step_chain(leave):
            return leave.x_annual_approval_state not in (
                False, 'draft', 'pending_dm')
        return leave.state not in ('draft', 'confirm')

    def _check_owner_edit(self, vals):
        """Refuse the employee changing what approvers already decided."""
        if self.env.su:
            return
        owned = self._owned_by_current_user()
        if not owned:
            return
        guarded = (self._DERIVED_FIELDS | self._OWNER_UNTOUCHABLE_FIELDS
                   | self._ACC_ONLY_FIELDS | self._HR_ONLY_FIELDS)
        for leave in owned.sudo():
            frozen = guarded | (self._OWNER_FROZEN_FIELDS
                                if leave._left_owners_hands() else frozenset())
            changed = []
            for fname in set(vals) & frozen:
                if fname not in leave._fields:
                    continue
                field = leave._fields[fname]
                new = field.convert_to_record(
                    field.convert_to_cache(vals[fname], leave), leave)
                if new != leave[fname]:
                    changed.append(field.string or fname)
            if changed:
                raise UserError(_(
                    'You cannot change %(fields)s on your own time off request '
                    '%(leave)s. Once an approver has signed it, the request can '
                    'only be changed by returning it; calculated and approver '
                    'figures are never yours to set.',
                    fields=', '.join(sorted(changed)),
                    leave=leave.display_name))

    def write(self, vals):
        """Re-trigger allocation validity on save for annual leaves.

        Two gaps we plug here:

        1. Base hr.leave.write() only calls _check_validity() when
           ``request_date_from`` (or date_from/to, holiday_status_id,
           employee_id, state) is in vals.  The base list has a typo —
           ``'request_date_from'`` appears twice and ``'request_date_to'``
           is missing — so modifying only the end date silently skips
           the check.  We explicitly cover all four date keys for
           annual leaves.

        2. Toggling x_excess_days_accepted or x_is_full_clearance
           changes number_of_days via _compute_duration but base does
           not re-check allocations on those field changes.

        Important UX choice: validation is **not** raised eagerly when
        the user only toggles a checkbox back-and-forth mid-edit.  Base
        already raises ValidationError at save-time when date/state/
        employee/type/toggle keys are in vals (covered below).  We also
        re-check at the start of each action_*_approve so advancing the
        multi-step chain never lets an out-of-balance leave through.

        The _skip_toggle_validity context flag is set by _compute_duration
        when auto-clearing stale toggles — those internal clears should
        NOT trigger validity checks (the compute is still in progress).
        """
        # A step the unit switched off is passed on to the next one that runs.
        if self._ksw_unit_redirect_write(vals, 'x_annual_approval_state'):
            return True
        self._check_owner_edit(vals)
        self._check_not_own_approval(vals)
        self._check_chain_write(vals)
        # Days at step: the clock restarts whenever the request moves.
        if ('state' in vals or 'x_annual_approval_state' in vals) and 'x_step_since' not in vals:
            vals = dict(vals, x_step_since=fields.Datetime.now())

        # Walking a finalised request backwards is Settings-Administrator
        # only. Guarding write() and not just the action_* methods closes the
        # direct-RPC route: core's own _check_approval_update happily lets the
        # employee's leave manager write state='refuse' on a validated leave.
        if vals.get('state') in self._REVERSAL_STATES:
            self._check_final_reversal_rights(_('reversed'))

        # Record rules only see the pre-write values, so re-pointing a
        # request at somebody outside the delegation would otherwise slip
        # past the scope-gated assistant rule.
        if vals.get('employee_id'):
            self._check_assistant_employee_scope(
                self.env['hr.employee'].sudo().browse(vals['employee_id']))

        # Enforce role-based write restrictions for sensitive fields.
        # Clearing fields to 0/False (e.g. from _reset_annual_multi_fields)
        # is allowed for all roles; only *setting* meaningful values is guarded.
        if not self.env.su:
            hr_set = {k for k in vals if k in self._HR_ONLY_FIELDS and vals[k]}
            if hr_set and not self.env.user.has_group(
                    'KSW_annual_leave.group_annual_leave_hr'):
                raise UserError(
                    'Only HR Approvers can fill in penalty, iqama renewal, '
                    'and flight ticket fields.')
            acc_set = {k for k in vals if k in self._ACC_ONLY_FIELDS and vals[k]}
            # For commission / other-deduction lines: treat create (0) or
            # update (1) commands as writes
            line_cmds = (vals.get('x_commission_line_ids', [])
                         + vals.get('x_deduction_line_ids', []))
            has_line_write = any(
                isinstance(cmd, (list, tuple)) and cmd[0] in (0, 1)
                for cmd in line_cmds
            )
            if (acc_set or has_line_write) and not self.env.user.has_group(
                    'KSW_annual_leave.group_annual_leave_acc'):
                raise UserError(
                    'Only Accounting Approvers can fill in commission, '
                    'other deduction, loan, and flight ticket fields.')
            self._check_custom_consumption_rights(vals)

        # A confirmed return date may still be corrected, but only by the
        # employee's leave manager (the same person who confirmed it).
        # View-level readonly is cosmetic — this is the real gate.
        amended_from = {}
        if 'x_return_date' in vals:
            new_date = fields.Date.to_date(vals['x_return_date'])
            for leave in self:
                if (leave.x_return_state != 'hr_confirmed'
                        or leave.x_return_date == new_date):
                    continue
                if not self.env.su:
                    leave._check_can_edit_return_date()
                amended_from[leave.id] = leave.x_return_date

        # Snapshot the pre-write leave type so _resync_multi_step_chain can
        # tell a genuine type switch from a re-save of the same type. The
        # *type id* is needed, not just its validation type: EOS types are
        # 'annual_multi' too, so Annual -> EOS is a real chain restart even
        # though the validation type never changes.
        types_before = {}
        if 'holiday_status_id' in vals:
            types_before = {l.id: l.holiday_status_id.id for l in self}

        result = super().write(vals)

        for leave in self.filtered(lambda l: l.id in amended_from):
            leave.sudo().message_post(
                body=Markup(
                    '<strong>📅 Return Date Amended</strong><br/>'
                    '<b>Was:</b> %(old)s<br/>'
                    '<b>Now:</b> %(new)s<br/>'
                    '<b>Changed by:</b> %(user)s<br/>'
                    '<i>Vacation/monthly payroll figures that depend on the '
                    'return date may need to be recomputed.</i>'
                ) % {
                    'old': amended_from[leave.id] or '—',
                    'new': leave.x_return_date or '—',
                    'user': self.env.user.name,
                },
                subtype_xmlid='mail.mt_note',
            )
            # A corrected return date moves the covered period and the
            # accrual restart with it.
            leave._apply_confirmed_return()

        # Keep the multi-step chain in sync with the leave type. Runs AFTER
        # super() so holiday_status_id (and the stored relateds derived from
        # it) already carry the new value, and before the
        # _skip_toggle_validity early return below — that flag is about
        # allocation re-validation, not about the chain.
        if types_before:
            self._resync_multi_step_chain(types_before)

        if self.env.context.get('_skip_toggle_validity'):
            return result

        # After the early return: a compute clearing an option is not a
        # new request, and the balance does not move with an option.
        if self._BALANCE_SNAPSHOT_KEYS & vals.keys():
            self._stamp_balance_snapshot()

        # Keys that must re-trigger _check_validity for annual leaves.
        # Covers the base typo (missing request_date_to) + toggle
        # changes that alter number_of_days through _compute_duration.
        revalidate_keys = {
            'request_date_from', 'request_date_to',
            'date_from', 'date_to',
            'x_excess_days_accepted', 'x_is_full_clearance',
            'x_is_custom_consumption', 'x_custom_consumption_days',
        }
        if revalidate_keys & vals.keys():
            annual_to_check = self.filtered(
                lambda l: self._is_annual_leave(l)
                and l.holiday_status_id.requires_allocation
                and l.state not in ('cancel', 'refuse')
            )
            if annual_to_check:
                annual_to_check._check_validity()
                self.env['hr.leave.allocation'].invalidate_model(
                    ['leaves_taken', 'max_leaves'])

        return result

    # ==================================================================
    # Multi-Step Approval: keep the chain in sync with the leave type
    # ==================================================================

    _CHAIN_RESYNC_MESSAGES = {
        'started': 'Approval chain started — this leave type uses the KSW '
                   'multi-step approval chain.',
        'restarted': 'Approval chain restarted from Direct Manager — the '
                     'approvals already recorded were given for the previous '
                     'leave type and no longer apply.',
        'repaired': 'Approval chain re-synchronised with the leave type.',
        'cleared': 'Approval chain cleared — this leave type uses the '
                   'standard approval flow.',
    }

    def _resync_multi_step_chain(self, types_before=None):
        """Re-sync ``x_annual_approval_state`` with the current leave type.

        ``x_annual_approval_state`` used to be stamped at create() time only,
        so a leave whose type was edited afterwards kept whatever the
        *original* type implied: a Sick -> Annual switch left the field False
        (the KSW statusbar is hidden and the record falls back to the stock
        2-step bar), and an Annual -> Sick switch left a stale ``pending_*``
        value behind (which hides the *stock* statusbar instead).

        This method reconciles the two and is safe to call repeatedly — it is
        a no-op once the record is consistent, so simply re-saving a record
        broken by the old behaviour heals it.

        Only draft/confirm records are touched. From validate1 onwards the
        decision is made and the type field is readonly in the view; a
        programmatic write at that point must not silently rewind approvals.

        :param types_before: optional {leave_id: previous holiday_status_id}
            captured before the write. Needed to tell a genuine type switch
            from a re-save: Annual and EOS are both ``annual_multi``, so the
            validation type alone cannot tell them apart. When omitted, only
            the self-healing branches fire.
        """
        types_before = types_before or {}
        for leave in self:
            if leave.state not in ('draft', 'confirm'):
                continue

            wants_chain = self._uses_multi_step_chain(leave)
            current = leave.x_annual_approval_state
            type_changed = (
                leave.id in types_before
                and types_before[leave.id] != leave.holiday_status_id.id
            )

            if wants_chain and not current:
                # Switched into a chain, or a record broken by the old code.
                reason = 'started' if type_changed else 'repaired'
            elif not wants_chain and current:
                # Switched out of a chain: drop it so the stock statusbar and
                # the standard Approve/Validate buttons come back.
                leave._reset_chain_for_type_change(notify=False)
                leave._post_chain_resync_note('cleared')
                continue
            elif wants_chain and current and type_changed:
                if current == 'pending_dm':
                    # Nothing approved yet — clear the type-specific figures
                    # but stay at step 1 without re-notifying the DM.
                    leave._reset_chain_for_type_change(notify=False)
                    leave.sudo().write({
                        'x_annual_approval_state': 'pending_dm'})
                    continue
                # Approvals already given were given for a *different* leave
                # type and no longer mean anything. Restart from the top.
                reason = 'restarted'
            else:
                continue

            leave._reset_chain_for_type_change(notify=True)
            leave._post_chain_resync_note(reason)

    def _reset_chain_for_type_change(self, notify):
        """Clear every chain stamp and, when entering a chain, restart at DM.

        sudo() is required on two counts: _reset_annual_multi_fields unlinks
        x_commission_line_ids / x_deduction_line_ids (unlink is granted to
        group_leave_officer only,
        yet the chain reaches pending_acc while state is still 'confirm' and
        the type field is still editable), and the reset writes fields behind
        the _HR_ONLY_FIELDS / _ACC_ONLY_FIELDS role guards.

        _skip_toggle_validity suppresses the redundant _check_validity that
        the reset's own write() would trigger through x_excess_days_accepted /
        x_is_full_clearance — base hr.leave.write already validated the new
        type inside the enclosing super() call.
        """
        self.ensure_one()
        record = self.sudo().with_context(_skip_toggle_validity=True)
        record._reset_annual_multi_fields()
        if notify:
            record.write({'x_annual_approval_state': 'pending_dm'})
            # Notify as the acting user (not sudo) so the DM sees who made
            # the change. leave_manager_id carries no field-level groups= and
            # the pending_dm branch never dereferences a res.groups, so this
            # is safe for employee-level users — it is the same call create()
            # already makes on their behalf.
            self._notify_pending_approvers(self, 'pending_dm')

    def _post_chain_resync_note(self, reason):
        self.ensure_one()
        self.sudo().message_post(
            body=Markup(
                '<strong>🔄 Leave Type Changed</strong><br/>'
                '<b>New type:</b> %(type)s<br/>'
                '<b>Changed by:</b> %(user)s<br/>'
                '<i>%(detail)s</i>'
            ) % {
                'type': self.holiday_status_id.display_name or '—',
                'user': self.env.user.name,
                'detail': self._CHAIN_RESYNC_MESSAGES[reason],
            },
            subtype_xmlid='mail.mt_note',
        )

    # ==================================================================
    # Multi-Step Approval: create hook
    # ==================================================================

    @api.model_create_multi
    def create(self, vals_list):
        # Checked before super() so a Manager Assistant filing for someone
        # outside their delegation gets an explanatory UserError rather
        # than the bare AccessError the create record rule would raise.
        for vals in vals_list:
            if vals.get('employee_id'):
                self._check_assistant_employee_scope(
                    self.env['hr.employee'].sudo().browse(vals['employee_id']))
        if not self.env.su:
            # A stored compute takes a value given at create as-is, so an
            # employee could file a request with his own number_of_days.
            # Drop the derived and approver figures; the computes and the
            # approvers fill them.
            own_employee_ids = set(self.env.user.employee_ids.ids)
            strip = self._DERIVED_FIELDS | self._OWNER_UNTOUCHABLE_FIELDS
            for vals in vals_list:
                if vals.get('employee_id') in own_employee_ids:
                    for fname in strip & set(vals):
                        vals.pop(fname)
                self._check_custom_consumption_rights(vals)
        records = super().create(vals_list)
        records._stamp_balance_snapshot()
        for leave in records:
            # Deliberately _is_annual_multi, NOT _uses_multi_step_chain:
            # KSW_unpaid_leave.create() stamps its own leaves after its own
            # super() call, so widening this check would stamp and notify
            # twice for unpaid leaves. The chain/type re-sync in write()
            # (_resync_multi_step_chain) is the one that uses the hook.
            if self._is_annual_multi(leave):
                leave.sudo().write({'x_annual_approval_state': 'pending_dm'})
                # In Odoo 19, leaves are created directly in 'confirm' state
                # (no action_confirm). Notify the DM here.
                self._notify_pending_approvers(leave, 'pending_dm')
        return records

    # ==================================================================
    # Multi-Step Approval: action_approve intercept
    # ==================================================================

    def action_approve(self, check_state=True):
        """Intercept annual_multi leaves — route through multi-step."""
        annual_multi = self.filtered(self._is_annual_multi)
        remaining = self - annual_multi

        if annual_multi:
            for leave in annual_multi:
                if leave.x_annual_approval_state == 'pending_dm':
                    leave.action_dm_approve()

        if remaining:
            return super(HrLeave, remaining).action_approve(
                check_state=check_state)
        return True

    # ==================================================================
    # Multi-Step Approval: Step-by-step action methods
    # ==================================================================

    def _check_annual_approval_can_advance(self):
        """Validate that an annual leave is fit to move to the next step.

        Re-runs the allocation check because the multi-step chain writes
        only ``x_annual_approval_state`` (not ``state``), so base
        hr.leave's state-change validation never fires.  Without this
        guard, an employee whose dates were edited to exceed the
        balance (with all toggles cleared) could still be approved.
        """
        annual_to_check = self.filtered(
            lambda l: self._is_annual_leave(l)
            and l.holiday_status_id.requires_allocation
            and l.state not in ('cancel', 'refuse')
        )
        if annual_to_check:
            annual_to_check._check_validity()

    def action_dm_approve(self):
        """Step 1: Direct Manager approves the initial request."""
        self = self.with_context(ksw_leave_step=LEAVE_STEP)
        self._check_annual_approval_can_advance()
        for leave in self:
            if leave.x_annual_approval_state != 'pending_dm':
                raise UserError(
                    'This leave is not pending DM approval.')
            if not self.env.su:
                dm = leave._ksw_dm_user()
                if dm:
                    # DM is configured: only that specific user may approve
                    if dm != self.env.user:
                        raise UserError(
                            'Only %s (the leave manager) can approve this step.'
                            % dm.name
                        )
                else:
                    # No DM configured: HR Approver acts as fallback
                    if not self.env.user.has_group(
                            'KSW_annual_leave.group_annual_leave_hr'):
                        raise UserError(
                            'No Direct Manager is configured for this employee. '
                            'An HR Approver must perform this step.'
                        )
            leave.write({
                'x_annual_approval_state': 'pending_hr',
                'x_dm_approved_by': self.env.user.employee_id.id,
                'x_dm_approved_date': fields.Datetime.now(),
            })
            leave.message_post(
                body=Markup(
                    '<strong>✅ Step 1 — DM Approval</strong><br/>'
                    '<b>Approved by:</b> %(approver)s<br/>'
                    '<b>Employee:</b> %(employee)s<br/>'
                    '<b>Leave Period:</b> %(date_from)s → %(date_to)s'
                    '<br/><b>Days:</b> %(days)s'
                ) % {
                    'approver': self.env.user.name,
                    'employee': leave.employee_id.name,
                    'date_from': leave.request_date_from,
                    'date_to': leave.request_date_to,
                    'days': leave.number_of_days,
                },
                subtype_xmlid='mail.mt_note',
            )
            self._notify_pending_approvers(leave, 'pending_hr')

        # The DM no longer gets an 'Update Attendance Sheet' dialog here
        # (removed Sept 2026): it asked him to mark a vacation that could
        # still be refused four steps later, nothing undid it, and most
        # dismissed it. The sheet is now settled automatically when the
        # vacation actually starts, at GM final approval, and released on
        # every route back (KSW_unpaid_leave: vacation_sheet_settlement).

    def action_hr_approve(self):
        """Step 2: HR approves and fills penalty + iqama renewal."""
        self = self.with_context(ksw_leave_step=LEAVE_STEP)
        self._check_group(
            'KSW_annual_leave.group_annual_leave_hr',
            'Only HR Approvers can approve this step.',
        )
        self._check_annual_approval_can_advance()
        for leave in self:
            if leave.x_annual_approval_state != 'pending_hr':
                raise UserError(
                    'This leave is not pending HR approval.')
            if not self.env.su and leave._ksw_signed_manager_step():
                # 19 KSWCO requests had both steps signed by one person (Dec 2026).
                raise UserError(self.env._(
                    'You approved this request as its manager: another HR approver checks it.'))
            leave.write({
                'x_annual_approval_state': 'pending_gm_initial',
                'x_hr_approved_by': self.env.user.employee_id.id,
                'x_hr_approved_date': fields.Datetime.now(),
            })
            body = Markup(
                '<strong>✅ Step 2 — HR Approval</strong><br/>'
                '<b>Approved by:</b> %(user)s<br/>'
            ) % {'user': self.env.user.name}
            if leave.x_penalty_amount:
                body += Markup(
                    '<b>Penalty:</b> %(amt).2f SAR'
                ) % {'amt': leave.x_penalty_amount}
                if leave.x_penalty_description:
                    body += Markup(' — %(desc)s') % {
                        'desc': leave.x_penalty_description}
                body += Markup('<br/>')
            if leave.x_iqama_renewal_amount:
                body += Markup(
                    '<b>Iqama Renewal:</b> %(amt).2f SAR'
                ) % {'amt': leave.x_iqama_renewal_amount}
                if leave.x_iqama_renewal_description:
                    body += Markup(' — %(desc)s') % {
                        'desc': leave.x_iqama_renewal_description}
                body += Markup('<br/>')
            if leave.x_flight_ticket_amount:
                body += Markup(
                    '<b>Flight Ticket:</b> %(amt).2f SAR'
                ) % {'amt': leave.x_flight_ticket_amount}
                if leave.x_flight_ticket_description:
                    body += Markup(' — %(desc)s') % {
                        'desc': leave.x_flight_ticket_description}
                body += Markup('<br/>')
            leave.message_post(
                body=body,
                subtype_xmlid='mail.mt_note',
            )
            self._notify_pending_approvers(leave, 'pending_gm_initial')

    def action_gm_initial_approve(self):
        """Step 3: GM gives initial approval (read-only review)."""
        self = self.with_context(ksw_leave_step=LEAVE_STEP)
        self._check_annual_approval_can_advance()
        for leave in self:
            self._check_department_gm(leave)
            if leave.x_annual_approval_state != 'pending_gm_initial':
                raise UserError(
                    'This leave is not pending GM initial approval.')
            leave.write({
                'x_annual_approval_state': 'pending_acc',
                'x_gm_initial_approved_by':
                    self.env.user.employee_id.id,
                'x_gm_initial_approved_date': fields.Datetime.now(),
            })
            leave.message_post(
                body=Markup(
                    '<strong>✅ Step 3 — GM Initial Approval</strong>'
                    '<br/><b>Approved by:</b> %(approver)s'
                ) % {'approver': self._ksw_gm_signature_label(leave)},
                subtype_xmlid='mail.mt_note',
            )
            self._notify_pending_approvers(leave, 'pending_acc')

    def action_acc_approve(self):
        """Step 4: Accounting approves and fills flight ticket."""
        self = self.with_context(ksw_leave_step=LEAVE_STEP)
        self._check_annual_approval_can_advance()
        for leave in self:
            self._check_department_accountant(leave)
            if leave.x_annual_approval_state != 'pending_acc':
                raise UserError(
                    'This leave is not pending accounting approval.')
            leave.write({
                'x_annual_approval_state': 'pending_gm_final',
                'x_acc_approved_by': self.env.user.employee_id.id,
                'x_acc_approved_date': fields.Datetime.now(),
            })
            body = Markup(
                '<strong>✅ Step 4 — Accounting Approval</strong><br/>'
                '<b>Approved by:</b> %(user)s<br/>'
            ) % {'user': self.env.user.name}
            if leave.x_commission_line_ids:
                body += Markup('<b>Additional Commissions:</b><br/>')
                for line in leave.x_commission_line_ids:
                    body += Markup(
                        '&nbsp;&nbsp;• %(name)s: %(amt).2f SAR<br/>'
                    ) % {'name': line.name, 'amt': line.amount}
                body += Markup(
                    '<b>Total:</b> %(total).2f SAR<br/>'
                ) % {'total': leave.x_additional_commissions}
            if leave.x_remaining_loans:
                body += Markup(
                    '<b>Remaining Loans:</b> %(amt).2f SAR'
                ) % {'amt': leave.x_remaining_loans}
                if leave.x_remaining_loans_description:
                    body += Markup(' — %(desc)s') % {
                        'desc': leave.x_remaining_loans_description}
                body += Markup('<br/>')
            if leave.x_deduction_line_ids:
                body += Markup('<b>Other Deductions:</b><br/>')
                for line in leave.x_deduction_line_ids:
                    body += Markup(
                        '&nbsp;&nbsp;• %(name)s: %(amt).2f SAR<br/>'
                    ) % {'name': line.name, 'amt': line.amount}
                body += Markup(
                    '<b>Total:</b> %(total).2f SAR<br/>'
                ) % {'total': leave.x_other_deductions}
            leave.message_post(
                body=body,
                subtype_xmlid='mail.mt_note',
            )
            self._notify_pending_approvers(leave, 'pending_gm_final')

    def action_gm_final_approve(self):
        """Step 5: GM gives final approval, which approves the request.

        Creates the vacation payslip (all financial data is now ready),
        validates the leave, and leaves one HR task: filing the signed form
        (Step 6). The decision is the GM's; the form is evidence, so it no
        longer holds the request in "not approved" (Dec 2026: HR filed it
        17 days after the GM at p90, and until then Attendance counted the
        vacation as absences and the manager could not confirm the return).
        """
        self = self.with_context(ksw_leave_step=LEAVE_STEP)
        self._check_annual_approval_can_advance()
        for leave in self:
            self._check_department_gm(leave)
            if leave.x_annual_approval_state != 'pending_gm_final':
                raise UserError(
                    'This leave is not pending GM final approval.')

            leave.write({
                'x_annual_approval_state': 'pending_employee_signature',
                'x_gm_final_approved_by':
                    self.env.user.employee_id.id,
                'x_gm_final_approved_date': fields.Datetime.now(),
            })

            # Create the vacation payslip *before* opening the return:
            # x_return_state is the payslip guard, and this slip is the one
            # legitimate exception to it.
            leave._create_vacation_payslip()

            # The employee leaves on the GM's signature, not on HR's filing
            # of the signed form days later: the request is approved here and
            # 'On Vacation' opens here (_action_validate re-syncs it).
            if leave.state != 'validate':
                leave._action_validate(check_state=False)
                leave._mark_attendance_sheet_leave_absent()
            leave._sync_gm_final_state()

            leave.message_post(
                body=Markup(
                    '<strong>✅ Step 5 — GM Final Approval</strong>'
                    '<br/><b>Approved by:</b> %(approver)s<br/>'
                    '<b>Next:</b> HR files the signed form.'
                ) % {'approver': self._ksw_gm_signature_label(leave)},
                subtype_xmlid='mail.mt_note',
            )
            self._notify_pending_approvers(leave, 'pending_employee_signature')

    def action_open_gm_return_wizard(self):
        """Open the return wizard — two audiences, one button.

        The approver the request is waiting on (HR, the department's
        accountant, or its GM) may send it back to a step it already passed.
        The Settings Administrator may return *any* request to *any* step at
        any time (including one already validated); the wizard itself
        decides which targets each role may pick.
        """
        self.ensure_one()
        is_admin = self.env.su or self.env.user.has_group(SETTINGS_ADMIN_GROUP)
        wizard = self.env['ksw.gm.return.approver.wizard']
        if not is_admin and not wizard._holds_current_step(self):
            if self.x_annual_approval_state in (
                    'pending_gm_initial', 'pending_gm_final'):
                # Names the department's GM, or says none is set.
                self._check_department_gm(self)
            raise UserError(_(
                'Only the approver this request is waiting on can return it '
                'to an earlier step.'))
        return {
            'type': 'ir.actions.act_window',
            'name': 'Return to Approver',
            'res_model': 'ksw.gm.return.approver.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_leave_id': self.id},
        }

    def action_open_hr_confirm_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Confirm Signed Vacation Form',
            'res_model': 'ksw.hr.confirm.signature.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_leave_id': self.id},
        }

    def action_employee_confirm_signature(self):
        """Step 6: HR files the signed form.

        Requires at least one attachment (the signed vacation form). The
        request was already approved at GM final approval; the validation
        below only catches up requests that reached this step before that
        change (Dec 2026).
        """
        self = self.with_context(ksw_leave_step=LEAVE_STEP)
        user = self.env.user
        for leave in self:
            if leave.x_annual_approval_state != 'pending_employee_signature':
                raise UserError(
                    'This leave is not pending HR confirmation.')
            if not self.env.su:
                is_hr = user.has_group('KSW_annual_leave.group_annual_leave_hr')
                if not is_hr:
                    raise UserError(
                        'Only an HR Approver can confirm the document upload.')
            if not leave.x_attachment_ids:
                raise at_field(UserError(
                    'Please upload the signed vacation form as an attachment '
                    'before confirming.'), leave, 'x_attachment_ids')

            leave.write({
                'x_annual_approval_state': 'approved',
                'x_employee_signed_by': user.employee_id.id,
                'x_employee_signed_date': fields.Datetime.now(),
            })
            leave.message_post(
                body=Markup(
                    '<strong>✅ Step 6 — HR Document Confirmation</strong><br/>'
                    '<b>Confirmed by:</b> %(user)s<br/>'
                    '<b>Employee:</b> %(employee)s<br/>'
                    '<b>Status:</b> Signed form filed.'
                ) % {
                    'user': user.name,
                    'employee': leave.employee_id.name,
                },
                subtype_xmlid='mail.mt_note',
            )

        # Standard Odoo validation — skip leaves already in 'validate'
        # state (e.g. retroactive signature requests on leaves approved
        # before this step existed).
        to_validate = self.filtered(lambda l: l.state != 'validate')
        if to_validate:
            to_validate._action_validate(check_state=False)
            # Safety net: mark any remaining attended workday lines absent.
            # No-op if the DM already did this via the wizard at step 1.
            to_validate._mark_attendance_sheet_leave_absent()

    # ==================================================================
    # Vacation payslip hook (overridden by KSW_payroll)
    # ==================================================================

    def _create_vacation_payslip(self):
        """Hook for KSW_payroll to create a vacation payslip.

        Base implementation does nothing. KSW_payroll overrides this
        to create an actual payslip with vacation inputs.
        """
        pass

    # ==================================================================
    # Helpers
    # ==================================================================

    # Approval steps a person may never take on their own request.
    _OWN_BLOCKED_STEPS = ('pending_hr', 'pending_gm_initial', 'pending_acc', 'pending_gm_final',
                          'pending_employee_signature', 'approved')

    @api.depends('state', 'x_annual_approval_state', 'holiday_status_id.leave_validation_type')
    def _compute_stage(self):
        chain = {'pending_dm': 'manager', 'pending_hr': 'hr', 'pending_gm_initial': 'gm', 'pending_acc': 'acc',
                 'pending_gm_final': 'gm_final', 'pending_employee_signature': 'file', 'approved': 'approved'}
        for leave in self:
            if leave.state == 'refuse':
                stage = 'refused'
            elif leave.state == 'cancel':
                stage = 'cancelled'
            elif leave.x_annual_approval_state == 'pending_employee_signature':
                # Approved at GM final; HR still files the signed form.
                stage = 'file'
            elif leave.state == 'validate':
                stage = 'approved'
            elif leave.x_annual_approval_state in chain:
                stage = chain[leave.x_annual_approval_state]
            elif leave.state == 'validate1':
                stage = 'hr'
            elif leave.state == 'confirm':
                # Straight to HR when the unit switched the manager step off.
                stage = 'manager' if leave._ksw_step_runs('confirm') else 'hr'
            else:
                stage = 'draft'
            leave.x_stage = stage

    def _ksw_waiting_users(self):
        """Who acts now on this request (users)."""
        self.ensure_one()
        Users = self.env['res.users']
        stage = self.x_stage
        emp = self.employee_id.sudo()
        if stage == 'manager':
            return self._ksw_dm_user() or emp.parent_id.user_id or Users
        if stage in ('hr', 'file'):
            if not self._uses_multi_step_chain(self) and hasattr(self, '_ksw_second_step_users'):
                return self._ksw_second_step_users()
            hr = self.env.ref('KSW_annual_leave.group_annual_leave_hr').sudo().user_ids.filtered('active')
            if stage == 'hr' and self.x_dm_approved_by.user_id and len(hr) > 1:
                hr -= self.x_dm_approved_by.user_id
            return hr
        if stage in ('gm', 'gm_final'):
            return (self._department_gm_signer_users(self)
                    or (self.env.ref('KSW_annual_leave.group_annual_leave_hr').sudo().user_ids.filtered('active')
                        if emp._ksw_gm_step_on_paper() else Users))
        if stage == 'acc':
            return self._department_accountant_users(self)
        return Users

    @api.depends('x_stage', 'x_step_since', 'employee_id', 'state', 'x_return_state', 'request_date_to')
    @api.depends_context('uid', 'lang')
    def _compute_waiting_on(self):
        """Who acts now, for how long, and what they do. The chain step comes
        first; once the leave has ended, its manager's return is a task too."""
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        actions = self._ksw_step_actions()
        cap = lambda s: s[:1].upper() + s[1:]
        for leave in self:
            leave.x_todo = leave.x_waiting_on = ''
            leave.x_step_days = 0
            if not leave.id:
                continue
            manager = leave.employee_id.sudo().leave_manager_id
            return_due = leave._ksw_return_due()
            if leave.x_stage in actions:
                users = leave.sudo()._ksw_waiting_users()
                if self.env.user in users:
                    label = self.env._('You')
                elif leave.x_stage in ('hr', 'file') and len(users) > 1:
                    label = self.env._('HR (%(n)s approvers)', n=len(users))
                else:
                    label = ', '.join(users.mapped('name')[:2]) or self.env._('No one set')
                leave.x_waiting_on = label
                since = leave.x_step_since or leave.write_date or leave.create_date
                leave.x_step_days = (now - since).days if since else 0
                if return_due and manager == self.env.user and self.env.user not in users:
                    # The manager's own task on this request is the return.
                    leave.x_todo = self.env._('Confirm the return')
                    leave.x_waiting_on = self.env._('You')
                    leave.x_step_days = (today - leave.request_date_to).days
                else:
                    leave.x_todo = cap(actions[leave.x_stage])
            elif return_due:
                leave.x_waiting_on = self.env._('You') if manager == self.env.user else (manager.name or '')
                leave.x_step_days = (today - leave.request_date_to).days
                leave.x_todo = self.env._('Confirm the return')

    @api.depends('x_stage', 'x_dm_approved_by', 'x_hr_approved_by', 'x_gm_initial_approved_by',
                 'x_acc_approved_by', 'x_gm_final_approved_by', 'x_employee_signed_by',
                 'first_approver_id', 'second_approver_id')
    @api.depends_context('lang', 'uid')
    def _compute_steps_html(self):
        """The request's steps as one track across the page (Fiori process
        flow): done ones with who and when, the current one with who it waits
        on and for how long, the rest greyed."""
        fmt = lambda d: fields.Datetime.context_timestamp(self, d).strftime('%d/%m') if d else ''
        for leave in self:
            if not leave.id:
                leave.x_steps_html = False
                continue
            rec = leave.sudo()
            if self._uses_multi_step_chain(rec):
                steps = [
                    ('manager', self.env._('Manager'), rec.x_dm_approved_by, rec.x_dm_approved_date),
                    ('hr', self.env._('HR'), rec.x_hr_approved_by, rec.x_hr_approved_date),
                    ('gm', self.env._('GM'), rec.x_gm_initial_approved_by, rec.x_gm_initial_approved_date),
                    ('acc', self.env._('Accounting'), rec.x_acc_approved_by, rec.x_acc_approved_date),
                    ('gm_final', self.env._('GM, final'), rec.x_gm_final_approved_by, rec.x_gm_final_approved_date),
                    ('file', self.env._('Form filed'), rec.x_employee_signed_by, rec.x_employee_signed_date),
                ]
            else:
                steps = [
                    ('manager', self.env._('Manager'), rec.first_approver_id, False),
                    ('hr', self.env._('HR'), rec.second_approver_id, False),
                ]
            # A step the employee's unit switched off is not on the track
            # (unless it was signed before it was switched off).
            off = {key for key, __, who, __ in steps if not who and key in leave._ksw_track_steps_off()}
            steps = [s for s in steps if s[0] not in off]
            principal = rec.employee_id._ksw_gm_step()[1] if rec.employee_id else False
            order = [s[0] for s in steps]
            current = order.index(rec.x_stage) if rec.x_stage in order else (
                len(order) if rec.x_stage == 'approved' else -1)
            rows = Markup('')
            for i, (key, label, who, when) in enumerate(steps):
                if rec.x_stage in ('refused', 'cancelled'):
                    cls, icon = ('is_done', 'fa-check-circle') if who else ('is_todo', 'fa-circle-o')
                elif i < current or rec.x_stage == 'approved':
                    cls, icon = 'is_done', 'fa-check-circle'
                elif i == current:
                    cls, icon = 'is_current', 'fa-hand-o-right'
                else:
                    cls, icon = 'is_todo', 'fa-circle-o'
                if who:
                    short = ' '.join((who.name or '').split()[:2])
                    if key in ('gm', 'gm_final') and principal and who != principal:
                        short = self.env._('%(who)s for %(gm)s', who=short,
                                           gm=' '.join((principal.name or '').split()[:2]))
                    meta = '%s · %s' % (short, fmt(when)) if when else short
                elif i == current:
                    meta = self.env._('%(who)s · %(n)s d', who=leave.x_waiting_on or '—', n=leave.x_step_days)
                else:
                    meta = ''
                rows += Markup('<div class="o_ksw_track_step %(c)s"><i class="fa %(i)s"/>'
                               '<div><b>%(l)s</b><span>%(m)s</span></div></div>') % {
                    'c': cls, 'i': icon, 'l': label, 'm': meta}
            leave.x_steps_html = Markup('<div class="o_ksw_track">%s</div>') % rows

    def _ksw_track_steps_off(self):
        """Track keys (manager, hr, gm…) of the steps switched off for this
        request's unit; the chain's step codes are the track's keys."""
        self.ensure_one()
        process, chain = self._ksw_unit_chain()
        if not process:
            return set()
        employee = self.sudo().employee_id
        return {step for __, step in chain if step and not employee._ksw_step_enabled(process, step)}

    # Where each step's person acts, in words (the next line).
    def _ksw_step_actions(self):
        return {
            'manager': self.env._('approve as the manager'),
            'hr': self.env._('check the penalty and the iqama renewal, then approve for HR'),
            'gm': self.env._("give the GM's first approval"),
            'acc': self.env._("enter the vacation's figures and approve for Accounting"),
            'gm_final': self.env._('give the final approval'),
            'file': self.env._('file the signed form'),
        }

    @api.depends('x_stage', 'x_step_days', 'x_waiting_on', 'x_return_state', 'x_return_date',
                 'request_date_to', 'x_is_full_clearance', 'x_is_custom_consumption',
                 'x_excess_days_accepted', 'x_gm_final_approved_date')
    @api.depends_context('lang', 'uid')
    def _compute_next_html(self):
        """One line on what happens now and who does it, plus a line for each
        option an approver must weigh (replaces the ribbons and statusbar)."""
        today = fields.Date.context_today(self)
        stages = dict(self._fields['x_stage']._description_selection(self.env))
        line = lambda cls, icon, text: Markup(
            '<div class="o_ksw_next %(c)s"><i class="fa %(i)s"/><span class="o_ksw_next_text">%(t)s</span></div>'
        ) % {'c': cls, 'i': icon, 't': text}
        day = lambda d: format_date(self.env, d, date_format='d MMM y') if d else ''
        actions = self._ksw_step_actions()
        is_hr = self.env.user.has_group('KSW_annual_leave.group_annual_leave_hr')
        for leave in self:
            if not leave.id or leave.x_stage == 'draft':
                leave.x_next_html = False
                continue
            stage, n = leave.x_stage, leave.x_step_days
            me = leave.x_is_pending_my_action
            if me and leave.x_annual_approval_state:
                # Pending may be the return alone; the step line asks the chain.
                me = leave._ksw_chain_pending(self.env.user, is_hr)
            back = leave.request_date_to + timedelta(days=1) if leave.request_date_to else False
            out = Markup('')
            if stage == 'refused':
                out += line('o_ksw_next_alert', 'fa-ban', self.env._('Refused.'))
            elif stage == 'cancelled':
                out += line('o_ksw_next_alert', 'fa-ban', self.env._('Cancelled.'))
            elif stage in actions:
                if me:
                    text = Markup('<b>%s</b> %s') % (
                        self.env._('Your step:'),
                        self.env._('%(action)s. %(n)s day(s) at this step.', action=actions[stage], n=n))
                    out += line('o_ksw_next_me', 'fa-hand-o-right', text)
                elif stage == 'file':
                    out += line('', 'fa-check', self.env._(
                        'Approved by the GM on %(date)s. HR files the signed form (%(n)s day(s)).',
                        date=day(leave.x_gm_final_approved_date), n=n))
                else:
                    out += line('', 'fa-clock-o', self.env._(
                        '%(stage)s: waiting on %(who)s · %(n)s day(s).',
                        stage=stages.get(stage, ''), who=leave.x_waiting_on or '—', n=n))
            # The vacation itself, once approved. The return, when due, shows
            # even while HR still files the form: the two are independent.
            if leave.state == 'validate':
                ret = leave.x_return_state
                mine_return = leave.employee_id.sudo().leave_manager_id == self.env.user
                if leave._ksw_return_due():
                    if mine_return:
                        out += line('o_ksw_next_me', 'fa-sign-in', Markup('<b>%s</b> %s') % (
                            self.env._('Your step:'),
                            self.env._('confirm the return. The vacation ended on %(date)s: set the day '
                                       'the employee came back, then press Confirm Return.',
                                       date=day(leave.request_date_to))))
                    else:
                        manager = leave.employee_id.sudo().leave_manager_id.name or self.env._('the manager')
                        out += line('o_ksw_next_warn', 'fa-exclamation-triangle', self.env._(
                            'Return not confirmed: the vacation ended on %(date)s, waiting on %(who)s. '
                            'Payroll skips the employee until then.',
                            date=day(leave.request_date_to), who=manager))
                elif me and stage in actions:
                    pass
                elif ret == 'on_vacation':
                    out += line('', 'fa-plane', self.env._(
                        'On vacation until %(to)s; back at work on %(back)s.',
                        to=day(leave.request_date_to), back=day(back)))
                elif ret == 'hr_confirmed':
                    out += line('', 'fa-check', self.env._(
                        'Back at work on %(date)s, confirmed by %(who)s.', date=day(leave.x_return_date),
                        who=leave.sudo().x_manager_return_confirmed_by.name or '—'))
                elif stage == 'approved':
                    out += line('', 'fa-check', self.env._('Approved.'))
            # Options an approver must weigh.
            if leave.x_is_full_clearance:
                out += line('o_ksw_next_warn', 'fa-exclamation-circle', self.env._(
                    'Full balance clearance: %(c)s days charged to the balance for %(a)s days away.',
                    c=float_round(leave.x_clearance_balance or leave.number_of_days, 2),
                    a=float_round(leave.x_actual_vacation_days or leave.x_requested_days, 2)))
            if leave.x_is_custom_consumption:
                out += line('o_ksw_next_warn', 'fa-exclamation-circle', self.env._(
                    'Custom consumption: %(c)s days charged to the balance.',
                    c=float_round(leave.x_custom_consumption_days, 2)))
            if leave.x_excess_days_accepted and leave.x_unpaid_portion_days:
                out += line('o_ksw_next_warn', 'fa-exclamation-circle', self.env._(
                    'More than the balance: %(a)s days annual, %(u)s days unpaid.',
                    a=float_round(leave.x_annual_portion_days, 2), u=float_round(leave.x_unpaid_portion_days, 2)))
            leave.x_next_html = out or False

    @api.depends('employee_id', 'employee_id.country_id', 'holiday_status_id', 'request_date_from',
                 'request_date_to', 'number_of_days', 'x_requested_days', 'x_balance_at_request',
                 'x_unpaid_portion_days', 'x_return_state', 'x_return_date', 'name', 'x_request_kind', 'x_stage',
                 'x_attendance_line_ids.duration_minutes', 'x_attendance_line_ids.accepted_minutes',
                 'request_unit_hours', 'request_hour_from', 'request_hour_to')
    @api.depends_context('lang')
    def _compute_summary_html(self):
        """The head of the page (Fiori object page header): who, then the
        request's key figures in one row, read-only. The editable fields show
        only while the request can still change (see the view)."""
        day = lambda d: format_date(self.env, d, date_format='EEE d MMM y') if d else '—'
        num = lambda v: ('%.2f' % v).rstrip('0').rstrip('.') if v else '0'
        for leave in self:
            if not leave.id or not leave.employee_id:
                leave.x_summary_html = False
                continue
            rec, emp = leave.sudo(), leave.employee_id.sudo()
            dept = (emp.department_id.name or '').split(' / ')[-1]
            no = emp.x_employee_no if 'x_employee_no' in emp._fields else ''
            sub = [s for s in (dept, emp.job_title, no and self.env._('No. %(no)s', no=no)) if s]
            # Every request, not only annual / EOS: tickets, exit visas and
            # GOSI follow it. Shown even when empty, so a gap is seen.
            sub.append(self.env._('Nationality: %(country)s', country=emp.country_id.name or '—'))
            facts = [(self.env._('Type'), rec.holiday_status_id.name or '—')]
            if getattr(rec, 'x_is_eos_leave', False):
                facts.append((self.env._('Last Working Day'), day(rec.request_date_from)))
            elif rec._ksw_time_off_measure() != 'days':
                facts += rec._ksw_hour_facts(day)
            else:
                days = rec.x_requested_days if self._is_annual_leave(rec) and rec.x_requested_days else rec.number_of_days
                facts += [(self.env._('First Day'), day(rec.request_date_from)),
                          (self.env._('Last Day'), day(rec.request_date_to)),
                          (self.env._('Days'), num(days))]
                if rec.x_return_state == 'hr_confirmed' and rec.x_return_date:
                    facts.append((self.env._('Returned On'), day(rec.x_return_date)))
                elif rec.request_date_to:
                    facts.append((self.env._('Back at Work'), day(rec.request_date_to + timedelta(days=1))))
                if self._is_annual_leave(rec):
                    facts.append((self.env._('Balance After'),
                                  num(max(rec.x_balance_at_request - rec.number_of_days, 0.0))))
                if rec.x_unpaid_portion_days:
                    facts.append((self.env._('Unpaid Days'), num(rec.x_unpaid_portion_days)))
            html = Markup('')
            if sub:
                html += Markup('<div class="o_ksw_head_sub">%s</div>') % ' · '.join(sub)
            html += Markup('<div class="o_ksw_head_facts">%s</div>') % Markup('').join(
                Markup('<div><span>%s</span><b>%s</b></div>') % (label, value) for label, value in facts)
            if rec.name:
                html += Markup('<div class="o_ksw_head_note"><span>%s</span> %s</div>') % (
                    self.env._('Reason:'), rec.name)
            leave.x_summary_html = html

    @api.depends('x_balance_at_request', 'number_of_days', 'x_requested_days', 'x_unpaid_portion_days',
                 'x_joining_date', 'x_last_return_date', 'x_bal_daily_rate', 'x_bal_effective_start_date',
                 'x_bal_leaves_taken', 'x_bal_total_accrued')
    @api.depends_context('lang')
    def _compute_balance_html(self):
        """The balance card: before, this request, after; service and the
        last return; how the balance accrues, in one muted line."""
        today = fields.Date.context_today(self)
        num = lambda v: ('%.2f' % v).rstrip('0').rstrip('.') if v else '0'
        day = lambda d: format_date(self.env, d, date_format='d MMM y') if d else '—'
        for leave in self:
            if not leave.employee_id or not self._shows_annual_balance(leave):
                leave.x_balance_html = False
                continue
            annual = self._is_annual_leave(leave)
            rows = [(self.env._('Balance when requested'), num(leave.x_balance_at_request), '')]
            if annual:
                rows.append((self.env._('This request takes'), '− %s' % num(leave.number_of_days), ''))
                if leave.x_requested_days and abs(leave.x_requested_days - leave.number_of_days) > 0.001:
                    rows.append((self.env._('Days away'), num(leave.x_requested_days), 'is_muted'))
                if leave.x_unpaid_portion_days:
                    rows.append((self.env._('Unpaid days'), num(leave.x_unpaid_portion_days), 'is_warn'))
                rows.append((self.env._('Balance after'),
                             num(max(leave.x_balance_at_request - leave.number_of_days, 0.0)), 'is_total'))
            body = Markup('').join(
                Markup('<div class="o_ksw_card_row %(c)s"><span>%(l)s</span><b>%(v)s</b></div>') % {
                    'c': c, 'l': l, 'v': v} for l, v, c in rows)
            service = ''
            if leave.x_joining_date:
                years = (today - leave.x_joining_date).days / 365.25
                service = self.env._('%(y)s years', y=('%.1f' % years))
            facts = Markup(
                '<div class="o_ksw_card_meta"><span>%(jl)s <b>%(j)s</b>%(s)s</span>'
                '<span>%(rl)s <b>%(r)s</b></span></div>') % {
                'jl': self.env._('Joined'), 'j': day(leave.x_joining_date),
                's': Markup(' · %s') % service if service else '',
                'rl': self.env._('Last return'), 'r': day(leave.x_last_return_date)}
            how = ''
            if leave.x_bal_daily_rate:
                how = Markup('<div class="o_ksw_card_note">%s</div>') % self.env._(
                    'Accrues %(rate)s a day since %(start)s: %(acc)s accrued, %(taken)s taken.',
                    rate=('%.4f' % leave.x_bal_daily_rate).rstrip('0'), start=day(leave.x_bal_effective_start_date),
                    acc=num(leave.x_bal_total_accrued), taken=num(leave.x_bal_leaves_taken))
            leave.x_balance_html = Markup(
                '<div class="o_ksw_card"><div class="o_ksw_card_title">%(t)s</div>%(b)s%(f)s%(h)s</div>') % {
                't': self.env._('Annual leave balance (days)'), 'b': body, 'f': facts, 'h': how}

    # ------------------------------------------------------------------
    # The form's tabs become sections on one page (Dec 2026 UI revision).
    # Eight tabs from six modules did not fit the width: the reader scrolled
    # the tab strip sideways and opened each tab to find what the step was
    # about. Done here, after every module's view has been applied, so their
    # xpaths into the pages (by name) keep working unchanged.
    # ------------------------------------------------------------------
    _KSW_SECTION_ORDER = ('eos_review', 'hr_review', 'accounting_page', 'vacation_calculation',
                          'decision_support', 'attachments_page')
    _KSW_SECTION_HIDDEN = ('balance_calculation', 'approval_trail')  # shown by the card and the track

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            for notebook in arch.xpath("//notebook[page[@name='hr_review']]"):
                self._ksw_notebook_to_sections(notebook)
            for button in arch.xpath('//header//button[@string]'):
                button.set('string', self._ksw_strip_symbol(button.get('string')))
            for opts in arch.xpath("//group[@name='ksw_annual_options']"):
                # Set while the request is filled in and checked; afterwards
                # shown only when one is on (its effect is in the next line).
                cond = ("x_stage not in ('draft', 'manager', 'hr') and not x_is_full_clearance "
                        "and not x_is_custom_consumption and not x_excess_days_accepted")
                old_cond = opts.get('invisible')
                opts.set('invisible', '(%s) or (%s)' % (old_cond, cond) if old_cond else cond)
            if arch.xpath("//h1[hasclass('o_ksw_leave_title')]"):
                # The employee is the title of a saved request (the manager
                # form also lists the field in its first group).
                # Department and company too: the head shows them.
                for emp in arch.xpath("//group[@name='col_left']/field[@name='employee_id' or "
                                      "@name='department_id' or @name='company_id']"):
                    cond = emp.get('invisible')
                    emp.set('invisible', '(%s) or id' % cond if cond else 'id')
            if arch.xpath("//field[@name='x_steps_html']"):
                # Saved requests show their steps as the track; the four
                # statusbars (core one-step, two-step, annual, unpaid chains)
                # overflowed the header and said the same thing.
                for bar in arch.xpath("//header/field[@widget='statusbar']"):
                    cond = bar.get('invisible')
                    bar.set('invisible', '(%s) or id' % cond if cond else 'id')
                # The ribbons (up to six, stacked on one corner) are said by
                # the next line; only Cancelled stays.
                for ribbon in arch.xpath("//widget[@name='web_ribbon']"):
                    if (ribbon.get('invisible') or '').replace(' ', '') != "state!='cancel'":
                        ribbon.set('invisible', '1')
        return arch, view

    @staticmethod
    def _ksw_strip_symbol(text):
        # "🧮 Balance Calculation" → "Balance Calculation" (any language).
        return re.sub(r'^[^\w(]+', '', text or '').strip() or text

    @api.model
    def _ksw_notebook_to_sections(self, notebook):
        pages = list(notebook.iterchildren('page'))
        rank = {name: i for i, name in enumerate(self._KSW_SECTION_ORDER)}
        pages.sort(key=lambda p: rank.get(p.get('name'), len(rank)))
        box = etree.Element('div', {'class': 'o_ksw_leave_sections'})
        if notebook.get('invisible'):
            box.set('invisible', notebook.get('invisible'))
        for page in pages:
            name = page.get('name') or ''
            section = etree.SubElement(box, 'div', {'class': 'o_ksw_card o_ksw_leave_section', 'name': name})
            invisible = '1' if name in self._KSW_SECTION_HIDDEN else page.get('invisible')
            if invisible:
                section.set('invisible', invisible)
            if page.get('groups'):
                section.set('groups', page.get('groups'))
            title = etree.SubElement(section, 'div', {'class': 'o_ksw_card_title'})
            title.text = self._ksw_strip_symbol(page.get('string'))
            for child in list(page):
                section.append(child)
            if name in self._KSW_SECTION_OWNER_STEPS:
                self._ksw_hide_empty(section, self._KSW_SECTION_OWNER_STEPS[name])
        notebook.getparent().replace(notebook, box)

    # A section's figures are entered at its own step (the steps _check_chain_write
    # allows). Elsewhere a figure shows only when it has a value (Fiori display
    # mode): at the GM's step the Accounting part was twenty rows of 0.00 and
    # empty tables.
    _KSW_SECTION_OWNER_STEPS = {
        'hr_review': ('pending_dm', 'pending_hr'),
        'accounting_page': ('pending_dm', 'pending_acc'),
    }

    @api.model
    def _ksw_hide_empty(self, section, steps):
        not_at_step = 'x_annual_approval_state not in %r' % (tuple(steps),)

        def own_fields(node):
            out = []
            for f in node.iter('field'):
                if f.get('invisible') in ('1', 'True') or not f.get('name'):
                    continue
                anc, sub = f.getparent(), False
                while anc is not None and anc is not node:
                    if anc.tag in ('list', 'tree', 'kanban', 'form'):
                        sub = True
                        break
                    anc = anc.getparent()
                if not sub:
                    out.append(f)
            return out

        def add(node, cond):
            old = node.get('invisible')
            node.set('invisible', '(%s) or (%s)' % (old, cond) if old else cond)

        groups = list(section.iter('group'))
        labels = {lab.get('for'): lab for lab in section.iter('label') if lab.get('for')}
        for f in own_fields(section):
            cond = 'not %s and %s' % (f.get('name'), not_at_step)
            add(f, cond)
            if f.get('name') in labels:
                add(labels[f.get('name')], cond)
            prev = f.getprevious()
            if prev is not None and prev.tag == 'separator':
                add(prev, cond)
        for g in groups:
            names = sorted({f.get('name') for f in own_fields(g)})
            if names:
                add(g, ' and '.join('not %s' % n for n in names) + ' and ' + not_at_step)
        # Nothing entered and not its step: the whole section goes, rather
        # than an empty card with only its title.
        names = sorted({f.get('name') for f in own_fields(section)})
        if names:
            add(section, ' and '.join('not %s' % n for n in names) + ' and ' + not_at_step)

    def _ksw_request_print_data(self):
        """What the printed Time Off Request needs (the form the employee
        signs and HR files at the last step), in both languages."""
        self.ensure_one()
        rec = self.sudo()
        en, ar = rec.with_context(lang='en_US'), rec.with_context(lang='ar_001')
        day = lambda r, d: format_date(r.env, d, date_format='EEEE d MMMM y') if d else ''
        back = rec.request_date_to + timedelta(days=1) if rec.request_date_to else False
        # Every figure the approvers entered, signed as it reaches the pay:
        # paid to the employee positive, deducted negative.
        items = []
        if rec.x_penalty_amount:
            items.append({'label': 'Penalty · جزاء', 'note': rec.x_penalty_description,
                          'amount': -rec.x_penalty_amount})
        if rec.x_iqama_renewal_amount:
            items.append({'label': 'Iqama renewal · تجديد الإقامة', 'note': rec.x_iqama_renewal_description,
                          'amount': -rec.x_iqama_renewal_amount, 'off_slip': True})
        if rec.x_flight_ticket_amount:
            items.append({'label': 'Flight ticket · تذكرة السفر', 'note': rec.x_flight_ticket_description,
                          'amount': rec.x_flight_ticket_amount})
        for line in rec.x_commission_line_ids:
            items.append({'label': 'Additional commission · عمولة إضافية', 'note': line.name,
                          'amount': line.amount})
        if rec.x_remaining_loans:
            items.append({'label': 'Remaining loans · قروض متبقية', 'note': rec.x_remaining_loans_description,
                          'amount': -rec.x_remaining_loans})
        for line in rec.x_deduction_line_ids:
            items.append({'label': 'Additional deduction · خصم إضافي', 'note': line.name,
                          'amount': -line.amount})
        emp = rec.employee_id.sudo()
        annual = self._is_annual_leave(rec)
        nature = None
        if rec.x_is_full_clearance:
            n = round(rec.x_clearance_balance or rec.number_of_days, 2)
            nature = {'en': 'Full balance clearance: %g days consumed' % n,
                      'ar': 'تصفية كامل الرصيد: %g يوم مستهلك' % n}
        elif rec.x_is_custom_consumption:
            n = round(rec.x_custom_consumption_days, 2)
            nature = {'en': 'Custom balance consumption: %g days' % n,
                      'ar': 'استهلاك مخصص للرصيد: %g يوم' % n}
        elif rec.x_excess_days_accepted and rec.x_unpaid_portion_days:
            a, u = round(rec.x_annual_portion_days, 2), round(rec.x_unpaid_portion_days, 2)
            nature = {'en': 'Combined leave: %g days annual, %g days unpaid' % (a, u),
                      'ar': 'إجازة مدمجة: %g يوم سنوية و%g يوم بدون أجر' % (a, u)}
        ret = None
        if rec.x_return_state and rec.x_return_state != 'not_applicable':
            ret = {'date_en': day(en, rec.x_return_date), 'date_ar': day(ar, rec.x_return_date),
                   'confirmed': rec.x_return_state == 'hr_confirmed',
                   'by': rec.x_manager_return_confirmed_by.name or ''}
        # Who signs (the old Annual Vacation Report's five, the document upload
        # line dropped: filing is recorded in the system). The applicant is
        # whoever raised the request: the employee, or the manager for them.
        requester = (emp.name if (rec.create_uid == emp.user_id or not emp.leave_manager_id)
                     else rec.create_uid.name)
        signatures = [
            {'en': 'Applicant', 'ar': 'مقدم الطلب', 'name': requester or ''},
            {'en': 'HR Manager', 'ar': 'مدير الموارد البشرية', 'name': rec.x_hr_approved_by.name or ''},
            {'en': 'Accountant', 'ar': 'المحاسب', 'name': rec.x_acc_approved_by.name or ''},
            {'en': 'Accounting Manager', 'ar': 'مدير الحسابات', 'name': ''},
            {'en': 'General Manager', 'ar': 'المدير العام', 'name': rec.x_gm_final_approved_by.name or ''},
        ]
        return {
            'id_no': emp.ssnid or emp.identification_id or '',
            'job': emp.job_id.name or emp.job_title or '',
            'company': emp.company_id.name or '',
            'manager': emp.leave_manager_id.name or '',
            'joining_en': day(en, rec.x_joining_date), 'joining_ar': day(ar, rec.x_joining_date),
            'last_return_en': day(en, rec.x_last_return_date), 'last_return_ar': day(ar, rec.x_last_return_date),
            'consumed': rec.number_of_days if annual else None,
            'balance_after': max(rec.x_balance_at_request - rec.number_of_days, 0.0) if annual else None,
            'nature': nature,
            'ret': ret,
            'signatures': signatures,
            'rec': rec, 'emp': rec.employee_id,
            'type_en': en.holiday_status_id.name or '', 'type_ar': ar.holiday_status_id.name or '',
            'stage_en': dict(en._fields['x_stage']._description_selection(en.env)).get(rec.x_stage, ''),
            'stage_ar': dict(ar._fields['x_stage']._description_selection(ar.env)).get(rec.x_stage, ''),
            'from_en': day(en, rec.request_date_from), 'to_en': day(en, rec.request_date_to),
            'from_ar': day(ar, rec.request_date_from), 'to_ar': day(ar, rec.request_date_to),
            'back_en': day(en, back), 'back_ar': day(ar, back),
            'days': rec.x_requested_days if 'x_requested_days' in rec._fields and rec.x_requested_days else rec.number_of_days,
            'balance': rec.x_balance_at_request if self._is_annual_leave(rec) else None,
            'unpaid': rec.x_unpaid_portion_days if rec.x_excess_days_accepted else 0,
            'items': items,
        }

    def _check_chain_write(self, vals):
        """The chain moves only through its buttons; a step's figures change
        only at that step; the request itself only before the manager
        approves, or by the GM at his step (exploit probe, Dec 2026: 9 of 18
        attacks, e.g. HR changing the dates and Accounting the flight ticket
        after their steps)."""
        if self.env.su or self.env.context.get('ksw_leave_step') is LEAVE_STEP:
            return
        msg_step = self.env._("A request moves to its next step only through that step's button.")
        if 'x_annual_approval_state' in vals and vals['x_annual_approval_state'] not in (False, 'pending_dm'):
            raise UserError(msg_step)
        if any(vals.get(f) for f in LEAVE_STEP_STAMPS & set(vals)):
            raise UserError(msg_step)
        terms = LEAVE_REQUEST_TERMS & set(vals)
        # Clearing counts too: zeroing a penalty after the HR step removes a deduction.
        hr_set = self._HR_ONLY_FIELDS & set(vals)
        acc_set = self._ACC_ONLY_FIELDS & set(vals)
        if not (terms or hr_set or acc_set) or self.env.user.has_group(SETTINGS_ADMIN_GROUP):
            return
        def changed(leave, fnames):
            # A form re-sending the current value is not a change.
            for fname in fnames:
                field = leave._fields[fname]
                new = field.convert_to_record(field.convert_to_cache(vals[fname], leave), leave)
                if new != leave[fname] and (new or leave[fname]):
                    return True
            return False
        for leave in self:
            step = leave.x_annual_approval_state
            if not step or not self._uses_multi_step_chain(leave):
                continue
            if terms and step != 'pending_dm' and changed(leave, terms) and not (
                    step in ('pending_gm_initial', 'pending_gm_final')
                    and self._ksw_is_gm_signer(leave, self.env.user)):
                raise UserError(self.env._(
                    '%(name)s is past the manager\'s step: only the General Manager changes the dates or the '
                    'type, at his step. Return the request with a note instead.', name=leave.display_name))
            if hr_set and step not in ('pending_dm', 'pending_hr') and changed(leave, hr_set):
                raise UserError(self.env._('HR\'s figures change only at the HR step.'))
            if acc_set and step not in ('pending_dm', 'pending_acc') and changed(leave, acc_set):
                raise UserError(self.env._('Accounting\'s figures change only at the Accounting step.'))

    def _check_not_own_approval(self, vals):
        """Nobody approves a step of their own leave (Dec 2026, KSWCO: leave 5383,
        an HR officer did Step 6 of their own vacation; leave 5391, an employee
        holding the GM role signed both GM steps of their own). Guarded on the
        write every step makes, so annual, unpaid and two-step leaves alike."""
        if self.env.su:
            return
        if (vals.get('x_annual_approval_state') not in self._OWN_BLOCKED_STEPS
                and vals.get('state') not in ('validate1', 'validate')):
            return
        user = self.env.user
        for leave in self:
            if leave.employee_id.sudo().user_id == user:
                raise UserError(self.env._(
                    'This is your own leave request: another approver of this step acts on it.'))

    def _ksw_signed_manager_step(self):
        """True when the current user signed this request's manager step, and
        another HR approver exists to take the HR step instead."""
        self.ensure_one()
        me = self.env.user.employee_id
        if not me or self.x_dm_approved_by != me:
            return False
        others = self.env.ref('KSW_annual_leave.group_annual_leave_hr').sudo().user_ids.filtered(
            lambda u: u.active and u != self.env.user)
        return bool(others)

    def _check_group(self, group_xmlid, message):
        """Raise UserError if current user doesn't belong to the group."""
        if not self.env.user.has_group(group_xmlid):
            raise UserError(message)

    # ------------------------------------------------------------------
    # Department GM
    # ------------------------------------------------------------------
    #
    # A group answers "may you act as a GM at all"; it can never answer
    # "for whom". `_check_group` does not even iterate `self` -- it is
    # blind to the record -- which is exactly how one GM group came to
    # mean one GM over the whole company. The department carries the
    # answer instead: `hr.department.x_effective_gm_id`, seeded to the
    # sitting GM and editable per department.
    #
    # There is deliberately NO company-wide override here. A GM who is not
    # named on a department cannot approve its requests, whoever he is.

    @api.model
    def _department_gm_user(self, leave):
        """The General Manager the GM steps are signed for (Dec 2026: the
        unit's GM; the Group Head for a GM's own request). Who may sign is
        `_department_gm_signer_users`: the GM and whoever signs for him."""
        employee = leave.employee_id.sudo()
        if not employee:
            return self.env['res.users']
        return employee._ksw_gm_step()[1].sudo().user_id

    @api.model
    def _department_gm_signer_users(self, leave):
        """Users who may sign this request's GM steps, never the one who
        signed its manager step while another remains (one request, one
        signature per person)."""
        employee = leave.employee_id.sudo()
        if not employee:
            return self.env['res.users']
        return employee._ksw_gm_signer_users(exclude=leave.sudo().x_dm_approved_by.user_id)

    @api.model
    def _ksw_is_gm_signer(self, leave, user):
        """May `user` act at this request's GM step? A signer, or HR when the
        step is decided on paper (the Group Head has no login)."""
        signers = self._department_gm_signer_users(leave)
        if signers:
            return user in signers
        return (leave.employee_id.sudo()._ksw_gm_step_on_paper()
                and user.has_group('KSW_annual_leave.group_annual_leave_hr'))

    def _ksw_dm_user(self):
        """The manager step's approver: the leave manager, or the unit GM when
        the leave manager is the one who signs the GM steps for him."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        return employee._ksw_manager_step_user(employee.leave_manager_id)

    @api.model
    def _ksw_gm_signature_label(self, leave):
        """'Ahmed Nazmi for Ali H. Shakhs' when signing for the GM; 'Kadem
        (HR) for Hussain Al-Shakhs, signed on paper' when HR records it."""
        user = self.env.user
        principal = leave.employee_id.sudo()._ksw_gm_step()[1]
        if principal and principal.sudo().user_id != user:
            if not self._department_gm_signer_users(leave):
                return self.env._('%(user)s for %(head)s, signed on paper', user=user.name, head=principal.name)
            return self.env._('%(user)s for %(gm)s', user=user.name, gm=principal.name)
        return user.name

    def _check_department_gm(self, leave):
        """Raise unless the caller may sign this request's GM step."""
        if self.env.su:
            return
        employee = leave.employee_id.sudo()
        signers = self._department_gm_signer_users(leave)
        dept = employee.department_id.display_name or _('this employee')
        if not signers:
            if employee._ksw_gm_step()[1] and employee._ksw_gm_step_on_paper():
                if not self.env.user.has_group('KSW_annual_leave.group_annual_leave_hr'):
                    raise UserError(_(
                        "%(head)s decides this step on paper: HR records his signed approval.",
                        head=employee._ksw_gm_step()[1].name))
                if not leave.x_attachment_ids:
                    raise UserError(_(
                        "Attach %(head)s's signed approval to the request first: HR records it for him.",
                        head=employee._ksw_gm_step()[1].name))
                return
            raise UserError(_(
                "No General Manager is set for %(dept)s, so this step "
                "cannot be approved. Ask HR to set the department's "
                "General Manager.", dept=dept))
        if self.env.user not in signers:
            raise UserError(_(
                "Only %(who)s can approve this step for the General Manager of %(dept)s.",
                who=', '.join(signers.mapped('name')), dept=dept))

    # ------------------------------------------------------------------
    # Department accountants (accounting step)
    # ------------------------------------------------------------------
    #
    # September 2026. The same argument as the GM above, one step later in
    # the chain: `group_annual_leave_acc` answers "may you act at the
    # accounting step at all", never "for whom". An accountant who handles
    # one department was reading -- and being notified about -- every other
    # department's requests, because the group check never looked at the
    # record.
    #
    # A SET, not one name, and that is the difference from the GM. The
    # accounting step is worked by a team; any of them may clear it. What
    # narrows is which departments a given person appears on, so somebody
    # named on one department is in that department and nowhere else.
    #
    # Deliberately NOT a separate "is he in the group" test on top. Being
    # named on the department (or being in the company default team) is the
    # whole qualification, and naming somebody grants the group
    # automatically via `hr.department._ksw_accountant_capability_groups`.
    # A second gate here would only ever fire as a setup error nobody can
    # act on.

    @api.model
    def _department_accountant_users(self, leave):
        """The users who may clear the accounting step for this request.

        sudo() throughout for the same reason as `_department_gm_user`:
        the acting user has no `hr.employee` model access, so reading the
        requester's department is impossible in their own right. An
        identity read, not a scope one.
        """
        employee = leave.employee_id.sudo()
        accountants = employee.department_id.x_effective_accountant_ids
        if not accountants:
            # No department at all, so the company team is the only answer
            # left -- the same fallback the GM steps use.
            accountants = (
                leave.company_id or self.env.company
            ).sudo().x_default_accountant_ids
        return accountants.sudo().user_id

    def _check_department_accountant(self, leave):
        """Raise unless the caller is one of this request's accountants."""
        if self.env.su:
            return
        acc_users = self._department_accountant_users(leave)
        dept_name = (leave.employee_id.sudo().department_id.display_name
                     or _('this employee'))
        if not acc_users:
            raise UserError(_(
                "No Accounting Approver is set for %(dept)s, so this step "
                "cannot be approved. Ask HR to set the department's "
                "Accounting Approvers.",
                dept=dept_name,
            ))
        if self.env.user not in acc_users:
            # Name who can, rather than only who cannot: the reader of this
            # message is usually the person who has to go and find them.
            raise UserError(_(
                "Only the Accounting Approvers of %(dept)s can approve this "
                "step: %(names)s.",
                dept=dept_name,
                names=', '.join(sorted(acc_users.mapped('name'))),
            ))

    def _mark_attendance_sheet_leave_absent(self):
        """Mark remaining attended workday lines absent on draft attendance sheets.

        Called at final validation as a safety net. If the DM already marked
        the lines via the wizard, this search returns nothing and is a no-op.
        Only acts when KSW_attendance_sheet is installed.

        Confirmed sheets are deliberately NOT excluded. A leave approved
        after the supervisor already released the month still has to correct
        those days — and doing so withdraws the confirmation
        (ksw.attendance.sheet.line._reopen_confirmed_sheets), so the
        supervisor is asked to look again rather than payroll silently
        keeping figures that no longer match the leave record.
        """
        if 'ksw.attendance.sheet' not in self.env:
            return
        Line = self.env['ksw.attendance.sheet.line'].sudo()
        for leave in self:
            emp = leave.employee_id
            if not emp.sudo().x_is_attendance_sheet:
                continue
            lines = Line.search([
                ('sheet_id.employee_id', '=', emp.id),
                ('date', '>=', leave._ksw_first_day_away()),
                ('date', '<=', leave.request_date_to),
                ('is_workday', '=', True),
                ('is_attended', '=', True),
            ])
            if not lines:
                continue
            lines.with_context(ksw_system_write=True).write({'is_attended': False})
            months = sorted({(l.date.year, l.date.month) for l in lines})
            month_strs = ', '.join(
                '%s %d' % (_cal.month_name[m], y) for y, m in months
            )
            leave.message_post(
                body=Markup(
                    '<strong>📋 Attendance Sheet Auto-Updated at Validation</strong><br/>'
                    '<b>%(emp)s</b>: %(count)d remaining workday(s) marked absent '
                    'across %(months)s (leave %(from_)s – %(to_)s).'
                ) % {
                    'emp': emp.name,
                    'count': len(lines),
                    'months': month_strs,
                    'from_': leave.request_date_from,
                    'to_': leave.request_date_to,
                },
                subtype_xmlid='mail.mt_note',
            )

    # 'department_gm' / 'department_accountant' mark the steps whose
    # recipient is one named person derived from the request, not a whole
    # group. Data-driven rather than a state-name test in the body, so a new
    # step of either kind cannot be added without deciding how it routes.
    _ANNUAL_MULTI_STEP_CONFIG = {
        'pending_dm':                 {'label': 'Direct Manager Approval',  'group': None},
        'pending_hr':                 {'label': 'HR Approval',              'group': 'KSW_annual_leave.group_annual_leave_hr'},
        'pending_gm_initial':         {'label': 'GM Initial Approval',      'group': None, 'department_gm': True},
        'pending_acc':                {'label': 'Accounting Approval',      'group': None, 'department_accountant': True},
        'pending_gm_final':           {'label': 'GM Final Approval',        'group': None, 'department_gm': True},
        'pending_employee_signature': {'label': 'HR Confirmation',           'group': 'KSW_annual_leave.group_annual_leave_hr'},
    }

    def _notify_pending_approvers(self, leave, pending_state):
        """Send an inbox + email notification to whoever must act on this step."""
        if pending_state != leave.x_annual_approval_state and not leave._ksw_step_runs(pending_state):
            # The unit switched that step off: the request went on to the next.
            pending_state = leave.x_annual_approval_state
        config = self._ANNUAL_MULTI_STEP_CONFIG.get(pending_state)
        if not config:
            return

        if pending_state == 'pending_dm':
            dm_user = leave._ksw_dm_user()  # res.users
            partner_ids = [dm_user.partner_id.id] if dm_user and dm_user.partner_id else []
        elif config.get('department_gm'):
            # The GM and whoever signs for him; HR when the step is decided
            # on paper (the Group Head's own approval, recorded by HR).
            signers = self._department_gm_signer_users(leave)
            if not signers and leave.employee_id.sudo()._ksw_gm_step_on_paper():
                signers = self.env.ref('KSW_annual_leave.group_annual_leave_hr').sudo().user_ids
            partner_ids = signers.mapped('partner_id').ids
        elif config.get('department_accountant'):
            # The whole team of that department, and only that department:
            # the notification is the other half of the narrowing, not just
            # the button.
            partner_ids = self._department_accountant_users(
                leave).mapped('partner_id').ids
        else:
            group = self.env.ref(config['group'], raise_if_not_found=False)
            partner_ids = group.user_ids.mapped('partner_id').ids if group else []

        if not partner_ids:
            return

        if pending_state == 'pending_employee_signature':
            instruction = (
                'Please upload the signed vacation request form as an '
                'attachment, then click "Confirm & Finalise" to complete the approval.'
            )
        else:
            instruction = 'This annual leave request is awaiting your approval.'

        # Name whoever actually filed the request when that is not the
        # employee themselves — typically a Manager Assistant preparing it
        # for the DM. create_uid is the single source of truth here; it is
        # immutable and already what the vacation report prints as
        # "Requested By". Lives in _notify_pending_approvers rather than
        # create() so KSW_unpaid_leave's own stamp+notify pair inherits it.
        prepared_by = Markup('')
        if leave.create_uid and leave.create_uid != leave.employee_id.sudo().user_id:
            prepared_by = Markup('<b>Prepared by:</b> %(by)s<br/>') % {
                'by': leave.create_uid.name,
            }

        leave.message_post(
            body=Markup(
                '<strong>&#9203; Action Required — %(label)s</strong><br/>'
                '<b>Employee:</b> %(employee)s<br/>'
                '<b>Period:</b> %(date_from)s &#8594; %(date_to)s<br/>'
                '<b>Days:</b> %(days).1f<br/>'
                '%(prepared_by)s'
                '%(instruction)s'
            ) % {
                'label': config['label'],
                'employee': leave.employee_id.name,
                'date_from': leave.request_date_from,
                'date_to': leave.request_date_to,
                'days': leave.number_of_days,
                'prepared_by': prepared_by,
                'instruction': instruction,
            },
            partner_ids=partner_ids,
            subtype_xmlid='mail.mt_comment',
        )

    def _reset_annual_multi_fields(self):
        """Reset all multi-step approval fields to their defaults."""
        # A reset of the whole chain (refuse, draft, back to approval, type
        # change): the chain guard lets it clear every step's figures.
        self = self.with_context(ksw_leave_step=LEAVE_STEP)
        # Delete commission / other-deduction lines (cascaded by ORM, but
        # explicit is clearer)
        self.mapped('x_commission_line_ids').unlink()
        self.mapped('x_deduction_line_ids').unlink()
        self.write({
            'x_annual_approval_state': False,
            'x_is_full_clearance': False,
            'x_is_custom_consumption': False,
            'x_custom_consumption_days': 0,
            'x_penalty_amount': 0,
            'x_penalty_description': False,
            'x_iqama_renewal_amount': 0,
            'x_iqama_renewal_description': False,
            'x_flight_ticket_amount': 0,
            'x_flight_ticket_description': False,
            'x_remaining_loans': 0,
            'x_remaining_loans_description': False,
            'x_excess_days_accepted': False,
            'x_annual_portion_days': 0,
            'x_unpaid_portion_days': 0,
            'x_dm_approved_by': False,
            'x_dm_approved_date': False,
            'x_hr_approved_by': False,
            'x_hr_approved_date': False,
            'x_gm_initial_approved_by': False,
            'x_gm_initial_approved_date': False,
            'x_acc_approved_by': False,
            'x_acc_approved_date': False,
            'x_gm_final_approved_by': False,
            'x_gm_final_approved_date': False,
            'x_employee_signed_by': False,
            'x_employee_signed_date': False,
        })

    # ==================================================================
    # Override _action_validate — set return state on vacation
    # ==================================================================

    def _action_validate(self, check_state=True):
        """Catch up the return state for annual types with no KSW chain.

        On a multi-step request this is a no-op: 'On Vacation' was already
        opened at GM final approval, days earlier (see
        ``_sync_gm_final_state``).  A one/two-step annual type has no GM
        final, so ``validate`` is its finish line and the stamp lands here.
        """
        result = super()._action_validate(check_state=check_state)
        annual = self.filtered(self._is_annual_leave)
        if annual:
            annual._sync_gm_final_state()
            # Refresh accrual — leaves_taken changed (leave now validated)
            emp_ids = annual.mapped('employee_id').ids
            self.env['ksw.annual.leave']._refresh_accrual_for_employees(emp_ids)
        return result

    # ==================================================================
    # Override action_refuse — reset multi-step fields
    # ==================================================================

    def _move_validate_leave_to_confirm(self):
        """Override 'Back to Approval' to reset multi-step approval,
        return state, and restart the approval chain."""
        self._check_final_reversal_rights(_('sent back to approval'))
        annual = self.filtered(
            lambda l: self._is_annual_leave(l)
            and l.x_return_state != 'not_applicable'
        )
        annual_multi = self.filtered(self._is_annual_multi)

        # Collect employee IDs before state changes
        annual_emp_ids = self.filtered(self._is_annual_leave).mapped('employee_id').ids

        if annual:
            annual._reset_return_tracking()

        # A *targeted* return (the admin wizard picking a specific step) keeps
        # every figure the approvers already entered and sets its own target
        # state afterwards — only the plain "Back to Approval" restarts the
        # chain from scratch.
        keep_data = self.env.context.get('ksw_keep_approval_data')

        if annual_multi and not keep_data:
            annual_multi._reset_annual_multi_fields()

        result = super()._move_validate_leave_to_confirm()

        # After super sets state='confirm', restart the approval chain
        if annual_multi and not keep_data:
            annual_multi.write({'x_annual_approval_state': 'pending_dm'})

        # Refresh accrual — leaves_taken changed
        if annual_emp_ids:
            self.env['ksw.annual.leave'].with_user(1)._refresh_accrual_for_employees(annual_emp_ids)

        # The leave is no longer validated, so its days are uncovered again —
        # revoke any weekend they had earned. Idempotent in both directions.
        self._recheck_weekend_grants()

        # GM final approval no longer stands: close 'On Vacation' (and, in
        # KSW_eos_leave, restore the archived employee).
        self._sync_gm_final_state()

        return result

    def action_refuse(self):
        """Reset return and multi-step fields when refused."""
        self._check_final_reversal_rights(_('refused'))
        annual = self.filtered(
            lambda l: self._is_annual_leave(l)
            and l.x_return_state != 'not_applicable'
        )
        annual_multi = self.filtered(self._is_annual_multi)

        # Collect employee IDs before state changes
        annual_emp_ids = self.filtered(self._is_annual_leave).mapped('employee_id').ids

        result = super().action_refuse()

        if annual:
            annual._reset_return_tracking()

        if annual_multi:
            annual_multi._reset_annual_multi_fields()
            # Vacation payslip cancellation handled by KSW_payroll override

        # Refresh accrual — leaves_taken changed (leave no longer validated)
        if annual_emp_ids:
            self.env['ksw.annual.leave']._refresh_accrual_for_employees(annual_emp_ids)

        self._sync_gm_final_state()

        return result

    # ==================================================================
    # Override action_draft — restart multi-step chain
    # ==================================================================

    def action_draft(self):
        """When resetting to draft, restart the approval chain."""
        self._check_final_reversal_rights(_('reset to draft'))
        # Collect employee IDs before state changes
        annual_emp_ids = self.filtered(self._is_annual_leave).mapped('employee_id').ids

        result = super().action_draft()
        annual_multi = self.filtered(self._is_annual_multi)
        if annual_multi:
            annual_multi._reset_annual_multi_fields()
            for leave in annual_multi:
                leave.x_annual_approval_state = 'pending_dm'
            # Vacation payslip cancellation handled by KSW_payroll override

        # Refresh accrual — leaves_taken changed
        if annual_emp_ids:
            self.env['ksw.annual.leave'].with_user(1)._refresh_accrual_for_employees(annual_emp_ids)

        self._sync_gm_final_state()

        return result

    # ==================================================================
    # Override _unlink_if_correct_states — allow KSW managers to delete past leaves
    # ==================================================================

    def _is_own_untouched_request(self):
        """True when this leave is the current user's own request and no
        approver has acted on it yet.

        The employee owns the request only until somebody signs off a step:
        on the KSW chains that is any ``x_annual_approval_state`` past
        ``pending_dm``, on the stock flows the first approval (``validate1``
        / ``first_approver_id``). Up to that point the request may be deleted
        whatever its start date — Odoo core blocks non-Officer users from
        deleting a leave whose ``date_from`` is in the past, which strands
        employees whose request is still crawling through the chain past its
        own start date.
        """
        self.ensure_one()
        if self.employee_id.sudo().user_id != self.env.user:
            return False
        # `cancel` is deliberately excluded: those are handled by Odoo's own
        # cancellation flow, not by deletion.
        if self.state != 'confirm':
            return False
        return not self._has_approver_action()

    @api.ondelete(at_uninstall=False)
    def _unlink_if_correct_states(self):
        """Override Odoo's deletion rules: one tightening, two relaxations.

        0. A **finalised** request (validated, or a KSW chain past GM final
           approval, or one carrying a confirmed payslip) can only be deleted
           by the Settings Administrator — ahead of every branch below,
           including Odoo's own Time-Off-Administrator bypass. A multi-step
           request sits in ``state == 'confirm'`` even after GM final
           approval, so the state checks further down would wave it through.
        1. KSW Supervisors/Officers may delete leaves that started in the
           past — they manage subordinate leaves that just started and need
           correction/deletion — and may also delete a **refused** request,
           which Odoo core reserves for Administrators.
        2. Any employee may delete their **own** request as long as no
           approver has acted on it yet, whatever its start date. Odoo core
           blocks non-Officer users from deleting a leave whose ``date_from``
           is in the past, which strands employees whose request is still
           crawling through the multi-step approval chain past its own start
           date.
        """
        self._check_final_reversal_rights(_('deleted'))

        if self.env.user.has_group(SETTINGS_ADMIN_GROUP):
            # The Settings Administrator owns every reversal route, so they
            # must not be stopped by the state checks below. Spelled out
            # rather than leaning on the Time-Off-Administrator bypass that
            # follows: holding one group does not imply the other, and in
            # KSWCO it is only ever true by coincidence of assignment.
            return

        if self.env.user.has_group('hr_holidays.group_hr_holidays_manager'):
            # Core Time-Off Administrators have no restrictions at all (matches
            # Odoo core's own bypass) — don't let the KSW state check below
            # shadow that for them.
            return

        is_ksw_manager = self.env.user.has_group('KSW_annual_leave.group_leave_supervisor') or \
                         self.env.user.has_group('KSW_annual_leave.group_leave_officer')

        if is_ksw_manager:
            # We enforce a state check (confirm/validate1/cancel/refuse)
            # but SKIP the date check for KSW managers.
            #
            # 'refuse' is KSW-specific: a supervisor who refused a wrong
            # request (typically one they raised themselves for a
            # subordinate) must be able to clear it away afterwards.
            # A refused leave has no payroll or attendance effect left —
            # action_refuse already cancelled the vacation payslip,
            # released the attendance lines and refreshed the accrual.
            error_message = self.env._('Oops! %(state)s Time-Off requests can only be deleted by Administrators.')
            state_description_values = {elem[0]: elem[1] for elem in self._fields['state']._description_selection(self.env)}
            for holiday in self:
                if holiday.state not in ['confirm', 'validate1', 'cancel', 'refuse']:
                    raise UserError(error_message % {'state': state_description_values.get(holiday.state)})
            return # Bypass Odoo's core check

        # Own requests: still-untouched ones bypass core's past-date guard,
        # but the window closes the moment an approver signs off a step —
        # core would still allow deleting an own future 'validate1' leave, so
        # refuse it explicitly instead of falling through. Refused/cancelled
        # requests are not "approved" and keep their existing treatment.
        own = self.filtered(
            lambda l: l.employee_id.sudo().user_id == self.env.user)
        own_touched = own.filtered(
            lambda l: l.state not in ('refuse', 'cancel')
            and l._has_approver_action())
        if own_touched:
            raise UserError(_(
                'This time off request has already been approved by one of '
                'the approvers and can no longer be deleted. Ask HR to '
                'refuse it instead.'))
        # The rest of the recordset still goes through Odoo's checks — never
        # drop the complement (see July 2026 audit, mixed-batch filter drop).
        own_pending = own.filtered(lambda l: l._is_own_untouched_request())
        remaining = self - own_pending
        if remaining:
            return super(HrLeave, remaining)._unlink_if_correct_states()
        return None

    # ==================================================================
    # Override unlink — refresh accrual when annual leave is deleted
    # ==================================================================

    def unlink(self):
        """Refresh accrual when an annual leave record is deleted."""
        annual = self.filtered(self._is_annual_leave)
        annual_emp_ids = annual.mapped('employee_id').ids
        result = super().unlink()
        if annual_emp_ids:
            self.env['ksw.annual.leave'].with_user(1)._refresh_accrual_for_employees(annual_emp_ids)
        return result
