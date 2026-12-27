import logging
import math

from datetime import date
from dateutil.relativedelta import relativedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.osv import expression as odoo_expr
from odoo.tools import float_compare
from odoo.tools.misc import format_amount, format_date

from odoo.tools.safe_eval import safe_eval
from odoo.addons.KSW_form_guide import at_field

_logger = logging.getLogger(__name__)


# Saudi Labour Law Art. 92 position of a deduction (see x_art92_status).
ART92_STATES = [
    ('within', 'Within the legal limits'),
    ('consent', "Employee's written consent needed"),
    ('over_half', 'Over half the salary'),
]

# One status for lists, boards and grouping: the lifecycle, with a loan's
# approval step in place of "Draft" while it is in the chain.
DEDUCTION_STAGES = [
    ('draft', 'Draft'),
    ('pending_dm', 'With the Manager'),
    ('pending_hr', 'With HR'),
    ('pending_acc', 'With Accounting'),
    ('pending_gm', 'With the GM'),
    ('pending_disbursement', 'To Pay Out'),
    ('active', 'Running'),
    ('completed', 'Settled'),
    ('refused', 'Refused'),
    ('cancelled', 'Cancelled'),
]


def review_note(deduction, title, review):
    """The chatter note of a reviewed step: every check, what was ticked, the attestation."""
    marks = {'ok': '✓', 'warn': '⚠', 'missing': '✗', 'info': '•'}
    env = deduction.env
    body = Markup('<strong>%s</strong><br/>') % title
    body += Markup('<b>%s</b> %s · %s<br/>') % (
        env._('Reviewed by:'), env.user.name,
        fields.Datetime.context_timestamp(deduction, fields.Datetime.now()).strftime('%Y-%m-%d %H:%M'))
    for check in review['checks']:
        seen = Markup(' <i>(%s)</i>') % env._('seen') if check.get('acknowledged') else Markup('')
        body += Markup('%s %s: %s%s<br/>') % (marks.get(check['status'], '•'), check['label'], check['detail'], seen)
    body += Markup('<b>%s</b> %s<br/>') % (env._('Confirmed:'), review['attestation'])
    if review.get('note'):
        body += Markup('<b>%s</b> %s') % (env._('Note:'), review['note'])
    return body


LOAN_APPROVAL_STATES = [
    ('pending_dm', 'Pending DM Approval'),
    ('pending_hr', 'Pending HR Approval'),
    ('pending_acc', 'Pending Accounting'),
    ('pending_gm', 'Pending GM Final'),
    ('pending_disbursement', 'Pending Disbursement'),
    ('approved', 'Approved'),
    ('refused', 'Refused'),
]

# Every group that carries a *scope* on ksw.deduction (a management role,
# an approval role, a delegation, or a Loan Modification level). A user
# holding none of these reaches deductions solely through the self-service
# record rule, and is the only audience of the self-service write/unlink
# guards below. Keep in sync with security/security.xml.
PRIVILEGED_DEDUCTION_GROUPS = (
    'KSW_deduction.group_deduction_officer',
    'KSW_deduction.group_deduction_manager',
    'KSW_deduction.group_deduction_supervisor',
    'KSW_deduction.group_acc_data_entry',
    'KSW_deduction.group_loan_hr',
    'KSW_deduction.group_loan_acc',
    'KSW_deduction.group_loan_gm',
    'KSW_deduction.group_loan_disbursement',
    'KSW_deduction.group_loan_edit',
    'KSW_deduction.group_loan_delete',
    'KSW_deduction.group_installment_edit',
    'KSW_base_security.group_manager_assistant',
)

# What a plain employee may change on their own not-yet-approved request.
# Everything else (state, approval_state, employee_id, the approval
# stamps, the installment lines) is off-limits — the record rule already
# scopes *which* records they reach, this scopes *what* they may set.
# `type_id` is deliberately absent: a plain user's type dropdown is
# filtered to NON-loan types (x_can_select_loan_type), so letting them
# set it would turn their loan into a penalty.
SELF_SERVICE_WRITABLE_FIELDS = frozenset({
    'amount', 'installments', 'start_month', 'x_plan_by', 'x_monthly_amount',
    'reason', 'description', 'attachment_ids', 'currency_id',
})

# A loan in its approval chain (user, Dec 2026): its terms change only at the
# first step (requester or direct manager, before anyone approved) or by the
# GM at his step; every other approver returns it with a note. Who it is for
# and what it is never change after submission, and an approver whose step is
# done can no longer change anything.
LOAN_TERMS = frozenset({'amount', 'installments', 'start_month', 'x_plan_by', 'x_monthly_amount'})
LOAN_FIXED = frozenset({'employee_id', 'type_id'})
LOAN_CHAIN = ('pending_dm', 'pending_hr', 'pending_acc', 'pending_gm', 'pending_disbursement')
# Set only by the step buttons; an object, so no RPC caller can send it in the
# context (call_kw applies the client's context as sent).
WORKFLOW_STEP = object()
# Written only by the step buttons (context ksw_workflow) or as superuser:
# a direct write would skip a step or forge another approver's stamp
# (exploit probe, Dec 2026).
WORKFLOW_FIELDS = frozenset({
    'state', 'approval_state',
    'dm_approved_by', 'dm_approved_date', 'hr_approved_by', 'hr_approved_date',
    'acc_approved_by', 'acc_approved_date', 'gm_approved_by', 'gm_approved_date',
    'disbursement_confirmed_by', 'disbursement_confirmed_date',
    'x_refused_by', 'x_refused_date', 'x_refused_at_step', 'x_refusal_reason',
    'gm_original_amount', 'gm_original_installments', 'acc_original_amount', 'acc_original_installments',
    'x_concurrent_ack_hr', 'x_concurrent_ack_acc', 'x_concurrent_ack_gm',
    'x_hr_no_penalties_confirmed', 'x_acc_budget_confirmed', 'x_charge_date', 'x_writeoff_date',
    'x_bas_debt_balance', 'x_bas_debt_account', 'x_bas_loan_balance', 'x_bas_loan_account',
    'x_bas_amanat_balance', 'x_bas_read_on', 'x_bas_read_error',
})
# A running (or closed) deduction keeps who, what and how much; it changes
# through Reschedule Installments / Record Payment, or is cancelled with a reason.
RUNNING_FROZEN = frozenset({'employee_id', 'type_id', 'amount', 'installments', 'start_month',
                            'x_plan_by', 'x_monthly_amount'})

# How a repayment plan is set: a number of equal installments, or a fixed
# monthly amount with the remainder in the last month (the way SAP and
# Oracle define a loan: 6,500 at 1,500 a month = 4 x 1,500 + 500).
PLAN_BY = [
    ('count', 'Number of installments'),
    ('amount', 'Monthly amount'),
]


def plan_amounts(total, installments=0, monthly=0.0):
    """The installments of `total`, oldest first.

    `monthly`: that amount each month, the remainder in the last one.
    Otherwise `installments` equal parts, the rounding residue in the last.
    One rule for the first schedule and for Reschedule.
    """
    if not total or total <= 0:
        return []
    if monthly and monthly > 0:
        n = max(int(math.ceil(round(total / monthly, 6))), 1)
        amounts = [round(monthly, 2)] * (n - 1)
    else:
        if not installments or installments < 1:
            return []
        n = installments
        amounts = [round(total / n, 2)] * (n - 1)
    amounts.append(round(total - sum(amounts), 2))
    return amounts

# mail.thread / mail.activity.mixin bookkeeping. Following a thread or
# posting in the chatter writes these; they are not business edits and
# must stay available for the whole life of the record.
MAIL_BOOKKEEPING_FIELDS = frozenset({
    'message_ids', 'message_follower_ids', 'message_partner_ids',
    'message_main_attachment_id', 'activity_ids',
})


class KswDeduction(models.Model):
    _name = 'ksw.deduction'
    _description = 'KSW Deduction'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ksw.unit.steps.mixin']
    _order = 'create_date desc, id desc'

    # ------------------------------------------------------------------
    # Identification
    # ------------------------------------------------------------------
    name = fields.Char(
        required=True, copy=False, readonly=True, default='New', tracking=True,
    )
    employee_id = fields.Many2one(
        'hr.employee', required=True, tracking=True, ondelete='restrict',
    )
    department_id = fields.Many2one(
        related='employee_id.department_id', store=True, readonly=True,
    )
    manager_id = fields.Many2one(
        related='employee_id.parent_id', store=True, readonly=True,
    )
    # Read-only mirrors of employee identification fields.
    # Computed with sudo() rather than `related=`, because a related field
    # inherits the source field's `groups` (hr.group_hr_user here) and the
    # accounting data-entry / loan-approver roles are not HR users — they
    # still need the employee number and SSN to identify who they are
    # deducting from. Visibility is controlled view-side (see the "Employee"
    # group in the form), never with a model-level `groups=`
    # (Odoo 19 Pitfalls #31).
    x_emp_employee_no = fields.Char(
        compute='_compute_employee_identifiers', readonly=True,
        string='Employee No.',
    )
    x_emp_ssnid = fields.Char(
        compute='_compute_employee_identifiers', readonly=True,
        string='Iqama / National ID No.',
    )
    x_emp_loan_acc_no = fields.Char(
        compute='_compute_employee_identifiers', readonly=True,
        string='Loan Acc No. in BAS',
    )

    # ------------------------------------------------------------------
    # Type & category (drives workflow)
    # ------------------------------------------------------------------
    type_id = fields.Many2one(
        'ksw.deduction.type', required=True, tracking=True,
        ondelete='restrict',
    )
    category = fields.Selection(
        related='type_id.category', store=True, readonly=True,
    )
    is_loan = fields.Boolean(
        related='type_id.is_loan', store=True, readonly=True,
    )
    x_single_installment = fields.Boolean(
        related='type_id.x_single_installment', readonly=True,
    )
    managed_by = fields.Selection(
        related='type_id.managed_by', store=True, readonly=True,
        string='Managed By',
    )
    payroll_priority = fields.Integer(
        related='type_id.payroll_priority', store=True, readonly=True,
        string='Payroll Priority',
        help='Lower is collected first when salary is insufficient.',
    )

    # ------------------------------------------------------------------
    # Financial details
    # ------------------------------------------------------------------
    amount = fields.Monetary(
        required=True, tracking=True,
        help='Total amount of the deduction.',
    )
    installments = fields.Integer(
        default=1, required=True, tracking=True,
        help='Number of monthly installments. Defaults to the type suggestion.',
    )
    x_plan_by = fields.Selection(
        PLAN_BY, string='Plan By', default='count', required=True, tracking=True,
        help='Number of installments: the amount in equal parts. Monthly amount: that amount '
             'every month and the remainder in the last month; the installments follow from it.')
    x_monthly_amount = fields.Monetary(
        string='Monthly Amount', tracking=True,
        help='Deducted every month; the last month takes what is left.')
    x_plan_summary = fields.Char(
        string='Plan', compute='_compute_plan_summary',
        help='The installments this plan makes, e.g. 4 x 1,500.00 then 500.00.')
    installment_amount = fields.Monetary(
        compute='_compute_installment_amount', store=True,
        help='Base amount per installment (amount / installments). '
             'The last line absorbs the rounding residue.',
    )
    currency_id = fields.Many2one(
        'res.currency', default=lambda s: s.env.company.currency_id,
        required=True,
    )
    start_month = fields.Date(
        required=True, tracking=True,
        default=lambda s: fields.Date.context_today(s).replace(day=1),
        help='Month from which installments start (first day of month).',
    )
    reason = fields.Text()
    description = fields.Text()
    attachment_ids = fields.Many2many(
        'ir.attachment', 'ksw_deduction_attachment_rel',
        'deduction_id', 'attachment_id',
        string='Attachments',
    )

    # ------------------------------------------------------------------
    # State machine (lifecycle)
    # ------------------------------------------------------------------
    state = fields.Selection([
        ('draft', 'Draft'),
        ('active', 'Active'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    ], default='draft', required=True, tracking=True, copy=False)

    # Loan approval workflow (in parallel with state='draft')
    approval_state = fields.Selection(
        LOAN_APPROVAL_STATES, copy=False, tracking=True,
        help='Only relevant for loan types. Drives the 5-step approval chain.',
    )

    # ------------------------------------------------------------------
    # Ledger dates (Statement of Account)
    # ------------------------------------------------------------------
    # The statement is a ledger, and a ledger needs a date on every
    # movement. `state` alone cannot say *when* the deduction was charged
    # to the employee or *when* an unrecoverable remainder was written
    # off, so both are stamped here at the single transition that causes
    # them. Cleared together by `action_reset_to_draft`, which returns
    # the record to a state where neither movement has happened yet.
    #
    # No model-level `groups=` on purpose: these are read by the
    # statement's `invisible=` expressions for roles outside
    # hr.group_hr_user (see Odoo 19 Pitfalls #31).
    x_charge_date = fields.Date(
        string='Charge Date', readonly=True, copy=False,
        help='Date the deduction was charged to the employee — i.e. when it '
             'went active. The debit side of the Statement of Account.',
    )
    x_writeoff_date = fields.Date(
        string='Write-off Date', readonly=True, copy=False,
        help='Date the deduction was cancelled and its still-pending '
             'installments written off. Without it a cancelled deduction '
             'would carry its unrecovered balance forever on the statement.',
    )

    # ------------------------------------------------------------------
    # Installment schedule
    # ------------------------------------------------------------------
    line_ids = fields.One2many('ksw.deduction.line', 'deduction_id',
                               string='Installment Lines', copy=False)
    total_paid = fields.Monetary(
        compute='_compute_progress', store=True,
    )
    total_pending = fields.Monetary(
        compute='_compute_progress', store=True,
    )
    progress_percent = fields.Float(
        compute='_compute_progress', store=True,
        help='Percentage of the total amount already paid.',
    )

    # ------------------------------------------------------------------
    # Approvers tracking (loan only)
    # ------------------------------------------------------------------
    dm_approved_by = fields.Many2one('hr.employee', readonly=True, copy=False)
    dm_approved_date = fields.Datetime(readonly=True, copy=False)
    hr_approved_by = fields.Many2one('hr.employee', readonly=True, copy=False)
    hr_approved_date = fields.Datetime(readonly=True, copy=False)
    acc_approved_by = fields.Many2one('hr.employee', readonly=True, copy=False)
    acc_approved_date = fields.Datetime(readonly=True, copy=False)
    gm_approved_by = fields.Many2one('hr.employee', readonly=True, copy=False)
    gm_approved_date = fields.Datetime(readonly=True, copy=False)
    disbursement_confirmed_by = fields.Many2one('hr.employee', readonly=True, copy=False)
    disbursement_confirmed_date = fields.Datetime(readonly=True, copy=False)

    # GM modification tracking
    gm_original_amount = fields.Monetary(readonly=True, copy=False)
    gm_original_installments = fields.Integer(readonly=True, copy=False)

    # Accountant modification tracking (mirror of GM snapshot)
    acc_original_amount = fields.Monetary(readonly=True, copy=False)
    acc_original_installments = fields.Integer(readonly=True, copy=False)

    # Approval confirmation checkboxes (shown in Decision Support tab)
    # Set by the approval itself since Dec 2026 (the step's confirmation
    # dialog is the attestation); kept for the history of older loans.
    x_hr_no_penalties_confirmed = fields.Boolean(
        string='HR: No penalty pending outside the system',
        tracking=True, copy=False,
        help='Stamped when HR approves: HR confirmed that no penalty is '
             'pending outside the system.',
    )
    x_acc_budget_confirmed = fields.Boolean(
        string='Accounting: Nothing owed outside the system',
        tracking=True, copy=False,
        help='Stamped when Accounting approves: Accounting confirmed that '
             'nothing this employee owes is missing from the system.',
    )

    # ------------------------------------------------------------------
    # Concurrent personal loans
    # ------------------------------------------------------------------
    # Policy up to Sep 2026 was one personal loan at a time, enforced as a
    # hard block at submission. It is now an *overridable warning*: the
    # second request goes through the chain like any other, but every
    # approver from HR to GM Final has to accept the concurrent loan before
    # their own Approve button will run. The acceptance is per step and is
    # stamped on the record, so the audit trail says which role took on the
    # extra exposure, not just that somebody did.
    #
    # No model-level groups= on any of these: they are read by `invisible=`
    # expressions on a banner and a header button that every user who can
    # open the record may see (Odoo 19 Pitfalls #31).
    x_has_concurrent_loan = fields.Boolean(
        string='Employee Has Another Loan',
        compute='_compute_concurrent_loans',
    )
    x_concurrent_loan_count = fields.Integer(
        string='Other Loans in Progress',
        compute='_compute_concurrent_loans',
    )
    x_concurrent_loan_outstanding = fields.Monetary(
        string='Other Loans Outstanding',
        compute='_compute_concurrent_loans',
        currency_field='currency_id',
    )
    x_concurrent_loan_summary = fields.Html(
        string='Concurrent Loans Breakdown',
        compute='_compute_concurrent_loans',
        sanitize=False,
    )
    x_concurrent_ack_hr = fields.Boolean(
        string='HR: Concurrent loan accepted',
        tracking=True, copy=False, readonly=True,
    )
    x_concurrent_ack_acc = fields.Boolean(
        string='Accounting: Concurrent loan accepted',
        tracking=True, copy=False, readonly=True,
    )
    x_concurrent_ack_gm = fields.Boolean(
        string='GM: Concurrent loan accepted',
        tracking=True, copy=False, readonly=True,
    )
    x_concurrent_ack_pending = fields.Boolean(
        string='Concurrent Loan Awaiting My Acceptance',
        compute='_compute_x_concurrent_ack_pending',
        help='True when the employee carries another personal loan, the '
             'request sits at a step that must accept it, and the current '
             'user is the role acting at that step.',
    )

    # Who can manually close installments on this deduction (add manual
    # paid lines or edit year/month/amount on pending lines):
    #   - group_installment_edit: accounting — can close ANY type
    #   - group_deduction_officer: HR — can close HR-managed types only
    x_can_edit_installments = fields.Boolean(
        compute='_compute_x_can_edit_installments',
        help='True if the current user may add manual installment lines or '
             'reschedule pending installments on this deduction.',
    )

    # Submit-button visibility (creator or officer)
    x_can_submit = fields.Boolean(compute='_compute_x_can_submit')

    # True when the current user may select a loan type in the type_id
    # dropdown. Restricted to accounting approvers, deduction officers,
    # managers, and supervisors (who can request loans for subordinates).
    # Non-loan HR officers, plain loan approvers (HR/GM), and regular
    # users should never see loan types in the type selector.
    x_can_select_loan_type = fields.Boolean(
        compute='_compute_x_can_select_loan_type',
    )

    # What the form's pickers may offer the current user, read off the
    # access-right system itself: the record rules (`ir.rule`) for the
    # employee, the rules + the create guard for the type. Every role gets
    # exactly what its save would accept, and a rule change moves the
    # pickers with it. (Before: every type and every employee for anyone,
    # then the save refused — Mishal, a supervisor, Dec 2026.)
    x_allowed_type_ids = fields.Many2many(
        'ksw.deduction.type', compute='_compute_x_picker_scope',
    )
    x_employee_domain = fields.Binary(compute='_compute_x_picker_scope')

    # Cancel-button visibility.
    # - Loans: only the requesting employee (employee_id.user_id) can
    #   cancel their own request. Approvers must use "Refuse" (with
    #   mandatory reason) instead of cancelling.
    # - Non-loans: Deduction Officer/Manager only.
    x_can_cancel = fields.Boolean(compute='_compute_x_can_cancel')
    x_can_reset = fields.Boolean(compute='_compute_can_reset')

    # Self-service edit window. True only for a plain employee (no
    # management, approval, delegation or Loan Modification group) looking
    # at their OWN request while no approver has acted on it yet. Backs
    # the `readonly=` expressions that keep employee_id / type_id fixed on
    # the form, and mirrors the record rule + Python guards that let them
    # correct or withdraw the request.
    x_can_employee_edit = fields.Boolean(
        string='Employee May Edit',
        compute='_compute_x_can_employee_edit',
        help='True when you may still correct or delete this request '
             'yourself, because it is your own and no approver has acted '
             'on it yet.',
    )

    # ------------------------------------------------------------------
    # Refusal tracking (loan only — any approval step)
    # ------------------------------------------------------------------
    x_refusal_reason = fields.Text(
        string='Refusal Reason', readonly=True, copy=False, tracking=True,
        help='Reason provided by the approver when refusing the loan '
             'request. Visible to the employee so they know why it was '
             'rejected and can decide whether to modify and resubmit.',
    )
    x_refused_by = fields.Many2one(
        'hr.employee', string='Refused By',
        readonly=True, copy=False, tracking=True,
    )
    x_refused_date = fields.Datetime(readonly=True, copy=False, tracking=True)
    x_refused_at_step = fields.Selection(
        LOAN_APPROVAL_STATES, string='Refused At',
        readonly=True, copy=False, tracking=True,
        help='Which approval step the loan was at when it was refused.',
    )

    # ------------------------------------------------------------------
    # DM approval authorization (derived — no dedicated group)
    # ------------------------------------------------------------------
    # DM approval authority is NOT a separate group; it is conferred by
    # being the employee's direct manager (employee.parent_id.user_id)
    # or by holding Deduction Officer/Manager privileges.
    x_can_dm_approve = fields.Boolean(
        compute='_compute_x_can_dm_approve',
        help="True if the current user can perform the DM approval step "
             "on this deduction — either they are the employee's direct "
             "manager, or they hold the Deduction Officer/Manager role.",
    )

    # ==================================================================
    # Per-user permission mirrors (read-only, driven by the
    # "Loan Modification" privilege on res.groups)
    # ==================================================================
    # These three fields mirror the current user's Loan Modification
    # level (blank / Edit only / Delete only / Edit and Delete) so the
    # form view can use them in ``readonly`` expressions. They are NOT
    # stored — the authoritative state is group membership, set on the
    # user form (Access Rights tab → KSW Deductions → Loan Modification).
    #
    #   x_allow_edit_amount       ↔ has_group('group_loan_edit')
    #   x_allow_edit_installments ↔ has_group('group_loan_edit')
    #   x_allow_delete            ↔ has_group('group_loan_delete')
    #
    # "Edit and Delete" implies both "Edit only" and "Delete only", so a
    # user at that level gets True for all three mirrors. Deduction
    # Managers also get True for all three (Manager implies
    # group_loan_edit_delete).
    x_allow_edit_amount = fields.Boolean(
        string='Current user may edit amount',
        compute='_compute_user_permissions',
        help='True if the current user holds the "Edit only" or '
             '"Edit and Delete" level of the Loan Modification privilege.',
    )
    x_allow_edit_installments = fields.Boolean(
        string='Current user may edit installments',
        compute='_compute_user_permissions',
        help='True if the current user holds the "Edit only" or '
             '"Edit and Delete" level of the Loan Modification privilege.',
    )
    x_allow_delete = fields.Boolean(
        string='Current user may delete',
        compute='_compute_user_permissions',
        help='True if the current user holds the "Delete only" or '
             '"Edit and Delete" level of the Loan Modification privilege.',
    )

    @api.depends_context('uid')
    def _compute_user_permissions(self):
        """Reflect the current user's Loan Modification privilege level.

        Read once (group membership doesn't vary per record) and fan
        out to every record in self.
        """
        user = self.env.user
        can_edit = user.has_group('KSW_deduction.group_loan_edit')
        can_delete = user.has_group('KSW_deduction.group_loan_delete')
        for rec in self:
            rec.x_allow_edit_amount = can_edit
            rec.x_allow_edit_installments = can_edit
            rec.x_allow_delete = can_delete

    # ==================================================================
    # HR Decisions (Pass 2): EOS / Vacation balance / Active deductions
    # ==================================================================

    # --- End-of-Service Benefit (Saudi Articles 84–88) ---
    x_eos_service_years = fields.Float(
        string='Service Years', compute='_compute_eos_fields',
        digits=(5, 2),
        help='Years of service from earliest contract_date_start of '
             'any version to today (calendar days / 365.25).',
    )
    x_eos_last_wage = fields.Monetary(
        string='Last Wage', compute='_compute_eos_fields',
        help='Wage of the current active version.',
    )
    # Kept for history only: no longer on the form, no longer in any figure.
    x_eos_force_majeure = fields.Boolean(string='Force Majeure (Art. 87)')
    # "If He Leaves": what he would be paid on leaving against what he owes.
    x_exit_picture_html = fields.Html(
        string='If He Leaves', compute='_compute_exit_picture', sanitize=False)
    x_eos_termination_amount = fields.Monetary(
        string='EOS — Termination (Art. 84)',
        compute='_compute_eos_fields',
        help='Article 84: ½ month wage × first 5 years + 1 month wage × '
             'years above 5 (pro-rated for fractional years).',
    )
    x_eos_resignation_amount = fields.Monetary(
        string='EOS — Resignation (Art. 85)',
        compute='_compute_eos_fields',
        help='Article 85: tiered fraction of the termination amount — '
             '<2 yrs: nothing, 2–5: 1/3, 5–10: 2/3, ≥10: full. '
             'Force majeure → full termination amount.',
    )

    # --- Translated annual vacation balance ---
    x_vac_balance_days = fields.Float(
        string='Vacation Balance (days)',
        compute='_compute_vacation_balance',
        digits=(10, 4),
        help='Accrued untaken annual leave balance for the employee, '
             'taken from ksw.annual.leave.remaining_balance.',
    )
    x_vac_balance_value = fields.Monetary(
        string='Vacation Balance Value',
        compute='_compute_vacation_balance',
        help='Monetary value of the vacation balance using FIFO '
             'historical wage slicing per hr.version.',
    )
    x_vac_balance_breakdown = fields.Char(
        string='Vacation Balance Breakdown',
        compute='_compute_vacation_balance',
        help='Human-readable per-version daily-rate breakdown.',
    )

    # --- Active deductions summary (other deductions for the same employee) ---
    x_active_deductions_count = fields.Integer(
        string='Other Active Deductions',
        compute='_compute_active_deductions_summary',
    )
    x_active_deductions_total_outstanding = fields.Monetary(
        string='Total Outstanding (other)',
        compute='_compute_active_deductions_summary',
    )
    x_active_deductions_monthly_impact = fields.Monetary(
        string='Monthly Impact (other)',
        compute='_compute_active_deductions_summary',
    )
    x_active_deductions_summary = fields.Html(
        string='Active Deductions Breakdown',
        compute='_compute_active_deductions_summary',
        sanitize=False,
    )

    # Employee's totals across ALL active deductions (this record included) —
    # useful on the list view for HR/Accounting.
    #
    # These are computes reading the employee with sudo(), NOT related fields:
    # a related field inherits the source field's `groups` (see
    # `_related_groups` in odoo/orm/fields.py), and the hr.employee sources are
    # gated to hr.group_hr_user — which the loan approver groups
    # (group_loan_acc / group_loan_gm / group_loan_disbursement) do NOT imply.
    # The form/list/kanban deliberately expose these figures to those groups.
    x_emp_monthly_total = fields.Monetary(
        string="Employee's Total This Month",
        compute='_compute_employee_deduction_totals',
        currency_field='currency_id',
        help='What the next payroll will collect from this employee '
             'across every active deduction (this one included): '
             'installments scheduled up to the payroll month in progress '
             '(last month until its payslip is confirmed) plus any left '
             'pending from earlier months.',
    )
    x_emp_outstanding_total = fields.Monetary(
        string="Employee's Total Outstanding",
        compute='_compute_employee_deduction_totals',
        currency_field='currency_id',
        help='All still-pending installments of this employee across every '
             'active deduction, regardless of month.',
    )
    x_gross_salary = fields.Monetary(
        string='Gross Salary',
        compute='_compute_gross_salary',
        help='Current contract wage of the employee.',
    )
    # Saudi Labour Law Art. 92: a loan may be recovered from the wage without
    # the worker's written consent only up to 10% of it, and all deductions
    # together may not exceed half of it (more only by a Labour Court
    # decision). Shown from the first screen so the consent is collected with
    # the request, not discovered at the GM's step (7 of 45 loans were sent
    # back from the GM to the start for it, Jul-Dec 2026). Informational: it
    # blocks nothing. No groups=: the status names a range, not a figure, and
    # every audience of the form reads it (Odoo 19 Pitfalls #31).
    x_installment_pct = fields.Float(
        string='Installment % of Salary', compute='_compute_art92', digits=(16, 1),
        help='This installment as a share of the gross salary (basic plus allowances).')
    x_month_total_pct = fields.Float(
        string="Month's Deductions % of Salary", compute='_compute_art92', digits=(16, 1),
        help='Everything the next payroll deducts from this employee, this '
             'installment included, as a share of the gross salary.')
    x_art92_status = fields.Selection(
        ART92_STATES, string='Labour Law Art. 92', compute='_compute_art92')
    # The paper the GM used to ask for at the last step (Dec 2026): the
    # employee's signed agreement to a monthly deduction above 10% of his
    # wage. Required at Submit; its own field so HR and the GM see at once
    # whether it is there, instead of searching the general attachments.
    x_consent_attachment_ids = fields.Many2many(
        'ir.attachment', 'ksw_deduction_consent_attachment_rel',
        'deduction_id', 'attachment_id', copy=False,
        string="Employee's Signed Consent",
        help="The employee's signed agreement to this monthly deduction, "
             "required when it is over 10% of the salary (Labour Law, Art. 92).")

    # Worklist: one status, who it waits on, and for how long.
    x_stage = fields.Selection(
        DEDUCTION_STAGES, string='Status', compute='_compute_stage', store=True)
    x_step_since = fields.Datetime(
        string='At This Step Since', copy=False, readonly=True,
        default=fields.Datetime.now,
        help='When the request reached the status it is in now.')
    x_step_days = fields.Integer(string='Days', compute='_compute_step_days')
    # The form's editability, from the same rule the server enforces.
    x_can_edit_terms = fields.Boolean(compute='_compute_can_edit_loan')
    x_can_edit_request = fields.Boolean(compute='_compute_can_edit_loan')
    x_at_first_step = fields.Boolean(compute='_compute_can_edit_loan')

    # What each approver's step checks, run by the system and shown at the
    # step (SAP My Inbox / Oracle approval-task style): the approver reads the
    # results and decides; he attests only what the system cannot know. The
    # HR and Accounting checkboxes these replace were blind declarations.
    x_hr_checks_html = fields.Html(
        string='HR Checks', compute='_compute_step_checks', sanitize=False)
    x_acc_checks_html = fields.Html(
        string='Accounting Checks', compute='_compute_step_checks', sanitize=False)
    x_waiting_on = fields.Char(string='Waiting On', compute='_compute_waiting_on')

    # ==================================================================
    # Computed fields
    # ==================================================================

    @api.depends('amount', 'installments', 'x_plan_by', 'x_monthly_amount', 'type_id')
    def _compute_installment_amount(self):
        for rec in self:
            if rec._ksw_monthly_plan():
                rec.installment_amount = min(rec.x_monthly_amount, rec.amount)
            elif rec.installments and rec.amount:
                rec.installment_amount = rec.amount / rec.installments
            else:
                rec.installment_amount = 0.0

    def _ksw_monthly_plan(self):
        """The monthly amount this record is planned by, or 0.0 (a count plan, or a single-installment type)."""
        self.ensure_one()
        if self.x_plan_by == 'amount' and not self.type_id.x_single_installment:
            return self.x_monthly_amount or 0.0
        return 0.0

    def _ksw_plan_amounts(self):
        self.ensure_one()
        return plan_amounts(self.amount, self.installments, self._ksw_monthly_plan())

    @api.depends('amount', 'installments', 'x_plan_by', 'x_monthly_amount', 'type_id', 'currency_id',
                 'state', 'line_ids.amount', 'line_ids.state')
    @api.depends_context('lang')
    def _compute_plan_summary(self):
        for rec in self:
            # Once the schedule exists it is the plan (Reschedule may have changed it).
            lines = rec.line_ids.filtered(lambda l: l.state != 'skipped').sorted(
                lambda l: (l.period_date or date.max, l.sequence, l.id))
            amounts = lines.mapped('amount') if rec.state != 'draft' and lines else rec._ksw_plan_amounts()
            money = lambda v: format_amount(rec.env, v, rec.currency_id)
            if not amounts:
                rec.x_plan_summary = ''
            elif len(amounts) == 1:
                rec.x_plan_summary = rec.env._('1 x %(a)s', a=money(amounts[0]))
            elif any(abs(a - amounts[0]) >= 0.005 for a in amounts[:-1]):
                rec.x_plan_summary = rec.env._('%(n)s installments', n=len(amounts))
            elif abs(amounts[-1] - amounts[0]) < 0.005:
                rec.x_plan_summary = rec.env._('%(n)s x %(a)s', n=len(amounts), a=money(amounts[0]))
            else:
                rec.x_plan_summary = rec.env._('%(n)s x %(a)s, then %(last)s', n=len(amounts) - 1,
                                              a=money(amounts[0]), last=money(amounts[-1]))

    @api.onchange('x_plan_by', 'x_monthly_amount', 'amount')
    def _onchange_monthly_plan(self):
        n = self._ksw_plan_installments(self.amount, self.x_plan_by, self.x_monthly_amount, self.type_id)
        if n:
            self.installments = n

    @api.model
    def _ksw_plan_installments(self, amount, plan_by, monthly, ded_type):
        """The installment count a monthly-amount plan makes, or None."""
        if plan_by != 'amount' or not monthly or monthly <= 0 or not amount or amount <= 0:
            return None
        if ded_type and ded_type.sudo().x_single_installment:
            return 1
        return len(plan_amounts(amount, monthly=monthly))

    @api.depends(
        'employee_id',
        'employee_id.current_version_id.wage',
        'employee_id.current_version_id.hra',
        'employee_id.current_version_id.travel_allowance',
        'employee_id.current_version_id.da',
        'employee_id.current_version_id.meal_allowance',
        'employee_id.current_version_id.medical_allowance',
        'employee_id.current_version_id.other_allowance',
        'employee_id.current_version_id.mobile_allowance',
        'employee_id.current_version_id.collection_commission_allowance',
    )
    def _compute_gross_salary(self):
        for rec in self:
            rec.x_gross_salary = self._ksw_gross_of(rec.employee_id)

    @api.model
    def _ksw_gross_of(self, employee):
        """Basic plus allowances of the employee's current contract (sudo: wage is HR-gated)."""
        if not employee:
            return 0.0
        ver = employee.sudo().current_version_id
        return sum(getattr(ver, f, 0.0) or 0.0 for f in (
            'wage', 'hra', 'travel_allowance', 'da',
            'meal_allowance', 'medical_allowance', 'other_allowance',
            'mobile_allowance', 'collection_commission_allowance'))

    def _ksw_loan_edit_rights(self):
        """(at the first step, may change the terms, may change anything) for the current user."""
        self.ensure_one()
        if self.env.su or self.env.user.has_group('base.group_system'):
            return True, True, True
        if not self.is_loan or not self.approval_state:
            draft = self.state == 'draft'
            return draft, draft, draft
        if self.approval_state not in LOAN_CHAIN:
            return False, False, False
        first = self.approval_state == 'pending_dm' and (
            self.x_can_dm_approve or self._is_own_request_before_approval())
        gm_now = self.approval_state == 'pending_gm' and self._ksw_is_gm_signer(self.env.user)
        return first, first or gm_now, first or self.x_is_pending_my_action

    @api.depends_context('uid')
    @api.depends('state', 'approval_state', 'is_loan', 'employee_id')
    def _compute_can_edit_loan(self):
        for rec in self:
            first, terms, anything = rec._ksw_loan_edit_rights() if rec.id else (True, True, True)
            rec.x_at_first_step = first
            rec.x_can_edit_terms = terms
            rec.x_can_edit_request = anything

    def _check_loan_chain_write(self, vals):
        """Server side of the rule above, whatever the client sends."""
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        business = set(vals) - MAIL_BOOKKEEPING_FIELDS - {'x_step_since'}
        if not business:
            return
        for rec in self.filtered(lambda r: r.is_loan and r.approval_state in LOAN_CHAIN):
            if business & WORKFLOW_FIELDS and self.env.context.get('ksw_workflow') is not WORKFLOW_STEP:
                raise UserError(_(
                    "The steps of %(name)s move only through their buttons (Approve, Refuse, Return "
                    "to Approver): its status and approvals cannot be written directly.", name=rec.name))
            first, terms, anything = rec._ksw_loan_edit_rights()
            if business & LOAN_FIXED:
                raise UserError(_(
                    "%(name)s is submitted: its employee and loan type no longer change. "
                    "Refuse it, and raise a new request.", name=rec.name))
            if business & LOAN_TERMS and not terms:
                raise UserError(_(
                    "Only the General Manager, at his step, changes the amount, installments or start "
                    "month of %(name)s. Use Return to Approver and write the change you want in the message.",
                    name=rec.name))
            if not anything:
                raise UserError(_(
                    "%(name)s is no longer waiting for you: once your step is done the request can only "
                    "be read. Ask the approver it is with, or return it from your next step.",
                    name=rec.name))

    def _check_running_write(self, vals):
        """The status and approvals of any deduction, a draft included, change
        only through its buttons (audit H3, Dec 2026: a supervisor wrote a
        draft loan straight to the pay-out step with all four approvals on
        it); a running or closed one also keeps its employee, type, amount
        and plan."""
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        keys = set(vals)
        step = self.env.context.get('ksw_workflow') is WORKFLOW_STEP
        locked = keys & (WORKFLOW_FIELDS | self._ksw_derived_fields())
        for rec in self:
            if locked and not step:
                raise UserError(_(
                    "The status of %(name)s changes only through its buttons.", name=rec.name))
            if keys & RUNNING_FROZEN and rec.state in ('active', 'completed', 'cancelled'):
                raise UserError(_(
                    "%(name)s is running: its employee, type, amount, installments and start month stay "
                    "as approved. Use Reschedule Installments or Record Payment, or cancel it with a reason.",
                    name=rec.name))

    @api.model
    def _ksw_derived_fields(self):
        """Stored figures the system derives (is_loan and managed_by from the
        type, totals from the installments). The ORM stores a value written
        to one of them as given, so is_loan=False turned a loan into a
        deduction that starts with no approval."""
        return {name for name, field in self._fields.items()
                if field.store and field.readonly and (field.compute or field.related)}

    def _check_create_values(self, vals_list):
        """A new deduction starts as an unsubmitted draft. The web client sends
        the starting values themselves, so only a different one is refused; a
        `default_<field>` in the context counts, create() applies it later.
        Returns self without the defaults of derived fields (the Loans menu
        passes default_is_loan for its onchange; the type decides it)."""
        if self.env.su or self.env.user.has_group('base.group_system') \
                or self.env.context.get('ksw_workflow') is WORKFLOW_STEP:
            return self
        derived = self._ksw_derived_fields()
        for vals in vals_list:
            for name in derived & set(vals):
                vals.pop(name)
        for name in WORKFLOW_FIELDS - derived:
            if name not in self._fields:
                continue
            field = self._fields[name]
            start = (field.default(self) if field.default else False) or False
            sent = [vals[name] for vals in vals_list if name in vals]
            if 'default_' + name in self.env.context:
                sent.append(self.env.context['default_' + name])
            if any((value or False) != start for value in sent):
                raise UserError(_(
                    "A new deduction starts as a draft with no approvals: press Submit and each "
                    "approver uses his own button."))
        return self.with_context({key: value for key, value in self.env.context.items()
                                  if not (key.startswith('default_') and key[8:] in derived)})

    def _ksw_owns_non_loan(self):
        """May the current user start, cancel or reopen this non-loan
        deduction? Its owner in Accounting (August 2026): Accounting Data
        Entry, or Loan Modification = Full. The Deduction Manager always."""
        self.ensure_one()
        user = self.env.user
        if self.env.su or user.has_group('KSW_deduction.group_deduction_manager') \
                or user.has_group('KSW_deduction.group_installment_edit'):
            return True
        if self.managed_by == 'acc_data_entry':
            return user.has_group('KSW_deduction.group_acc_data_entry')
        return user.has_group('KSW_deduction.group_deduction_officer')

    def _check_owns_non_loan(self):
        for rec in self:
            if not rec.is_loan and not rec._ksw_owns_non_loan():
                raise UserError(_(
                    "%(name)s belongs to Accounting: only Accounting Data Entry (or Loan "
                    "Modification = Full) can start, cancel or reopen it.", name=rec.name))

    def _ksw_can_reset(self):
        """Who may take this deduction back to draft: whoever may stop it.

        A refused loan: its requester or an Officer. One that has a schedule
        (paid out, running, or cancelled after it ran): the Deduction Manager
        only, because resetting it removes the schedule. One in the approval
        chain: nobody, it is returned or refused from its step."""
        self.ensure_one()
        user = self.env.user
        if self.env.su or user.has_group('KSW_deduction.group_deduction_manager') \
                or user.has_group('base.group_system'):
            return True
        if self.is_loan and self.approval_state == 'refused':
            return (self._employee_user_id() == user.id
                    or user.has_group('KSW_deduction.group_deduction_officer'))
        if self.state != 'cancelled' or self.sudo().line_ids:
            return False
        if self.is_loan:
            return user.has_group('KSW_deduction.group_deduction_officer')
        return self._ksw_owns_non_loan()

    @api.depends_context('uid')
    @api.depends('state', 'approval_state', 'is_loan', 'managed_by', 'line_ids', 'employee_id')
    def _compute_can_reset(self):
        for rec in self:
            rec.x_can_reset = bool(rec.id) and (
                rec.state in ('active', 'cancelled') or rec.approval_state == 'refused'
            ) and rec._ksw_can_reset()

    # Every approval the pay-out relies on, and the step that leaves it.
    _KSW_STEP_STAMPS = {'pending_dm': 'dm_approved_date', 'pending_hr': 'hr_approved_date',
                        'pending_acc': 'acc_approved_date', 'pending_gm': 'gm_approved_date'}

    def _check_approvals_complete(self):
        """Money leaves on the approvals themselves, not on the status that
        says they were given (audit H3, Dec 2026)."""
        labels = dict(self._fields['approval_state']._description_selection(self.env))
        for rec in self:
            missing = [state for state, stamp in self._KSW_STEP_STAMPS.items()
                       if rec._ksw_step_runs(state) and not rec[stamp]]
            if missing:
                raise UserError(_(
                    "%(name)s cannot be paid out: these approvals are not on it: %(steps)s. Use Return "
                    "to Approver so each of them is given.", name=rec.name,
                    steps=', '.join(labels[state] for state in missing)))

    def _check_not_own_request(self):
        """Nobody approves or pays out his own loan."""
        if self.env.su:
            return
        for rec in self:
            if rec.employee_id.sudo().user_id == self.env.user:
                raise UserError(_(
                    "%(name)s is your own loan: another approver of this step must decide it.",
                    name=rec.name))

    @api.depends('state', 'approval_state', 'is_loan')
    def _compute_stage(self):
        for rec in self:
            if rec.state == 'cancelled':
                rec.x_stage = 'cancelled'
            elif rec.approval_state == 'refused':
                rec.x_stage = 'refused'
            elif rec.state == 'draft' and rec.is_loan and rec.approval_state in (
                    'pending_dm', 'pending_hr', 'pending_acc', 'pending_gm', 'pending_disbursement'):
                rec.x_stage = rec.approval_state
            else:
                rec.x_stage = rec.state

    @api.depends('x_step_since')
    def _compute_step_days(self):
        now = fields.Datetime.now()
        for rec in self:
            rec.x_step_days = (now - rec.x_step_since).days if rec.x_step_since else 0

    @api.depends('x_stage', 'employee_id')
    def _compute_waiting_on(self):
        """Who the request waits for, by name where one person decides."""
        def names(xmlid):
            users = self.env.ref(xmlid).sudo().all_user_ids.filtered(
                lambda u: u.active and not u.share and u.id not in (1, 2))
            return ', '.join(users.mapped('name')[:2])
        team = {}
        for rec in self:
            stage = rec.x_stage
            if stage == 'pending_dm':
                rec.x_waiting_on = rec.employee_id.sudo().parent_id.name or self.env._('Manager')
            elif stage == 'pending_hr':
                rec.x_waiting_on = team.setdefault('hr', names('KSW_deduction.group_loan_hr')) or self.env._('HR')
            elif stage == 'pending_acc':
                rec.x_waiting_on = team.setdefault('acc', names('KSW_deduction.group_loan_acc')) or self.env._('Accounting')
            elif stage == 'pending_gm':
                rec.x_waiting_on = (', '.join(rec._department_gm_signer_users().mapped('name'))
                                    or self.env._('General Manager'))
            elif stage == 'pending_disbursement':
                rec.x_waiting_on = team.setdefault(
                    'disb', names('KSW_deduction.group_loan_disbursement')) or self.env._('Pay-out')
            elif stage == 'draft':
                rec.x_waiting_on = rec.create_uid.name or False
            else:
                rec.x_waiting_on = False

    # ------------------------------------------------------------------
    # Step checks
    # ------------------------------------------------------------------
    # A check is {'label', 'status' (ok | warn | missing | info), 'detail'}.
    # Extend _ksw_hr_checks / _ksw_acc_checks to add one (KSW_employee_ledger
    # adds the BAS personal accounts to Accounting's).

    def _ksw_money(self, amount):
        return '{:,.2f} {}'.format(amount or 0.0, self.currency_id.symbol or '')

    def _ksw_exit_figures(self):
        """If he left now: what he would be paid against what he would owe."""
        self.ensure_one()
        resign = self.x_eos_resignation_amount
        leave_value = self.x_vac_balance_value
        owed = self.x_emp_outstanding_total + (0.0 if self.state == 'active' else self.amount)
        return {'resign': resign, 'termination': self.x_eos_termination_amount, 'leave_value': leave_value,
                'available': resign + leave_value, 'owed': owed}

    def _ksw_tier_text(self):
        years = self.x_eos_service_years
        if years < 2:
            return self.env._('nothing under two years of service')
        if years < 5:
            return self.env._('one third: 2 to 5 years of service')
        if years < 10:
            return self.env._('two thirds: 5 to 10 years of service')
        return self.env._('in full: 10 years of service or more')

    @api.depends_context('uid', 'lang')
    @api.depends('employee_id', 'amount', 'state')
    def _compute_exit_picture(self):
        user = self.env.user
        reader = self.env.su or any(user.has_group(g) for g in (
            'KSW_deduction.group_loan_hr', 'KSW_deduction.group_loan_acc', 'KSW_deduction.group_loan_gm',
            'KSW_deduction.group_deduction_officer', 'KSW_deduction.group_acc_data_entry'))
        for rec in self:
            if not (reader and rec.employee_id):
                rec.x_exit_picture_html = False
                continue
            f = rec._ksw_exit_figures()
            _ = self.env._
            versions = rec.employee_id.sudo().version_ids.filtered('contract_date_start')
            since = min(versions.mapped('contract_date_start')) if versions else False
            rows = [
                (_('Service'), _('%(years)s years%(since)s', years='%.1f' % rec.x_eos_service_years,
                                 since=(_(', since %s', format_date(self.env, since)) if since else '')), ''),
                (_('End-of-service award if he resigns (Art. 85)'), rec._ksw_money(f['resign']), rec._ksw_tier_text()),
                (_('End-of-service award if the contract is ended for him, or he leaves for a reason beyond his control (Art. 84, 87)'),
                 rec._ksw_money(f['termination']), _('half a month per year for the first 5 years, a month per year after')),
                (_('Unused annual leave, paid on leaving'), rec._ksw_money(f['leave_value']),
                 _('%s days', '%.1f' % rec.x_vac_balance_days)),
            ]
            body = Markup('<table class="table table-sm o_ksw_exit mb-2"><tbody>')
            for label, value, note in rows:
                body += Markup('<tr><td>%s<div class="text-muted small">%s</div></td><td class="text-end text-nowrap">%s</td></tr>') % (
                    label, note, value)
            body += Markup('<tr class="fw-bold"><td>%s</td><td class="text-end text-nowrap">%s</td></tr>') % (
                _('Paid to him if he resigns'), rec._ksw_money(f['available']))
            body += Markup('<tr class="fw-bold"><td>%s<div class="text-muted small fw-normal">%s</div></td>'
                           '<td class="text-end text-nowrap">%s</td></tr>') % (
                _('What he would owe'), _('every running deduction, this loan included'), rec._ksw_money(f['owed']))
            body += Markup('</tbody></table>')
            short = f['owed'] - f['available']
            if short > 0:
                body += Markup('<div class="o_ksw_exit_result is_short">%s</div>') % _(
                    'Short by %s if he resigns: the rest could only be recovered from him directly.', rec._ksw_money(short))
            else:
                body += Markup('<div class="o_ksw_exit_result is_covered">%s</div>') % _(
                    'Covered if he resigns, with %s to spare.', rec._ksw_money(-short))
            body += Markup('<div class="text-muted small mt-2">%s</div>') % _(
                'Estimate on the basic wage of %s, before unpaid-leave days are taken out of the service; '
                'the end-of-service request computes the final figure.', rec._ksw_money(rec.x_eos_last_wage))
            rec.x_exit_picture_html = body

    def _ksw_hr_checks(self):
        self.ensure_one()
        checks = []
        penalty_types = self.env.ref('KSW_deduction.type_gov_penalty', raise_if_not_found=False) \
            | self.env.ref('KSW_deduction.type_internal_penalty', raise_if_not_found=False)
        penalties = self.sudo().search([
            ('employee_id', '=', self.employee_id.id), ('type_id', 'in', penalty_types.ids),
            ('state', 'in', ('draft', 'active'))])
        if penalties:
            owed = sum(p.total_pending if p.state == 'active' else p.amount for p in penalties)
            checks.append({'label': self.env._('Penalties on record'), 'status': 'warn',
                           'detail': self.env._('%(n)s open, %(amount)s still to deduct',
                                        n=len(penalties), amount=self._ksw_money(owed))})
        else:
            checks.append({'label': self.env._('Penalties on record'), 'status': 'ok', 'detail': self.env._('None open')})
        if self.x_has_concurrent_loan:
            accepted = self.x_concurrent_ack_hr
            checks.append({'label': self.env._('Other personal loans'), 'status': 'ok' if accepted else 'warn',
                           'detail': self.env._('%(n)s in progress, %(amount)s outstanding%(acc)s',
                                        n=self.x_concurrent_loan_count,
                                        amount=self._ksw_money(self.x_concurrent_loan_outstanding),
                                        acc=self.env._(' · accepted at this step') if accepted else self.env._(' · accept it before approving'))})
        else:
            checks.append({'label': self.env._('Other personal loans'), 'status': 'ok', 'detail': self.env._('None')})
        if self.x_art92_status == 'consent':
            checks.append({'label': self.env._('Signed consent (Art. 92)'),
                           'status': 'ok' if self.x_consent_attachment_ids else 'missing',
                           'detail': self.env._('Attached') if self.x_consent_attachment_ids
                           else self.env._('Missing: the installment is over 10% of the salary')})
        elif self.x_art92_status == 'over_half':
            checks.append({'label': self.env._('Labour Law Art. 92'), 'status': 'warn',
                           'detail': self.env._('More than half the salary would be deducted in a month')})
        elif self.x_art92_status == 'within':
            checks.append({'label': self.env._('Labour Law Art. 92'), 'status': 'ok',
                           'detail': self.env._('Installment within 10% of the salary')})
        # If he leaves, what he is paid then is what settles his debts (the
        # same figures as the "If He Leaves" tab).
        f = self._ksw_exit_figures()
        checks.append({'label': self.env._('Paid on leaving covers the debt'),
                       'status': 'ok' if f['available'] >= f['owed'] else 'warn',
                       'detail': self.env._('If he resigns: %(paid)s (end of service and unused leave) against %(owed)s owed%(short)s',
                                            paid=self._ksw_money(f['available']), owed=self._ksw_money(f['owed']),
                                            short='' if f['available'] >= f['owed'] else self.env._(
                                                ' · short by %s', self._ksw_money(f['owed'] - f['available'])))})
        end = self.employee_id.sudo().current_version_id.contract_date_end
        last = self.start_month and (self.start_month + relativedelta(months=max(self.installments, 1) - 1))
        if end and last:
            checks.append({'label': self.env._('Contract outlasts the loan'), 'status': 'ok' if end >= last else 'warn',
                           'detail': self.env._('Contract ends %(end)s · last installment %(last)s',
                                        end=format_date(self.env, end), last=format_date(self.env, last, date_format='MMM y'))})
        else:
            checks.append({'label': self.env._('Contract outlasts the loan'), 'status': 'ok',
                           'detail': self.env._('Open-ended contract')})
        return checks

    def _ksw_acc_checks(self):
        self.ensure_one()
        checks = []
        if self.x_month_total_pct:
            checks.append({'label': self.env._('Deducted in the month'),
                           'status': 'ok' if self.x_month_total_pct <= 50 else 'warn',
                           'detail': self.env._('%(pct)s%% of the gross salary, this loan included',
                                        pct=round(self.x_month_total_pct))})
        checks.append({'label': self.env._('Outstanding in Odoo'), 'status': 'info',
                       'detail': self.env._('%s across all his running deductions', self._ksw_money(self.x_emp_outstanding_total))})
        return checks

    @api.model
    def _ksw_checks_html(self, checks):
        icons = {'ok': ('fa-check-circle', 'is_done'), 'warn': ('fa-exclamation-circle', 'is_warn'),
                 'missing': ('fa-times-circle', 'is_refused'), 'info': ('fa-info-circle', 'is_info')}
        rows = Markup('')
        for check in checks:
            icon, css = icons.get(check['status'], icons['info'])
            rows += Markup(
                '<div class="o_ksw_step %(css)s"><i class="fa %(icon)s o_ksw_step_icon" role="img" aria-label="%(status)s"/>'
                '<div class="o_ksw_step_body"><div class="o_ksw_step_name">%(label)s</div>'
                '<div class="o_ksw_step_meta">%(detail)s</div></div></div>') % {
                'css': css, 'icon': icon, 'status': check['status'],
                'label': check['label'], 'detail': check['detail']}
        return rows

    @api.depends_context('uid', 'lang')
    @api.depends('approval_state', 'employee_id', 'amount', 'installments', 'start_month',
                 'x_consent_attachment_ids', 'x_concurrent_ack_hr')
    def _compute_step_checks(self):
        # Only for the roles that decide or oversee these steps: the checks
        # name penalties, end-of-service amounts and BAS balances.
        user = self.env.user
        reader = self.env.su or any(user.has_group(g) for g in (
            'KSW_deduction.group_loan_hr', 'KSW_deduction.group_loan_acc', 'KSW_deduction.group_loan_gm',
            'KSW_deduction.group_deduction_officer'))
        for rec in self:
            pending = reader and rec.approval_state in ('pending_hr', 'pending_acc') and rec.employee_id
            rec.x_hr_checks_html = self._ksw_checks_html(rec._ksw_hr_checks()) if pending else False
            rec.x_acc_checks_html = self._ksw_checks_html(rec._ksw_acc_checks()) if pending else False

    def _ksw_checks_note(self, title, checks, attestation):
        """The checks as they stood at approval, for the chatter."""
        marks = {'ok': '✓', 'warn': '⚠', 'missing': '✗', 'info': '•'}
        body = Markup('<strong>%s</strong><br/>') % title
        body += Markup('<b>%s</b> %s<br/>') % (self.env._('By:'), self.env.user.name)
        for check in checks:
            body += Markup('%s %s: %s<br/>') % (marks.get(check['status'], '•'), check['label'], check['detail'])
        body += Markup('<i>%s</i>') % attestation
        return body

    @api.model
    def _ksw_art92(self, employee, installment, borrowed, in_month_total=False):
        """(installment %, month total %, status) of a deduction against Art. 92.

        `in_month_total`: the employee's month total already holds this
        deduction's due line (a running deduction), so it is not added again.
        One helper for the record and the request dialog.
        """
        if not employee or not installment:
            return 0.0, 0.0, False
        gross = self._ksw_gross_of(employee)
        if not gross:
            return 0.0, 0.0, False
        month = employee.sudo().x_deduction_monthly_total + (0.0 if in_month_total else installment)
        inst_pct = installment / gross * 100.0
        # What a month can actually take: payroll caps at net pay and carries
        # the rest, so a large arrear reads as "the whole salary", not 2,500%.
        month_pct = min(month, gross) / gross * 100.0
        if month_pct > 50.0:
            status = 'over_half'
        elif borrowed and inst_pct > 10.0:
            status = 'consent'
        else:
            status = 'within'
        return inst_pct, month_pct, status

    @api.depends('employee_id', 'installment_amount', 'category', 'state',
                 'line_ids.state')
    def _compute_art92(self):
        for rec in self:
            # A running deduction's due line is already inside the employee's
            # month total (same period rule as hr.employee); a request's is not.
            in_total = False
            if rec.state == 'active' and rec.employee_id:
                period_end = rec.employee_id.sudo()._ksw_deduction_period_end().get(rec.employee_id.id)
                in_total = bool(period_end) and any(
                    l.state == 'pending' and l.period_date and l.period_date <= period_end
                    for l in rec.line_ids)
            inst, month, status = self._ksw_art92(
                rec.employee_id, rec.installment_amount,
                rec.category == 'borrowed', in_total)
            rec.x_installment_pct = inst
            rec.x_month_total_pct = month
            rec.x_art92_status = status

    @api.depends('employee_id', 'employee_id.x_employee_no',
                 'employee_id.ssnid', 'employee_id.x_loan_acc_no')
    def _compute_employee_identifiers(self):
        """Mirror the employee's identifiers onto the deduction.

        Read through `sudo()`: the sources are gated to hr.group_hr_user,
        while accounting data-entry staff and loan approvers — who are not
        HR users — need them to identify the employee on the record.
        """
        for rec in self:
            emp = rec.employee_id.sudo()
            rec.x_emp_employee_no = emp.x_employee_no if emp else False
            rec.x_emp_ssnid = emp.ssnid if emp else False
            rec.x_emp_loan_acc_no = emp.x_loan_acc_no if emp else False

    @api.depends('employee_id')
    def _compute_employee_deduction_totals(self):
        """Mirror the employee-level deduction totals onto the deduction.

        Read through `sudo()` because the hr.employee source fields are
        restricted to hr.group_hr_user, while these figures are shown to every
        loan/deduction approver group.
        """
        for rec in self:
            emp = rec.employee_id.sudo()
            rec.x_emp_monthly_total = emp.x_deduction_monthly_total if emp else 0.0
            rec.x_emp_outstanding_total = (
                emp.x_deduction_outstanding_total if emp else 0.0)

    @api.depends('line_ids.state', 'line_ids.amount', 'amount')
    def _compute_progress(self):
        for rec in self:
            paid = sum(rec.line_ids.filtered(
                lambda l: l.state == 'paid').mapped('amount'))
            pending = sum(rec.line_ids.filtered(
                lambda l: l.state == 'pending').mapped('amount'))
            rec.total_paid = paid
            rec.total_pending = pending
            rec.progress_percent = (
                (paid / rec.amount * 100.0) if rec.amount else 0.0)

    # ------------------------------------------------------------------
    # HR Decisions: End-of-Service computation
    # ------------------------------------------------------------------
    @api.depends(
        'employee_id',
        'employee_id.version_ids.contract_date_start',
        'employee_id.version_ids.active',
        'employee_id.current_version_id.wage',
        'x_eos_force_majeure',
    )
    def _compute_eos_fields(self):
        today = fields.Date.context_today(self)
        for rec in self:
            wage = 0.0
            years = 0.0
            if rec.employee_id:
                emp = rec.employee_id.sudo()
                wage = emp.current_version_id.wage or 0.0
                versions = emp.version_ids.filtered(
                    lambda v: v.contract_date_start)
                if versions:
                    joining = min(versions.mapped('contract_date_start'))
                    days = max((today - joining).days, 0)
                    years = days / 365.25
            rec.x_eos_service_years = years
            rec.x_eos_last_wage = wage
            # Article 84 — termination
            first = min(years, 5.0)
            extra = max(years - 5.0, 0.0)
            term = 0.5 * wage * first + 1.0 * wage * extra
            rec.x_eos_termination_amount = term
            # Article 85 — resignation tiers (or force majeure → full)
            # Art. 87 (leaving for a reason beyond his control) is shown as its
            # own scenario on "If He Leaves", never as a tick that changes this
            # figure (it could turn the HR check green; 0 of 327 used it).
            if years < 2.0:
                resig = 0.0
            elif years < 5.0:
                resig = term / 3.0
            elif years < 10.0:
                resig = term * 2.0 / 3.0
            else:
                resig = term
            rec.x_eos_resignation_amount = resig

    # ------------------------------------------------------------------
    # HR Decisions: Vacation balance translated via FIFO historical wage
    # ------------------------------------------------------------------
    @api.depends('employee_id')
    def _compute_vacation_balance(self):
        AnnualLeave = self.env['ksw.annual.leave'].sudo()
        for rec in self:
            days = 0.0
            value = 0.0
            label = ''
            if rec.employee_id:
                ksw_rec = AnnualLeave.search(
                    [('employee_id', '=', rec.employee_id.id)], limit=1)
                if ksw_rec:
                    days = ksw_rec.remaining_balance or 0.0
                if days > 0:
                    result = AnnualLeave._compute_historical_vacation_value(
                        rec.employee_id, days, exclude_days=0.0)
                    value = result.get('total', 0.0)
                    label = result.get('label', '') or ''
            rec.x_vac_balance_days = days
            rec.x_vac_balance_value = value
            rec.x_vac_balance_breakdown = label

    # ------------------------------------------------------------------
    # HR Decisions: Other active deductions for the same employee
    # ------------------------------------------------------------------
    @api.depends('employee_id')
    def _compute_active_deductions_summary(self):
        for rec in self:
            count = 0
            outstanding = 0.0
            monthly = 0.0
            html = ''
            if rec.employee_id:
                self_id = rec.id if isinstance(rec.id, int) else 0
                siblings = self.sudo().search([
                    ('employee_id', '=', rec.employee_id.id),
                    ('state', '=', 'active'),
                    ('id', '!=', self_id),
                ])
                count = len(siblings)
                outstanding = sum(siblings.mapped('total_pending'))
                monthly = sum(siblings.mapped('installment_amount'))
                if siblings:
                    # Group per type for display
                    groups = {}
                    for sib in siblings:
                        key = sib.type_id.name or _('Unknown')
                        g = groups.setdefault(
                            key, {'n': 0, 'out': 0.0, 'mo': 0.0})
                        g['n'] += 1
                        g['out'] += sib.total_pending
                        g['mo'] += sib.installment_amount
                    items = []
                    for name, g in groups.items():
                        items.append(Markup(
                            '<li><b>%s</b>: %d active, '
                            '%.2f outstanding, %.2f/month</li>'
                        ) % (name, g['n'], g['out'], g['mo']))
                    html = Markup('<ul>') + Markup('').join(items) + Markup('</ul>')
            rec.x_active_deductions_count = count
            rec.x_active_deductions_total_outstanding = outstanding
            rec.x_active_deductions_monthly_impact = monthly
            rec.x_active_deductions_summary = html

    # ==================================================================
    # Onchange helpers
    # ==================================================================

    @api.onchange('type_id')
    def _onchange_type_id(self):
        if self.type_id and self.type_id.x_single_installment:
            self.installments = 1
        elif self.type_id and self.type_id.default_installments:
            self.installments = self.type_id.default_installments

    def _check_single_installment(self):
        """A type locked to one installment stays one installment, from
        every route that sets the count (form, RPC, reschedule)."""
        for rec in self:
            if rec.type_id.x_single_installment and rec.installments != 1:
                raise UserError(_(
                    '%(type)s deductions are a single installment. A system '
                    'administrator can unlock this on the deduction type.',
                    type=rec.type_id.display_name))

    # ==================================================================
    # UI helpers (smart buttons)
    # ==================================================================

    def _ksw_record_print_data(self):
        """What the printed Loan / Deduction Record needs, in both languages.

        The paper is the employee's acknowledgement (and, over 10% of the
        salary, the Art. 92 consent the loan asks for): terms, approvals,
        schedule, then the statement he signs.
        """
        self.ensure_one()
        rec = self.sudo()
        ar = rec.with_context(lang='ar_001')
        en = rec.with_context(lang='en_US')
        month = lambda r, d: format_date(r.env, d, date_format='MMM y') if d else ''
        lines = rec.line_ids.sorted(lambda l: (l.period_date or date.max, l.sequence, l.id))
        live = lines.filtered(lambda l: l.state != 'skipped')
        steps = []
        if rec.is_loan:
            for label, by, when in (
                    ('Direct Manager · المدير المباشر', rec.dm_approved_by, rec.dm_approved_date),
                    ('Human Resources · الموارد البشرية', rec.hr_approved_by, rec.hr_approved_date),
                    ('Accounting · المحاسبة', rec.acc_approved_by, rec.acc_approved_date),
                    ('General Manager · المدير العام', rec.gm_approved_by, rec.gm_approved_date),
                    ('Paid out · الصرف', rec.disbursement_confirmed_by, rec.disbursement_confirmed_date)):
                steps.append({'label': label, 'by': by.name or '',
                              'when': fields.Datetime.context_timestamp(rec, when).strftime('%Y-%m-%d %H:%M') if when else ''})
        else:
            steps.append({'label': 'Entered by · أدخله', 'by': rec.create_uid.name or '',
                          'when': fields.Datetime.context_timestamp(rec, rec.create_date).strftime('%Y-%m-%d %H:%M')})
        consent = rec.x_art92_status == 'consent' or (rec.x_installment_pct or 0.0) > 10.0
        amount = '{:,.2f}'.format(rec.amount)
        return {
            'rec': rec,
            'emp': rec.employee_id,
            'type_en': en.type_id.name or '',
            'type_ar': ar.type_id.name or '',
            'stage_en': dict(en._fields['x_stage']._description_selection(en.env)).get(rec.x_stage, ''),
            'stage_ar': dict(ar._fields['x_stage']._description_selection(ar.env)).get(rec.x_stage, ''),
            'plan_en': en.x_plan_summary or '',
            'plan_ar': ar.x_plan_summary or '',
            'start_en': month(en, rec.start_month),
            'start_ar': month(ar, rec.start_month),
            'last_en': month(en, live[-1:].period_date),
            'last_ar': month(ar, live[-1:].period_date),
            'amount': amount,
            'lines': lines,
            'paid': sum(lines.filtered(lambda l: l.state == 'paid').mapped('amount')),
            'due': sum(lines.filtered(lambda l: l.state == 'pending').mapped('amount')),
            'steps': steps,
            'consent': consent,
            'consent_files': rec.x_consent_attachment_ids.mapped('name'),
            'printed_by': self.env.user.name,
            'printed_on': fields.Date.context_today(self),
        }

    def action_record_payment(self):
        """Open the payment wizard (partial or full payment outside payroll).

        Available on any active deduction type — loans, salary advances
        and penalties. The privilege check lives in
        `ksw.loan.payment.wizard.action_confirm`, which mirrors
        `x_can_edit_installments`.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Record Payment — %s') % self.name,
            'res_model': 'ksw.loan.payment.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_deduction_id': self.id,
            },
        }

    def action_reschedule_installments(self):
        """Open the reschedule wizard (re-spread the remaining balance).

        The Installments tab can re-value and postpone the lines that
        already exist, but it can never lengthen a plan — a row added by
        hand there is a manual *payment* entry, and an auto line cannot be
        deleted outside the cancel / reset-to-draft flow. This is the route
        for "spread what is left over N months instead".

        The privilege check lives in
        `ksw.deduction.reschedule.wizard.action_confirm`, which mirrors
        `x_can_edit_installments` per record — the same matrix as the
        Installments tab and the payment wizard.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reschedule Installments — %s') % self.name,
            'res_model': 'ksw.deduction.reschedule.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_deduction_id': self.id,
            },
        }

    def action_view_installments(self):
        """Smart-button target. Re-opens the record on the same form
        (scrolls back to the Installments page via `default_tab`).
        Used for the summary stat buttons in the header — clicking
        them simply returns the user to the form, which is the
        expected no-op behaviour of an info-only pill.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _action_employee_installments(self, name, extra_domain=None):
        """Open the installment lines behind an employee-level total.

        The domain mirrors `hr.employee._compute_deduction_count` (pending
        lines of active deductions) so the list always adds up to the figure
        displayed on the form. Record rules still apply: an approver may not be
        able to open every parent deduction listed here.
        """
        self.ensure_one()
        domain = [
            ('employee_id', '=', self.employee_id.id),
            ('state', '=', 'pending'),
            ('deduction_id.state', '=', 'active'),
        ] + (extra_domain or [])
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': 'ksw.deduction.line',
            'view_mode': 'list,form',
            'views': [
                (self.env.ref('KSW_deduction.ksw_deduction_line_view_list').id, 'list'),
                (self.env.ref('KSW_deduction.ksw_deduction_line_view_form').id, 'form'),
            ],
            'search_view_id': self.env.ref(
                'KSW_deduction.ksw_deduction_line_view_search').id,
            'domain': domain,
            'context': {'search_default_group_deduction': 1, 'create': False},
            'target': 'current',
        }

    def action_view_employee_month_installments(self):
        """Drill-down behind "Total Deductions This Month".

        No lower bound on the period: an installment left pending in an
        earlier month is collected by this month's payslip (see
        `hr.payslip._ksw_pending_lines_domain`), so it belongs in this list.
        """
        self.ensure_one()
        # Same period as the figure: the payroll month in progress, not the
        # calendar month (see hr.employee._ksw_deduction_period_end).
        employee = self.employee_id.sudo()
        period_end = employee._ksw_deduction_period_end()[employee.id]
        return self._action_employee_installments(
            _('Deductions This Month — %s') % (self.employee_id.name or ''),
            [('period_date', '<=', period_end)],
        )

    def action_view_employee_outstanding_installments(self):
        """Drill-down behind "Total Outstanding Deductions"."""
        self.ensure_one()
        return self._action_employee_installments(
            _('Outstanding Deductions — %s') % (self.employee_id.name or ''),
        )

    # ==================================================================
    # CRUD
    # ==================================================================

    @api.model_create_multi
    def create(self, vals_list):
        # Category-scoped reference:
        #   loans                   -> LO00001  (code 'ksw.deduction.loan')
        #   company-paid (penalty)  -> PE00001  (code 'ksw.deduction.penalty')
        #   borrowed non-loan       -> DE00001  (code 'ksw.deduction.regular')
        # Falls back to the legacy 'ksw.deduction' sequence only if
        # type_id is missing at create-time (UI always requires it).
        Seq = self.env['ir.sequence']
        DeductionType = self.env['ksw.deduction.type']
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == 'New':
                code = 'ksw.deduction'
                type_id = vals.get('type_id')
                if type_id:
                    ded_type = DeductionType.browse(type_id)
                    if ded_type.is_loan:
                        code = 'ksw.deduction.loan'
                    elif ded_type.category == 'company_paid':
                        code = 'ksw.deduction.penalty'
                    else:
                        code = 'ksw.deduction.regular'
                vals['name'] = Seq.next_by_code(code) or 'New'
        self = self._check_create_values(vals_list)  # noqa: PLW0642
        self._check_acc_data_entry_ownership(vals_list)
        for vals in vals_list:
            if vals.get('employee_id'):
                self._check_assistant_employee_scope(vals['employee_id'])
        for vals in vals_list:
            n = self._ksw_plan_installments(
                vals.get('amount'), vals.get('x_plan_by'), vals.get('x_monthly_amount'),
                DeductionType.browse(vals['type_id']) if vals.get('type_id') else None)
            if n:
                vals['installments'] = n
            type_id = vals.get('type_id')
            if type_id and DeductionType.browse(type_id).sudo(
            ).x_single_installment:
                vals['installments'] = 1
        records = super().create(vals_list)
        return records

    @api.model
    def _ksw_assistant_reaches(self, user, employee):
        """Is `employee` within the Manager Assistant `user`'s delegation?
        A direct subordinate of a manager he assists, or anyone in a
        department that manager heads (Dec 2026: one scope in every app,
        KSW_base_security._ksw_assisted_department_ids). Mirrors the rules."""
        employee = employee.sudo()
        if not employee:
            return False
        if employee.parent_id.user_id.id in user._ksw_assisted_manager_ids():
            return True
        return employee.department_id.id in user._ksw_assisted_department_ids()

    def _check_assistant_employee_scope(self, employee_id):
        """Keep a Manager Assistant inside their delegation.

        Record rules are evaluated on the PRE-write values only, so the
        scope-gated prepare rule cannot stop an assistant re-pointing an
        in-scope loan at somebody else's employee. Called from create()
        too, so an out-of-scope create surfaces as an explanatory
        UserError rather than a bare AccessError (Pitfalls #12).
        """
        if self.env.su:
            return
        user = self.env.user
        if not user.has_group('KSW_base_security.group_manager_assistant'):
            return
        if user.has_group('KSW_deduction.group_deduction_officer'):
            return
        employee = self.env['hr.employee'].sudo().browse(employee_id)
        if employee.user_id == user:
            return
        if employee.parent_id.user_id == user:
            return
        if self._ksw_assistant_reaches(user, employee):
            return
        raise UserError(_(
            "You may only raise requests for the employees of the managers "
            "you assist: their direct subordinates and the departments they "
            "head."))

    @api.model
    def _check_acc_data_entry_ownership(self, vals_list):
        """Non-loan deductions belong to the accounting data-entry team;
        loan-tier (managed_by='accounting') deductions belong to Officer /
        Loan Modification: Full / Manager. Both directions must be checked
        per-type here — exempting a role wholesale (instead of checking the
        specific type being created) lets e.g. an Accounting Data Entry user
        fall through to a bare AccessError from the record rules when the
        type they picked is actually loan-tier (CLAUDE.md gotcha #26: a
        guard covering only one direction is not a guard).

        The record rules already block the write, but they surface as a
        bare AccessError; raise the explanatory message first (Odoo 19
        Pitfalls #12 — the Python guard is what reaches the caller).
        """
        if self.env.su:
            return
        allowed = self._creatable_managed_by()
        DeductionType = self.env['ksw.deduction.type']
        for vals in vals_list:
            type_id = vals.get('type_id')
            if not type_id:
                continue
            ded_type = DeductionType.browse(type_id).sudo()
            if ded_type.managed_by in allowed:
                continue
            if ded_type.managed_by == 'acc_data_entry':
                raise UserError(_(
                    "'%(type)s' deductions are handled by the Accounting "
                    "Data Entry team. Ask an administrator to grant you "
                    "Settings → Users → Access Rights → KSW Deductions → "
                    "Deduction Management = Accounting Data Entry "
                    "(Non-Loan).",
                    type=ded_type.name,
                ))
            if ded_type.managed_by == 'accounting':
                raise UserError(_(
                    "'%(type)s' deductions are handled by the Officer / "
                    "Accounting (Loans) team. Ask an administrator to "
                    "grant you Settings → Users → Access Rights → KSW "
                    "Deductions → Deduction Management = Officer, or "
                    "Loan Modification = Full.",
                    type=ded_type.name,
                ))

    @api.model
    def _creatable_managed_by(self):
        """The `managed_by` values the current user may create. The one
        predicate behind both the create guard above and the type picker
        (`x_allowed_type_ids`), so the form never offers a type the save
        refuses."""
        if self.env.su:
            return {'acc_data_entry', 'accounting'}
        user = self.env.user
        full = (user.has_group('KSW_deduction.group_installment_edit')
                or user.has_group('KSW_deduction.group_deduction_manager'))
        allowed = set()
        if full or user.has_group('KSW_deduction.group_acc_data_entry'):
            allowed.add('acc_data_entry')
        # A Manager Assistant raises loans for his managers' people (the
        # record rules keep him to loans and to that scope). Left out when
        # this predicate was added, so no assistant could raise a loan at all
        # (KSWCO, Dec 2026).
        if full or user.has_group('KSW_deduction.group_deduction_officer') \
                or user.has_group('KSW_deduction.group_deduction_supervisor') \
                or user.has_group('KSW_base_security.group_manager_assistant'):
            allowed.add('accounting')
        return allowed

    def unlink(self):
        # Block deletion if any installment has been paid (linked to a confirmed payslip)
        # and honour the per-record "Allow deletion" override.
        is_super = self.env.su
        # Requests the current user is deleting purely as the employee
        # who raised them: allowed inside the pre-approval window, and
        # exempt from the Loan Modification privilege below (an employee
        # withdrawing their own unapproved request is not "loan
        # modification"). Raises for anything outside that window.
        self_service = self.browse() if is_super else \
            self._check_employee_self_unlink()
        for rec in self:
            if rec.state in ('active', 'completed') and not is_super \
                    and not self.env.user.has_group('base.group_system'):
                raise UserError(_(
                    "%(name)s is running or settled: cancel it with a reason instead of deleting it, "
                    "so its history stays.", name=rec.name))
            paid_lines = rec.line_ids.filtered(lambda l: l.state == 'paid')
            if paid_lines:
                raise UserError(_(
                    "Deduction %(name)s cannot be deleted because %(n)s "
                    "installment(s) have already been paid. "
                    "Cancel it instead.",
                    name=rec.name, n=len(paid_lines),
                ))
            # The Loan Modification privilege only governs LOAN records.
            # Non-loan deductions (penalties, advances, etc.) are gated
            # purely by the model-level ACL (perm_unlink — Manager only),
            # so we don't run the x_allow_delete check here. This keeps
            # Loan Modification orthogonal to Deduction Management:
            # an HR/Admin can be a Deduction Manager (delete any
            # non-loan) without inheriting loan-delete rights, and a
            # non-Manager loan approver can be granted loan-delete via
            # Loan Modification = Delete only / Edit and Delete.
            if (rec.is_loan and not rec.x_allow_delete and not is_super
                    and rec not in self_service):
                raise UserError(_(
                    "You are not allowed to delete loan deduction "
                    "%(name)s. Deleting loans requires the "
                    "\"Delete only\" or \"Edit and Delete\" level of "
                    "the Loan Modification privilege. Ask an "
                    "administrator to set it on your user (Access "
                    "Rights → KSW Deductions → Loan Modification).",
                    name=rec.name,
                ))
        return super().unlink()

    # ==================================================================
    # State transitions
    # ==================================================================

    def action_submit(self):
        """Submit a draft deduction.

        - Non-loan types: draft -> active (instant, with attachments).
        - Loan types:     draft -> pending_dm (starts approval chain).
        """
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        self._check_owns_non_loan()
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_("Only draft deductions can be submitted."))
            # Guard against re-submitting a loan whose approval chain
            # has already started. `state` stays 'draft' throughout the
            # DM→HR→Acc→GM chain; only `approval_state` advances. The
            # view hides the Submit button in that case, but keep a
            # server-side check in case the method is called from
            # elsewhere (RPC, automation, etc.).
            if rec.is_loan and rec.approval_state:
                raise UserError(_(
                    "This loan request has already been submitted and "
                    "is currently %(s)s. It cannot be submitted again.",
                    s=dict(LOAN_APPROVAL_STATES).get(
                        rec.approval_state, rec.approval_state),
                ))
            # Scope guard: non-officers can only submit loans for
            # themselves, (supervisors) for direct subordinates, or
            # (manager assistants) for the direct subordinates of a
            # manager who nominated them.
            if rec.is_loan and not self.env.su:
                user = self.env.user
                is_officer = user.has_group(
                    'KSW_deduction.group_deduction_officer')
                if not is_officer:
                    mgr_user_id = rec._manager_user_id()
                    is_own = (rec._employee_user_id() == user.id)
                    is_subordinate = (mgr_user_id == user.id)
                    is_assistant = self._ksw_assistant_reaches(
                        user, rec.employee_id)
                    if not (is_own or is_subordinate or is_assistant):
                        raise UserError(_(
                            "You can only submit loan requests for "
                            "yourself, as a supervisor for your direct "
                            "subordinates, or as an assistant for the "
                            "direct subordinates of a manager you assist."
                        ))
            if rec.amount <= 0:
                raise at_field(ValidationError(_("Amount must be greater than zero.")), rec, 'amount')
            if rec.installments < 1:
                raise ValidationError(
                    _("Installments must be at least 1."))
            # Labour Law Art. 92. Not exempt for sudo: the loan request
            # dialog submits as superuser, and this is the law, not a role.
            if rec.is_loan and rec.x_art92_status == 'consent' and not rec.x_consent_attachment_ids:
                raise at_field(UserError(_(
                    "The installment is over 10%% of %(emp)s's salary, so his signed "
                    "consent to this monthly deduction is needed (Labour Law, Art. 92). "
                    "Attach it under Employee's Signed Consent, then submit.",
                    emp=rec.employee_id.name)), rec, 'x_consent_attachment_ids')
            if rec.is_loan:
                # More than one personal loan at a time is allowed, but
                # never silently: the request carries a warning that each
                # approver from HR to GM Final has to accept explicitly
                # (`_check_concurrent_loan_ack`).
                first_step = rec._ksw_next_loan_state()
                rec.write({'approval_state': first_step})
                rec.message_post(
                    body=Markup(
                        '<strong>📤 Loan Request Submitted</strong><br/>'
                        '<b>Amount:</b> %(amt)s<br/>'
                        '<b>Installments:</b> %(n)s<br/>'
                        '<b>Reason:</b> %(r)s'
                    ) % {
                        'amt': rec.amount,
                        'n': rec.installments,
                        'r': rec.reason or '—',
                    },
                    subtype_xmlid='mail.mt_note',
                )
                if rec.x_has_concurrent_loan:
                    rec.message_post(
                        body=Markup(
                            '<strong>⚠️ Concurrent Personal Loan</strong><br/>'
                            '%(emp)s already has %(n)d other personal '
                            'loan(s) in progress, %(out).2f still '
                            'outstanding. Every approver from HR to GM '
                            'Final must accept this before approving.'
                            '%(list)s'
                        ) % {
                            'emp': rec.employee_id.name,
                            'n': rec.x_concurrent_loan_count,
                            'out': rec.x_concurrent_loan_outstanding,
                            'list': rec.x_concurrent_loan_summary or Markup(''),
                        },
                        subtype_xmlid='mail.mt_note',
                    )
                rec._notify_pending_approvers(first_step)
            else:
                rec._activate_and_generate_lines()
                rec.message_post(
                    body=Markup(
                        '<strong>✅ Deduction Activated (Instant)</strong>'
                    ),
                    subtype_xmlid='mail.mt_note',
                )
                rec._notify_dm_deduction_applied()

    def action_open_cancel(self):
        """Cancel: a running deduction asks for the reason first."""
        self.ensure_one()
        if self.state != 'active':
            return self.action_cancel()
        return {
            'type': 'ir.actions.act_window', 'name': _('Cancel %s', self.name),
            'res_model': 'ksw.deduction.cancel.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_deduction_id': self.id},
        }

    def action_cancel(self):
        """Cancel a deduction.

        Authorization:
          - Loan records: only the employee who requested the loan
            (``employee_id.user_id``) or the superuser may cancel. This
            deliberately excludes approvers — they must use the
            "Refuse" flow (which records a mandatory reason) instead of
            cancelling.
          - Non-loan records: whoever owns them (`_ksw_owns_non_loan`).
            Not "write access": a supervisor has it on his own team, and
            could end a penalty of one of them (audit H3, Dec 2026).
        """
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        self._check_owns_non_loan()
        for rec in self:
            if rec.state == 'completed':
                raise UserError(
                    _("Completed deductions cannot be cancelled."))
            is_employee_owner = (rec._employee_user_id() == self.env.uid)
            if rec.is_loan and rec.state == 'active' and not self.env.su \
                    and not self.env.user.has_group('base.group_system'):
                raise UserError(_(
                    "%(name)s has been paid out: it is repaid, rescheduled or settled, not cancelled. "
                    "Only an administrator can cancel a paid-out loan.", name=rec.name))
            if rec.state == 'active' and not self.env.su and not self.env.context.get('ksw_cancel_reason'):
                raise UserError(_(
                    "Give a reason to cancel %(name)s: press Cancel on the form.", name=rec.name))
            if rec.is_loan and not self.env.su and not is_employee_owner:
                raise UserError(_(
                    "Only the employee who submitted the loan request "
                    "can cancel it. Approvers must use the 'Refuse' "
                    "button, which records a mandatory reason that is "
                    "shown to the employee."
                ))
            # The requesting employee has only read access to
            # ksw.deduction (record rule lets them see their own), so
            # elevate to write the cancel transition.
            target = rec.sudo() if rec.is_loan else rec
            # Order matters, and it was wrong here: skipping the pending
            # lines first fired `_check_total_matches_deduction_amount`
            # while the deduction was still 'active', where
            # `_validate_installments_total` demands
            # Σ(pending+paid) == amount — which skipping them has just
            # broken. Cancelling an active deduction therefore always
            # raised ValidationError, from the button as well as from
            # code. Moving the state write first puts the record outside
            # that check (it only guards 'active'/'completed') before the
            # lines change, which is the state the check itself already
            # documents as the cancelled case.
            #
            # `x_writeoff_date` dates the write-off so the Statement of
            # Account can credit the uncollected balance back out instead
            # of carrying a phantom debt for the rest of time.
            target.write({
                'state': 'cancelled',
                'approval_state': False,
                'x_writeoff_date': fields.Date.context_today(self),
            })
            target.line_ids.filtered(
                lambda l: l.state == 'pending').write({'state': 'skipped'})
            target.message_post(
                body=Markup(
                    '<strong>⛔ Cancelled by %s</strong>'
                ) % self.env.user.name,
                subtype_xmlid='mail.mt_note',
            )

    def action_reset_to_draft(self):
        """Reset to draft.

        Who may: `_ksw_can_reset` (the button reads the same rule). The
        requesting employee has read access only, so the writes go through
        sudo() after that check.

        All refusal / approval snapshots are cleared so the record is
        returned to a clean draft state.
        """
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        for rec in self:
            if rec.line_ids.filtered(lambda l: l.state == 'paid'):
                raise UserError(_(
                    "Cannot reset to draft: some installments are already paid."))
            if not rec._ksw_can_reset():
                if rec.is_loan and rec.approval_state == 'refused':
                    raise UserError(_(
                        "Only the requesting employee or a Deduction "
                        "Officer/Manager can reset a refused loan "
                        "request to draft."
                    ))
                raise UserError(_(
                    "%(name)s cannot be reset to draft here: a request in its approval steps is "
                    "returned or refused by its approver, and a deduction with a schedule is reset "
                    "only by the Deduction Manager.", name=rec.name))
            target = rec.sudo()
            target.line_ids.unlink()
            target.write({
                'state': 'draft',
                'approval_state': False,
                'dm_approved_by': False, 'dm_approved_date': False,
                'hr_approved_by': False, 'hr_approved_date': False,
                'acc_approved_by': False, 'acc_approved_date': False,
                'gm_approved_by': False, 'gm_approved_date': False,
                'disbursement_confirmed_by': False, 'disbursement_confirmed_date': False,
                'gm_original_amount': 0.0, 'gm_original_installments': 0,
                'acc_original_amount': 0.0, 'acc_original_installments': 0,
                'x_hr_no_penalties_confirmed': False,
                'x_acc_budget_confirmed': False,
                'x_concurrent_ack_hr': False,
                'x_concurrent_ack_acc': False,
                'x_concurrent_ack_gm': False,
                'x_refusal_reason': False,
                'x_refused_by': False,
                'x_refused_date': False,
                'x_refused_at_step': False,
                # Neither movement has happened any more: the record is
                # back to being an un-charged request. A re-activation
                # re-stamps `x_charge_date` from _activate_and_generate_lines.
                'x_charge_date': False,
                'x_writeoff_date': False,
            })

    # ==================================================================
    # Constraints
    # ==================================================================

    @api.constrains('installments')
    def _check_installments_positive(self):
        if any(rec.installments < 1 for rec in self):
            raise ValidationError(_("Installments must be at least 1."))

    @api.constrains('type_id')
    def _check_loan_type_allowed(self):
        """Prevent non-authorised users from selecting a loan type."""
        if self.env.su:
            return
        user = self.env.user
        can = (
            user.has_group('KSW_deduction.group_loan_acc')
            or user.has_group('KSW_deduction.group_deduction_officer')
            or user.has_group('KSW_deduction.group_deduction_supervisor')
        )
        for rec in self:
            if rec.is_loan and not can:
                raise ValidationError(_(
                    "Loan-type deductions can only be created by Accounting "
                    "Approvers, Deduction Officers, or Supervisors."
                ))

    # ==================================================================
    # Loan workflow
    # ==================================================================

    def _check_loan(self):
        for rec in self:
            if not rec.is_loan:
                raise UserError(_(
                    "This action is only available for loan-type deductions."))

    # A loan is "in progress" for concurrency purposes while it is
    # anywhere in the approval chain, or active with money still owed.
    # A cancelled or completed request is neither, whatever approval_state
    # it was left holding.
    _CONCURRENT_LOAN_CHAIN = (
        'pending_dm', 'pending_hr', 'pending_acc', 'pending_gm',
        'pending_disbursement',
    )

    # The steps that must accept a concurrent loan before approving, and
    # the role acting at each: {approval_state: (ack field, group, label)}.
    # The DM step is deliberately absent — the warning is raised from HR
    # up to GM Final, which is where the exposure is actually judged.
    _CONCURRENT_ACK_STEPS = {
        'pending_hr': ('x_concurrent_ack_hr',
                       'KSW_deduction.group_loan_hr', 'HR Approver'),
        'pending_acc': ('x_concurrent_ack_acc',
                        'KSW_deduction.group_loan_acc', 'Accounting Approver'),
        'pending_gm': ('x_concurrent_ack_gm',
                       'KSW_deduction.group_loan_gm', 'General Manager'),
    }

    def _concurrent_loan_domain(self):
        """Other personal loans of the same employee that are still live."""
        self.ensure_one()
        return [
            ('employee_id', '=', self.employee_id.id),
            ('is_loan', '=', True),
            ('id', '!=', self.id if isinstance(self.id, int) else 0),
            ('state', 'not in', ('cancelled', 'completed')),
            '|',
                ('approval_state', 'in', list(self._CONCURRENT_LOAN_CHAIN)),
                '&', ('state', '=', 'active'), ('total_pending', '>', 0),
        ]

    def _concurrent_loans(self):
        """The live loans this request would run alongside."""
        self.ensure_one()
        if not (self.is_loan and self.employee_id):
            return self.browse()
        return self.sudo().search(self._concurrent_loan_domain())

    @api.depends('employee_id', 'is_loan', 'state', 'approval_state')
    def _compute_concurrent_loans(self):
        state_labels = dict(LOAN_APPROVAL_STATES)
        for rec in self:
            others = rec._concurrent_loans()
            rec.x_concurrent_loan_count = len(others)
            rec.x_has_concurrent_loan = bool(others)
            rec.x_concurrent_loan_outstanding = sum(
                others.mapped('total_pending'))
            items = []
            for other in others:
                if other.state == 'active':
                    status = _('active')
                else:
                    status = state_labels.get(
                        other.approval_state, other.approval_state or '')
                items.append(Markup(
                    '<li><b>%(name)s</b> — %(amt).2f over %(inst)d '
                    'installment(s), %(out).2f still outstanding '
                    '(%(status)s)</li>'
                ) % {
                    'name': other.name or '',
                    'amt': other.amount,
                    'inst': other.installments,
                    'out': other.total_pending,
                    'status': status,
                })
            rec.x_concurrent_loan_summary = (
                Markup('<ul>') + Markup('').join(items) + Markup('</ul>')
                if items else ''
            )

    # Per-user: only the role acting at the current step sees the button.
    @api.depends_context('uid')
    @api.depends('is_loan', 'approval_state', 'x_has_concurrent_loan',
                 'x_concurrent_ack_hr', 'x_concurrent_ack_acc',
                 'x_concurrent_ack_gm')
    def _compute_x_concurrent_ack_pending(self):
        user = self.env.user
        for rec in self:
            step = self._CONCURRENT_ACK_STEPS.get(rec.approval_state)
            if not (rec.is_loan and rec.x_has_concurrent_loan and step):
                rec.x_concurrent_ack_pending = False
                continue
            ack_field, group, _label = step
            rec.x_concurrent_ack_pending = bool(
                not rec[ack_field]
                and (self.env.su or user.has_group(group))
            )

    def action_bypass_concurrent_loan(self):
        """Accept the concurrent-loan warning at the current step.

        This is not a shortcut past the approval: it only records that the
        approver acting at this step has seen that the employee is already
        carrying another personal loan and chose to continue anyway. Their
        own Approve button stays exactly where it was, and refuses to run
        until this is stamped (`_check_concurrent_loan_ack`).
        """
        self._check_loan()
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        for rec in self:
            step = self._CONCURRENT_ACK_STEPS.get(rec.approval_state)
            if not step:
                raise UserError(_(
                    "The concurrent-loan warning is only accepted between "
                    "the HR and the GM Final approval steps."))
            ack_field, group, label = step
            if not rec.x_has_concurrent_loan:
                raise UserError(_(
                    "%(emp)s has no other personal loan in progress — there "
                    "is nothing to accept.", emp=rec.employee_id.name))
            if not self.env.su and not self.env.user.has_group(group):
                raise UserError(_(
                    "Only the %(role)s can accept the concurrent-loan "
                    "warning at this step.", role=label))
            if rec.approval_state == 'pending_gm':
                # Being a GM somewhere is not enough — same predicate the
                # GM approve button uses.
                rec._check_department_gm()
            if rec[ack_field]:
                continue
            rec.write({ack_field: True})
            rec.message_post(
                body=Markup(
                    '<strong>⚠️ Concurrent Loan Accepted — %(role)s</strong>'
                    '<br/>'
                    '<b>By:</b> %(user)s<br/>'
                    '<b>Other loans in progress:</b> %(n)d '
                    '(%(out).2f outstanding)<br/>'
                    'This request may now be approved at this step despite '
                    'the employee already carrying another personal loan.'
                ) % {
                    'role': label,
                    'user': self.env.user.name,
                    'n': rec.x_concurrent_loan_count,
                    'out': rec.x_concurrent_loan_outstanding,
                },
                subtype_xmlid='mail.mt_note',
            )

    def _check_concurrent_loan_ack(self, step_state):
        """Block this step's approval until the warning has been accepted."""
        self.ensure_one()
        if not self.x_has_concurrent_loan:
            return
        ack_field, _group, label = self._CONCURRENT_ACK_STEPS[step_state]
        if not self[ack_field]:
            raise ValidationError(_(
                "%(emp)s already has %(n)d other personal loan(s) in "
                "progress, with %(out).2f still outstanding. This request "
                "can still be approved, but the %(role)s must click "
                "'⚠ Accept Concurrent Loan' first so the decision is on "
                "record.",
                emp=self.employee_id.name,
                n=self.x_concurrent_loan_count,
                out=self.x_concurrent_loan_outstanding,
                role=label,
            ))

    def action_dm_approve(self):
        """Step 1: DM (direct manager) approval.

        There is no dedicated 'DM Approver' group. Only one of the
        following may run this action:
          - The employee's direct manager (employee.parent_id.user_id),
          - A Deduction Officer, only when the employee has no manager
            with a user account,
          - A Deduction Manager / superuser.
        """
        self._check_loan()
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        self._check_not_own_request()
        for rec in self:
            if rec.approval_state != 'pending_dm':
                raise UserError(_("Not pending DM approval."))
            if not rec.x_can_dm_approve:
                rec._raise_not_the_dm(_(
                    "Only the employee's direct manager (or a Deduction "
                    "Officer/Manager) can perform the DM approval step."
                ))
            # Plain internal users (the normal case for a line manager)
            # only have read access to ksw.deduction. Since DM authority
            # is derived, we elevate for this specific transition.
            next_step = rec._ksw_next_loan_state('pending_dm')
            rec.sudo().write({
                'approval_state': next_step,
                'dm_approved_by': self.env.user.employee_id.id,
                'dm_approved_date': fields.Datetime.now(),
            })
            rec.sudo().message_post(
                body=Markup(
                    '<strong>✅ Step 1 — DM Approval</strong><br/>'
                    '<b>By:</b> %s'
                ) % self.env.user.name,
                subtype_xmlid='mail.mt_note',
            )
            rec._notify_pending_approvers(next_step)

    def _ksw_prepare_step_review(self, step):
        """Hook run before the review dialog opens (KSW_employee_ledger reads BAS)."""
        return True

    def action_open_step_review(self):
        """HR's and Accounting's Approve: through the step's checks, ticked as read."""
        self.ensure_one()
        step = self.approval_state
        group = {'pending_hr': 'KSW_deduction.group_loan_hr', 'pending_acc': 'KSW_deduction.group_loan_acc'}.get(step)
        if not group:
            raise UserError(_('This loan is not at the HR or Accounting step.'))
        if not self.env.su and not self.env.user.has_group(group):
            raise UserError(_('Only the approvers of this step can review it.'))
        self._ksw_prepare_step_review(step)
        Review = self.env['ksw.loan.step.review']
        review = Review.create({'deduction_id': self.id, 'step': step,
                                'line_ids': Review._lines_for(self, step)})
        return {
            'type': 'ir.actions.act_window',
            'name': _('HR Approval: %s', self.name) if step == 'pending_hr' else _('Accounting Approval: %s', self.name),
            'res_model': 'ksw.loan.step.review',
            'res_id': review.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def _ksw_require_review(self):
        """A person approves HR's and Accounting's steps only through the review dialog."""
        if not self.env.su and not self.env.context.get('ksw_step_review'):
            raise UserError(_('Approve from the step\'s review: press Approve on the loan, read the checks, '
                              'tick the ones that need attention, then confirm.'))

    def action_hr_approve(self):
        self._check_loan()
        self._ksw_require_review()
        if not self.env.su and not self.env.user.has_group(
            'KSW_deduction.group_loan_hr'
        ):
            raise UserError(_('Only HR Approvers can approve at the HR step.'))
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        self._check_not_own_request()
        for rec in self:
            if rec.approval_state != 'pending_hr':
                raise UserError(_("Not pending HR approval."))
            rec._check_concurrent_loan_ack('pending_hr')
            # The checks as HR saw them, then the one thing HR attests: the
            # Approve button's confirmation (no penalty pending outside Odoo).
            review = self.env.context.get('ksw_step_review')
            note = review_note(rec, _('✅ Step 2 — HR Approval'), review) if review else rec._ksw_checks_note(
                _('✅ Step 2 — HR Approval'), rec._ksw_hr_checks(),
                _('Confirmed: no penalty is pending outside the system.'))
            next_step = rec._ksw_next_loan_state('pending_hr')
            rec.write({
                'approval_state': next_step,
                'hr_approved_by': self.env.user.employee_id.id,
                'hr_approved_date': fields.Datetime.now(),
                'x_hr_no_penalties_confirmed': True,
            })
            rec.message_post(body=note, subtype_xmlid='mail.mt_note')
            rec._notify_pending_approvers(next_step)

    def action_acc_approve(self):
        self._check_loan()
        self._ksw_require_review()
        if not self.env.su and not self.env.user.has_group(
            'KSW_deduction.group_loan_acc'
        ):
            raise UserError(_('Only Accounting Approvers can approve at the Accounting step.'))
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        self._check_not_own_request()
        for rec in self:
            if rec.approval_state != 'pending_acc':
                raise UserError(_("Not pending accounting approval."))
            rec._check_concurrent_loan_ack('pending_acc')
            review = self.env.context.get('ksw_step_review')
            acc_note = review_note(rec, _('Accounting checks'), review) if review else rec._ksw_checks_note(
                _('Accounting checks'), rec._ksw_acc_checks(),
                _('Confirmed: nothing this employee owes is missing from the system.'))
            # Log any modification done during pending_acc
            modified = []
            if (rec.acc_original_amount
                    and rec.acc_original_amount != rec.amount):
                modified.append(
                    'Amount: %.2f → %.2f' % (
                        rec.acc_original_amount, rec.amount))
            if (rec.acc_original_installments
                    and rec.acc_original_installments != rec.installments):
                modified.append(
                    'Installments: %d → %d' % (
                        rec.acc_original_installments, rec.installments))
            next_step = rec._ksw_next_loan_state('pending_acc')
            rec.write({
                'approval_state': next_step,
                'acc_approved_by': self.env.user.employee_id.id,
                'acc_approved_date': fields.Datetime.now(),
                'x_acc_budget_confirmed': True,
            })
            body = Markup(
                '<strong>✅ Step 3 — Accounting Approval</strong><br/>'
                '<b>Installments:</b> %(inst)d<br/>'
                '<b>Installment Amount:</b> %(amt).2f<br/>'
            ) % {
                'inst': rec.installments,
                'amt': rec.installment_amount,
            }
            body += acc_note
            if modified:
                body += Markup('<br/><b>Modifications by Accounting:</b><br/>')
                for m in modified:
                    body += Markup('&nbsp;&nbsp;• %(m)s<br/>') % {'m': m}
            rec.message_post(
                body=body,
                subtype_xmlid='mail.mt_note',
            )
            rec._notify_pending_approvers(next_step)


    def action_gm_approve(self):
        """Step 4: GM final approval.

        GM may have modified `amount` and/or `installments` before clicking.
        Any change is logged (gm_original_* was captured when entering the
        pending_gm state via write()). After approval, the loan moves to
        'pending_disbursement' — installment lines are NOT generated yet.
        The Loan Disbursement Officer triggers generation in the next step.
        """
        self._check_loan()
        self._check_department_gm()
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        self._check_not_own_request()
        for rec in self:
            if rec.approval_state != 'pending_gm':
                raise UserError(_("Not pending GM final approval."))
            rec._check_concurrent_loan_ack('pending_gm')
            # Log any modification
            modified = []
            if (rec.gm_original_amount
                    and rec.gm_original_amount != rec.amount):
                modified.append(
                    'Amount: %.2f → %.2f' % (
                        rec.gm_original_amount, rec.amount))
            if (rec.gm_original_installments
                    and rec.gm_original_installments != rec.installments):
                modified.append(
                    'Installments: %d → %d' % (
                        rec.gm_original_installments, rec.installments))
            rec.write({
                'approval_state': 'pending_disbursement',
                'gm_approved_by': self.env.user.employee_id.id,
                'gm_approved_date': fields.Datetime.now(),
            })
            body = Markup(
                '<strong>✅ Step 4 — GM Final Approval</strong><br/>'
                '<b>By:</b> %(user)s<br/>'
            ) % {'user': rec._ksw_gm_signature_label()}
            if modified:
                body += Markup('<b>Modifications:</b><br/>')
                for m in modified:
                    body += Markup('&nbsp;&nbsp;• %(m)s<br/>') % {'m': m}
            body += Markup('<b>Next:</b> Awaiting Loan Disbursement Officer confirmation.')
            rec.message_post(
                body=body,
                subtype_xmlid='mail.mt_note',
            )
            rec._notify_pending_approvers('pending_disbursement')
            rec._notify_requester_disbursement()

    _DM_NOTIFY_PARAM = 'KSW_deduction.notify_dm_non_loan'

    @api.model
    def _dm_non_loan_notify_enabled(self):
        """On unless switched off in Settings. A missing parameter means
        on, so the switch is stored as an explicit 'True'/'False'."""
        return self.env['ir.config_parameter'].sudo().get_param(
            self._DM_NOTIFY_PARAM, 'True') != 'False'

    @staticmethod
    def _email_text(text):
        """Plain multi-line text as escaped HTML, keeping its line breaks."""
        text = (text or '').strip()
        if not text:
            return Markup('—')
        return Markup('<br/>').join(text.splitlines())

    def _notify_dm_deduction_applied(self):
        """Email the employee's direct manager that a non-loan deduction
        is now being taken from their subordinate.

        Non-loan types have no approval chain: Submit is their approval
        and activates them on the spot (``action_submit``), so this is
        the one moment to tell the manager. Sent as a plain email (not an
        Odoo inbox notification, whatever the manager's own preference),
        queued so it leaves with the transaction. Skipped when the manager
        has no email address, or submitted it himself.
        """
        self.ensure_one()
        if self.is_loan or not self._dm_non_loan_notify_enabled():
            return
        # sudo: the submitter (accounting data entry) cannot read the
        # manager's employee record.
        manager = self.employee_id.sudo().parent_id
        email = manager.work_email or manager.user_id.email
        if not email or (manager.user_id
                         and manager.user_id == self.env.user):
            return
        emp = self.employee_id.sudo()
        link = '%s/odoo/ksw.deduction/%d' % (
            self.get_base_url(), self.id)
        applied = self.x_charge_date or fields.Date.context_today(self)
        # The body is the Details tab: Reason, then Notes when there are any.
        body = Markup(
            '<p>Dear %(mgr)s,</p>'
            '<p>A deduction has been applied to your team member '
            '<b>%(emp)s</b>.</p>'
            '<p><b>Reason:</b><br/>%(reason)s</p>'
        ) % {
            'mgr': manager.name,
            'emp': emp.name,
            'reason': self._email_text(self.reason),
        }
        if (self.description or '').strip():
            body += Markup('<p><b>Notes:</b><br/>%(notes)s</p>') % {
                'notes': self._email_text(self.description)}
        body += Markup(
            '<p><b>Reference:</b> %(ref)s<br/>'
            '<b>Type:</b> %(type)s<br/>'
            '<b>Date:</b> %(date)s<br/>'
            '<b>Amount:</b> %(amt).2f SAR over %(inst)d installment(s) '
            'starting %(start)s</p>'
            '<p><a href="%(link)s">Open the deduction</a></p>'
        ) % {
            'ref': self.name,
            'type': self.type_id.name,
            'date': applied,
            'amt': self.amount,
            'inst': self.installments,
            'start': self.start_month or '—',
            'link': link,
        }
        self.env['mail.mail'].sudo().create({
            'subject': '%s - %s - %s' % (emp.name, self.type_id.name, applied),
            'body_html': body,
            'email_to': email,
            'model': self._name,
            'res_id': self.id,
            'auto_delete': True,
        })
        self.sudo().message_post(
            body=Markup(
                '&#9993; Direct manager %(mgr)s notified by email (%(email)s).'
            ) % {'mgr': manager.name, 'email': email},
            subtype_xmlid='mail.mt_note',
        )

    def _notify_requester_disbursement(self):
        """Notify whoever requested the loan (the creator — the employee or the
        supervisor who submitted on their behalf) plus the employee, that the
        loan is fully approved and ready for disbursement. In practice they go
        and collect the funds; the officer confirms disbursement afterwards.
        """
        self.ensure_one()
        partners = set()
        if self.create_uid and self.create_uid.partner_id:
            partners.add(self.create_uid.partner_id.id)
        if self.employee_id.user_id and self.employee_id.user_id.partner_id:
            partners.add(self.employee_id.user_id.partner_id.id)
        if not partners:
            return
        self.sudo().message_post(
            body=Markup(
                '<strong>&#128181; Loan Approved — Ready for Disbursement</strong><br/>'
                '<b>Employee:</b> %(emp)s<br/>'
                '<b>Amount:</b> %(amt).2f SAR over %(inst)d installment(s)<br/>'
                'Your loan request has completed the approval chain. Please '
                'collect the funds from the disbursement officer; the loan '
                'becomes active once disbursement is confirmed.'
            ) % {
                'emp': self.employee_id.name,
                'amt': self.amount,
                'inst': self.installments,
            },
            partner_ids=list(partners),
            subtype_xmlid='mail.mt_comment',
        )

    def action_disbursement_confirm(self):
        """Step 5: Loan Disbursement Officer confirms and activates the loan.

        This is the ONLY step that generates the installment schedule and
        sets the loan active. Restricted to group_loan_disbursement — a
        single dedicated accounting role separate from the Accounting
        Approver (group_loan_acc) that acts at step 3.
        """
        self._check_loan()
        # Its writes are the step itself: allowed past the workflow-field guard.
        self = self.with_context(ksw_workflow=WORKFLOW_STEP)  # noqa: PLW0642
        self._check_not_own_request()
        for rec in self:
            if not self.env.su and not self.env.user.has_group(
                'KSW_deduction.group_loan_disbursement'
            ):
                raise UserError(_(
                    'Only the Loan Disbursement Officer can confirm disbursement.'))
            if rec.approval_state != 'pending_disbursement':
                raise UserError(_('Loan is not in Pending Disbursement state.'))
            if not self.env.su:
                rec._check_approvals_complete()
            rec.write({
                'approval_state': 'approved',
                'disbursement_confirmed_by': self.env.user.employee_id.id,
                'disbursement_confirmed_date': fields.Datetime.now(),
            })
            # Authorised above; the schedule lines need rights the pay-out
            # officer role alone does not carry (exploit probe, Dec 2026).
            rec.sudo()._activate_and_generate_lines()
            body = Markup(
                '<strong>✅ Step 5 — Disbursement Confirmed</strong><br/>'
                '<b>By:</b> %(user)s<br/>'
                '<b>Amount:</b> %(amount).2f SAR<br/>'
                '<b>Installments:</b> %(inst)d starting %(start)s'
            ) % {
                'user': self.env.user.name,
                'amount': rec.amount,
                'inst': rec.installments,
                'start': rec.start_month,
            }
            emp_user = rec.employee_id.user_id
            rec.sudo().message_post(
                body=body,
                partner_ids=(
                    [emp_user.partner_id.id]
                    if emp_user and emp_user.partner_id else []),
                subtype_xmlid='mail.mt_comment',
            )

    # ==================================================================
    # Loan refusal (any step)
    # ==================================================================
    # Refusal is handled via a wizard that collects a mandatory reason.
    # Each step has a thin action that just opens the wizard with the
    # right context; the wizard calls ``_do_refuse`` which runs the
    # real authorization + state transition. The reason is shown to
    # the employee on the form (refusal banner) and in the chatter.

    def _open_refuse_wizard(self, step):
        self.ensure_one()
        self._check_loan()
        if self.approval_state != step:
            raise UserError(_(
                "This loan is not currently at the %s step.",
            ) % dict(LOAN_APPROVAL_STATES).get(step, step))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Refuse Loan Request'),
            'res_model': 'ksw.loan.refuse.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_deduction_id': self.id,
                'default_step': step,
            },
        }

    def action_refuse_dm(self):
        return self._open_refuse_wizard('pending_dm')

    def action_refuse_hr(self):
        return self._open_refuse_wizard('pending_hr')

    def action_refuse_acc(self):
        return self._open_refuse_wizard('pending_acc')

    def action_refuse_gm(self):
        return self._open_refuse_wizard('pending_gm')

    def _do_refuse(self, reason, step):
        """Apply a refusal from the refuse-wizard.

        Performs per-step authorization:
          * pending_dm: current user must qualify via ``x_can_dm_approve``
            (derived — see ``_compute_x_can_dm_approve``).
          * pending_hr/acc/gm: current user must hold the matching
            Loan Approval group.

        Uses ``sudo()`` for the write/message_post because the DM
        approver may only have read access, and mirrors the pattern
        used by ``action_dm_approve``.
        """
        self.ensure_one()
        self._check_loan()
        if self.approval_state != step:
            raise UserError(_(
                "This loan is not currently at the %s step.",
            ) % dict(LOAN_APPROVAL_STATES).get(step, step))
        reason = (reason or '').strip()
        if not reason:
            raise ValidationError(_("A refusal reason is required."))
        user = self.env.user
        if step == 'pending_dm':
            if not self.x_can_dm_approve:
                self._raise_not_the_dm(_(
                    "Only the employee's direct manager (or a Deduction "
                    "Officer/Manager) can refuse at the DM step."
                ))
        elif step == 'pending_hr':
            if not user.has_group('KSW_deduction.group_loan_hr'):
                raise UserError(_(
                    "Only HR Approvers can refuse at the HR step."))
        elif step == 'pending_acc':
            if not user.has_group('KSW_deduction.group_loan_acc'):
                raise UserError(_(
                    "Only Accounting Approvers can refuse at the "
                    "Accounting step."))
        elif step == 'pending_gm':
            # Refusing is as much an act of authority as approving, and it is
            # the same authority: this department's GM, not any GM.
            self._check_department_gm()
        else:
            raise UserError(_("Invalid refusal step."))

        self.sudo().write({
            'approval_state': 'refused',
            'x_refusal_reason': reason,
            'x_refused_by': user.employee_id.id,
            'x_refused_date': fields.Datetime.now(),
            'x_refused_at_step': step,
        })
        self.sudo().message_post(
            body=Markup(
                '<strong>⛔ Refused at %(step)s</strong><br/>'
                '<b>By:</b> %(by)s<br/>'
                '<b>Reason:</b> %(r)s'
            ) % {
                'step': dict(LOAN_APPROVAL_STATES).get(step, step),
                'by': user.name,
                'r': reason,
            },
            partner_ids=(
                [self.employee_id.user_id.partner_id.id]
                if self.employee_id.user_id
                and self.employee_id.user_id.partner_id else []),
            subtype_xmlid='mail.mt_comment',
        )

    # ==================================================================
    # Approver notifications (inbox + email)
    # ==================================================================

    _LOAN_STEP_NOTIFY_CONFIG = {
        'pending_dm': {
            'label': 'Direct Manager Approval', 'group': None},
        'pending_hr': {
            'label': 'HR Approval',
            'group': 'KSW_deduction.group_loan_hr'},
        'pending_acc': {
            'label': 'Accounting Approval',
            'group': 'KSW_deduction.group_loan_acc'},
        # 'department_gm': one named person derived from the request, not a
        # group. Data-driven so a new GM-style step cannot be added without
        # deciding how it routes.
        'pending_gm': {
            'label': 'GM Final Approval',
            'group': None, 'department_gm': True},
        'pending_disbursement': {
            'label': 'Disbursement Confirmation',
            'group': 'KSW_deduction.group_loan_disbursement'},
    }

    def _notify_pending_approvers(self, pending_state):
        """Send an inbox + email notification to whoever must act on the
        given approval step (mirrors the KSW_annual_leave pattern).

        Uses ``sudo()`` for the post because the previous actor (the
        submitting employee or the DM) may only have read access to
        ksw.deduction; authorization was already checked by the calling
        action. ``sudo()`` preserves the author (uid).
        """
        self.ensure_one()
        config = self._LOAN_STEP_NOTIFY_CONFIG.get(pending_state)
        if not config:
            return

        if pending_state == 'pending_dm':
            # sudo: the caller may be the requesting employee or the DM,
            # neither of whom can read the manager's employee record.
            mgr_user = self.employee_id.sudo().parent_id.user_id
            if mgr_user and mgr_user.partner_id:
                partner_ids = [mgr_user.partner_id.id]
            else:
                # No manager user configured: officers act as fallback
                group = self.env.ref(
                    'KSW_deduction.group_deduction_officer',
                    raise_if_not_found=False)
                partner_ids = group.user_ids.partner_id.ids if group else []
        elif config.get('department_gm'):
            # The GM and whoever signs for him; HR when it is decided on paper.
            signers = self._department_gm_signer_users()
            if not signers and self.employee_id.sudo()._ksw_gm_step_on_paper():
                signers = self.env.ref('KSW_deduction.group_loan_hr').sudo().user_ids
            partner_ids = signers.partner_id.ids
        else:
            group = self.env.ref(config['group'], raise_if_not_found=False)
            partner_ids = group.user_ids.partner_id.ids if group else []

        if not partner_ids:
            return

        self.sudo().message_post(
            body=Markup(
                '<strong>&#9203; Action Required — %(label)s</strong><br/>'
                '<b>Employee:</b> %(employee)s<br/>'
                '<b>Amount:</b> %(amount).2f SAR<br/>'
                '<b>Installments:</b> %(inst)d<br/>'
                'This loan request is awaiting your approval.'
            ) % {
                'label': config['label'],
                'employee': self.employee_id.sudo().name,
                'amount': self.amount,
                'inst': self.installments,
            },
            partner_ids=partner_ids,
            subtype_xmlid='mail.mt_comment',
        )

    # ==================================================================
    # GM entry hook: snapshot amount/installments
    # ==================================================================

    def write(self, vals):
        # The worklist's "Days": restart the clock whenever the status moves.
        if ('state' in vals or 'approval_state' in vals) and 'x_step_since' not in vals:
            vals = dict(vals, x_step_since=fields.Datetime.now())
        # Record rules only see the pre-write values, so re-pointing a
        # loan at somebody outside the delegation would otherwise slip
        # past the scope-gated manager-assistant rule. The view's
        # readonly="state != 'draft'" on employee_id is cosmetic.
        if vals.get('employee_id'):
            self._check_assistant_employee_scope(vals['employee_id'])

        # Plain employees may correct their own request until the first
        # approver signs — and nothing else (see the guard's docstring).
        if not self.env.su:
            self._check_employee_self_write(vals)
            self._check_loan_chain_write(vals)
            self._check_running_write(vals)

        # Block edits to core loan terms once the GM has approved and sent
        # to disbursement. The loan is still state='draft' at that point,
        # so the normal "state != draft" guard doesn't protect these fields.
        if not self.env.su:
            frozen = {'amount', 'installments', 'start_month', 'x_plan_by', 'x_monthly_amount'}
            if frozen & set(vals):
                for rec in self:
                    if rec.approval_state == 'pending_disbursement':
                        raise UserError(_(
                            'Loan terms (amount, installments, start month) '
                            'cannot be changed once the loan is pending disbursement.'
                        ))

        # Snapshot original values when moving into pending_acc / pending_gm
        # so we can log any modifications done during those steps.
        if 'approval_state' in vals:
            if vals['approval_state'] == 'pending_acc':
                for rec in self:
                    rec.acc_original_amount = rec.amount
                    rec.acc_original_installments = rec.installments
            elif vals['approval_state'] == 'pending_gm':
                for rec in self:
                    rec.gm_original_amount = rec.amount
                    rec.gm_original_installments = rec.installments

        # ------------------------------------------------------------------
        # Defer the installment-total-consistency check when O2M commands
        # are present in `vals`. Odoo dispatches each (1, id, vals)
        # update as an individual `ksw.deduction.line.write`, and the
        # @api.constrains on the line fires after every one of those
        # calls. If the user balances a decrease on one line with an
        # increase on another (e.g. #5: 200→150, #6: 200→250), the
        # per-line constraint would reject the first write before the
        # compensating second write is applied. We mute the line-level
        # check via `_skip_installment_total_check` in the context and
        # run ONE authoritative check on the fully-updated parent after
        # super().write() returns.
        # ------------------------------------------------------------------
        has_line_commands = bool(vals.get('line_ids'))
        self_for_write = (
            self.with_context(_skip_installment_total_check=WORKFLOW_STEP)
            if has_line_commands else self
        )
        res = super(KswDeduction, self_for_write).write(vals)
        if has_line_commands:
            # Run on the originals (without the skip-flag) so any
            # validation errors are raised in the caller's context.
            self._validate_installments_total()
        # A monthly-amount plan derives its installments, until the schedule
        # exists (a running deduction is re-planned by Reschedule).
        if {'amount', 'installments', 'x_plan_by', 'x_monthly_amount', 'type_id'} & set(vals):
            for rec in self.filtered(lambda r: r.state == 'draft'):
                n = rec._ksw_plan_installments(rec.amount, rec.x_plan_by, rec.x_monthly_amount, rec.type_id)
                if n and n != rec.installments:
                    super(KswDeduction, rec).write({'installments': n})
        if {'installments', 'type_id'} & set(vals):
            self._check_single_installment()
        return res

    # ------------------------------------------------------------------
    # Installment total consistency (shared entry point)
    # ------------------------------------------------------------------
    def _validate_installments_total(self):
        """Assert that the sum of non-skipped installments equals the
        deduction's total `amount`.

        Invoked from two places:
          1. `ksw.deduction.line._check_total_matches_deduction_amount`
             — the @api.constrains that fires on direct line writes
             (outside a parent save).
          2. `ksw.deduction.write()` — the deferred post-batch hook
             that runs ONCE after all O2M line writes have settled,
             bypassing the per-line fire-too-early problem.

        Only 'active' and 'completed' deductions are checked. 'draft'
        has no lines yet, and 'cancelled' lines are marked 'skipped'
        (explicitly excluded from the sum).
        """
        for ded in self:
            if ded.state not in ('active', 'completed'):
                continue
            relevant = ded.line_ids.filtered(
                lambda l: l.state in ('pending', 'paid'))
            total = sum(relevant.mapped('amount'))
            # Use the deduction's currency for float comparison so
            # sub-cent rounding noise does not trigger a false
            # positive.
            if ded.currency_id.compare_amounts(total, ded.amount) != 0:
                diff = ded.amount - total
                raise ValidationError(_(
                    "The sum of the installments on %(name)s no "
                    "longer matches the total amount.\n\n"
                    "  • Total amount      : %(amt).2f %(cur)s\n"
                    "  • Sum of installments: %(tot).2f %(cur)s\n"
                    "  • Difference        : %(diff).2f %(cur)s\n\n"
                    "Adjust one or more of the other pending "
                    "installments so the totals match, then save again.",
                    name=ded.name or '',
                    amt=ded.amount,
                    tot=total,
                    diff=diff,
                    cur=ded.currency_id.name or '',
                ))

    # ==================================================================
    # Decision Support helpers
    # ==================================================================

    @api.depends_context('uid')
    @api.depends('managed_by', 'state')
    def _compute_x_can_edit_installments(self):
        """Who may manually close installments on this deduction.

        Accounting staff holding "Loan Modification: Full"
        (group_installment_edit) can close any type. The Accounting Data
        Entry role — plus the Deduction Manager, who administers the
        module — can close the non-loan types they own
        (managed_by='acc_data_entry'). HR-side roles (Officer, HR
        Approver) are read-only on those since August 2026.
        In every case the deduction must be active.
        """
        user = self.env.user
        can_acc = user.has_group('KSW_deduction.group_installment_edit')
        can_data_entry = (
            user.has_group('KSW_deduction.group_acc_data_entry')
            or user.has_group('KSW_deduction.group_deduction_manager')
        )
        for rec in self:
            if rec.state != 'active':
                rec.x_can_edit_installments = False
            elif can_acc:
                rec.x_can_edit_installments = True
            elif can_data_entry and rec.managed_by == 'acc_data_entry':
                rec.x_can_edit_installments = True
            else:
                rec.x_can_edit_installments = False

    @api.depends_context('uid')
    @api.depends('employee_id', 'employee_id.parent_id.user_id', 'create_uid', 'is_loan', 'managed_by')
    def _compute_x_can_submit(self):
        """Submit button visible to:
        - Deduction officers/managers (any employee)
        - The record's creator
        - Supervisors submitting for a direct subordinate
        - Manager assistants submitting for a delegated manager's direct
          subordinate
        """
        user = self.env.user
        officer_grp = self.env.ref(
            'KSW_deduction.group_deduction_officer',
            raise_if_not_found=False)
        is_officer = bool(officer_grp and user in officer_grp.user_ids)
        is_supervisor = user.has_group(
            'KSW_deduction.group_deduction_supervisor')
        assisted_manager_ids = user._ksw_assisted_manager_ids()
        uid = self.env.uid
        for rec in self:
            if rec.id and not rec.is_loan:
                # Submitting one starts it at once: its owner only.
                rec.x_can_submit = rec._ksw_owns_non_loan()
                continue
            mgr_user_id = rec._manager_user_id()
            is_subordinate = is_supervisor and mgr_user_id == uid
            is_assistant = bool(assisted_manager_ids) \
                and rec._ksw_assistant_reaches(user, rec.employee_id)
            rec.x_can_submit = (
                is_officer
                or (rec.create_uid and rec.create_uid.id == uid)
                or not rec.id  # new record being composed
                or is_subordinate
                or is_assistant
            )

    @api.depends_context('uid')
    def _compute_x_can_select_loan_type(self):
        user = self.env.user
        can = (
            self.env.su
            or user.has_group('KSW_deduction.group_loan_acc')
            or user.has_group('KSW_deduction.group_deduction_officer')
            or user.has_group('KSW_deduction.group_deduction_supervisor')
            # Required, not cosmetic: without it the type_id view domain
            # stays [('is_loan','=',False)] and an assistant literally
            # cannot pick a Loan type.
            or user.has_group('KSW_base_security.group_manager_assistant')
        )
        for rec in self:
            rec.x_can_select_loan_type = can

    # Fields that describe the record itself rather than its employee. A
    # rule condition on them is decided on a probe record (the type being
    # raised, a fresh draft); a condition on `employee_id[.x]` becomes a
    # condition on hr.employee.
    _EMPLOYEE_FIELD = 'employee_id'

    @api.model
    def _rule_employee_domain(self, mode, probe=None):
        """The hr.employee domain the current user's record rules allow for
        `mode` on ksw.deduction. With `probe` (an unsaved deduction), rule
        conditions on the deduction's own fields are evaluated against it;
        without, they are taken as satisfiable (some deduction of that
        employee may match). Mirrors ir.rule._compute_domain: global rules
        AND, group rules OR.
        """
        if self.env.su:
            return Domain.TRUE
        if not self.browse().has_access(mode):
            return Domain.FALSE
        Rule = self.env['ir.rule']
        eval_context = Rule._eval_context()
        user_groups = self.env.user.all_group_ids
        prefix = self._EMPLOYEE_FIELD + '.'

        def to_employee(cond):
            path, op, value = cond.field_expr, cond.operator, cond.value
            if path == self._EMPLOYEE_FIELD:
                if op in ('any', 'not any'):
                    sub = Domain(value)
                    return sub if op == 'any' else ~sub
                return Domain('id', op, value)
            if path.startswith(prefix):
                return Domain(path[len(prefix):], op, value)
            if probe is None:
                return Domain.TRUE
            return Domain.TRUE if probe.filtered_domain(
                [(path, op, value)]) else Domain.FALSE

        global_domains, group_domains = [], []
        for rule in Rule._get_rules(self._name, mode=mode).sudo():
            if rule.groups and not (rule.groups & user_groups):
                continue
            dom = (Domain(safe_eval(rule.domain_force, eval_context))
                   if rule.domain_force else Domain.TRUE)
            dom = dom.map_conditions(to_employee)
            (group_domains if rule.groups else global_domains).append(dom)
        if group_domains:
            global_domains.append(Domain.OR(group_domains))
        return Domain.AND(global_domains)

    @api.model
    def _domain_is_empty(self, domain):
        return domain.optimize(self.env['hr.employee']).is_false()

    @api.model
    def _picker_scope(self, mode):
        """{type: hr.employee domain} for every type the current user may
        raise (`mode` 'create') or switch a draft to ('write'): the create
        guard's types, kept only where the record rules leave someone."""
        scope = {}
        types = self.env['ksw.deduction.type'].search(
            [('managed_by', 'in', list(self._creatable_managed_by()))])
        for t in types:
            probe = self.new({'type_id': t.id, 'state': 'draft',
                              'approval_state': False})
            dom = self._rule_employee_domain(mode, probe)
            if not self._domain_is_empty(dom):
                scope[t] = dom
        return scope

    @api.depends_context('uid')
    @api.depends('type_id')
    def _compute_x_picker_scope(self):
        Type = self.env['ksw.deduction.type']
        cache = {}
        for rec in self:
            mode = 'write' if rec._origin.id else 'create'
            if mode not in cache:
                cache[mode] = self._picker_scope(mode)
            per_type = cache[mode]
            rec.x_allowed_type_ids = Type.union(*per_type)
            chosen = rec.type_id._origin
            if chosen in per_type:
                dom = per_type[chosen]
            else:
                dom = Domain.OR(per_type.values()) if per_type else Domain.FALSE
            rec.x_employee_domain = list(dom)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        # Only one type this user may raise (a supervisor: Personal Loan)
        # — preselect it instead of making him pick from a list of one.
        if 'type_id' in fields_list and not res.get('type_id'):
            types = list(self._picker_scope('create'))
            if len(types) == 1:
                res['type_id'] = types[0].id
        return res

    @api.depends_context('uid')
    @api.depends('employee_id', 'employee_id.parent_id.user_id')
    def _compute_x_can_dm_approve(self):
        """True when the current user is entitled to perform the DM
        approval step on this record.

        Authority sources (any one is sufficient):
          1. The current user IS the employee's direct manager
             (employee.parent_id.user_id == env.user).
          2. The employee has NO direct manager with a user account, and
             the current user is a Deduction Officer — someone has to
             clear the step. When a manager exists, the officer role is
             not a stand-in: a GM holding it approved the DM step of
             LO00097 (KSWCO, Oct 2026) right after returning the loan to
             that DM, signing a step that belonged to someone else.
          3. Deduction Manager (the module's administrator) / superuser.

        A Manager Assistant is deliberately NOT an authority source: they
        prepare the request, the manager approves it. That is the whole
        point of the delegation, so never add the group here — and never
        let group_manager_assistant imply group_deduction_officer, which
        would grant it through source 2. Locked by
        test_manager_assistant_loans.
        """
        uid = self.env.uid
        user = self.env.user
        is_officer = user.has_group('KSW_deduction.group_deduction_officer')
        is_admin = (
            self.env.su or uid == self.env.ref('base.user_root').id
            or user.has_group('KSW_deduction.group_deduction_manager'))
        for rec in self:
            mgr_user_id = rec._manager_user_id()
            rec.x_can_dm_approve = bool(
                is_admin
                or (mgr_user_id and mgr_user_id == uid)
                or (not mgr_user_id and is_officer)
            )

    # ------------------------------------------------------------------
    # GM: Return to Approver (loan chain only)
    # ------------------------------------------------------------------
    # No model-level groups= on purpose: both are read by an invisible=
    # expression on a button every user can see (Odoo 19 Pitfalls #31).
    x_can_gm_return = fields.Boolean(compute='_compute_return_role_gates')
    # Whoever holds the current step (HR, accounting or the GM) may send the
    # loan back to a step it already passed.
    x_can_step_return = fields.Boolean(compute='_compute_return_role_gates')
    x_can_admin_return = fields.Boolean(
        compute='_compute_return_role_gates',
        help='True for a Deduction Manager, who may return a loan request '
             'to any earlier approval step, from any step it has already '
             'reached (except once fully disbursed). Deliberately gated on '
             'group_deduction_manager rather than the Settings '
             'Administrator group: this module never grants the latter any '
             'ksw.deduction access (unlike hr.leave), while Deduction '
             'Manager already has unconditional read/write on every '
             'deduction — see ksw_deduction_rule_manager_all.',
    )

    @api.depends_context('uid')
    @api.depends('is_loan', 'approval_state', 'employee_id',
                 'employee_id.department_id.x_effective_gm_id',
                 'employee_id.department_id.x_effective_gm_signer_ids')
    def _compute_return_role_gates(self):
        user = self.env.user
        is_admin = self.env.su or user.has_group(
            'KSW_deduction.group_deduction_manager')
        wizard = self.env['ksw.loan.return.approver.wizard']
        for rec in self:
            has_id = bool(rec.id)
            rec.x_can_gm_return = (
                has_id
                and rec.approval_state == 'pending_gm'
                and rec._ksw_is_gm_signer(user))
            # The Deduction Manager may return a request from any state it
            # has reached — but only where there is somewhere earlier to
            # send it back to. A request still at the first step has no
            # return target, so the button stays hidden.
            rec.x_can_admin_return = bool(
                is_admin and has_id and wizard._allowed_targets(rec))
            rec.x_can_step_return = bool(
                has_id and rec.is_loan and wizard._holds_current_step(rec)
                and wizard._allowed_targets(rec))

    def action_open_loan_return_wizard(self):
        """Open the return wizard — two audiences, one button.

        The approver the loan is waiting on (HR, accounting or the
        department's GM) may send it back to a step it already passed. A
        Deduction Manager may return any loan request to any earlier step it
        has already reached; the wizard itself decides which targets each
        role may pick.
        """
        self.ensure_one()
        is_admin = self.env.su or self.env.user.has_group(
            'KSW_deduction.group_deduction_manager')
        wizard = self.env['ksw.loan.return.approver.wizard']
        if not is_admin and not wizard._holds_current_step(self):
            raise UserError(_(
                'Only the approver this loan request is waiting on can '
                'return it to an earlier step.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Return to Approver'),
            'res_model': 'ksw.loan.return.approver.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_deduction_id': self.id},
        }

    x_is_pending_my_action = fields.Boolean(
        compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action',
        string='Pending My Action',
    )

    @api.depends_context('uid')
    @api.depends('approval_state', 'employee_id',
                 'employee_id.parent_id.user_id',
                 'employee_id.department_id.x_effective_gm_id',
                 'employee_id.department_id.x_effective_gm_signer_ids')
    def _compute_is_pending_my_action(self):
        """True when the current loan approval step requires the current
        user's action. Backs the "Waiting For Me" search filter.

        Note: deliberately no superuser shortcut — an admin browsing the
        list should not see every pending loan flagged as "mine".
        """
        user = self.env.user
        uid = user.id
        is_officer = user.has_group('KSW_deduction.group_deduction_officer')
        is_hr = user.has_group('KSW_deduction.group_loan_hr')
        is_acc = user.has_group('KSW_deduction.group_loan_acc')
        is_disb = user.has_group('KSW_deduction.group_loan_disbursement')
        for rec in self:
            s = rec.approval_state
            if not s or not rec.id:
                rec.x_is_pending_my_action = False
            elif rec.employee_id.sudo().user_id == user:
                # Never your own loan (_check_not_own_request).
                rec.x_is_pending_my_action = False
            elif s == 'pending_dm':
                mgr_user_id = rec._manager_user_id()
                rec.x_is_pending_my_action = bool(
                    (mgr_user_id and mgr_user_id == uid)
                    or (not mgr_user_id and is_officer)
                )
            elif s == 'pending_hr':
                rec.x_is_pending_my_action = is_hr
            elif s == 'pending_acc':
                rec.x_is_pending_my_action = is_acc
            elif s == 'pending_gm':
                rec.x_is_pending_my_action = rec._ksw_is_gm_signer(user)
            elif s == 'pending_disbursement':
                rec.x_is_pending_my_action = is_disb
            else:
                rec.x_is_pending_my_action = False

    def _search_is_pending_my_action(self, operator, value):
        """Build the ORM domain for the "Waiting For Me" filter.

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

        parts = [
            # Manager and GM steps (Dec 2026, business units): the manager
            # step moves to the GM when the manager signs for him, a signer's
            # own loan goes to the others and a GM's own to the Group Head,
            # HR records the Group Head's paper approval. Narrowed in SQL,
            # decided by the predicates the buttons use.
            [('id', 'in', self._ksw_pending_chain_ids(user))],
        ]
        if user.has_group('KSW_deduction.group_deduction_officer'):
            # Officer fallback when no manager user is configured —
            # either the employee has no manager at all, or the manager
            # has no linked user (a dotted path alone would not match
            # records whose intermediate parent_id is null).
            parts.append([
                ('approval_state', '=', 'pending_dm'),
                '|',
                ('employee_id.parent_id', '=', False),
                ('employee_id.parent_id.user_id', '=', False),
            ])
        for group_xmlid, state in (
            ('KSW_deduction.group_loan_hr', 'pending_hr'),
            ('KSW_deduction.group_loan_acc', 'pending_acc'),
            ('KSW_deduction.group_loan_disbursement', 'pending_disbursement'),
        ):
            if user.has_group(group_xmlid):
                parts.append([('approval_state', '=', state)])

        positive = odoo_expr.AND([odoo_expr.OR(parts), [('employee_id.user_id', '!=', uid)]])
        if positive_wanted:
            return positive
        matching_ids = self.with_context(active_test=False).search(positive).ids
        return [('id', 'not in', matching_ids)]

    @api.depends_context('uid')
    @api.depends('is_loan', 'state', 'managed_by', 'employee_id.user_id')
    def _compute_x_can_cancel(self):
        """Who may click the Cancel button.

        - Loan: only the requesting employee (employee_id.user_id ==
          env.user) or superuser. Approvers must use "Refuse" instead.
        - Non-loan: whoever owns it in Accounting (`_ksw_owns_non_loan`).
          It read the Officer until Dec 2026, who has only read them since
          August: he had a button that failed, their owners had none.
        In both cases, completed/already-cancelled records hide the
        button.
        """
        uid = self.env.uid
        is_super = self.env.su or uid == self.env.ref('base.user_root').id
        for rec in self:
            if rec.state in ('cancelled', 'completed'):
                rec.x_can_cancel = False
                continue
            if rec.is_loan:
                # A paid-out loan: only an administrator (action_cancel).
                rec.x_can_cancel = is_super or (
                    rec._employee_user_id() == uid and rec.state != 'active') or (
                    rec.state == 'active' and self.env.user.has_group('base.group_system'))
            else:
                rec.x_can_cancel = is_super or rec._ksw_owns_non_loan()

    # ------------------------------------------------------------------
    # Employee / manager identity (always read with sudo)
    # ------------------------------------------------------------------
    # Every authorisation check below asks "whose request is this?" and
    # "who is their manager?". Both answers live on hr.employee, whose
    # own record rule ("Employee: Own records only", KSW_base_security)
    # stops a plain employee from reading ANY employee but themselves —
    # including their own manager. Reading `employee_id.parent_id.user_id`
    # unelevated therefore took the whole deduction form down with an
    # AccessError on hr.employee for every employee holding the
    # Employees→Employee privilege. Identity is not confidential data;
    # sudo() it here and let the record rules do the scoping.
    def _employee_user_id(self):
        """Id of the user behind ``employee_id`` (0 when unlinked)."""
        self.ensure_one()
        return self.employee_id.sudo().user_id.id or 0

    def _raise_not_the_dm(self, fallback_message):
        """Refuse the DM step, naming the manager when there is one — an
        officer refused here needs to know whose step it is."""
        self.ensure_one()
        manager = self.employee_id.sudo().parent_id
        if manager.user_id:
            raise UserError(_(
                "This step belongs to %s, the employee's direct manager. "
                "Only that manager can approve or refuse it.", manager.name))
        raise UserError(fallback_message)

    # The loan steps each business unit may switch off (Business Units ▸
    # Approval Steps). Accounting stays on: it records the budget check the
    # pay-out relies on.
    _KSW_LOAN_UNIT_STEPS = {'pending_dm': 'manager', 'pending_hr': 'hr', 'pending_acc': 'acc', 'pending_gm': 'gm'}

    def _ksw_unit_chain(self):
        """The loan's approval_state values and their unit steps (the status
        bar hides a switched-off one)."""
        if not self.is_loan:
            return False, []
        return 'loan', [(state, self._KSW_LOAN_UNIT_STEPS.get(state, False)) for state in LOAN_CHAIN]

    def _ksw_next_loan_state(self, after=None):
        """The next loan step that runs for this employee's unit after
        `after` (from the start when None); pay-out always runs."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        start = LOAN_CHAIN.index(after) + 1 if after else 0
        for state in LOAN_CHAIN[start:]:
            step = self._KSW_LOAN_UNIT_STEPS.get(state)
            if not step or employee._ksw_step_enabled('loan', step):
                return state
        return LOAN_CHAIN[-1]

    def _manager_user_id(self):
        """Id of the user behind the employee's direct manager (0 when
        there is no manager, or the manager has no user account). The unit GM
        instead when the manager is the one who signs the GM step for him
        (Dec 2026: Compound, Nazmi manages and signs for Ali)."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        return employee._ksw_manager_step_user(employee.parent_id.user_id).id or 0

    @api.model
    def _ksw_pending_chain_ids(self, user):
        """Ids of loans whose manager or GM step is `user`'s."""
        uid = user.id
        signer = ('employee_id.department_id.x_effective_gm_signer_ids.user_id', '=', uid)
        gm_reach = Domain.OR([
            Domain([signer]),
            Domain([('employee_id', 'in', user._ksw_gm_escalation_employee_ids())]),
            Domain([('employee_id.department_id', '=', False)]),
        ])
        if user.has_group('KSW_deduction.group_loan_hr'):
            gm_reach |= Domain([('employee_id', 'in', self.env['hr.employee']._ksw_on_paper_employee_ids())])
        candidates = self.sudo().search(Domain.OR([
            Domain([('approval_state', '=', 'pending_dm')])
            & Domain.OR([Domain([('employee_id.parent_id.user_id', '=', uid)]), Domain([signer])]),
            Domain([('approval_state', '=', 'pending_gm')]) & gm_reach,
        ]))
        return candidates.filtered(lambda r: (
            r._manager_user_id() == uid if r.approval_state == 'pending_dm'
            else r._ksw_is_gm_signer(user))).ids

    # ------------------------------------------------------------------
    # Department GM (loan chain)
    # ------------------------------------------------------------------
    #
    # `group_loan_gm` says whether you may act as a GM at all; it cannot say
    # for whom, because `has_group` never sees the record. The department
    # carries that: `hr.department.x_effective_gm_id`, which already folds in
    # the parent-department climb and the company default. Same predicate as
    # the leave chain (KSW_annual_leave.hr_leave._department_gm_user), and
    # sudo() for the same reason as `_manager_user_id` above -- identity is
    # not confidential data, and an approver has no hr.employee scope of his
    # own.

    def _department_gm_user(self):
        """The General Manager the GM step is signed for (the unit's GM; the
        Group Head for a GM's own loan). Who may sign is
        `_department_gm_signer_users`."""
        self.ensure_one()
        return self.employee_id.sudo()._ksw_gm_step()[1].sudo().user_id

    def _department_gm_signer_users(self):
        """Users who may sign the GM step: the GM and whoever signs for him,
        never who signed the manager step while another remains."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        if not employee:
            return self.env['res.users']
        return employee._ksw_gm_signer_users(exclude=self.sudo().dm_approved_by.user_id)

    def _ksw_is_gm_signer(self, user):
        """May `user` act at the GM step? A signer, or loan HR when the step
        is decided on paper (the Group Head has no login)."""
        self.ensure_one()
        signers = self._department_gm_signer_users()
        if signers:
            return user in signers
        return (self.employee_id.sudo()._ksw_gm_step_on_paper()
                and user.has_group('KSW_deduction.group_loan_hr'))

    def _ksw_gm_signature_label(self):
        """'Ahmed Nazmi for Ali H. Shakhs' when signing for the GM; HR's name
        'for Hussain Al-Shakhs, signed on paper' when recording it."""
        self.ensure_one()
        user = self.env.user
        principal = self.employee_id.sudo()._ksw_gm_step()[1]
        if principal and principal.sudo().user_id != user:
            if not self._department_gm_signer_users():
                return self.env._('%(user)s for %(head)s, signed on paper', user=user.name, head=principal.name)
            return self.env._('%(user)s for %(gm)s', user=user.name, gm=principal.name)
        return user.name

    def _check_department_gm(self):
        """Raise unless the caller may sign this request's GM step."""
        if self.env.su:
            return
        for rec in self:
            employee = rec.employee_id.sudo()
            signers = rec._department_gm_signer_users()
            dept = employee.department_id.display_name or _('this department')
            if not signers:
                head = employee._ksw_gm_step()[1]
                if head and employee._ksw_gm_step_on_paper():
                    if not self.env.user.has_group('KSW_deduction.group_loan_hr'):
                        raise UserError(_(
                            "%(head)s decides this step on paper: HR records his signed approval.",
                            head=head.name))
                    if not self.env['ir.attachment'].sudo().search_count(
                            [('res_model', '=', rec._name), ('res_id', '=', rec.id)]):
                        raise UserError(_(
                            "Attach %(head)s's signed approval to the loan first: HR records it for him.",
                            head=head.name))
                    continue
                raise UserError(_(
                    "No General Manager is set for %(dept)s, so this step "
                    "cannot be approved. Ask HR to set the department's "
                    "General Manager.", dept=dept))
            if self.env.user not in signers:
                raise UserError(_(
                    "Only %(who)s can act at the GM step of this request for the "
                    "General Manager of %(dept)s.",
                    who=', '.join(signers.mapped('name')), dept=dept))

    # ==================================================================
    # Employee self-service (own request, before the first approval)
    # ==================================================================

    @api.model
    def _is_plain_deduction_user(self):
        """True when the current user holds no deduction *scope* group.

        Such a user reaches ksw.deduction only through the self-service
        record rule, so the guards below are the whole of their write /
        unlink authorisation. Everybody else (officer, supervisor,
        approver, accounting, assistant, Loan Modification holder) keeps
        the rights their own rules already grant.
        """
        if self.env.su:
            return False
        user = self.env.user
        return not any(
            user.has_group(xmlid) for xmlid in PRIVILEGED_DEDUCTION_GROUPS
        )

    def _is_own_request_before_approval(self):
        """The self-service window: my own loan request, on which no
        approver has acted yet.

        A loan stays ``state == 'draft'`` for the entire DM → HR → Acc →
        GM chain, so ``approval_state`` — not ``state`` — is what says
        whether anybody has signed. 'pending_dm' means submitted and
        waiting for the first signature, which still counts as "no
        approval happened".

        Scoped to loans on purpose: they are the only deduction an
        employee raises. Penalties and advances belong to the accounting
        data-entry team, and a draft penalty must never be editable by
        the employee it is aimed at.
        """
        self.ensure_one()
        return bool(
            self.is_loan
            and self.state == 'draft'
            and self.approval_state in (False, 'pending_dm')
            and self._employee_user_id() == self.env.uid
        )

    @api.depends_context('uid')
    @api.depends('is_loan', 'state', 'approval_state', 'employee_id.user_id')
    def _compute_x_can_employee_edit(self):
        is_plain = self._is_plain_deduction_user()
        for rec in self:
            rec.x_can_employee_edit = (
                is_plain and rec._is_own_request_before_approval()
            )

    def _check_employee_self_write(self, vals):
        """Server-side half of the self-service edit window.

        The record rule already decides WHICH records a plain employee
        may write; this decides WHAT they may set on them, and raises an
        explanatory UserError instead of the ORM's bare AccessError
        (Odoo 19 Pitfalls #12). Without the field whitelist, write access
        on their own draft loan would let an employee push
        ``approval_state`` straight to 'pending_gm' over RPC and skip
        three approvers (Pitfalls #15).
        """
        if not self._is_plain_deduction_user():
            return
        if self.env.context.get('ksw_workflow') is WORKFLOW_STEP:
            # His own Submit button, which checked him already.
            return
        business_vals = set(vals) - MAIL_BOOKKEEPING_FIELDS
        if not business_vals:
            return
        forbidden = sorted(business_vals - SELF_SERVICE_WRITABLE_FIELDS)
        if forbidden:
            raise UserError(_(
                "You may only change the amount, installments, start "
                "month, reason, description and attachments of your own "
                "loan request. Not allowed here: %(fields)s.",
                fields=', '.join(forbidden),
            ))
        for rec in self:
            if not rec._is_own_request_before_approval():
                raise UserError(_(
                    "%(name)s can no longer be edited. A request can only "
                    "be changed by the employee who raised it, and only "
                    "while it is still waiting for the first approval.",
                    name=rec.name or '',
                ))

    def _check_employee_self_unlink(self):
        """Same window, for deletion. Returns the records the current
        user is deleting purely as their own requester, so ``unlink()``
        can skip the Loan Modification privilege check for them."""
        if not self._is_plain_deduction_user():
            return self.browse()
        for rec in self:
            if not rec._is_own_request_before_approval():
                raise UserError(_(
                    "%(name)s can no longer be deleted. You may delete "
                    "your own request only while it is still waiting for "
                    "the first approval — afterwards use Cancel, which "
                    "keeps a trace of the request.",
                    name=rec.name or '',
                ))
        return self

    def action_create_new_penalty(self):
        """Open the deductions form pre-filled for a new penalty record
        on the same employee. Used by HR from the Decision Support tab
        to log a pending penalty before ticking the confirmation."""
        self.ensure_one()
        penalty_type = self.env.ref(
            'KSW_deduction.type_internal_penalty',
            raise_if_not_found=False)
        ctx = {
            'default_employee_id': self.employee_id.id,
        }
        if penalty_type:
            ctx['default_type_id'] = penalty_type.id
        return {
            'name': _('New Penalty for %s') % (self.employee_id.name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'ksw.deduction',
            'view_mode': 'form',
            'target': 'current',
            'context': ctx,
        }


    # ==================================================================
    # Installment generation
    # ==================================================================

    def _activate_and_generate_lines(self):
        self.ensure_one()
        if self.line_ids:
            # Already generated (shouldn't happen normally)
            self.line_ids.unlink()
        self._generate_installment_lines()
        # `x_charge_date` is the debit date on the Statement of Account.
        # This is the one place both loans (via disbursement confirmation)
        # and non-loans (via action_submit) go active, so stamping here
        # covers every route without a second guess.
        self.write({
            'state': 'active',
            'x_charge_date': fields.Date.context_today(self),
            'x_writeoff_date': False,
        })
        self._refresh_draft_payslips()

    def _refresh_draft_payslips(self):
        """Pull a newly activated deduction into any DRAFT payslip that
        could already have collected it.

        `_inject_ksw_deduction_inputs` only runs inside `compute_sheet()`,
        and a payslip batch is normally computed once — at generation. A
        deduction activated after that moment therefore stays invisible
        until something recomputes the slip, and the one thing that always
        does is `action_payslip_done()`, i.e. **confirmation** — which in
        this shop happens *after* the bank file has been exported and paid.

        Batch 250 (August 2026) lost 2,550 SAR exactly that way: three loans
        disbursement-confirmed 12 minutes after the batch was generated
        surfaced on the payslips only when the batch was confirmed, a day
        after the transfer had gone out. The installments were then marked
        collected against money that had never been withheld. See CLAUDE.md
        pitfall #120.

        Recomputing here closes that window: the installment lands in the
        draft batch immediately, so whatever is exported already carries it.
        Only `draft` payslips are touched — a `done` payslip has been paid
        and is never restated by a later deduction (that is a Payslip
        Revision decision), and `compute_sheet()` skips done slips anyway.
        """
        self.ensure_one()
        pending = self.line_ids.filtered(lambda l: l.state == 'pending')
        if not pending or not self.employee_id:
            return
        # A pending installment has no lower period bound in
        # `_ksw_pending_lines_domain` — any payslip ending on or after its
        # own period can collect it, so that is the window to refresh.
        earliest = min(date(l.year, l.month, 1) for l in pending)
        slips = self.env['hr.payslip'].sudo().search([
            ('employee_id', '=', self.employee_id.id),
            ('state', '=', 'draft'),
            ('date_to', '>=', earliest),
            # A revision restates a period that was already paid; the
            # installments it reproduces are frozen (`KSW_DEDP_`, see
            # `_revision_frozen_deduction_inputs`). Leave it alone.
            ('x_is_revision', '=', False),
        ])
        if not slips:
            return

        touched = self.env['hr.payslip'].sudo()
        for slip in slips:
            # A slip that was never computed has no NET to have exported, so
            # it is refreshed silently — there is nothing to warn about.
            was_computed = bool(slip.line_ids)
            net_before = slip._ksw_net_amount()
            try:
                # One savepoint per slip: a payslip that cannot be recomputed
                # (stale data, a blocking guard) must not abort the
                # disbursement that triggered this.
                with self.env.cr.savepoint():
                    slip.compute_sheet()
            except Exception:  # noqa: BLE001 - logged, never fatal here
                # A savepoint rollback does not clear the ORM cache, so drop
                # it before touching anything else.
                self.env.invalidate_all()
                _logger.exception(
                    'KSW_deduction: could not refresh draft payslip %s after '
                    'activating deduction %s', slip.number or slip.id, self.name)
                continue
            if was_computed and float_compare(
                    slip._ksw_net_amount(), net_before, precision_digits=2) != 0:
                touched |= slip
                slip.sudo().message_post(body=Markup(
                    '<strong>&#8635; Recomputed &mdash; %(ded)s was activated'
                    '</strong><br/>'
                    'This payslip is still a draft, so the new installment(s) '
                    'were pulled in now rather than at confirmation.<br/>'
                    '<b>NET:</b> %(before).2f &rarr; %(after).2f SAR<br/>'
                    '<b>Re-export the bank file</b> if it was already '
                    'generated for this batch.'
                ) % {
                    'ded': self.name,
                    'before': net_before,
                    'after': slip._ksw_net_amount(),
                }, subtype_xmlid='mail.mt_note')

        for run in touched.mapped('payslip_run_id'):
            run_slips = touched.filtered(lambda s: s.payslip_run_id == run)
            run.sudo().message_post(body=Markup(
                '<strong>&#9888; A deduction was activated after this batch '
                'was generated</strong><br/>'
                '<b>%(ded)s</b> (%(emp)s) was activated today and has been '
                'pulled into %(n)d draft payslip(s) in this batch: %(slips)s.'
                '<br/><b>If a bank file has already been exported for this '
                'batch, export it again</b> &mdash; the figures have changed.'
            ) % {
                'ded': self.name,
                'emp': self.employee_id.name,
                'n': len(run_slips),
                # `number` is only stamped at confirmation — a draft slip
                # falls back to the employee it belongs to.
                'slips': ', '.join(
                    s.number or s.employee_id.name or str(s.id)
                    for s in run_slips),
            }, subtype_xmlid='mail.mt_note')

    def _generate_installment_lines(self):
        """Create one ksw.deduction.line per month starting from start_month.

        `plan_amounts`: equal parts with the residue in the last line, or the
        monthly amount with the remainder in the last line. The sum equals
        the total exactly either way.
        """
        self.ensure_one()
        if not self.start_month or self.installments < 1:
            return
        lines = []
        start = self.start_month.replace(day=1)
        for i, line_amount in enumerate(self._ksw_plan_amounts()):
            period = start + relativedelta(months=i)
            lines.append((0, 0, {
                'sequence': i + 1,
                'year': period.year,
                'month': period.month,
                'amount': line_amount,
            }))
        # `_ksw_auto_generating` tells `ksw.deduction.line.create()`
        # that these are schedule lines, not manual entries — so it
        # skips the manual-entry guards (privilege check, forced
        # is_manual/state=paid stamping, audit post).
        # The token itself, not True: a client can send True.
        self.with_context(_ksw_auto_generating=WORKFLOW_STEP).write(
            {'line_ids': lines})

    # ==================================================================
    # Mark lines paid / unpaid (called by hr.payslip state transitions)
    # ==================================================================

    def _settle_payslip_lines(self, lines, alloc, payslip):
        """Reconcile installment lines with what `payslip` collected.

        `alloc` maps line id -> amount actually deducted (already capped
        by `hr.payslip._ksw_apply_deduction_priority`). Per line:
          • collected == full  → mark paid;
          • collected == 0      → leave pending (rolls forward next month);
          • 0 < collected < full → split: pay the collected part, forward
            the remainder as a new pending line that points back at the
            origin (so a payslip reset can merge it back).
        """
        # When the money actually left the employee's pay — the date the
        # Statement of Account credits: the day the payslip is confirmed,
        # which this shop does only after the transfer has gone out.
        #
        # Not the period end (`payslip.date_to`), which is what this used
        # to stamp. A deduction activated after its first installment's
        # month closed — a loan disbursed on 10 Sep whose August
        # installment is collected afterwards — then showed the collection
        # on 31 Aug, BEFORE its own charge on 10 Sep. And a slip confirmed
        # before its period closes would be dated in the future, which
        # `_split_movements` silently drops from today's statement.
        settled_on = fields.Date.context_today(self)
        for ded in lines.mapped('deduction_id'):
            cur = ded.currency_id
            commands = []
            for line in lines.filtered(lambda l: l.deduction_id == ded):
                collected = cur.round(alloc.get(line.id, 0.0))
                original = line.amount
                if cur.is_zero(collected):
                    continue  # nothing collected; stays pending
                if cur.compare_amounts(collected, original) >= 0:
                    commands.append((1, line.id, {
                        'state': 'paid',
                        'payslip_id': payslip.id,
                        'x_settlement_date': settled_on,
                    }))
                else:
                    remainder = cur.round(original - collected)
                    commands.append((1, line.id, {
                        'amount': collected,
                        'state': 'paid',
                        'payslip_id': payslip.id,
                        'x_settlement_date': settled_on,
                    }))
                    commands.append((0, 0, {
                        'sequence': line.sequence,
                        'year': line.year,
                        'month': line.month,
                        'amount': remainder,
                        'state': 'pending',
                        'split_origin_id': line.id,
                        'forwarded_from_payslip_id': payslip.id,
                    }))
            if commands:
                ded.sudo().write({'line_ids': commands})
            ded._complete_if_fully_paid()

    def _complete_if_fully_paid(self):
        """Complete every active deduction whose installments are all paid.

        The one rule for every collection route: payslip, manual payment and
        commission (``ksw.pay.run.line._apply_loan_offset``). The commission
        route never called it, so 61 fully-paid deductions stayed Active on
        KSWCO (PE00289, Dec 2026). The routes that give an installment back
        reactivate (``_unmark_lines_paid``, ``_unwind_loan_offset``).

        A 0.00 pending row owes nothing and is removed on completion
        (KSWCO LO00066 / LO00068: July leftovers kept fully paid loans
        Active).
        """
        for ded in self.sudo():
            if ded.state != 'active' or not ded.line_ids:
                continue
            empty = ded.line_ids.filtered(
                lambda l: l.state == 'pending' and round(l.amount, 2) == 0)
            owed = ded.line_ids - empty
            if owed and all(l.state == 'paid' for l in owed):
                empty.with_context(_skip_installment_total_check=True).unlink()
                ded.write({'state': 'completed'})
                ded.message_post(
                    body=Markup('<strong>🏁 Completed</strong> — all '
                                'installments paid.'),
                    subtype_xmlid='mail.mt_note',
                )

    def _unmark_lines_paid(self, payslip):
        """Reverse `_settle_payslip_lines` when a payslip is reset.

        Reverts the lines this payslip paid back to pending and merges any
        split remainder it created back into its origin line, so a
        draft → done → draft cycle leaves the schedule unchanged.
        """
        Line = self.env['ksw.deduction.line'].sudo()
        paid = Line.search([
            ('payslip_id', '=', payslip.id), ('state', '=', 'paid')])
        remainders = Line.search([
            ('forwarded_from_payslip_id', '=', payslip.id)])
        deductions = paid.mapped('deduction_id') | remainders.mapped(
            'deduction_id')
        if not deductions:
            return
        # Reopen auto-completed deductions first.
        deductions.filtered(lambda d: d.state == 'completed').sudo().write(
            {'state': 'active'})
        # Phase A: revert paid lines (state/payslip only — not an edit key,
        # so the per-line write guard is not triggered).
        if paid:
            paid.write({
                'state': 'pending',
                'payslip_id': False,
                'x_settlement_date': False,
            })
        # Phase B: merge each split remainder back into its (now pending)
        # origin line and delete the remainder. Batched per deduction so
        # the total-consistency check validates once on the final state.
        for ded in deductions:
            ded_rem = remainders.filtered(lambda l: l.deduction_id == ded)
            if not ded_rem:
                continue
            cur = ded.currency_id
            merged = {}
            commands = []
            for rem in ded_rem:
                origin = rem.split_origin_id
                if origin and origin.exists():
                    merged[origin.id] = cur.round(
                        merged.get(origin.id, origin.amount) + rem.amount)
                commands.append((2, rem.id, 0))
            for lid, amt in merged.items():
                commands.append((1, lid, {'amount': amt}))
            ded.sudo().write({'line_ids': commands})


