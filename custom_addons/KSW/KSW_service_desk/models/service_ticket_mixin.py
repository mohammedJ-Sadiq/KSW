"""The parts of a KSW ticket desk that are the same for every desk.

A desk model inherits ``ksw.service.ticket.mixin`` and provides:

* ``employee_id`` (Many2one hr.employee): who the ticket is for
* ``is_closed`` (stored Boolean): the ticket is finished
* ``x_due_date`` (Datetime): its own computation, usually via ``_ksw_plan_due``
* ``_pending_domain()``: the tickets waiting on the current user
* ``_step_write(vals)``: the desk's guarded write, used for the KPI counters
* ``_ksw_solved_states()``: the states that count as solved for the KPIs
* ``satisfaction`` (Selection with 'great'), ``approved_date`` (Datetime)

KPIs (Dec 2026, as ServiceNow, Freshservice and HDI measure a desk): times
reassigned / reopened / handed over, solved first time, approval turnaround.
A rate or a duration is averaged only over the records it applies to (an open
ticket is neither on time nor late): see ``_read_group_select``.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.fields import Domain
from odoo.orm.models import parse_read_group_spec
from odoo.tools import SQL

KPI_FIELDS = {'x_reassign_count', 'x_reopen_count', 'x_handover_count'}


def wanted_from(operator, value):
    """Odoo 19 hands a Boolean search= method 'in'/'not in' with an OrderedSet
    (gotcha #24). True when the positive set is wanted, None when unsupported."""
    if operator in ('in', 'not in'):
        return (operator == 'in') == any(value)
    if operator in ('=', '!='):
        return (operator == '=') == bool(value)
    return None


class KswServiceTicketMixin(models.AbstractModel):
    _name = 'ksw.service.ticket.mixin'
    _description = 'Service Desk Ticket'

    # Requester card: sudo compute, not related=, so desk staff who are not HR
    # users still see who they are helping (related= copies the source groups=).
    caller_email = fields.Char(compute='_compute_caller_info', string='Email')
    caller_work_phone = fields.Char(compute='_compute_caller_info', string='Work Phone')
    caller_mobile_phone = fields.Char(compute='_compute_caller_info', string='Mobile')
    caller_job_title = fields.Char(compute='_compute_caller_info', string='Job Position')
    caller_department_id = fields.Many2one('hr.department', compute='_compute_caller_info', string='Department')

    x_days_open = fields.Integer(string='Days Open', compute='_compute_days_open')
    is_overdue = fields.Boolean(string='Overdue', compute='_compute_is_overdue', search='_search_is_overdue')
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action')

    # KPIs. The counters move only through the desk's steps (``_step_write``).
    x_reassign_count = fields.Integer(string='Times Reassigned', readonly=True, copy=False)
    x_reopen_count = fields.Integer(string='Times Reopened', readonly=True, copy=False)
    x_handover_count = fields.Integer(string='Times Handed Over', readonly=True, copy=False)
    x_kpi_solved = fields.Boolean(string='Solved', compute='_compute_kpi_solved', store=True, index=True)
    x_first_time_pct = fields.Float(
        string='Solved First Time (%)', compute='_compute_kpi_solved', store=True, aggregator='avg', digits=(5, 0),
        help='Solved by the first person who took it: never reassigned, handed over or reopened. '
             'Averaged over solved records only.')
    x_requester_department_id = fields.Many2one(
        'hr.department', string="Requester's Department", compute='_compute_requester_department', store=True,
        index=True, help='The department of the person the ticket is for, when it was raised.')
    x_csat_pct = fields.Float(
        string='Satisfied (%)', compute='_compute_csat', store=True, aggregator='avg', digits=(5, 0),
        help='Share of rated tickets rated Great (CSAT). Averaged over rated tickets only.')
    x_approval_hours = fields.Float(
        string='Approval Time (h)', compute='_compute_approval_hours', store=True, aggregator='avg', digits=(16, 1),
        help='From receipt to approval. Averaged over approved records only.')

    # ------------------------------------------------------------------ KPIs
    def _ksw_solved_states(self):
        return ()

    @api.depends('state', 'x_reassign_count', 'x_reopen_count', 'x_handover_count')
    def _compute_kpi_solved(self):
        solved_states = self._ksw_solved_states()
        for ticket in self:
            ticket.x_kpi_solved = ticket.state in solved_states
            ticket.x_first_time_pct = 100.0 if ticket.x_kpi_solved and not (
                ticket.x_reassign_count or ticket.x_reopen_count or ticket.x_handover_count) else 0.0

    @api.depends('create_date', 'approved_date')
    def _compute_approval_hours(self):
        for ticket in self:
            ticket.x_approval_hours = (ticket.approved_date - ticket.create_date).total_seconds() / 3600.0 \
                if ticket.approved_date and ticket.create_date else 0.0

    @api.depends('employee_id')
    def _compute_requester_department(self):
        # Set once: a later move to another department does not rewrite history.
        for ticket in self:
            if not ticket.x_requester_department_id:
                ticket.x_requester_department_id = ticket.employee_id.sudo().department_id

    @api.depends('satisfaction')
    def _compute_csat(self):
        for ticket in self:
            ticket.x_csat_pct = 100.0 if ticket.satisfaction == 'great' else 0.0

    def _ksw_count(self, fname):
        for ticket in self:
            ticket._step_write({fname: ticket[fname] + 1})

    def _ksw_kpi_conditions(self):
        """Averaged KPI field -> the field that says the record counts for it."""
        return {'x_first_time_pct': 'x_kpi_solved', 'x_approval_hours': 'approved_date',
                'x_csat_pct': 'satisfaction'}

    def _read_group_select(self, aggregate_spec, query):
        # AVG over the records a figure applies to: an open ticket is neither
        # on time nor late, and must not pull a rate towards 0.
        if aggregate_spec != '__count':
            fname, _prop, func = parse_read_group_spec(aggregate_spec)
            condition = self._ksw_kpi_conditions().get(fname)
            if condition and func == 'avg':
                value = self._field_to_sql(self._table, fname, query)
                cond = self._field_to_sql(self._table, condition, query)
                test = SQL('%s IS TRUE', cond) if self._fields[condition].type == 'boolean' else \
                    SQL('%s IS NOT NULL', cond)
                return SQL('AVG(CASE WHEN %s THEN %s END)', test, value)
        return super()._read_group_select(aggregate_spec, query)

    # ------------------------------------------------------------------ requester
    @api.depends('employee_id')
    def _compute_caller_info(self):
        for ticket in self:
            employee = ticket.employee_id.sudo()
            ticket.caller_email = employee.work_email
            ticket.caller_work_phone = employee.work_phone
            ticket.caller_mobile_phone = employee.mobile_phone
            ticket.caller_job_title = employee.job_title
            ticket.caller_department_id = employee.department_id

    @api.model
    def _reporter_own_employees(self):
        # sudo() and no company filter on purpose: res.users.employee_id only
        # returns the employee of the *active* company, and a plain employee
        # may not even be able to read their own record.
        own = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)])
        return own.sorted(lambda e: e.company_id != self.env.company)

    @api.model
    def _reporter_employees(self):
        """Employees the current user may raise a ticket for: themselves and
        their direct reports (sudo recordset). Desks widen it by override."""
        own = self._reporter_own_employees()
        if not own:
            return own
        return own | own.search([('parent_id', 'in', own.ids)])

    def _default_employee_id(self):
        return self._reporter_own_employees()[:1].id

    def _relink_orphan_attachments(self, field_name='attachment_ids'):
        # Files added before the ticket's first save are uploaded with
        # res_id=0; ir.attachment then lets only their uploader read them.
        for ticket in self:
            orphans = ticket[field_name].filtered(lambda a: not a.res_id)
            if orphans:
                orphans.sudo().write({'res_model': ticket._name, 'res_id': ticket.id})

    # ------------------------------------------------------------------ time
    @api.model
    def _ksw_plan_due(self, start, days=0, hours=0):
        """Working time from the company calendar; calendar time when it has
        no working hours (KSWCO's "Standard 40 hours/week" has none)."""
        calendar = self.env.company.resource_calendar_id
        due = False
        if calendar:
            due = calendar.plan_hours(hours, start) if hours else calendar.plan_days(days, start)
        if not due:
            due = start + (timedelta(hours=hours) if hours else timedelta(days=days))
        return due.replace(tzinfo=None)

    @api.depends('create_date', 'is_closed')
    def _compute_days_open(self):
        now = fields.Datetime.now()
        for ticket in self:
            end = ticket._ksw_closed_on() or now
            ticket.x_days_open = max((end - ticket.create_date).days, 0) if ticket.create_date else 0

    def _ksw_closed_on(self):
        """When the ticket was closed; each desk names its own stamp."""
        return False

    def _compute_is_overdue(self):
        now = fields.Datetime.now()
        for ticket in self:
            ticket.is_overdue = bool(ticket.x_due_date and ticket.x_due_date < now and not ticket.is_closed)

    def _search_is_overdue(self, operator, value):
        wanted = wanted_from(operator, value)
        if wanted is None:
            return NotImplemented
        overdue = Domain([('x_due_date', '<', fields.Datetime.now()), ('is_closed', '=', False)])
        return overdue if wanted else ~overdue

    # ------------------------------------------------------------------ who acts
    def _pending_domain(self):
        return Domain.FALSE

    @api.model
    def _ksw_approver_ids(self):
        """Users whose named approvals the current user may give: his own, and
        those of whoever he signs or stands in for (KSW_base_security)."""
        user = self.env.user
        return user._ksw_signs_for_ids() if hasattr(user, '_ksw_signs_for_ids') else [user.id]

    def _ksw_is_approver(self):
        """Never of one's own request while standing in for the approver."""
        self.ensure_one()
        user = self.env.user
        if self.approver_id == user:
            return True
        return self.approver_id.id in self._ksw_approver_ids() and self.employee_id.sudo().user_id != user

    @api.model
    def _ksw_approval_domain(self):
        uid = self.env.uid
        others = [i for i in self._ksw_approver_ids() if i != uid]
        return Domain('state', '=', 'approval') & (
            Domain('approver_id', '=', uid)
            | (Domain('approver_id', 'in', others) & Domain('employee_id.user_id', '!=', uid)))

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(Domain('id', 'in', self.ids) & self._pending_domain()).ids) if self.ids else set()
        for ticket in self:
            ticket.x_is_pending_my_action = ticket.id in mine

    def _search_is_pending_my_action(self, operator, value):
        wanted = wanted_from(operator, value)
        if wanted is None:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain
