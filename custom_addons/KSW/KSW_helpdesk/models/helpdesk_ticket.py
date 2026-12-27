"""An IT ticket (IT uplift, Dec 2026).

Checked against ServiceNow ITSM, Jira Service Management, Freshservice and
Odoo Enterprise Helpdesk, and aligned with the KSW HR Desk:

* One fixed workflow, as ServiceNow's incident states: New, Waiting for
  Approval, In Progress, On Hold (with a reason), Resolved, Closed. Resolved
  closes by itself after five days; the requester's reply before that
  reopens it. Workflow fields move only through the buttons (``IT_STEP``).
* The catalogue card decides incident or service request. The requester says
  who is affected and how badly; the priority follows (impact × urgency,
  ITIL's matrix). An agent may override it.
* Service levels: a first-response and a resolution target per type and
  priority, in working hours, paused while the ticket waits on the requester,
  a vendor, a part or a known issue. A breach is stamped once and stays.
* Known issues (Freshservice's major incident): an agent marks one ticket as
  the known issue; people add themselves with "Me Too" instead of raising the
  same ticket; resolving it resolves them all and tells each requester.
* Reusable solutions: an agent marks a resolution as reusable; the new-ticket
  form shows the ones for its type before anyone raises it (Jira's knowledge
  deflection, without a separate knowledge base).
* Approval by the requester's manager or the business unit's GM before IT
  acts, on cards that cost money or grant access. Hand Over to a colleague or
  a vendor; the agent stays responsible.
* The requester gets three emails at most: received, a question, resolved.
"""
from datetime import datetime, time, timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import html2plaintext, is_html_empty
from odoo.tools.misc import format_date, format_datetime

from odoo.addons.KSW_form_guide import at_field
from odoo.addons.KSW_service_desk.models.service_ticket_mixin import KPI_FIELDS, wanted_from

from .helpdesk_ticket_category import AGENT

IT_STEP = object()

SEQUENCE_CODE_BY_TYPE = {
    'incident': 'helpdesk.ticket.incident',
    'request': 'helpdesk.ticket.request',
}
STATES = [
    ('new', 'New'),
    ('approval', 'Waiting for Approval'),
    ('progress', 'In Progress'),
    ('hold', 'On Hold'),
    ('resolved', 'Resolved'),
    ('closed', 'Closed'),
    ('cancelled', 'Cancelled'),
    ('refused', 'Refused'),
]
CLOSED = ('resolved', 'closed', 'cancelled', 'refused')
HOLD_REASONS = [
    ('requester', 'Waiting for the requester'),
    ('vendor', 'With a vendor'),
    ('colleague', 'With a colleague'),
    ('part', 'Waiting for a part'),
    ('known_issue', 'Part of a known issue'),
    ('other', 'Other'),
]
# Time the clock does not count (ServiceNow's SLA pause conditions).
PAUSE_REASONS = ('requester', 'vendor', 'part', 'known_issue')
IMPACT = [('single', 'Just me'), ('team', 'My team or one site'), ('many', 'Many people or a department')]
URGENCY = [('low', 'I can still work'), ('medium', 'It slows my work'), ('high', 'I cannot work')]
# ITIL's impact × urgency matrix, P1..P5 folded onto the four priorities.
PRIORITY_MATRIX = {
    ('many', 'high'): '3', ('many', 'medium'): '2', ('many', 'low'): '1',
    ('team', 'high'): '2', ('team', 'medium'): '1', ('team', 'low'): '0',
    ('single', 'high'): '1', ('single', 'medium'): '0', ('single', 'low'): '0',
}
AUTO_CLOSE_DAYS = 5
WORKFLOW_FIELDS = {
    'state', 'user_id', 'close_date', 'closed_by', 'x_hold_reason', 'question', 'x_step_since', 'x_reply_user_id',
    'executor_user_id', 'vendor_id', 'handed_note', 'approver_id', 'approved_by_id', 'approved_date',
    'refuse_reason', 'cancel_reason', 'x_first_response_date', 'x_paused_hours', 'x_paused_since',
    'x_response_breached', 'x_resolution_breached', 'x_escalated_date', 'kanban_state',
    'x_response_work_hours', 'x_resolution_work_hours',
} | KPI_FIELDS
FROZEN = {'ticket_type', 'employee_id', 'raised_by_id', 'channel', 'ticket_ref', 'company_id'}
REQUEST_FIELDS = {'name', 'description', 'location', 'needed_by', 'impact', 'urgency'}
AGENT_FIELDS = {'priority', 'deadline', 'category_id', 'parent_id', 'x_is_known_issue', 'x_known_issue_title',
                'vendor_reference', 'x_expected_date'}


class HelpdeskTicket(models.Model):
    _name = 'helpdesk.ticket'
    _description = 'IT Ticket'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ksw.service.ticket.mixin']
    _order = 'priority desc, create_date desc, id desc'

    # ------------------------------------------------------------------ what it is
    ticket_ref = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New')
    ticket_type = fields.Selection([('incident', 'Incident'), ('request', 'Service Request')],
                                   required=True, default='incident', tracking=True,
                                   help='Set by the catalogue card; fixed once the ticket exists (it picks the number).')
    name = fields.Char(string='Short Description', required=True, tracking=True)
    description = fields.Html(string='Detailed Description')
    category_id = fields.Many2one('helpdesk.ticket.category', string='Request Type', tracking=True, required=True,
                                  domain="[('ticket_type', '=', ticket_type), ('kind', '=', 'ticket')]")
    employee_id = fields.Many2one(
        'hr.employee', string='Requester', required=True, tracking=True,
        default=lambda self: self._default_employee_id(),
        domain=lambda self: self._domain_employee_id(),
        context={'ksw_helpdesk_reporter': True},
        help='Who the ticket is for: yourself, your team as their manager or Manager Assistant, or anyone for IT.')
    raised_by_id = fields.Many2one('res.users', string='Raised By', readonly=True, default=lambda self: self.env.user)
    channel = fields.Selection([
        ('self', 'Odoo, by the requester'), ('team', 'Odoo, by the manager'), ('walk_in', 'Walk-in'),
        ('phone', 'Phone Call'), ('whatsapp', 'WhatsApp'), ('email', 'Email'),
    ], string='Received Through')
    asset_id = fields.Many2one('it.asset', string='Asset', tracking=True,
                               domain="[('id', 'in', x_allowed_asset_ids)]",
                               help='The device or licence the ticket is about.')
    x_allowed_asset_ids = fields.Many2many('it.asset', compute='_compute_allowed_assets')
    location = fields.Char()
    needed_by = fields.Date(string='Needed By')
    attachment_ids = fields.Many2many('ir.attachment', string='Attachments',
                                      help='Screenshots, error messages, quotes: anything that helps IT.')
    f_asset = fields.Selection(related='category_id.f_asset', string='Asks for the Asset')
    f_needed_by = fields.Selection(related='category_id.f_needed_by', string='Asks for Needed By')
    f_location = fields.Selection(related='category_id.f_location', string='Asks for Location')
    f_attachment = fields.Selection(related='category_id.f_attachment', string='Asks for an Attachment')
    ask_impact = fields.Boolean(related='category_id.ask_impact')

    # ------------------------------------------------------------------ priority
    impact = fields.Selection(IMPACT, string='Who Is Affected', default='single', tracking=True)
    urgency = fields.Selection(URGENCY, string='How Badly', default='medium', tracking=True)
    priority = fields.Selection([('0', 'Low'), ('1', 'Medium'), ('2', 'High'), ('3', 'Urgent')],
                                compute='_compute_priority', store=True, readonly=False, precompute=True,
                                tracking=True, help='From who is affected and how badly; IT may change it.')

    # ------------------------------------------------------------------ workflow
    state = fields.Selection(STATES, string='Status', default='new', required=True, tracking=True, index=True,
                             copy=False)
    is_closed = fields.Boolean(compute='_compute_is_closed', store=True, index=True)
    user_id = fields.Many2one('res.users', string='Agent', tracking=True, index=True, copy=False)
    x_hold_reason = fields.Selection(HOLD_REASONS, string='On Hold Because', tracking=True, copy=False)
    question = fields.Text(string='Question to the Requester', readonly=True, copy=False)
    x_reply_user_id = fields.Many2one('res.users', string='Answers Questions', readonly=True, copy=False)
    executor_user_id = fields.Many2one('res.users', string='Colleague', readonly=True, copy=False, index=True,
                                       tracking=True)
    vendor_id = fields.Many2one('res.partner', string='Vendor', readonly=True, copy=False, tracking=True)
    vendor_reference = fields.Char(string="Vendor's Reference", copy=False)
    x_expected_date = fields.Date(string='Expected Back', copy=False, tracking=True)
    handed_note = fields.Text(string='What to Do', readonly=True, copy=False)
    approver_id = fields.Many2one('res.users', string='Approver', readonly=True, copy=False, index=True)
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    approved_date = fields.Datetime(string='Approved On', readonly=True, copy=False)
    refuse_reason = fields.Char(string='Refused Because', readonly=True, copy=False)
    cancel_reason = fields.Char(string='Cancelled Because', readonly=True, copy=False)
    deadline = fields.Date(string='Deadline (overrides Due)', tracking=True)
    close_date = fields.Datetime(string='Resolved On', readonly=True, copy=False)
    closed_by = fields.Many2one('res.users', string='Resolved By', readonly=True, copy=False)
    x_step_since = fields.Datetime(string='At This Step Since', readonly=True, copy=False, default=fields.Datetime.now)
    x_escalated_date = fields.Datetime(readonly=True, copy=False)
    resolution_notes = fields.Html(string='Resolution Notes',
                                   help='How it was solved: sent to the requester, and a reference for next time.')
    resolution_hours = fields.Float(string='Resolution Time (h)', compute='_compute_resolution_hours', store=True)
    satisfaction = fields.Selection([('great', 'Great'), ('okay', 'Okay'), ('bad', 'Not Good')], copy=False,
                                    tracking=True, string='Rating')
    active = fields.Boolean(default=True)
    color = fields.Integer(related='category_id.color', store=True, readonly=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)

    # ------------------------------------------------------------------ service levels
    x_sla_start = fields.Datetime(string='Clock Started', compute='_compute_sla_start', store=True)
    x_response_due = fields.Datetime(string='First Response Due', compute='_compute_response_due', store=True)
    x_due_date = fields.Datetime(string='Resolution Due', compute='_compute_due_date', store=True)
    x_first_response_date = fields.Datetime(string='First Response', readonly=True, copy=False)
    x_paused_hours = fields.Float(string='Hours Paused', readonly=True, copy=False)
    x_paused_since = fields.Datetime(readonly=True, copy=False)
    x_response_breached = fields.Boolean(string='Response Late', readonly=True, copy=False, index=True)
    x_resolution_breached = fields.Boolean(string='Resolution Late', readonly=True, copy=False, index=True)
    # KPIs in the service level's working hours, stamped when they happen
    x_response_work_hours = fields.Float(string='First Response Time (Working h)', readonly=True, copy=False,
                                         aggregator='avg', digits=(16, 1))
    x_resolution_work_hours = fields.Float(string='Resolution Time (Working h)', readonly=True, copy=False,
                                           aggregator='avg', digits=(16, 1),
                                           help='From receipt (or approval) to resolved, waiting time not counted.')
    x_on_time_pct = fields.Float(string='Resolved On Time (%)', compute='_compute_kpi_rates', store=True,
                                 aggregator='avg', digits=(5, 0))
    x_response_met_pct = fields.Float(string='First Response On Time (%)', compute='_compute_kpi_rates', store=True,
                                      aggregator='avg', digits=(5, 0))
    x_sla_status = fields.Selection([('on_track', 'On Track'), ('at_risk', 'At Risk'), ('paused', 'Paused'),
                                     ('breached', 'Late'), ('met', 'Met')],
                                    string='Service Level', compute='_compute_sla_status')

    # ------------------------------------------------------------------ known issues and solutions
    x_is_known_issue = fields.Boolean(string='Known Issue', tracking=True, copy=False,
                                      help='Others add themselves to this ticket instead of raising the same one.')
    x_known_issue_title = fields.Char(string='Known Issue Title', copy=False,
                                      help='What everyone sees, e.g. "Internet down at the Jubail compound".')
    parent_id = fields.Many2one('helpdesk.ticket', string='Same Problem As', index=True, copy=False,
                                domain="[('x_is_known_issue', '=', True), ('is_closed', '=', False)]",
                                tracking=True)
    child_ids = fields.One2many('helpdesk.ticket', 'parent_id', string='Linked Tickets')
    x_child_count = fields.Integer(string='Affected', compute='_compute_child_count')
    x_is_solution = fields.Boolean(string='Reusable Solution', copy=False,
                                   help='Shown on new tickets of this type, so people may solve it themselves.')
    x_solution_title = fields.Char(string='Solution Title', copy=False)
    x_solutions_html = fields.Html(compute='_compute_solutions_html', sanitize=False)
    x_known_issues_html = fields.Html(compute='_compute_known_issues_html', sanitize=False)
    x_has_known_issues = fields.Boolean(compute='_compute_known_issues_html')
    x_asset_recent_count = fields.Integer(string='Asset Tickets (90 Days)', compute='_compute_asset_recent_count')

    # ------------------------------------------------------------------ display
    x_employee_has_login = fields.Boolean(compute='_compute_employee_facts')
    x_waiting_on = fields.Char(string='Waiting On', compute='_compute_waiting_on')
    x_step_days = fields.Integer(string='Days', compute='_compute_step_days')
    x_next_text = fields.Char(string='Next', compute='_compute_next_text')
    x_track_html = fields.Html(compute='_compute_track_html', sanitize=False)
    x_is_agent = fields.Boolean(compute='_compute_rights')
    x_is_mine = fields.Boolean(compute='_compute_rights')
    x_can_take = fields.Boolean(compute='_compute_rights')
    x_can_assign = fields.Boolean(compute='_compute_rights')
    x_can_work = fields.Boolean(compute='_compute_rights')
    x_can_hand_over = fields.Boolean(compute='_compute_rights')
    x_can_work_done = fields.Boolean(compute='_compute_rights')
    x_can_take_back = fields.Boolean(compute='_compute_rights')
    x_can_approve = fields.Boolean(compute='_compute_rights')
    x_can_reopen = fields.Boolean(compute='_compute_rights')
    x_can_cancel = fields.Boolean(compute='_compute_rights')
    x_can_edit_request = fields.Boolean(compute='_compute_rights')

    # ------------------------------------------------------------------ titles
    @api.depends('ticket_ref', 'name')
    def _compute_display_name(self):
        for t in self:
            t.display_name = ' · '.join(filter(None, [t.ticket_ref if t.ticket_ref != 'New' else _('New'), t.name]))

    # ------------------------------------------------------------------ computes
    @api.depends('impact', 'urgency', 'ticket_type')
    def _compute_priority(self):
        for t in self:
            t.priority = PRIORITY_MATRIX.get((t.impact or 'single', t.urgency or 'medium'), '1')

    @api.depends('state')
    def _compute_is_closed(self):
        for t in self:
            t.is_closed = t.state in CLOSED

    def _ksw_solved_states(self):
        return ('resolved', 'closed')

    def _ksw_kpi_conditions(self):
        return dict(super()._ksw_kpi_conditions(), x_on_time_pct='x_kpi_solved',
                    x_resolution_work_hours='x_kpi_solved', x_response_met_pct='x_first_response_date',
                    x_response_work_hours='x_first_response_date')

    @api.depends('x_kpi_solved', 'x_resolution_breached', 'x_first_response_date', 'x_response_breached')
    def _compute_kpi_rates(self):
        for t in self:
            t.x_on_time_pct = 100.0 if t.x_kpi_solved and not t.x_resolution_breached else 0.0
            t.x_response_met_pct = 100.0 if t.x_first_response_date and not t.x_response_breached else 0.0

    def _ksw_work_hours(self, end):
        """Working hours of the ticket's service level from the clock start to ``end``."""
        self.ensure_one()
        if not self.x_sla_start or not end or end <= self.x_sla_start:
            return 0.0
        SLA = self.env['helpdesk.sla.target']
        return SLA._ksw_hours_between(self.x_sla_start, end, SLA._targets(self.ticket_type, self.priority)[2])

    def _ksw_stamp_resolution_hours(self, end):
        # After the transition: resolving from hold has just added the last
        # pause, which moves the due time too. A breach already stamped stays.
        for t in self:
            t._step_write({
                'x_resolution_work_hours': max(t._ksw_work_hours(end) - (t.x_paused_hours or 0.0), 0.0),
                'x_resolution_breached': t.x_resolution_breached or bool(t.x_due_date and end > t.x_due_date),
            })

    def _ksw_finish_repairs(self):
        """The asset's repair opened by this ticket's hand-over is over."""
        repairs = self.env['it.asset.maintenance'].sudo().search(
            [('ticket_id', 'in', self.ids), ('state', '=', 'in_progress')])
        repairs.write({'state': 'done'})

    def _ksw_closed_on(self):
        return self.close_date or (self.is_closed and self.write_date)

    @api.depends('create_date', 'approved_date', 'state')
    def _compute_sla_start(self):
        """The clock starts when IT may act: at receipt, or at approval."""
        for t in self:
            t.x_sla_start = False if t.state == 'approval' else (
                t.approved_date or t.create_date or fields.Datetime.now())

    @api.depends('x_sla_start', 'priority', 'ticket_type')
    def _compute_response_due(self):
        SLA = self.env['helpdesk.sla.target']
        for t in self:
            if not t.x_sla_start:
                t.x_response_due = False
                continue
            response, _resolution, calendar = SLA._targets(t.ticket_type, t.priority)
            t.x_response_due = SLA._ksw_plan(t.x_sla_start, response, calendar)

    @api.depends('x_sla_start', 'priority', 'ticket_type', 'deadline', 'x_paused_hours')
    def _compute_due_date(self):
        """Resolution target in the service level's working hours, plus the
        working hours the ticket spent paused."""
        SLA = self.env['helpdesk.sla.target']
        for t in self:
            if not t.x_sla_start:
                t.x_due_date = False
            elif t.deadline:
                t.x_due_date = datetime.combine(t.deadline, time(23, 59))
            else:
                _response, resolution, calendar = SLA._targets(t.ticket_type, t.priority)
                t.x_due_date = SLA._ksw_plan(t.x_sla_start, resolution + (t.x_paused_hours or 0.0), calendar)

    def _is_paused(self):
        self.ensure_one()
        return self.state == 'hold' and self.x_hold_reason in PAUSE_REASONS

    def _compute_is_overdue(self):
        now = fields.Datetime.now()
        for t in self:
            t.is_overdue = bool(t.x_due_date and t.x_due_date < now and not t.is_closed and not t._is_paused())

    def _search_is_overdue(self, operator, value):
        wanted = wanted_from(operator, value)
        if wanted is None:
            return NotImplemented
        overdue = Domain([('x_due_date', '<', fields.Datetime.now()), ('is_closed', '=', False)]) & ~(
            Domain('state', '=', 'hold') & Domain('x_hold_reason', 'in', list(PAUSE_REASONS)))
        return overdue if wanted else ~overdue

    @api.depends('x_due_date', 'x_sla_start', 'state', 'x_resolution_breached', 'x_response_breached',
                 'close_date')
    def _compute_sla_status(self):
        now = fields.Datetime.now()
        for t in self:
            if t.state in ('cancelled', 'refused') or not t.x_due_date:
                t.x_sla_status = False
            elif t.x_resolution_breached or (t.close_date and t.close_date > t.x_due_date):
                t.x_sla_status = 'breached'
            elif t.is_closed:
                t.x_sla_status = 'met'
            elif t._is_paused():
                t.x_sla_status = 'paused'
            elif t.x_due_date < now or t.x_response_breached:
                t.x_sla_status = 'breached'
            else:
                span = (t.x_due_date - (t.x_sla_start or now)).total_seconds() or 1
                used = (now - (t.x_sla_start or now)).total_seconds()
                t.x_sla_status = 'at_risk' if used / span >= 0.75 else 'on_track'

    @api.depends('create_date', 'close_date')
    def _compute_resolution_hours(self):
        for t in self:
            if t.create_date and t.close_date:
                t.resolution_hours = (t.close_date - t.create_date).total_seconds() / 3600.0
            else:
                t.resolution_hours = 0.0

    @api.depends('employee_id')
    def _compute_employee_facts(self):
        for t in self:
            t.x_employee_has_login = bool(t.employee_id.sudo().user_id)

    @api.depends('x_step_since')
    def _compute_step_days(self):
        now = fields.Datetime.now()
        for t in self:
            t.x_step_days = (now - t.x_step_since).days if t.x_step_since and not t.is_closed else 0

    @api.depends('child_ids')
    def _compute_child_count(self):
        # How many are affected is not private: count every linked ticket, not
        # only the ones the viewer may open.
        counts = {p.id: n for p, n in self.sudo()._read_group([('parent_id', 'in', self.ids)], ['parent_id'], ['__count'])}
        for t in self:
            t.x_child_count = counts.get(t.id, 0)

    @api.depends('asset_id')
    def _compute_asset_recent_count(self):
        since = fields.Datetime.now() - timedelta(days=90)
        for t in self:
            if not t.asset_id:
                t.x_asset_recent_count = 0
                continue
            t.x_asset_recent_count = self.sudo().search_count([
                ('asset_id', '=', t.asset_id.id), ('create_date', '>=', since), ('id', '!=', t._origin.id or 0)])

    @api.depends_context('uid')
    @api.depends('employee_id')
    def _compute_allowed_assets(self):
        Asset = self.env['it.asset'].sudo()
        agent = self.env.su or self.env.user.has_group(AGENT)
        everything = Asset.search([]).ids if agent else []
        for t in self:
            if agent:
                t.x_allowed_asset_ids = [(6, 0, everything)]
            else:
                emps = t.employee_id.sudo() | self._reporter_employees()
                t.x_allowed_asset_ids = [(6, 0, Asset.search([('employee_id', 'in', emps.ids)]).ids)]

    @api.depends('category_id', 'asset_id')
    def _compute_solutions_html(self):
        for t in self:
            if not t.category_id:
                t.x_solutions_html = False
                continue
            sols = self.sudo().search([('x_is_solution', '=', True), ('category_id', '=', t.category_id.id),
                                       ('id', '!=', t._origin.id or 0)], order='close_date desc', limit=3)
            if not sols:
                t.x_solutions_html = False
                continue
            rows = Markup('')
            for s in sols:
                text = html2plaintext(s.resolution_notes or '')[:300]
                rows += Markup('<div class="o_ksw_step is_info"><i class="fa fa-lightbulb-o o_ksw_step_icon"/>'
                               '<div class="o_ksw_step_body"><div class="o_ksw_step_name">%(t)s</div>'
                               '<div class="o_ksw_step_meta">%(x)s</div></div></div>') % {
                    't': s.x_solution_title or s.name, 'x': text}
            t.x_solutions_html = Markup('<div class="o_ksw_steps">%s</div>') % rows

    @api.depends('category_id')
    def _compute_known_issues_html(self):
        issues = self.sudo().search([('x_is_known_issue', '=', True), ('is_closed', '=', False)],
                                    order='create_date desc', limit=5)
        for t in self:
            shown = issues.filtered(lambda i: i != t._origin and (not t.category_id or i.category_id == t.category_id))
            t.x_has_known_issues = bool(shown) and not t.x_is_known_issue
            rows = Markup('')
            for i in shown:
                rows += Markup('<div class="o_ksw_step is_warn"><i class="fa fa-bullhorn o_ksw_step_icon"/>'
                               '<div class="o_ksw_step_body"><div class="o_ksw_step_name">%(t)s</div>'
                               '<div class="o_ksw_step_meta">%(m)s</div></div></div>') % {
                    't': i.x_known_issue_title or i.name,
                    'm': _('Since %(d)s · %(n)s people affected', d=format_datetime(
                        self.env, i.create_date, dt_format='d MMM, HH:mm'), n=i.x_child_count + 1)}
            t.x_known_issues_html = Markup('<div class="o_ksw_steps">%s</div>') % rows if shown else False

    @api.depends_context('uid')
    @api.depends('state', 'user_id', 'x_reply_user_id', 'employee_id', 'approver_id', 'executor_user_id',
                 'x_hold_reason', 'vendor_id')
    def _compute_waiting_on(self):
        for t in self:
            if t.state == 'approval':
                t.x_waiting_on = t.approver_id.name
            elif t.state == 'new':
                t.x_waiting_on = _('IT Team')
            elif t.state == 'progress':
                t.x_waiting_on = t.user_id.name
            elif t.state == 'hold':
                t.x_waiting_on = {
                    'requester': t.x_reply_user_id.name or t.employee_id.sudo().name,
                    'colleague': t.executor_user_id.name,
                    'vendor': t.vendor_id.name,
                    'known_issue': t.parent_id.user_id.name or _('IT Team'),
                }.get(t.x_hold_reason) or t.user_id.name
            else:
                t.x_waiting_on = False

    @api.depends_context('uid')
    @api.depends('state', 'user_id', 'employee_id', 'raised_by_id', 'executor_user_id', 'approver_id',
                 'x_hold_reason')
    def _compute_rights(self):
        user = self.env.user
        su = self.env.su
        agent = su or user.has_group(AGENT)
        for t in self:
            about_me = bool(t.employee_id) and t.employee_id.sudo().user_id == user
            mine = about_me or t.raised_by_id == user
            open_ = t.state not in CLOSED
            handler = t.user_id == user
            t.x_is_agent = agent
            t.x_is_mine = mine
            t.x_can_take = bool(t.id) and agent and t.state == 'new' and not handler
            t.x_can_assign = bool(t.id) and agent and open_ and t.state != 'approval'
            t.x_can_work = bool(t.id) and agent and t.state in ('progress', 'hold') and t.x_hold_reason != 'known_issue'
            t.x_can_hand_over = t.x_can_work and t.state == 'progress'
            t.x_can_work_done = bool(t.id) and t.state == 'hold' and t.x_hold_reason == 'colleague' \
                and (su or t.executor_user_id == user)
            t.x_can_take_back = bool(t.id) and agent and t.state == 'hold' and t.x_hold_reason in ('colleague', 'vendor')
            t.x_can_approve = bool(t.id) and t.state == 'approval' and (su or t._ksw_is_approver())
            t.x_can_reopen = bool(t.id) and agent and t.state == 'resolved'
            t.x_can_cancel = bool(t.id) and open_ and (mine or agent)
            t.x_can_edit_request = not t.id or (open_ and (agent or (
                mine and (t.state in ('new', 'approval') or (t.state == 'hold' and t.x_hold_reason == 'requester')))))

    # ------------------------------------------------------------------ who acts
    def _pending_domain(self):
        user = self.env.user
        today = fields.Date.context_today(self)
        hold = Domain('state', '=', 'hold')
        parts = [Domain('state', '=', 'progress') & Domain('user_id', '=', user.id),
                 self._ksw_approval_domain(),
                 hold & Domain('x_hold_reason', '=', 'colleague') & Domain('executor_user_id', '=', user.id),
                 hold & Domain('x_hold_reason', '=', 'requester') & (
                     Domain('x_reply_user_id', '=', user.id)
                     | (Domain('x_reply_user_id', '=', False) & Domain('user_id', '=', user.id))),
                 # A vendor or a part past the date given: the agent chases it.
                 hold & Domain('x_hold_reason', 'in', ['vendor', 'part']) & Domain('user_id', '=', user.id)
                 & Domain('x_expected_date', '<', today)]
        if user.has_group(AGENT):
            parts.append(Domain('state', '=', 'new') & Domain('user_id', '=', False)
                         & Domain('employee_id.user_id', '!=', user.id))
        return Domain.OR(parts)

    @api.depends_context('uid')
    @api.depends('state', 'user_id', 'x_reply_user_id', 'x_step_since', 'x_hold_reason', 'executor_user_id',
                 'approver_id', 'x_expected_date')
    def _compute_next_text(self):
        user = self.env.user
        for t in self:
            if not t.id:
                t.x_next_text = False
                continue
            since = format_date(self.env, t.x_step_since, date_format='d MMM') if t.x_step_since else ''
            due = format_datetime(self.env, t.x_due_date, dt_format='EEE d MMM, HH:mm') if t.x_due_date else ''
            if t.state == 'approval':
                t.x_next_text = _('Your step: approve or refuse it before IT acts.') if t._ksw_is_approver() else \
                    _('Waiting for %(who)s to approve it since %(since)s.', who=t.approver_id.name, since=since)
            elif t.state == 'new':
                t.x_next_text = _('Your step: take it or assign it. Received %(since)s, due %(due)s.',
                                  since=since, due=due) if t.x_is_pending_my_action else \
                    _('Received %(since)s, waiting for IT to pick it up. Due %(due)s.', since=since, due=due)
            elif t.state == 'progress':
                t.x_next_text = _('Your step: solve it by %(due)s.', due=due) if t.user_id == user else \
                    _('With %(who)s since %(since)s. Due %(due)s.', who=t.user_id.name, since=since, due=due)
            elif t.state == 'hold':
                expected = format_date(self.env, t.x_expected_date, date_format='d MMM') if t.x_expected_date else ''
                if t.x_hold_reason == 'requester':
                    if t.x_reply_user_id == user:
                        t.x_next_text = _('IT asked a question: reply in the messages below. Your reply sends the '
                                          'ticket back to IT.')
                    elif not t.x_reply_user_id and t.user_id == user:
                        phone = t.caller_mobile_phone or t.caller_work_phone
                        t.x_next_text = _('%(emp)s has no login: call %(phone)s, then click Answer Received.',
                                          emp=t.employee_id.sudo().name, phone=phone or _('them'))
                    else:
                        t.x_next_text = _('Waiting for %(who)s to answer IT since %(since)s. The clock is paused.',
                                          who=t.x_waiting_on, since=since)
                elif t.x_hold_reason == 'colleague':
                    t.x_next_text = _('Your step: IT handed this to you. Click Work Done when it is done.') \
                        if t.executor_user_id == user else \
                        _('With %(who)s since %(since)s; it comes back when they click Work Done.',
                          who=t.executor_user_id.name, since=since)
                elif t.x_hold_reason == 'vendor':
                    t.x_next_text = _('With the vendor %(v)s since %(since)s, expected back %(exp)s. The clock is '
                                      'paused.', v=t.vendor_id.name or '', since=since, exp=expected or '-')
                elif t.x_hold_reason == 'part':
                    t.x_next_text = _('Waiting for a part since %(since)s, expected %(exp)s. The clock is paused.',
                                      since=since, exp=expected or '-')
                elif t.x_hold_reason == 'known_issue':
                    t.x_next_text = _('Part of the known issue %(ref)s: you are told when it is fixed.',
                                      ref=t.parent_id.x_known_issue_title or t.parent_id.display_name)
                else:
                    t.x_next_text = _('On hold since %(since)s.', since=since)
            elif t.state == 'resolved':
                t.x_next_text = _('Resolved. If it is not, reply in the messages before %(date)s and it reopens.',
                                  date=format_date(self.env, (t.close_date or fields.Datetime.now())
                                                   + timedelta(days=AUTO_CLOSE_DAYS), date_format='d MMM'))
            elif t.state == 'refused':
                t.x_next_text = _('Refused by %(who)s: %(why)s', who=t.approver_id.name or '', why=t.refuse_reason or '')
            elif t.state == 'cancelled':
                t.x_next_text = _('Cancelled: %s', t.cancel_reason or '')
            else:
                t.x_next_text = False

    @api.depends('state', 'user_id', 'approver_id', 'x_hold_reason', 'close_date', 'create_date')
    def _compute_track_html(self):
        icons = {'done': 'fa-check-circle', 'current': 'fa-hand-o-right', 'todo': 'fa-circle-o'}
        labels = dict(self._fields['state']._description_selection(self.env))
        reasons = dict(self._fields['x_hold_reason']._description_selection(self.env))
        for t in self:
            if not t.id or t.state in ('cancelled', 'refused'):
                t.x_track_html = False
                continue
            order = ['new', 'progress', 'resolved', 'closed']
            if t.approver_id:
                order.insert(0, 'approval')
            if t.state == 'hold':
                order.insert(order.index('resolved'), 'hold')
            current = order.index(t.state)
            meta = {'approval': t.approver_id.name or '', 'new': format_date(self.env, t.create_date, date_format='d MMM'),
                    'progress': t.user_id.name or '', 'hold': reasons.get(t.x_hold_reason, ''),
                    'resolved': format_date(self.env, t.close_date, date_format='d MMM') if t.close_date else '',
                    'closed': ''}
            rows = Markup('')
            for i, key in enumerate(order):
                state = 'done' if i < current or t.state == 'closed' else ('current' if i == current else 'todo')
                rows += Markup('<div class="o_ksw_track_step is_%(s)s"><i class="fa %(i)s"/>'
                               '<div><b>%(l)s</b><span>%(m)s</span></div></div>') % {
                    's': state, 'i': icons[state], 'l': labels[key], 'm': meta[key]}
            t.x_track_html = Markup('<div class="o_ksw_track">%s</div>') % rows

    # ------------------------------------------------------------------ scope
    def _is_helpdesk_agent(self):
        return self.env.su or self.env.user.has_group(AGENT)

    @api.model
    def _reporter_employees(self):
        """Yourself, your direct reports, and as a Manager Assistant the teams
        of the managers you assist."""
        employees = super()._reporter_employees()
        managers = self.env.user._ksw_assisted_manager_ids()
        if managers:
            employees |= self.env['hr.employee'].sudo().search(
                ['|', ('parent_id.user_id', 'in', managers), ('leave_manager_id', 'in', managers)])
        return employees

    def _domain_employee_id(self):
        if self.env.su or self.env.user.has_group(AGENT):
            return []
        return [('id', 'in', self._reporter_employees().ids)]

    def _check_employee_scope(self, employee_id):
        if not employee_id or self.env.su or self.env.user.has_group(AGENT):
            return
        if employee_id not in self._reporter_employees().ids:
            raise UserError(_('You can raise IT tickets for yourself, and for your team as their manager or '
                              'Manager Assistant.'))

    # ------------------------------------------------------------------ CRUD
    @api.model_create_multi
    def create(self, vals_list):
        step = self.env.su or self.env.context.get('ksw_it_step') is IT_STEP
        agent = self.env.su or self.env.user.has_group(AGENT)
        Category = self.env['helpdesk.ticket.category']
        available = None
        for vals in vals_list:
            if not step:
                self._drop_default_workflow_values(vals)
            category = Category.browse(vals.get('category_id'))
            if category.kind == 'redirect':
                raise UserError(_('"%s" has its own request: start it from the catalogue.', category.name))
            if category and not step and not agent:
                available = Category._available_ids() if available is None else available
                if category.id not in available:
                    raise UserError(_('"%s" is not for your department.', category.name))
            if category:
                vals['ticket_type'] = category.ticket_type
            self._check_employee_scope(vals.get('employee_id'))
            parent = self.browse(vals.get('parent_id')).sudo()
            if parent and not (parent.x_is_known_issue and not parent.is_closed):
                raise UserError(_('You can only add yourself to an open known issue.'))
            if parent:
                vals.setdefault('name', parent.x_known_issue_title or parent.name)
                vals.setdefault('category_id', parent.category_id.id)
            elif not step:
                if not (vals.get('description') and not is_html_empty(vals['description'])):
                    raise at_field(
                        ValidationError(_('Describe the problem or the need in the Detailed Description.')),
                        self, 'description')
                for field, label in (('needed_by', _('Needed By')), ('location', _('Location')),
                                     ('asset_id', _('Asset'))):
                    if category['f_' + field.replace('_id', '')] == 'required' and not vals.get(field):
                        raise at_field(
                            ValidationError(_('Fill in %s: this request needs it.', label)), self, field)
            if not agent:
                for key in ('priority', 'deadline', 'x_is_known_issue', 'x_known_issue_title'):
                    vals.pop(key, None)
            employee = self.env['hr.employee'].sudo().browse(vals.get('employee_id'))
            if not agent or not vals.get('channel'):
                vals['channel'] = 'self' if employee.user_id == self.env.user else ('walk_in' if agent else 'team')
            if vals.get('ticket_ref', 'New') == 'New':
                code = SEQUENCE_CODE_BY_TYPE.get(vals.get('ticket_type', 'incident'), SEQUENCE_CODE_BY_TYPE['incident'])
                vals['ticket_ref'] = self.env['ir.sequence'].next_by_code(code) or 'New'
        tickets = super().create(vals_list)
        tickets._relink_orphan_attachments()
        for t in tickets:
            if t.category_id.f_attachment == 'required' and not t.attachment_ids and not t.parent_id:
                raise at_field(ValidationError(_('Attach the document this request needs.')), t, 'attachment_ids')
            reply = t.employee_id.sudo().user_id
            if not reply and t.raised_by_id and not t.raised_by_id.has_group(AGENT) \
                    and not t.raised_by_id._is_superuser():
                reply = t.raised_by_id
            t._step_write({'x_reply_user_id': reply.id or False})
            if reply:
                t.message_subscribe(partner_ids=reply.partner_id.ids)
        tickets._start()
        tickets._send_template('KSW_helpdesk.mail_template_ticket_received')
        return tickets

    def write(self, vals):
        if not self.env.su and self.env.context.get('ksw_it_step') is not IT_STEP:
            self._check_manual_write(vals)
        if 'deadline' in vals:
            vals = dict(vals, x_escalated_date=False)
        result = super().write(vals)
        if 'parent_id' in vals and self.env.context.get('ksw_it_step') is not IT_STEP:
            linked = self.filtered('parent_id')
            linked._transition('hold', 'known_issue', user_id=False)
            for t in linked:
                t._step_write({'user_id': t.parent_id.user_id.id})
        return result

    def _check_manual_write(self, vals):
        keys = set(vals)
        if keys & WORKFLOW_FIELDS:
            raise UserError(_('Use the buttons on the ticket to move it: take, assign, ask, hand over, resolve.'))
        for t in self:
            changed = {k for k in keys & FROZEN if t._fields[k].convert_to_write(t[k], t) != vals[k]}
            if changed:
                raise UserError(_('Who the ticket is for, who raised it, its type and how it came in do not change. '
                                  'Cancel it and raise a new one.'))
            if keys & AGENT_FIELDS and not (t.x_is_agent and not t.is_closed):
                raise UserError(_('Only IT changes the priority, the type, the deadline or the known issue.'))
            if 'parent_id' in keys and vals['parent_id']:
                parent = self.browse(vals['parent_id']).sudo()
                if not parent.x_is_known_issue or parent.is_closed or parent == t:
                    raise UserError(_('Link it only to another open known issue.'))
            if 'resolution_notes' in keys and not (t.x_is_agent and (t.x_can_work or t.state == 'resolved')):
                raise UserError(_('Only IT writes the resolution.'))
            if keys & {'x_is_solution', 'x_solution_title'} and not t.x_is_agent:
                raise UserError(_('Only IT marks a solution as reusable.'))
            if 'asset_id' in keys and not (t.x_is_agent or t.x_can_edit_request):
                raise UserError(_('The asset is changed by IT once the ticket is being worked.'))
            if keys & REQUEST_FIELDS and not t.x_can_edit_request:
                raise UserError(_('The ticket can be changed while IT waits for it, or by IT.'))
            if 'attachment_ids' in keys and not (not t.is_closed and (t.x_is_mine or t.x_is_agent)):
                raise UserError(_('Files are added while the ticket is open.'))
            if 'satisfaction' in keys and not (t.x_is_mine and t.state in ('resolved', 'closed')):
                raise UserError(_('The requester rates a ticket once it is resolved.'))

    def _drop_default_workflow_values(self, vals):
        """A form sends every field it shows, the invisible ones too (Status =
        New, no agent...). Those defaults are dropped; any other workflow value
        on a new ticket is refused."""
        keys = WORKFLOW_FIELDS & set(vals)
        if not keys:
            return
        defaults = self.default_get(list(keys))
        for key in keys:
            if not vals[key] or vals[key] == defaults.get(key):
                vals.pop(key)
            else:
                raise UserError(_('A new ticket starts as New; IT moves it with the buttons.'))

    def _step_write(self, vals):
        return self.with_context(ksw_it_step=IT_STEP).sudo().write(vals)

    def _transition(self, state, reason=False, **extra):
        """Every move of the workflow: the step's clock, and the SLA pause
        while the ticket waits on the requester, a vendor, a part or a known issue."""
        now = fields.Datetime.now()
        for t in self:
            vals = dict(extra, state=state, x_step_since=now, x_hold_reason=reason if state == 'hold' else False)
            pause_now = state == 'hold' and reason in PAUSE_REASONS
            if t.x_paused_since and not pause_now:
                calendar = self.env['helpdesk.sla.target']._targets(t.ticket_type, t.priority)[2]
                paused = self.env['helpdesk.sla.target']._ksw_hours_between(t.x_paused_since, now, calendar)
                vals['x_paused_hours'] = (t.x_paused_hours or 0.0) + paused
                vals['x_paused_since'] = False
            elif pause_now and not t.x_paused_since:
                vals['x_paused_since'] = now
            t._step_write(vals)

    def copy(self, default=None):
        raise UserError(_('Raise a new ticket instead of duplicating one.'))

    # ------------------------------------------------------------------ start: approval, then routing
    def _ksw_approver(self):
        self.ensure_one()
        if self.category_id.approval == 'manager':
            return self.employee_id.sudo().parent_id.user_id
        if self.category_id.approval == 'unit_gm':
            dept = self.employee_id.sudo().department_id
            return dept.x_effective_gm_id.user_id or dept.x_effective_business_unit_id.gm_id.user_id
        return self.env['res.users']

    def _start(self):
        to_route = self.browse()
        for t in self:
            if t.parent_id:
                t._transition('hold', 'known_issue', user_id=t.parent_id.user_id.id)
                t.message_post(body=_('Added to the known issue %s.', t.parent_id.display_name),
                               subtype_xmlid='mail.mt_note')
                continue
            if t.category_id.approval == 'none':
                to_route |= t
                continue
            approver = t._ksw_approver()
            if not approver:
                t.message_post(body=_('No approver found: sent straight to IT.'), subtype_xmlid='mail.mt_note')
                to_route |= t
            elif approver == t.raised_by_id:
                t._step_write({'approver_id': approver.id, 'approved_by_id': approver.id,
                               'approved_date': fields.Datetime.now()})
                t.message_post(body=_('Raised by its approver, %s: approved by raising it.', approver.name),
                               subtype_xmlid='mail.mt_note')
                to_route |= t
            else:
                t._transition('approval', approver_id=approver.id)
                t._notify(approver.partner_id, Markup(_('IT ticket <b>%(ref)s</b> (%(cat)s) waits for your approval '
                                                        'before IT acts.')) % {'ref': t.ticket_ref,
                                                                               'cat': t.category_id.name})
        to_route._route()

    def _route(self):
        """The card's default agent, or every agent until one takes it."""
        agents = self.env.ref(AGENT).sudo().all_user_ids.filtered(lambda u: u.active and not u.share)
        for t in self:
            handler = t.category_id.default_user_id
            if handler and handler.active and handler in agents and handler != t.employee_id.sudo().user_id:
                t._assign_to(handler, by_rule=True)
            else:
                others = agents - t.employee_id.sudo().user_id
                if others:
                    t._notify(others.partner_id, Markup(_('New IT ticket <b>%(ref)s</b>: %(name)s (%(prio)s).')) % {
                        'ref': t.ticket_ref, 'name': t.name,
                        'prio': dict(t._fields['priority']._description_selection(self.env)).get(t.priority)})

    def _assign_to(self, user, reason=None, by_rule=False):
        self.ensure_one()
        if user == self.employee_id.sudo().user_id:
            raise UserError(_('%s is the requester of this ticket: choose someone else.', user.name))
        if not user.has_group(AGENT):
            raise UserError(_('Tickets can only be assigned to the IT Team.'))
        previous = self.user_id
        if self.state == 'new':
            self._transition('progress', user_id=user.id)
        else:
            self._step_write({'user_id': user.id})
        self.sudo().message_subscribe(partner_ids=user.partner_id.ids)
        body = Markup(_('Assigned to <b>%(who)s</b> by the request type rule.')) % {'who': user.name} if by_rule else \
            Markup(_('Assigned to <b>%(who)s</b> by %(by)s.')) % {'who': user.name, 'by': self.env.user.name}
        if reason:
            body += Markup('<br/>') + Markup(_('Reason: %s')) % reason
        self._notify(user.partner_id, body + Markup('<br/>') + Markup(_('Due %s.')) % format_datetime(
            self.env, self.x_due_date, dt_format='EEE d MMM, HH:mm'))
        if previous and previous != user:
            self._ksw_count('x_reassign_count')
            self.sudo().message_post(body=Markup(_('No longer with you: reassigned to %s.')) % user.name,
                                     partner_ids=previous.partner_id.ids, subtype_xmlid='mail.mt_note')
        for child in self.child_ids.filtered(lambda c: not c.is_closed):
            child._step_write({'user_id': user.id})

    def _notify(self, partners, body):
        self.sudo().message_post(body=body, partner_ids=partners.ids, subtype_xmlid='mail.mt_note',
                                 message_type='comment')

    # ------------------------------------------------------------------ requester emails
    def _ksw_employee_email(self):
        emp = self.employee_id.sudo()
        return emp.work_email or emp.user_id.email or ''

    def _ksw_employee_lang(self):
        emp = self.employee_id.sudo()
        return emp.user_id.lang or emp.work_contact_id.lang or self.env.lang

    def _send_template(self, xmlid):
        template = self.env.ref(xmlid, raise_if_not_found=False)
        if not template:
            return
        for t in self:
            if t._ksw_employee_email():
                template.sudo().send_mail(t.id, force_send=False)

    # ------------------------------------------------------------------ actions
    def _check_right(self, field, message):
        for t in self:
            if not t[field]:
                raise UserError(message)

    def _wizard(self, model, name, **ctx):
        return {'type': 'ir.actions.act_window', 'res_model': model, 'name': name, 'view_mode': 'form',
                'target': 'new', 'context': dict(ctx, default_ticket_id=self.id)}

    def action_submit(self):
        """The new ticket form's Submit: the client saves the record first, and
        create() has already routed it; this only confirms it to the requester."""
        self.ensure_one()
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'sticky': False,
            'message': _('%s is sent to IT. Follow it in Helpdesk, My Tickets.', self.ticket_ref)}}

    def action_take(self):
        self._check_right('x_can_take', _('Only the IT Team takes a ticket.'))
        for t in self:
            t._assign_to(self.env.user)

    def action_assign_to_me(self):
        return self.action_take()

    def action_open_assign(self):
        self.ensure_one()
        self._check_right('x_can_assign', _('Only the IT Team assigns tickets.'))
        return self._wizard('helpdesk.ticket.assign.wizard', _('Assign Ticket'))

    def action_open_ask(self):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT asks the requester.'))
        return self._wizard('helpdesk.ticket.ask.wizard', _('Ask the Requester'))

    def action_open_hold(self):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT puts a ticket on hold.'))
        return self._wizard('helpdesk.ticket.hold.wizard', _('Put on Hold'))

    def action_open_hand_over(self):
        self.ensure_one()
        self._check_right('x_can_hand_over', _('Only IT hands a ticket over.'))
        return self._wizard('helpdesk.ticket.handover.wizard', _('Hand Over'))

    def action_open_work_done(self):
        self.ensure_one()
        self._check_right('x_can_work_done', _('Only the colleague it was handed to reports the work done.'))
        return self._wizard('helpdesk.ticket.note.wizard', _('Work Done'), default_mode='work_done')

    def action_open_resolve(self):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT resolves a ticket.'))
        return self._wizard('helpdesk.ticket.resolve.wizard', _('Resolve Ticket'))

    def action_close(self):
        return self.action_open_resolve()

    def action_open_cancel(self):
        self.ensure_one()
        self._check_right('x_can_cancel', _('Only the requester or IT cancels a ticket.'))
        return self._wizard('helpdesk.ticket.note.wizard', _('Cancel Ticket'), default_mode='cancel')

    def action_open_refuse(self):
        self.ensure_one()
        self._check_right('x_can_approve', _('Only the approver refuses it.'))
        return self._wizard('helpdesk.ticket.note.wizard', _('Refuse'), default_mode='refuse')

    def action_open_known_issue(self):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT marks a known issue.'))
        return self._wizard('helpdesk.ticket.note.wizard', _('Mark as Known Issue'), default_mode='known_issue',
                            default_note=self.name)

    def action_view_linked(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'helpdesk.ticket', 'name': _('Linked Tickets'),
                'view_mode': 'list,form', 'domain': [('parent_id', '=', self.id)]}

    def action_view_asset_tickets(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'helpdesk.ticket', 'name': self.asset_id.display_name,
                'view_mode': 'list,form', 'domain': [('asset_id', '=', self.asset_id.id)]}

    def action_approve(self):
        self._check_right('x_can_approve', _('Only the approver named on the ticket approves it.'))
        for t in self:
            t._transition('new', approved_by_id=self.env.user.id, approved_date=fields.Datetime.now())
            t.message_post(body=_('Approved by %s.', self.env.user.name), subtype_xmlid='mail.mt_note')
        self._route()

    def action_answer_received(self):
        self._check_right('x_can_work', _('Only IT records the answer.'))
        for t in self.filtered(lambda t: t.state == 'hold' and t.x_hold_reason == 'requester'):
            t._transition('progress')
            t.message_post(body=_('Answer received by phone or in person, recorded by %s.', self.env.user.name),
                           subtype_xmlid='mail.mt_note')

    def action_take_back(self):
        self._check_right('x_can_take_back', _('Only IT takes the work back.'))
        for t in self:
            colleague = t.executor_user_id if t.x_hold_reason == 'colleague' else self.env['res.users']
            t._transition('progress')
            if colleague:
                t._notify(colleague.partner_id, Markup(_('%(who)s took <b>%(ref)s</b> back: nothing more is needed '
                                                         'from you.')) % {'who': self.env.user.name, 'ref': t.ticket_ref})
            else:
                t._ksw_finish_repairs()
                t.message_post(body=_('Back from the vendor, recorded by %s.', self.env.user.name),
                               subtype_xmlid='mail.mt_note')

    def action_resume(self):
        self._check_right('x_can_work', _('Only IT resumes a ticket.'))
        self.filtered(lambda t: t.state == 'hold' and t.x_hold_reason in ('part', 'other'))._transition('progress')

    def action_reopen(self):
        self._check_right('x_can_reopen', _('Only IT reopens a resolved ticket.'))
        for t in self:
            t._transition('progress' if t.user_id else 'new', close_date=False, closed_by=False,
                          x_reopen_count=t.x_reopen_count + 1, x_resolution_work_hours=0.0)
            t.message_post(body=_('Reopened by %s.', self.env.user.name), subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------ the steps, called by the dialogs
    def _stamp_first_response(self):
        for t in self.filtered(lambda t: not t.x_first_response_date):
            now = fields.Datetime.now()
            t._step_write({'x_first_response_date': now, 'x_response_work_hours': t._ksw_work_hours(now),
                           'x_response_breached': bool(t.x_response_due and now > t.x_response_due)})

    def _do_ask(self, question):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT asks the requester.'))
        self._transition('hold', 'requester', question=question)
        self._stamp_first_response()
        body = Markup(_('<b>Question from IT:</b> %s')) % question
        if self.x_reply_user_id:
            self.sudo().message_post(body=body, partner_ids=self.x_reply_user_id.partner_id.ids,
                                     subtype_xmlid='mail.mt_comment', message_type='comment',
                                     author_id=self.env.user.partner_id.id)
        else:
            self.message_post(body=body, subtype_xmlid='mail.mt_note')
        if not self.x_reply_user_id or self.x_reply_user_id != self.employee_id.sudo().user_id:
            self._send_template('KSW_helpdesk.mail_template_ticket_question')

    def _do_hold(self, reason, note, expected=None):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT puts a ticket on hold.'))
        self._transition('hold', reason, x_expected_date=expected or False)
        self.message_post(body=_('On hold: %s', note), subtype_xmlid='mail.mt_note')

    def _do_hand_over(self, mode, note, user=None, vendor=None, reference=None, expected=None, repair=False):
        self.ensure_one()
        user = user or self.env['res.users']  # _() reads a local named `user` as the uid
        self._check_right('x_can_hand_over', _('Only IT hands a ticket over.'))
        if mode == 'colleague':
            if not user or user.share or user == self.user_id:
                raise UserError(_('Choose the colleague who carries it out.'))
        elif not vendor:
            raise UserError(_('Choose the vendor.'))
        self._transition('hold', mode, handed_note=note,
                         executor_user_id=user.id if mode == 'colleague' else False,
                         vendor_id=vendor.id if mode == 'vendor' else False,
                         vendor_reference=reference or False, x_expected_date=expected or False,
                         x_handover_count=self.x_handover_count + 1)
        if mode == 'colleague':
            self.sudo().message_subscribe(partner_ids=user.partner_id.ids)
            self._notify(user.partner_id, Markup(_('%(by)s handed you IT ticket <b>%(ref)s</b> (%(name)s):<br/>%(note)s'
                                                   '<br/>Click Work Done on the ticket when it is done.')) % {
                'by': self.env.user.name, 'ref': self.ticket_ref, 'name': self.name, 'note': note})
        else:
            if repair and self.asset_id and self.asset_id.state in ('available', 'assigned'):
                self.env['it.asset.maintenance'].create({
                    'asset_id': self.asset_id.id, 'issue': '%s · %s' % (self.ticket_ref, self.name),
                    'vendor_id': vendor.id, 'ticket_id': self.id, 'expected_date': expected or False})
            self.message_post(body=Markup(_('Handed to the vendor <b>%(v)s</b>, expected back %(d)s.<br/>%(note)s')) % {
                'v': vendor.name, 'd': format_date(self.env, expected) if expected else '-', 'note': note},
                subtype_xmlid='mail.mt_note')

    def _do_work_done(self, note):
        self.ensure_one()
        self._check_right('x_can_work_done', _('Only the colleague it was handed to reports the work done.'))
        self._transition('progress')
        self._notify(self.user_id.partner_id, Markup(_('%(who)s finished the work on <b>%(ref)s</b>:<br/>%(note)s'))
                     % {'who': self.env.user.name, 'ref': self.ticket_ref, 'note': note})

    def _do_resolve(self, notes, solution=False, solution_title=False):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT resolves a ticket.'))
        if is_html_empty(notes):
            raise UserError(_('Write how it was solved before resolving: the requester receives it.'))
        now = fields.Datetime.now()
        self._stamp_first_response()
        self._transition('resolved', resolution_notes=notes, close_date=now, closed_by=self.env.user.id,
                         x_is_solution=bool(solution), x_solution_title=solution_title or False)
        self._ksw_stamp_resolution_hours(now)
        self._ksw_finish_repairs()
        self.message_post(body=Markup(_('<b>Resolved</b> by %(who)s.<br/>%(notes)s')) % {
            'who': self.env.user.name, 'notes': self.resolution_notes or ''}, subtype_xmlid='mail.mt_note')
        self._send_template('KSW_helpdesk.mail_template_ticket_resolved')
        # A known issue resolves everyone who added themselves to it.
        children = self.child_ids.filtered(lambda c: not c.is_closed)
        for child in children:
            child._transition('resolved', resolution_notes=notes, close_date=now, closed_by=self.env.user.id)
            child._ksw_stamp_resolution_hours(now)
            child.message_post(body=_('Resolved with the known issue %s.', self.display_name),
                               subtype_xmlid='mail.mt_note')
        children._send_template('KSW_helpdesk.mail_template_ticket_resolved')

    def _do_cancel(self, reason):
        self.ensure_one()
        self._check_right('x_can_cancel', _('Only the requester or IT cancels a ticket.'))
        self._transition('cancelled', cancel_reason=reason)
        if self.user_id and self.user_id != self.env.user:
            self._notify(self.user_id.partner_id, Markup(_('Cancelled by %(who)s: %(why)s')) % {
                'who': self.env.user.name, 'why': reason})

    def _do_refuse(self, reason):
        self.ensure_one()
        self._check_right('x_can_approve', _('Only the approver refuses it.'))
        self._transition('refused', refuse_reason=reason)
        self.message_post(body=_('Refused by %(who)s: %(why)s', who=self.env.user.name, why=reason),
                          subtype_xmlid='mail.mt_note')
        self._send_template('KSW_helpdesk.mail_template_ticket_refused')

    def _do_mark_known_issue(self, title):
        self.ensure_one()
        self._check_right('x_can_work', _('Only IT marks a known issue.'))
        self.write({'x_is_known_issue': True, 'x_known_issue_title': title})
        self.message_post(body=_('Marked as a known issue: %s. New tickets of this type show it.', title),
                          subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------ replies
    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        if kwargs.get('message_type') != 'comment' or self.env.context.get('ksw_it_step'):
            return message
        author = message.author_id
        is_note = message.subtype_id == self.env.ref('mail.mt_note')
        for t in self:
            if t.x_reply_user_id and t.x_reply_user_id.partner_id == author:
                if t.state == 'hold' and t.x_hold_reason == 'requester':
                    t._transition('progress')
                    if t.user_id:
                        t._notify(t.user_id.partner_id, Markup(_('%s answered: the ticket is back with you.')) % author.name)
                elif t.state == 'resolved':
                    t._transition('progress' if t.user_id else 'new', close_date=False, closed_by=False,
                                  x_reopen_count=t.x_reopen_count + 1, x_resolution_work_hours=0.0)
                    if t.user_id:
                        t._notify(t.user_id.partner_id, Markup(_('%s says it is not solved: the ticket is reopened.'))
                                  % author.name)
            elif not is_note and author.user_ids & self.env.ref(AGENT).sudo().all_user_ids:
                t._stamp_first_response()
        return message

    # ------------------------------------------------------------------ the clock, on a schedule
    @api.model
    def _cron_check_service_levels(self):
        """Stamp each breach once, tell the agent (or the team), and close what
        stayed resolved for five days without a reply."""
        now = fields.Datetime.now()
        T = self.sudo()
        agents = self.env.ref(AGENT).sudo().all_user_ids.filtered(lambda u: u.active and not u.share)
        late_response = T.search([('is_closed', '=', False), ('x_first_response_date', '=', False),
                                  ('x_response_breached', '=', False), ('x_response_due', '<', now),
                                  ('state', 'not in', ('approval',))])
        late = T.search([('is_overdue', '=', True), ('x_resolution_breached', '=', False)])
        for t in late_response:
            t._step_write({'x_response_breached': True})
        for t in late:
            t._step_write({'x_resolution_breached': True})
            who = t.user_id or agents
            t._notify(who.partner_id, Markup(_('<b>%(ref)s</b> passed its resolution time (%(due)s).')) % {
                'ref': t.ticket_ref, 'due': format_datetime(self.env, t.x_due_date, dt_format='d MMM, HH:mm')})
        stale = T.search([('state', '=', 'resolved'), ('close_date', '<', now - timedelta(days=AUTO_CLOSE_DAYS))])
        stale._transition('closed')
        return True
