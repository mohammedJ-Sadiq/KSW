"""KSW Pay Sub-Batch — some employees' month, handed over ahead of the rest.

A department's month is one handover (``ksw.pay.submission``), and handing it
over freezes every batch in it. That is right at the end of the month and
wrong in the middle of it: an employee leaving on vacation on the 12th needs
what he has earned so far approved *now* — the vacation settlement only pays
entries the General Manager has approved — while the supervisor keeps typing
for everybody else.

A sub-batch is that early handover. It names employees, not rows: it takes
every draft entry those employees have in the department's batches for the
month (overtime, meals, Fridays — all of it), and anything typed for them
while the sub-batch is still open joins it. It has its own lock, separate
from the batches it cuts across:

* submitting it locks **only its rows** — the batches stay open;
* the GM approves it, or returns some of its employees and approves the
  rest (``ksw.pay.gm.review.wizard``);
* approved rows are frozen, and a batch holding them cannot be deleted;
* the GM may reopen an approved row until it is paid — on a vacation
  payslip, or in a month marked Paid — and never after.

It is still part of the department's month: the approved rows are paid by
the month's register (or by the vacation payslip, which the register then
skips), and when the supervisor finally submits the department, he is asked
whether he means the whole of it or only his open sub-batches.
"""
import calendar

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .ksw_commission_lock import (
    HANDED_STATES, LOCKING_STATES, check_period_unlocked, check_workflow_fields,
    pay_step_methods)

SUB_BATCH_STATES = [
    ('draft', 'Being Prepared'),
    ('checking', 'With Accounting'),
    ('submitted', 'Submitted to GM'),
    ('returned', 'Back with Supervisor'),
    ('approved', 'Approved'),
]

#: A sub-batch in one of these still owns its employees: a second one for
#: the same person would split his rows between two handovers.
OPEN_STATES = ('draft', 'returned') + HANDED_STATES


class KswPaySubBatch(models.Model):
    _name = 'ksw.pay.sub.batch'
    _WORKFLOW_FIELDS = frozenset({
        'state', 'submitted_by', 'submitted_date', 'approved_by', 'approved_date',
        # Whose decision it is: they follow the department's month.
        'gm_id', 'run_id', 'period', 'department_id'})
    #: What it was made for; chosen when it is created, never moved.
    _SCOPE_FIELDS = frozenset({'submission_id', 'batch_id'})
    _description = 'Commission Sub-Batch'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'period desc, id desc'

    name = fields.Char(readonly=True, default='New', copy=False)
    submission_id = fields.Many2one(
        'ksw.pay.submission', string='Department Month', required=True,
        ondelete='restrict', index=True, readonly=True,
    )
    run_id = fields.Many2one(
        related='submission_id.run_id', store=True, readonly=True)
    period = fields.Date(
        related='submission_id.period', store=True, readonly=True, index=True)
    department_id = fields.Many2one(
        related='submission_id.department_id', store=True, readonly=True)
    # Stored: the GM's record rule filters on it.
    gm_id = fields.Many2one(
        related='submission_id.gm_id', store=True, readonly=True,
        string='General Manager')
    currency_id = fields.Many2one(
        related='submission_id.currency_id', readonly=True)

    # Empty on every sub-batch made since Oct 2026: one sub-batch is one
    # department, days and reason, across every component (Hafiz's Friday
    # Work, Location Allowance and Other are one handover, not three). Set
    # only on the per-component sub-batches of 19.0.4.26.0 – 4.38.0, which
    # keep drawing from that one batch.
    batch_id = fields.Many2one(
        'ksw.pay.batch', string='Component', readonly=True,
        index=True, ondelete='restrict')
    component_id = fields.Many2one(
        related='batch_id.component_id', store=True, readonly=True,
        string='Pay Component')
    employee_ids = fields.Many2many(
        'hr.employee', 'ksw_pay_sub_batch_employee_rel', 'sub_batch_id',
        'employee_id', string='Employees',
        domain="[('id', 'in', allowed_employee_ids)]",
    )
    # Whoever has a draft row in this department's month — the only people
    # there is anything to hand over for. compute_sudo for the reason the
    # batch's own picker has it (Odoo 19 Pitfalls #34).
    allowed_employee_ids = fields.Many2many(
        'hr.employee', compute='_compute_allowed_employees',
        compute_sudo=True)
    # For the GM and the accountant: his hr.employee rule covers his
    # departments, not a supervisor's reporting chain in another one, so a
    # plain many2many of employees could fail to render for him.
    employee_names = fields.Char(
        compute='_compute_employee_names', compute_sudo=True,
        string='Employees ')
    entry_ids = fields.One2many(
        'ksw.pay.entry', 'x_sub_batch_id', string='Entries', readonly=True)
    # The days this handover is about. A row with a day of its own — an
    # overtime date, the days an imported trip figure covers — comes into
    # the sub-batch only when it falls inside; the Driver Trips import run
    # from here fetches exactly these days. A monthly allowance has no day
    # and comes with its employee regardless.
    date_from = fields.Date(
        string='From', copy=False, tracking=True,
        help='First day this sub-batch covers. Defaults to the 1st of the '
             'month.')
    date_to = fields.Date(
        string='To', copy=False, tracking=True,
        help='Last day this sub-batch covers. Defaults to today, or the '
             'end of the month for a month already over.')
    # A returned Driver Trips sub-batch cannot be corrected by hand (the
    # component is import-only): re-importing its drivers for its days is
    # the correction.
    x_can_reimport = fields.Boolean(compute='_compute_permissions')
    x_overlap_count = fields.Integer(
        compute='_compute_totals', string='Overlapping Rows')
    note = fields.Text(
        string='Why Early',
        help='Why these employees cannot wait for the rest of the month — '
             'a vacation from the 12th, a resignation, ...')

    state = fields.Selection(
        SUB_BATCH_STATES, default='draft', required=True, copy=False,
        tracking=True, readonly=True)
    submitted_by = fields.Many2one('res.users', readonly=True, copy=False)
    submitted_date = fields.Datetime(readonly=True, copy=False)
    approved_by = fields.Many2one('res.users', readonly=True, copy=False)
    approved_date = fields.Datetime(readonly=True, copy=False)
    return_reason = fields.Text(readonly=True, copy=False)

    entry_count = fields.Integer(compute='_compute_totals')
    pending_count = fields.Integer(compute='_compute_totals')
    approved_count = fields.Integer(compute='_compute_totals')
    total_amount = fields.Monetary(compute='_compute_totals')

    x_can_edit = fields.Boolean(compute='_compute_permissions')
    # Whoever made it, or a system administrator — while it is still being
    # prepared or has come back (Nov 2026: SUB00016 made to the 24th for a
    # driver leaving on the 19th, and nobody could correct it).
    x_can_edit_dates = fields.Boolean(compute='_compute_permissions')
    x_can_submit = fields.Boolean(compute='_compute_permissions')
    x_can_review = fields.Boolean(compute='_compute_permissions')
    # The system administrator's read-only look at the GM's review.
    x_can_view_review = fields.Boolean(compute='_compute_permissions')
    x_can_reopen = fields.Boolean(compute='_compute_permissions')
    # Pulled back from Accounting or the GM before either has decided, to
    # add what was missing (KSWCO SUB00021, Dec 2026: the driver's trips).
    # The supervisor's and his assistant's: withdrawing sends nothing on.
    x_can_take_back = fields.Boolean(compute='_compute_permissions')
    # The Manager Assistant prepares a sub-batch; his supervisor sends it.
    # The stamp is "ready for the supervisor": it puts the sub-batch on the
    # supervisor's Home until he submits it.
    x_prepared_by = fields.Many2one(
        'res.users', string='Prepared By', readonly=True, copy=False)
    x_prepared_date = fields.Datetime(
        string='Prepared On', readonly=True, copy=False)
    x_can_submit_for_review = fields.Boolean(
        compute='_compute_permissions')
    x_hand_over_user_id = fields.Many2one(
        'res.users', compute='_compute_permissions', string='Sends It On')
    # Accounting's check, before the GM (Nov 2026).
    acc_pending_count = fields.Integer(
        compute='_compute_totals', string='Entries with Accounting')
    x_can_acc_check = fields.Boolean(compute='_compute_permissions')
    x_is_pending_my_action = fields.Boolean(
        compute='_compute_permissions', search='_search_is_pending_my_action',
        string='Waiting for Me')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.depends('submission_id', 'batch_id')
    def _compute_allowed_employees(self):
        Entry = self.env['ksw.pay.entry']
        for rec in self:
            rec.allowed_employee_ids = Entry.search(
                rec._row_domain() + [('state', '=', 'draft')]
            ).employee_id if rec.submission_id else False

    def _row_domain(self):
        """The rows this sub-batch draws from: its component batch, or —
        for a sub-batch from before it had one — the whole month."""
        self.ensure_one()
        if self.batch_id:
            return [('batch_id', '=', self.batch_id.id)]
        return [('batch_id.submission_id', '=', self.submission_id.id)]

    @api.depends('employee_ids')
    def _compute_employee_names(self):
        for rec in self:
            rec.employee_names = ', '.join(rec.employee_ids.mapped('name'))

    @api.depends('entry_ids.state', 'entry_ids.amount',
                 'entry_ids.x_acc_checked_by')
    def _compute_totals(self):
        for rec in self:
            entries = rec.sudo().entry_ids
            rec.entry_count = len(entries)
            # pending_count is the GM's: rows Accounting has checked.
            rec.pending_count = len(entries.filtered(
                lambda e: e.state == 'submitted' and e.x_acc_checked_by))
            rec.acc_pending_count = len(entries.filtered(
                lambda e: e.state == 'submitted' and not e.x_acc_checked_by))
            rec.approved_count = len(
                entries.filtered(lambda e: e.state == 'approved'))
            rec.total_amount = sum(entries.mapped('amount'))
            rec.x_overlap_count = len(
                entries.filtered(lambda e: e.x_overlap_note))

    @api.depends_context('uid')
    @api.depends('state', 'gm_id', 'run_id.state', 'entry_ids.state',
                 'entry_ids.x_acc_checked_by', 'submitted_date', 'create_uid',
                 'x_prepared_date', 'submission_id.state')
    def _compute_permissions(self):
        user = self.env.user
        is_supervisor = user.has_group(
            'KSW_commissions.group_commission_supervisor')
        is_admin = user.has_group('base.group_system')
        signs_for = user._ksw_signs_for_ids()
        for rec in self:
            month_open = rec.run_id.state not in LOCKING_STATES
            is_my_gm = bool(rec.gm_id) and rec.gm_id.id in signs_for
            open_ = rec.state in ('draft', 'returned')
            signs = rec.submission_id._may_hand_over(user)
            rec.x_hand_over_user_id = \
                rec.sudo().department_id.manager_id.user_id
            rec.x_can_edit = is_supervisor and month_open and open_
            rec.x_can_submit = rec.x_can_edit and signs
            rec.x_can_submit_for_review = rec.x_can_edit and not signs \
                and rec.state == 'draft' and not rec.x_prepared_date
            rec.x_can_take_back = is_supervisor and month_open \
                and rec._take_back_blocker() is None \
                and rec._is_preparer(user)
            rec.x_can_edit_dates = month_open and open_ and (
                is_admin or rec.sudo().create_uid == user)
            rec.x_can_review = is_my_gm and month_open and bool(
                rec.pending_count)
            rec.x_can_view_review = is_admin and not is_my_gm \
                and month_open and bool(rec.pending_count)
            rec.x_can_reopen = is_my_gm and month_open and bool(
                rec.approved_count)
            rec.x_can_reimport = rec.x_can_edit and rec.state == 'returned' \
                and bool(rec._importer_batches())
            rec.x_can_acc_check = month_open \
                and rec._is_accounting_pending_for(user)
            rec.x_is_pending_my_action = rec._is_pending_for(user)

    def _is_accounting_pending_for(self, user):
        """Rows handed over here wait on ``user``'s check as one of the
        department's accountants. Identity reads, so sudo()."""
        self.ensure_one()
        rec = self.sudo()
        return bool(rec.acc_pending_count and rec.submitted_date) \
            and user in rec.submission_id._accountant_users()

    def _is_pending_for(self, user):
        """A step here waits on ``user``: his check, his decision as the
        department's General Manager on the rows Accounting checked, or —
        as the supervisor — sending on what his assistant prepared."""
        self.ensure_one()
        rec = self.sudo()
        if rec.run_id.state in LOCKING_STATES:
            return False
        return bool(rec.pending_count and rec.gm_id.id in user._ksw_signs_for_ids()) \
            or rec._is_accounting_pending_for(user) \
            or rec._is_send_on_pending_for(user)

    def _is_send_on_pending_for(self, user):
        """Prepared by the assistant, waiting on his supervisor's Submit."""
        self.ensure_one()
        rec = self.sudo()
        return rec.state == 'draft' and bool(rec.x_prepared_date) \
            and bool(rec.entry_ids.filtered(lambda e: e.state == 'draft')) \
            and rec.department_id.manager_id.user_id == user

    def _is_preparer(self, user):
        """The department's supervisor or his Manager Assistant: the two
        people who prepare its handovers (an officer for any department)."""
        self.ensure_one()
        if user.has_group('KSW_commissions.group_commission_officer'):
            return True
        manager = self.sudo().department_id.manager_id.user_id
        return bool(manager) and (
            manager == user or manager.id in user._ksw_assisted_manager_ids())

    def _take_back_blocker(self):
        """Why this sub-batch cannot be taken back, or None.

        Only before anyone has decided: every row it handed over still waits
        on Accounting or the GM. A row the GM approved is his to return."""
        self.ensure_one()
        rec = self.sudo()
        if rec.state not in HANDED_STATES:
            return _("%(name)s is not with Accounting or the General "
                     "Manager.", name=rec.name)
        if rec.submission_id.state in HANDED_STATES + ('approved',):
            return _("%(scope)s has been handed over as a whole; take the "
                     "department back instead.",
                     scope=rec.submission_id.display_name)
        if rec.entry_ids.filtered(lambda e: e.state == 'approved'):
            return _("The General Manager has already approved part of "
                     "%(name)s. Ask him to return the rows to correct.",
                     name=rec.name)
        return None

    def _pending_domain(self):
        """Sub-batches with a step waiting on the current user."""
        user = self.env.user
        candidates = self.env['ksw.pay.entry'].sudo().search([
            ('state', '=', 'submitted'),
            ('x_sub_batch_id', '!=', False)]).x_sub_batch_id
        candidates |= self.sudo().search([
            ('state', '=', 'draft'), ('x_prepared_date', '!=', False)])
        return [('id', 'in', candidates.filtered(
            lambda r: r._is_pending_for(user)).ids)]

    def _search_is_pending_my_action(self, operator, value):
        # Odoo 19 hands '=' / '!=' over as 'in' / 'not in' (gotcha #24).
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if positive else [('id', 'not in', domain[0][2])]

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        check_workflow_fields(self, vals_list, self._WORKFLOW_FIELDS, create=True)
        Seq = self.env['ir.sequence']
        employees = []
        for vals in vals_list:
            if not vals.get('name') or vals['name'] == 'New':
                vals['name'] = Seq.next_by_code('ksw.pay.sub.batch') or 'New'
            employees.append(vals.pop('employee_ids', None))
            if vals.get('batch_id'):
                batch = self.env['ksw.pay.batch'].sudo().browse(
                    vals['batch_id'])
                if not batch.submission_id:
                    batch._ensure_submission()
                vals.setdefault('submission_id', batch.submission_id.id)
            if not vals.get('submission_id'):
                raise UserError(_(
                    "A sub-batch belongs to a department's month: press "
                    "Submit to GM on it, or Send Early… on one of its "
                    "components."))
            self._default_range(vals)
        records = super().create(vals_list)
        for rec, commands in zip(records, employees):
            rec._check_can_prepare(_("Creating a sub-batch"))
            if commands:
                rec._write_employees(commands)
        records._collect_entries()
        return records

    def write(self, vals):
        check_workflow_fields(self, [vals], self._WORKFLOW_FIELDS | self._SCOPE_FIELDS)
        if self.env.context.get('ksw_sub_batch_employees'):
            return super().write(vals)
        commands = vals.pop('employee_ids', None)
        range_changed = bool({'date_from', 'date_to'} & set(vals))
        if range_changed and not self.env.su:
            for rec in self:
                rec._check_can_change_dates()
        res = super().write(vals) if vals else True
        if commands is not None:
            for rec in self:
                if not self.env.su:
                    rec._check_can_prepare(_("Changing its employees"))
                rec._write_employees(commands)
        if commands is not None or range_changed:
            self._collect_entries()
        if range_changed:
            self._refresh_trips_for_days()
        return res

    def _check_can_change_dates(self):
        """Its creator or a system administrator, while it is open."""
        self.ensure_one()
        what = _("Changing its dates")
        user = self.env.user
        if not (user.has_group('base.group_system')
                or self.sudo().create_uid == user):
            raise UserError(_(
                "Only %(who)s, who made %(name)s, or a system administrator "
                "can change its dates.",
                who=self.sudo().create_uid.name, name=self.name))
        self._check_can_prepare(what)

    def _refresh_trips_for_days(self):
        """Imported trips cover exactly the days they were fetched for: new
        days mean fetching the sub-batch's drivers again, or its trips row
        keeps the old days (and falls out of it on a shorter range)."""
        for rec in self:
            if rec.state not in ('draft', 'returned') \
                    or not rec._importer_batches():
                continue
            skipped = rec._import_trips(rec.sudo().employee_ids)
            rec._collect_entries()
            if skipped:
                rec.sudo().message_post(
                    body=Markup('%(t)s<br/>%(lines)s') % {
                        't': _('Days changed; trips not imported again:'),
                        'lines': Markup('<br/>').join(skipped)},
                    subtype_xmlid='mail.mt_note')

    @api.model
    def _default_range(self, vals):
        """1st of the month to today — or to the month's end when today
        is not in it. Filled server-side so a sub-batch made over RPC or by
        a script is never without days."""
        if vals.get('date_from') and vals.get('date_to'):
            return
        submission = self.env['ksw.pay.submission'].sudo().browse(
            vals.get('submission_id'))
        if not submission.period:
            return
        start = submission.period.replace(day=1)
        end = start.replace(
            day=calendar.monthrange(start.year, start.month)[1])
        today = fields.Date.context_today(self)
        vals.setdefault('date_from', start)
        vals.setdefault('date_to', today if start <= today <= end else end)

    @api.onchange('submission_id')
    def _onchange_submission_range(self):
        if self.submission_id and not (self.date_from and self.date_to):
            vals = {'submission_id': self.submission_id.id}
            self._default_range(vals)
            self.date_from = vals.get('date_from')
            self.date_to = vals.get('date_to')

    @api.constrains('date_from', 'date_to', 'period')
    def _check_range(self):
        for rec in self:
            if not rec.period:
                continue
            if not (rec.date_from and rec.date_to):
                raise ValidationError(_(
                    "%(name)s needs the days it covers (From and To).",
                    name=rec.name))
            start = rec.period.replace(day=1)
            end = start.replace(
                day=calendar.monthrange(start.year, start.month)[1])
            if not (start <= rec.date_from <= rec.date_to <= end):
                raise ValidationError(_(
                    "The days of %(name)s must run forward and stay inside "
                    "%(month)s.", name=rec.name,
                    month=start.strftime('%B %Y')))

    def _write_employees(self, commands):
        """Set the employees through sudo(), after the caller's authority
        was checked (_check_can_prepare) and the choice is proven to be his.

        Writing a many2many checks read access on hr.employee, which a
        supervisor has only through KSW_base_security's subordinate group —
        and has not at all without it (Odoo 19 Pitfalls #34). Whether he may
        name these people is this module's question, answered below: only
        someone with a row in this department's month.
        """
        self.ensure_one()
        self.sudo().with_context(ksw_sub_batch_employees=True).write(
            {'employee_ids': commands})
        known = self.env['ksw.pay.entry'].sudo().search(
            self._row_domain()).employee_id
        stray = self.sudo().employee_ids - known
        if stray:
            raise UserError(_(
                "%(who)s has no entry in %(scope)s, so there is nothing to "
                "hand over for them.",
                who=', '.join(stray.mapped('name')),
                scope=self.batch_id.display_name
                or self.submission_id.display_name))

    def unlink(self):
        for rec in self:
            if rec.state != 'draft' or rec.sudo().entry_ids.filtered(
                    lambda e: e.state != 'draft'):
                raise UserError(_(
                    "%(name)s has been handed to the General Manager and "
                    "cannot be deleted.", name=rec.name))
        return super().unlink()

    @api.constrains('employee_ids', 'submission_id', 'state')
    def _check_one_open_per_employee(self):
        """An employee's open rows belong to one handover at a time."""
        for rec in self:
            if rec.state not in OPEN_STATES:
                continue
            # A department-wide sub-batch takes every component, so it clashes
            # with any open one; an older per-component one only with its own
            # batch's and the department-wide ones.
            domain = [
                ('id', '!=', rec.id),
                ('submission_id', '=', rec.submission_id.id),
                ('state', 'in', OPEN_STATES),
                ('employee_ids', 'in', rec.employee_ids.ids),
            ]
            if rec.batch_id:
                domain.append(('batch_id', 'in', [rec.batch_id.id, False]))
            clash = self.sudo().search(domain, limit=1)
            if clash:
                who = rec.employee_ids & clash.employee_ids
                raise ValidationError(_(
                    "%(who)s is already in %(other)s, which is still open. "
                    "Add the rows there, or wait until it is approved.",
                    who=', '.join(who.sudo().mapped('name')),
                    other=clash.name))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _check_can_prepare(self, what):
        """The supervisor's side: his department, an open month, and a
        department that has not been handed over as a whole already."""
        self.ensure_one()
        self.submission_id._check_mine()
        self._check_month_open(what)
        check_period_unlocked(self.env, self.period, what,
                              gm=self.submission_id.sudo().run_id.gm_id)
        if self.submission_id.state in HANDED_STATES + ('approved',):
            raise UserError(_(
                "%(scope)s has already been handed to the General Manager as "
                "a whole — there is nothing left to send early.",
                scope=self.submission_id.display_name))
        if self.state not in ('draft', 'returned'):
            raise UserError(_(
                "%(name)s has been handed over (%(state)s). %(what)s is not "
                "possible until it is returned.", name=self.name, what=what,
                state=dict(self._fields['state']._description_selection(
                    self.env)).get(self.state)))

    def _check_month_open(self, what):
        """Not GM-exempt, unlike check_period_unlocked: once the month's
        register is built, a row approved or reopened after it is a row the
        bank file silently disagrees with."""
        for rec in self:
            if rec.run_id.state in LOCKING_STATES:
                raise UserError(_(
                    "%(month)s has already been finalised. %(what)s is no "
                    "longer possible — the month has to be reopened first.",
                    month=rec.run_id.display_name, what=what))

    def _check_gm(self):
        """Only this department's own General Manager decides it."""
        if self.env.su:
            return
        for rec in self:
            if not rec.gm_id or rec.gm_id.id not in self.env.user._ksw_signs_for_ids():
                raise UserError(_(
                    "Only %(gm)s, the General Manager of %(scope)s, can act "
                    "on %(name)s.", gm=rec.gm_id.name or _('the department GM'),
                    scope=rec.department_id.name or '', name=rec.name))

    def _importer_batches(self):
        """The imported components (Driver Trips) this sub-batch can fill:
        its own batch, or the department's open importer batches."""
        self.ensure_one()
        if self.batch_id:
            return self.batch_id.filtered('component_id.importer')
        return self.sudo().submission_id.batch_ids.filtered(
            lambda b: b.state == 'draft' and b.component_id.importer)

    def _import_trips(self, drivers):
        """Fetch ``drivers``' trips for this sub-batch's days, component by
        component. An empty BAS answer for one component is reported, not
        raised: it is no reason to refuse the driver's typed rows.
        Returns the messages for whatever could not be imported."""
        self.ensure_one()
        Wizard = self.env['ksw.pay.submit.wizard']
        skipped = []
        for batch in self._importer_batches():
            mine = drivers & Wizard._drivers(batch)
            if not mine:
                continue
            batch = batch.with_env(self.env).with_context(
                ksw_pay_importing=True)
            try:
                with self.env.cr.savepoint():
                    result = batch._import_bas_trips(
                        employees=mine, window=(self.date_from, self.date_to),
                        sub_batch=self)
            except UserError as err:
                skipped.append('%s: %s' % (batch.component_id.name,
                                           err.args[0]))
                continue
            # Inside the days rather than exactly them: days another
            # handover already holds are left out, so a row can be shorter.
            got = batch.sudo().entry_ids.filtered(
                lambda e: e.employee_id in mine and e.state == 'draft'
                and e.x_window_from
                and e._within(self.date_from, self.date_to))
            if not got:
                skipped.append('%s: %s' % (
                    batch.component_id.name,
                    result['params']['message']))
        return skipped

    def _add_employees(self, employees):
        """Put ``employees`` in this sub-batch with everything they have in
        its days: their typed rows, and their trips imported for the days.

        Only people with something to send are added. Returns messages for
        what could not be imported."""
        self.ensure_one()
        self._check_can_prepare(_("Adding employees"))
        if self.state != 'draft':
            raise UserError(_(
                "%(name)s has already been submitted, so nobody can be "
                "added to it. Start a new sub-batch with its own days and "
                "reason.", name=self.name))
        picked = employees.sudo() & self.env['ksw.pay.submit.wizard']._pool(
            self.submission_id, self.date_from, self.date_to)
        if not picked:
            return []
        skipped = self._import_trips(picked)
        has_rows = self.env['ksw.pay.entry'].sudo().search(
            self._row_domain() + [
                ('employee_id', 'in', picked.ids), ('state', '=', 'draft'),
                ('x_sub_batch_id', 'in', [False, self.id]),
            ]).filtered(
            lambda e: e._within(self.date_from, self.date_to)).employee_id
        if has_rows:
            self.write({'employee_ids': [(4, e.id) for e in has_rows]})
        return skipped

    def action_add_employees(self):
        """Add Employees…: the Submit to GM dialog, on this sub-batch."""
        self.ensure_one()
        self._check_can_prepare(_("Adding employees"))
        if self.state != 'draft':
            raise UserError(_(
                "%(name)s has already been submitted, so nobody can be "
                "added to it. Start a new sub-batch with its own days and "
                "reason.", name=self.name))
        return self.env['ksw.pay.submit.wizard']._open_for(
            self.submission_id, sub_batch=self)

    def _collect_entries(self):
        """Tag every draft row of these employees in the department's month,
        and let go of the rows of anyone taken off the list."""
        Entry = self.env['ksw.pay.entry'].sudo()
        for rec in self.sudo():
            if rec.state not in ('draft', 'returned'):
                continue
            rows = Entry.search(rec._row_domain() + [
                ('employee_id', 'in', rec.employee_ids.ids),
                ('state', '=', 'draft'),
                ('x_sub_batch_left_out', '=', False),
                '|', ('x_sub_batch_id', '=', False),
                ('x_sub_batch_id', '=', rec.id),
            ]).filtered(lambda e: e._within(rec.date_from, rec.date_to))
            (rows - rec.entry_ids).write({'x_sub_batch_id': rec.id})
            rec.entry_ids.filtered(
                lambda e: e.state == 'draft' and e not in rows
            ).write({'x_sub_batch_id': False})
        return True

    def _sync_state_from_entries(self):
        """The sub-batch reads what its rows say, once it has been handed
        over; before that it is simply being prepared."""
        for rec in self.sudo():
            handed = rec.submitted_date or rec.submission_id.state not in (
                False, 'draft')
            states = set(rec.entry_ids.mapped('state'))
            if not handed or not states:
                continue
            if 'submitted' in states:
                target = 'checking' if rec.entry_ids.filtered(
                    lambda e: e.state == 'submitted'
                    and not e.x_acc_checked_by) else 'submitted'
            elif 'draft' in states:
                target = 'returned'
            else:
                target = 'approved'
            if target != rec.state:
                rec.write({'state': target})
        return True

    def _gm_partners(self):
        return self.mapped('gm_id').partner_id

    def _supervisor_partners(self):
        users = self.mapped('submitted_by') | self.mapped('create_uid') \
            | self.mapped('submission_id.responsible_id')
        return users.partner_id

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    def action_submit(self):
        """Hand these employees' month so far over: to the department's
        accountants for their check, then to the General Manager.

        Locks only their rows. The batches they sit in stay open, so the
        supervisor keeps recording for everybody else — and for them too:
        anything typed afterwards is a new row, with the rest of the month.
        """
        for rec in self:
            rec._check_can_prepare(_("Submitting it"))
            # Preparing is the assistant's too; sending is the supervisor's.
            rec.submission_id._check_can_hand_over()
            rec._collect_entries()
            rows = rec.sudo().entry_ids.filtered(lambda e: e.state == 'draft')
            if not rows:
                raise UserError(_(
                    "%(name)s has nothing to submit: none of its employees "
                    "has a draft entry in %(scope)s.",
                    name=rec.name, scope=rec.submission_id.display_name))
            # Held rows go along and the register leaves them out — see
            # ksw.pay.batch._check_no_held_entries.
            held = rows._held_for_submit()
            if held:
                rec.sudo().message_post(body=held._held_submit_note(),
                                        subtype_xmlid='mail.mt_note')
            resubmitted = rec.state == 'returned'
            accountants = rec.submission_id._accountant_users()
            if not accountants:
                raise UserError(_(
                    "No Accounting Approver is set for %(scope)s, so nobody "
                    "could check %(name)s before the General Manager. Ask HR "
                    "to set the department's Accounting Approvers.",
                    scope=rec.submission_id.display_name, name=rec.name))
            rows._wf_submit()
            rec.sudo().write({
                'state': 'checking',
                'submitted_by': self.env.uid,
                'submitted_date': fields.Datetime.now(),
                'return_reason': False,
                'x_prepared_by': False,
                'x_prepared_date': False,
            })
            rows._sync_containers()
            rec.sudo().message_post(
                body=Markup(
                    '<strong>%(title)s</strong><br/>'
                    '<b>%(l_dept)s</b> %(dept)s<br/>'
                    '<b>%(l_emp)s</b> %(emp)s<br/>'
                    '<b>%(l_rows)s</b> %(rows)s · <b>%(l_total)s</b> '
                    '%(total).2f<br/>'
                    '<b>%(l_why)s</b> %(why)s'
                ) % {
                    'title': _('🔁 Sub-batch resubmitted') if resubmitted
                    else _('📤 Sub-batch submitted early'),
                    'l_dept': _('Department:'),
                    'dept': rec.submission_id.display_name,
                    'l_emp': _('Employees:'), 'emp': rec.employee_names,
                    'l_rows': _('Entries:'), 'rows': len(rows),
                    'l_total': _('Total:'),
                    'total': sum(rows.mapped('amount')),
                    'l_why': _('Why early:'), 'why': rec.note or '—',
                } + Markup('<br/><i>%s</i>') % _(
                    'With Accounting for checking; it goes on to the '
                    'General Manager once checked.'),
                # Accounting acts on it; a resubmission also tells the GM,
                # who returned it, that it is on its way back to him.
                partner_ids=(accountants.partner_id | (
                    rec._gm_partners() if resubmitted
                    else self.env['res.partner'])).ids,
                subtype_xmlid='mail.mt_comment',
            )
        self.mapped('run_id')._refresh_register()
        return True

    def action_submit_for_review(self):
        """The assistant's Submit: ready for his supervisor to send on."""
        for rec in self:
            rec._check_can_prepare(_("Submitting it for review"))
            if rec.state != 'draft':
                raise UserError(_(
                    "%(name)s is not being prepared.", name=rec.name))
            if not rec.sudo().employee_ids:
                raise UserError(_(
                    "%(name)s has nobody in it yet: press Add Employees….",
                    name=rec.name))
            if rec.x_prepared_date:
                continue
            rec._collect_entries()
            # An empty one would reach the supervisor only to be refused on
            # Submit (KSWCO SUB00021: allowance left out, trips not imported).
            if not rec.sudo().entry_ids.filtered(lambda e: e.state == 'draft'):
                raise UserError(_(
                    "%(name)s has nothing to send yet: none of its employees "
                    "has an entry in its days. Press Import on the Driver "
                    "Trips component, or Put Back what was left out.",
                    name=rec.name))
            supervisor = rec.sudo().department_id.manager_id.user_id
            rec.sudo().write({'x_prepared_by': self.env.uid,
                              'x_prepared_date': fields.Datetime.now()})
            rec.sudo().message_post(
                body=Markup(
                    '<strong>%(title)s</strong><br/>'
                    '<b>%(l_by)s</b> %(user)s<br/>'
                    '<b>%(l_emp)s</b> %(emp)s<br/><i>%(note)s</i>'
                ) % {
                    'title': _('📝 Prepared for the supervisor'),
                    'l_by': _('By:'), 'user': self.env.user.name,
                    'l_emp': _('Employees:'), 'emp': rec.employee_names,
                    'note': _('%(who)s checks it and presses Submit to send '
                              'it to Accounting.',
                              who=supervisor.name or _('The supervisor')),
                },
                partner_ids=supervisor.partner_id.ids,
                subtype_xmlid='mail.mt_comment')
        return True

    def action_take_back(self):
        """Take Back: pull the sub-batch out of Accounting / the GM before
        either has decided, so more can be added (KSWCO SUB00021, Dec 2026:
        the driver's trips for the same days). It comes back Being
        Prepared: Add Employees…, Import and typed rows join it again, and
        the supervisor submits it when it is complete."""
        for rec in self:
            if not self.env.su:
                if not self.env.user.has_group(
                        'KSW_commissions.group_commission_supervisor') \
                        or not rec._is_preparer(self.env.user):
                    raise UserError(_(
                        "Only the supervisor of %(scope)s or his assistant "
                        "can take %(name)s back.",
                        scope=rec.submission_id.display_name, name=rec.name))
                rec.submission_id._check_mine()
            rec._check_month_open(_("Taking it back"))
            check_period_unlocked(self.env, rec.period, _("Taking it back"),
                                  gm=rec.submission_id.sudo().run_id.gm_id)
            blocker = rec._take_back_blocker()
            if blocker:
                raise UserError(blocker)
            rows = rec.sudo().entry_ids.filtered(
                lambda e: e.state == 'submitted')
            told = rec.submission_id._accountant_users().partner_id
            if rows.filtered('x_acc_checked_by'):
                told |= rec._gm_partners()
            rows._wf_return()
            # Clearing submitted_date matters: _sync_state_from_entries reads
            # it as "handed over" and would flip it straight back.
            rec.sudo().write({
                'state': 'draft', 'submitted_by': False,
                'submitted_date': False, 'return_reason': False,
                'x_prepared_by': False, 'x_prepared_date': False,
            })
            rec._collect_entries()
            rows._sync_containers()
            rec.sudo().message_post(
                body=Markup(
                    '<strong>%(title)s</strong><br/>'
                    '<b>%(l_by)s</b> %(user)s<br/>'
                    '<b>%(l_rows)s</b> %(rows)s · <b>%(l_total)s</b> '
                    '%(total).2f<br/><i>%(note)s</i>'
                ) % {
                    'title': _('↩ Taken back to add more'),
                    'l_by': _('By:'), 'user': self.env.user.name,
                    'l_rows': _('Entries:'), 'rows': len(rows),
                    'l_total': _('Total:'),
                    'total': sum(rows.mapped('amount')),
                    'note': _('Nothing to check or approve here until it is '
                              'submitted again.'),
                },
                partner_ids=told.ids,
                subtype_xmlid='mail.mt_comment')
        self.mapped('run_id')._refresh_register()
        return True

    # ------------------------------------------------------------------
    # Accounting's check — before the General Manager (Nov 2026)
    # ------------------------------------------------------------------
    def _check_accountant(self):
        self.submission_id._check_is_accountant()

    def action_acc_check(self):
        """Accounting: everything here is checked — on to the GM."""
        self._check_accountant()
        for rec in self:
            rec._check_month_open(_("Checking it"))
            rows = rec.sudo().entry_ids.filtered(
                lambda e: e.state == 'submitted' and not e.x_acc_checked_by)
            if not rows:
                raise UserError(_(
                    "%(name)s has nothing waiting for Accounting's check.",
                    name=rec.name))
            rows._wf_acc_check()
            rows._sync_containers()
            rec._notify_checked(rows)
        return True

    def _notify_checked(self, rows):
        """Tell the GM the rows Accounting checked are now his."""
        self.ensure_one()
        self.sudo().message_post(
            body=Markup(
                '<strong>%(title)s</strong><br/>'
                '<b>%(l_by)s</b> %(user)s<br/>'
                '<b>%(l_emp)s</b> %(emp)s<br/>'
                '<b>%(l_rows)s</b> %(rows)s · <b>%(l_total)s</b> '
                '%(total).2f<br/><i>%(note)s</i>'
            ) % {
                'title': _('🧾 Checked by Accounting'),
                'l_by': _('By:'), 'user': self.env.user.name,
                'l_emp': _('Employees:'),
                'emp': ', '.join(rows.employee_id.sudo().mapped('name')),
                'l_rows': _('Entries:'), 'rows': len(rows),
                'l_total': _('Total:'), 'total': sum(rows.mapped('amount')),
                'note': _('Now waiting for the General Manager\'s approval.'),
            },
            partner_ids=self._gm_partners().ids,
            subtype_xmlid='mail.mt_comment',
        )

    def action_open_acc_review(self):
        """Accounting's review screen: send some employees on to the GM,
        return others to the supervisor."""
        self.ensure_one()
        self._check_accountant()
        return self.env['ksw.pay.gm.review.wizard']._open_for(
            self, mode='check')

    def action_approve(self):
        """The GM approves every row this sub-batch has waiting on him —
        the rows Accounting has checked.

        Deliberately does NOT finalise the month: approving one employee in
        the middle of it is not the month being finished.
        """
        self._check_gm()
        for rec in self:
            rec._check_month_open(_("Approving it"))
            rows = rec.sudo().entry_ids.filtered(
                lambda e: e.state == 'submitted' and e.x_acc_checked_by)
            if not rows:
                if rec.acc_pending_count:
                    raise UserError(_(
                        "%(name)s is still with Accounting for checking. It "
                        "reaches you once they have checked it.",
                        name=rec.name))
                raise UserError(_(
                    "%(name)s has nothing waiting for approval.",
                    name=rec.name))
            rows._wf_approve()
            rec.sudo().write({
                'approved_by': self.env.uid,
                'approved_date': fields.Datetime.now(),
            })
            rows._sync_containers()
            rec.sudo().message_post(
                body=Markup(
                    '<strong>%(title)s</strong><br/>'
                    '<b>%(l_by)s</b> %(user)s<br/>'
                    '<b>%(l_rows)s</b> %(rows)s · <b>%(l_total)s</b> '
                    '%(total).2f<br/><i>%(note)s</i>'
                ) % {
                    'title': _('✅ Approved'),
                    'l_by': _('By:'), 'user': self.env.user.name,
                    'l_rows': _('Entries:'), 'rows': len(rows),
                    'l_total': _('Total:'),
                    'total': sum(rows.mapped('amount')),
                    'note': _('These rows are now locked. The rest of the '
                              'month stays open.'),
                },
                partner_ids=rec._supervisor_partners().ids,
                subtype_xmlid='mail.mt_comment',
            )
        self.mapped('run_id')._sync_state()
        self.mapped('run_id')._refresh_register()
        return True

    def action_open_review(self):
        """The GM's review screen: approve or return some employees, per
        component; the rest stay waiting on him."""
        self.ensure_one()
        self._check_gm()
        return self.env['ksw.pay.gm.review.wizard']._open_for(
            self, mode='review')

    def action_open_review_readonly(self):
        """System administrator: the GM's review screen, view only."""
        self.ensure_one()
        self.env['ksw.pay.gm.review.wizard']._check_is_system_admin()
        return self.env['ksw.pay.gm.review.wizard']._open_for(
            self, mode='view')

    def action_open_reopen(self):
        """Send approved rows back to the supervisor, while unpaid."""
        self.ensure_one()
        self._check_gm()
        return self.env['ksw.pay.gm.review.wizard']._open_for(
            self, mode='reopen')

    def _review_entries(self, mode):
        """What the GM's review wizard lists for this sub-batch."""
        self.ensure_one()
        entries = self.sudo().entry_ids
        if mode == 'reopen':
            return entries.filtered(lambda e: e.state == 'approved')
        submitted = entries.filtered(lambda e: e.state == 'submitted')
        if mode == 'check':
            return submitted.filtered(lambda e: not e.x_acc_checked_by)
        return submitted.filtered('x_acc_checked_by')

    # ------------------------------------------------------------------
    # An imported component, returned by the GM
    # ------------------------------------------------------------------
    def action_reimport(self):
        """Fetch this sub-batch's drivers again for its days.

        Driver Trips cannot be corrected by hand, so when the GM returns
        one the correction is in BAS (or a driver's cost centre) and then
        a fresh import — for these drivers and these days only.
        """
        self.ensure_one()
        self._check_can_prepare(_("Importing again"))
        if not self._importer_batches():
            raise UserError(_(
                "%(name)s has no imported component — correct its rows in "
                "their components.", name=self.name))
        skipped = self._import_trips(self.sudo().employee_ids)
        self._collect_entries()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Imported Again'),
                'message': '\n'.join(skipped) or _(
                    "%(name)s: trips imported again for its days.",
                    name=self.name),
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_open_entries(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Entries — %(name)s', name=self.name),
            'res_model': 'ksw.pay.entry',
            'view_mode': 'list,form',
            'domain': [('x_sub_batch_id', '=', self.id)],
            'context': {'search_default_grp_employee': 1},
        }

pay_step_methods(KswPaySubBatch, '_sync_state_from_entries')
