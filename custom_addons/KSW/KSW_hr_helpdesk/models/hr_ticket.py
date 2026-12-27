"""An employee's request to HR.

Design review (16 Dec 2026), as SAP, Oracle HR Help Desk, Workday Help and
ServiceNow HRSD run HR cases:

* The category routes the request: to its default handler at once, or to the
  coordinators' To Assign list. One person is responsible (``user_id``); the
  HR Desk Manager and the Coordinators they name assign and reassign.
* Confidential categories are visible to the HR Desk Manager and the handler
  only (record rules), and the emails about them carry the number only.
* A request is FOR an employee and RAISED BY a user: most employees have no
  login, so HR logs walk-ins and calls and supervisors raise for their team.
* Workflow fields move only through the buttons (``HR_STEP``, compared with
  ``is`` so an RPC caller cannot forge it); one closing route, the Resolve
  dialog. Nobody handles or assigns a request about themselves.
* The employee gets three emails at most: received, a question, resolved.
  Notifications hang off the transitions, never a button alone.

Requests revision (design review 2.1, Dec 2026): every request goes to HR,
who decides how it is done.
* A request is about an employee, a vehicle, a facility or a department; the
  requester picks only from what they answer for.
* A category may need the requester's manager or the business unit's GM to
  approve it once, before HR acts; the approver's own request needs no one.
* Hand Over: the HR handler stays responsible; the work goes to a colleague
  in another department (sees only that request, Work Done returns it) or an
  external agent (reference, fee, expected date; HR-only fields).
* Licence renewals are raised by the document register and resolve
  themselves when the renewed document is confirmed (hr_ticket_register.py).
"""
from datetime import datetime, time

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import is_html_empty
from odoo.tools.misc import format_date, format_datetime

from odoo.addons.KSW_form_guide import at_field
from odoo.addons.KSW_service_desk.models.service_ticket_mixin import KPI_FIELDS

from .hr_desk import MANAGER, TEAM

# Set by the workflow methods only. Context values keep their identity, and a
# client's context arrives as sent, so an RPC call cannot pass this object.
HR_STEP = object()

STATES = [
    ('approval', 'Waiting for Approval'),
    ('new', 'Received'),
    ('progress', 'With Handler'),
    ('handed', 'Handed Over'),
    ('waiting', 'Waiting for the Employee'),
    ('resolved', 'Resolved'),
    ('withdrawn', 'Withdrawn'),
    ('refused', 'Refused'),
]
CLOSED = ('resolved', 'withdrawn', 'refused')
WORKFLOW_FIELDS = {
    'state', 'user_id', 'resolved_date', 'resolved_by_id', 'waiting_since', 'question',
    'x_step_since', 'escalated_date', 'letter_attachment_id', 'x_reply_user_id', 'withdraw_reason',
    'fulfilment', 'executor_user_id', 'agent_partner_id', 'handed_note', 'approver_id', 'approved_by_id',
    'approved_date', 'refuse_reason', 'document_id',
} | KPI_FIELDS
FROZEN = {'employee_id', 'raised_by_id', 'channel', 'name', 'company_id', 'vehicle_id', 'facility_id',
          'department_id'}
REQUEST_FIELDS = {'subject', 'description', 'addressed_to', 'needed_by', 'amount', 'reference', 'location'}
COORDINATOR_FIELDS = {'priority', 'deadline', 'category_id'}
# What the handler records while the work is done (agent and fees: HR only).
HANDLER_FIELDS = {'agent_reference', 'agent_fee', 'agent_expected_date', 'fee_amount', 'fee_reference'}
FEE_GROUPS = 'KSW_hr_helpdesk.group_hr_desk_team'



class KswHrTicket(models.Model):
    _name = 'ksw.hr.ticket'
    _description = 'Request'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ksw.service.ticket.mixin']
    _order = 'id desc'

    name = fields.Char(string='Reference', readonly=True, copy=False, default='/', index=True)
    subject = fields.Char(string='Short Summary', tracking=True)
    category_id = fields.Many2one(
        'ksw.hr.desk.category', string='Category', required=True, tracking=True, index=True,
        domain="[('kind', '=', 'ticket')]", ondelete='restrict')
    category_group = fields.Selection(related='category_id.group', store=True, string='Area')
    x_confidential = fields.Boolean(related='category_id.confidential', store=True, string='Confidential')
    letter_type = fields.Selection(related='category_id.letter_type')
    details_required = fields.Boolean(related='category_id.details_required')
    # Who the request is for, or for a request about a vehicle, a facility or
    # a department, the employee who asked (the one HR answers). Empty only on
    # what the register raises by itself.
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', tracking=True, index=True,
        default=lambda self: self._default_employee_id(),
        domain=lambda self: self._domain_employee_id(),
        help='Who the request is for.')
    about = fields.Selection(related='category_id.about', string='About (Kind)')
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', tracking=True, index=True,
                                 domain="[('id', 'in', x_allowed_vehicle_ids)]")
    facility_id = fields.Many2one('ksw.facility', string='Facility', tracking=True, index=True,
                                  domain="[('id', 'in', x_allowed_facility_ids)]")
    department_id = fields.Many2one('hr.department', string='For Department', tracking=True, index=True,
                                    domain="[('id', 'in', x_allowed_department_ids)]")
    business_unit_id = fields.Many2one('ksw.business.unit', string='Business Unit',
                                       compute='_compute_business_unit', store=True, index=True)
    x_allowed_vehicle_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_allowed_about')
    x_allowed_facility_ids = fields.Many2many('ksw.facility', compute='_compute_allowed_about')
    x_allowed_department_ids = fields.Many2many('hr.department', compute='_compute_allowed_about')
    # The fixed set of fields a category may ask for.
    f_needed_by = fields.Selection(related='category_id.f_needed_by', string='Asks for Needed By')
    f_amount = fields.Selection(related='category_id.f_amount', string='Asks for Amount')
    f_reference = fields.Selection(related='category_id.f_reference', string='Asks for a Reference')
    f_location = fields.Selection(related='category_id.f_location', string='Asks for Location')
    f_attachment = fields.Selection(related='category_id.f_attachment', string='Asks for an Attachment')
    needed_by = fields.Date(string='Needed By')
    amount = fields.Monetary(string='Amount', currency_field='currency_id')
    reference = fields.Char(string='Number or Reference', help='A licence, bill or case number the request refers to.')
    location = fields.Char(string='Location')
    currency_id = fields.Many2one(related='company_id.currency_id')
    # Approval before HR acts.
    approver_id = fields.Many2one('res.users', string='Approver', readonly=True, copy=False, index=True)
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    approved_date = fields.Datetime(string='Approved On', readonly=True, copy=False)
    refuse_reason = fields.Char(string='Refused Because', readonly=True, copy=False)
    # Hand Over: HR decides who carries it out; the handler stays responsible.
    fulfilment = fields.Selection([('hr', 'HR'), ('colleague', 'A Colleague'), ('external', 'An External Agent')],
                                  string='Carried Out By', default='hr', required=True, copy=False, tracking=True)
    executor_user_id = fields.Many2one('res.users', string='Colleague', readonly=True, copy=False, index=True,
                                       tracking=True)
    handed_note = fields.Text(string='What to Do', readonly=True, copy=False)
    agent_partner_id = fields.Many2one('res.partner', string='External Agent', readonly=True, copy=False,
                                       groups=FEE_GROUPS, tracking=True)
    agent_reference = fields.Char(string="Agent's Reference", copy=False, groups=FEE_GROUPS)
    agent_fee = fields.Monetary(string='Agreed Fee', currency_field='currency_id', copy=False, groups=FEE_GROUPS)
    agent_expected_date = fields.Date(string='Expected Back', copy=False, tracking=True)
    fee_amount = fields.Monetary(string='Government Fees', currency_field='currency_id', copy=False,
                                 groups=FEE_GROUPS)
    fee_reference = fields.Char(string='Bill / SADAD No.', copy=False, groups=FEE_GROUPS)
    # Raised by the register: the licence to renew.
    document_id = fields.Many2one('ksw.document', string='Licence', readonly=True, copy=False, index=True)
    document_expiry = fields.Date(related='document_id.expiry_date', string='Licence Expires')
    raised_by_id = fields.Many2one('res.users', string='Raised By', required=True, readonly=True, index=True,
                                   default=lambda self: self.env.user)
    channel = fields.Selection([
        ('self', 'Odoo, by the requester'),
        ('team', 'Odoo, by the manager'),
        ('walk_in', 'Walk-in'),
        ('phone', 'Phone Call'),
        ('whatsapp', 'WhatsApp'),
        ('email', 'Email'),
        ('register', 'Document Register'),
    ], string='Received Through', help='How HR received the request.')
    description = fields.Text(string='Details')
    addressed_to = fields.Char(string='Addressed To', help='Who the certificate is for: a bank, an embassy...')
    attachment_ids = fields.Many2many(
        'ir.attachment', 'ksw_hr_ticket_attachment_rel', 'ticket_id', 'attachment_id', string='Files')
    priority = fields.Selection([('normal', 'Normal'), ('urgent', 'Urgent')], default='normal', tracking=True)
    state = fields.Selection(STATES, string='Status', default='new', required=True, tracking=True,
                             index=True, copy=False)
    is_closed = fields.Boolean(compute='_compute_is_closed', store=True, index=True)
    user_id = fields.Many2one('res.users', string='Handler', tracking=True, index=True, copy=False)
    deadline = fields.Date(string='Due Date Set by Coordinator', tracking=True,
                           help='Replaces the due date from the category target.')
    x_due_date = fields.Datetime(string='Due', compute='_compute_due_date', store=True)
    response = fields.Html(string='Response', help="HR's answer, sent to the employee when the request is resolved.")
    letter_attachment_id = fields.Many2one('ir.attachment', string='Issued Certificate', readonly=True, copy=False)
    question = fields.Text(string='Question to the Employee', readonly=True, copy=False)
    waiting_since = fields.Datetime(readonly=True, copy=False)
    x_reply_user_id = fields.Many2one(
        'res.users', string='Answers Questions', readonly=True, copy=False,
        help='Who answers HR: the employee, or the manager who raised it when the employee has no login. '
             'Empty: HR calls the employee.')
    resolved_date = fields.Datetime(string='Resolved On', readonly=True, copy=False)
    resolved_by_id = fields.Many2one('res.users', string='Resolved By', readonly=True, copy=False)
    withdraw_reason = fields.Char(readonly=True, copy=False)
    x_step_since = fields.Datetime(string='At This Step Since', readonly=True, copy=False,
                                   default=fields.Datetime.now)
    escalated_date = fields.Datetime(string='Reported Overdue On', readonly=True, copy=False)
    satisfaction = fields.Selection([('great', 'Great'), ('okay', 'Okay'), ('bad', 'Not Good')],
                                    string='Rating', copy=False, tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    resolution_hours = fields.Float(string='Resolution Time (h)', compute='_compute_resolution_hours',
                                    store=True, aggregator='avg')

    # Display
    x_on_time_pct = fields.Float(string='Resolved On Time (%)', compute='_compute_kpi_rates', store=True,
                                 aggregator='avg', digits=(5, 0),
                                 help='Resolved by its due date. Averaged over resolved requests only.')
    x_resolution_days = fields.Float(string='Resolution Time (Days)', compute='_compute_kpi_rates', store=True,
                                     aggregator='avg', digits=(16, 1))
    x_employee_no = fields.Char(string='Employee No.', compute='_compute_employee_facts')
    x_employee_has_login = fields.Boolean(compute='_compute_employee_facts')
    x_waiting_on = fields.Char(string='Waiting On', compute='_compute_waiting_on')
    x_about_name = fields.Char(string='About', compute='_compute_about_name')
    x_step_days = fields.Integer(string='Days', compute='_compute_step_days')
    x_next_text = fields.Char(string='Next', compute='_compute_next_text')
    x_track_html = fields.Html(compute='_compute_track_html', sanitize=False)

    # Who may do what now (one computation for the buttons and the guards)
    x_is_team = fields.Boolean(compute='_compute_rights')
    x_is_coordinator = fields.Boolean(compute='_compute_rights')
    x_is_mine = fields.Boolean(compute='_compute_rights')
    x_can_take = fields.Boolean(compute='_compute_rights')
    x_can_assign = fields.Boolean(compute='_compute_rights')
    x_can_work = fields.Boolean(compute='_compute_rights')
    x_can_reopen = fields.Boolean(compute='_compute_rights')
    x_can_withdraw = fields.Boolean(compute='_compute_rights')
    x_can_edit_request = fields.Boolean(compute='_compute_rights')
    x_can_hand_over = fields.Boolean(compute='_compute_rights')
    x_can_work_done = fields.Boolean(compute='_compute_rights')
    x_can_take_back = fields.Boolean(compute='_compute_rights')
    x_can_approve = fields.Boolean(compute='_compute_rights')

    # ------------------------------------------------------------------ titles
    @api.depends('name', 'category_id')
    def _compute_display_name(self):
        for t in self:
            t.display_name = ' · '.join(filter(None, [t.name if t.name != '/' else _('New'), t.category_id.name]))

    # ------------------------------------------------------------------ computes
    @api.depends('state')
    def _compute_is_closed(self):
        for t in self:
            t.is_closed = t.state in CLOSED

    def _ksw_closed_on(self):
        return self.resolved_date or (self.is_closed and self.write_date)

    @api.depends('create_date', 'category_id.target_days', 'priority', 'deadline')
    def _compute_due_date(self):
        for t in self:
            if t.deadline:
                t.x_due_date = datetime.combine(t.deadline, time(23, 59))
                continue
            start = t.create_date or fields.Datetime.now()
            days = 1 if t.priority == 'urgent' else max(t.category_id.target_days or 3, 1)
            t.x_due_date = self._ksw_plan_due(start, days=days)

    @api.depends('create_date', 'resolved_date')
    def _ksw_solved_states(self):
        return ('resolved',)

    def _ksw_kpi_conditions(self):
        return dict(super()._ksw_kpi_conditions(), x_on_time_pct='x_kpi_solved', x_resolution_days='x_kpi_solved')

    @api.depends('x_kpi_solved', 'resolved_date', 'x_due_date', 'resolution_hours')
    def _compute_kpi_rates(self):
        for t in self:
            t.x_on_time_pct = 100.0 if t.x_kpi_solved and t.resolved_date and (
                not t.x_due_date or t.resolved_date <= t.x_due_date) else 0.0
            t.x_resolution_days = t.resolution_hours / 24.0 if t.x_kpi_solved else 0.0

    def _compute_resolution_hours(self):
        for t in self:
            if t.create_date and t.resolved_date:
                t.resolution_hours = (t.resolved_date - t.create_date).total_seconds() / 3600.0
            else:
                t.resolution_hours = 0.0

    @api.depends('employee_id')
    def _compute_employee_facts(self):
        for t in self:
            emp = t.employee_id.sudo()
            t.x_employee_no = getattr(emp, 'x_employee_no', False) or False
            t.x_employee_has_login = bool(emp.user_id)

    @api.depends('x_step_since')
    def _compute_step_days(self):
        now = fields.Datetime.now()
        for t in self:
            t.x_step_days = (now - t.x_step_since).days if t.x_step_since and not t.is_closed else 0

    @api.depends('facility_id.business_unit_id', 'vehicle_id.x_department_id', 'department_id', 'employee_id')
    def _compute_business_unit(self):
        for t in self:
            dept = t._ksw_request_department()
            t.business_unit_id = (t.facility_id.business_unit_id
                                  or dept.x_effective_business_unit_id) if (t.facility_id or dept) else False

    def _ksw_request_department(self):
        """The department the request is for: of the facility, the vehicle, the
        department named, or the employee (sudo)."""
        self.ensure_one()
        return (self.facility_id.sudo().department_id or self.vehicle_id.sudo().x_department_id
                or self.department_id or self.employee_id.sudo().department_id)

    @api.depends('vehicle_id', 'facility_id', 'department_id', 'employee_id', 'about')
    def _compute_about_name(self):
        for t in self:
            target = t.vehicle_id or t.facility_id or (t.department_id if t.about == 'department' else t.employee_id)
            t.x_about_name = target.sudo().display_name if target else False

    @api.depends_context('uid')
    def _compute_allowed_about(self):
        Category = self.env['ksw.hr.desk.category']
        if self.env.su or self.env.user.has_group(TEAM):
            vehicles = self.env['ksw.fleet.vehicle'].sudo().search([]).ids
            facilities = self.env['ksw.facility'].sudo().search([]).ids
            departments = self.env['hr.department'].sudo().search([]).ids
        else:
            scope = Category._ksw_scope()
            vehicles, facilities = sorted(scope['vehicles']), sorted(scope['facilities'])
            departments = sorted(scope['departments'] | scope['own_departments'])
        for t in self:
            t.x_allowed_vehicle_ids = [(6, 0, vehicles)]
            t.x_allowed_facility_ids = [(6, 0, facilities)]
            t.x_allowed_department_ids = [(6, 0, departments)]

    @api.depends_context('uid')
    @api.depends('state', 'user_id', 'x_reply_user_id', 'employee_id', 'approver_id', 'executor_user_id',
                 'fulfilment')
    def _compute_waiting_on(self):
        team = self.env.su or self.env.user.has_group(TEAM)
        for t in self:
            if t.state == 'approval':
                t.x_waiting_on = t.approver_id.name
            elif t.state == 'new':
                t.x_waiting_on = _('Coordinators')
            elif t.state == 'progress':
                t.x_waiting_on = t.user_id.name
            elif t.state == 'handed':
                if t.fulfilment == 'colleague':
                    t.x_waiting_on = t.executor_user_id.name
                else:
                    # The agent is HR's business; others read "HR".
                    t.x_waiting_on = t.sudo().agent_partner_id.name if team else _('HR')
            elif t.state == 'waiting':
                t.x_waiting_on = t.x_reply_user_id.name or t.employee_id.sudo().name
            else:
                t.x_waiting_on = False

    @api.depends_context('uid')
    @api.depends('state', 'user_id', 'employee_id', 'raised_by_id', 'x_confidential', 'executor_user_id',
                 'approver_id', 'fulfilment')
    def _compute_rights(self):
        user = self.env.user
        su = self.env.su
        is_team = su or user.has_group(TEAM)
        is_manager = su or user.has_group(MANAGER)
        is_coord = su or self.env['ksw.hr.desk']._is_coordinator(user)
        for t in self:
            about_me = bool(t.employee_id) and t.employee_id.sudo().user_id == user
            mine = about_me or t.raised_by_id == user
            open_ = t.state not in CLOSED
            handler = t.user_id == user
            may_assign = is_coord and (is_manager or not t.x_confidential) and (su or not about_me)
            t.x_is_team = is_team
            t.x_is_coordinator = is_coord
            t.x_is_mine = mine
            t.x_can_take = bool(t.id) and is_team and t.state == 'new' and not t.x_confidential \
                and (su or not about_me)
            t.x_can_assign = bool(t.id) and open_ and t.state != 'approval' and may_assign
            t.x_can_work = bool(t.id) and t.state in ('progress', 'waiting', 'handed') \
                and (handler or is_manager) and (su or not about_me)
            t.x_can_hand_over = t.x_can_work and t.state == 'progress'
            t.x_can_work_done = bool(t.id) and t.state == 'handed' and t.fulfilment == 'colleague' \
                and (su or t.executor_user_id == user)
            t.x_can_take_back = bool(t.id) and t.state == 'handed' and (handler or is_coord) \
                and (su or not about_me)
            t.x_can_approve = bool(t.id) and t.state == 'approval' and (su or t._ksw_is_approver())
            t.x_can_reopen = t.state == 'resolved' and (handler or is_coord) and (su or not about_me)
            t.x_can_withdraw = bool(t.id) and open_ and mine
            t.x_can_edit_request = not t.id or (open_ and (
                (mine and t.state in ('approval', 'new', 'waiting')) or is_team))

    # ------------------------------------------------------------------ who acts
    def _pending_domain(self):
        user = self.env.user
        today = fields.Date.context_today(self)
        parts = [Domain('state', '=', 'progress') & Domain('user_id', '=', user.id)]
        parts.append(Domain('state', '=', 'waiting') & (
            Domain('x_reply_user_id', '=', user.id)
            | (Domain('x_reply_user_id', '=', False) & Domain('user_id', '=', user.id))))
        parts.append(self._ksw_approval_domain())
        parts.append(Domain('state', '=', 'handed') & Domain('fulfilment', '=', 'colleague')
                     & Domain('executor_user_id', '=', user.id))
        # An outside agent past the date they gave: the handler chases them.
        parts.append(Domain('state', '=', 'handed') & Domain('fulfilment', '=', 'external')
                     & Domain('user_id', '=', user.id) & Domain('agent_expected_date', '<', today))
        if self.env['ksw.hr.desk']._is_coordinator(user):
            to_assign = Domain('state', '=', 'new') & Domain('employee_id.user_id', '!=', user.id)
            if not user.has_group(MANAGER):
                to_assign &= Domain('x_confidential', '=', False)
            parts.append(to_assign)
        return Domain.OR(parts)

    @api.depends_context('uid')
    @api.depends('state', 'user_id', 'x_reply_user_id', 'create_date', 'x_step_since', 'executor_user_id',
                 'agent_expected_date', 'approver_id')
    def _compute_next_text(self):
        user = self.env.user
        team = self.env.su or user.has_group(TEAM)
        for t in self:
            if not t.id:
                t.x_next_text = False
                continue
            since = format_date(self.env, t.x_step_since, date_format='d MMM') if t.x_step_since else ''
            due = format_datetime(self.env, t.x_due_date, dt_format='EEE d MMM, HH:mm') if t.x_due_date else ''
            if t.state == 'approval':
                if t._ksw_is_approver():
                    t.x_next_text = _('Your step: approve or refuse it before HR acts.')
                else:
                    t.x_next_text = _('Waiting for %(who)s to approve it since %(since)s.',
                                      who=t.approver_id.name, since=since)
            elif t.state == 'new':
                if t.x_is_pending_my_action:
                    t.x_next_text = _('Your step: choose who handles it. Received %(since)s, due %(due)s.',
                                      since=since, due=due)
                else:
                    t.x_next_text = _('Received %(since)s, waiting for HR to assign it. Due %(due)s.',
                                      since=since, due=due)
            elif t.state == 'progress':
                if t.user_id == user:
                    t.x_next_text = _('Your step: decide how it is done, and resolve it by %(due)s.', due=due)
                else:
                    t.x_next_text = _('With %(who)s since %(since)s. Due %(due)s.',
                                      who=t.user_id.name, since=since, due=due)
            elif t.state == 'handed':
                if t.fulfilment == 'colleague' and t.executor_user_id == user:
                    t.x_next_text = _('Your step: HR handed this to you. Click Work Done when it is done.')
                elif not team:
                    t.x_next_text = _('In progress with HR. Due %(due)s.', due=due)
                elif t.fulfilment == 'colleague':
                    t.x_next_text = _('With %(who)s since %(since)s; it comes back when they click Work Done.',
                                      who=t.executor_user_id.name, since=since)
                else:
                    expected = format_date(self.env, t.agent_expected_date, date_format='d MMM') \
                        if t.agent_expected_date else _('no date given')
                    t.x_next_text = _('With %(agent)s outside since %(since)s, expected back %(exp)s. '
                                      '%(who)s stays responsible.', agent=t.sudo().agent_partner_id.name,
                                      since=since, exp=expected, who=t.user_id.name)
            elif t.state == 'waiting':
                if t.x_reply_user_id == user:
                    t.x_next_text = _('HR asked a question: reply in the messages below. '
                                      'Your reply sends the request back to HR.')
                elif not t.x_reply_user_id and t.user_id == user:
                    phone = t.caller_mobile_phone or t.caller_work_phone
                    t.x_next_text = _('%(emp)s has no login: call %(phone)s, note the answer, '
                                      'then click Answer Received.',
                                      emp=t.employee_id.sudo().name, phone=phone or _('them'))
                else:
                    t.x_next_text = _('Waiting for %(who)s to answer HR since %(since)s.',
                                      who=t.x_waiting_on, since=since)
            elif t.state == 'resolved':
                t.x_next_text = False  # the Resolved stamp says who and when
            elif t.state == 'refused':
                t.x_next_text = _('Refused by %(who)s: %(why)s', who=t.approver_id.name or '',
                                  why=t.refuse_reason or '')
            else:
                t.x_next_text = _('Withdrawn: %s', t.withdraw_reason or '')

    @api.depends_context('uid')
    @api.depends('state', 'user_id', 'waiting_since', 'resolved_date', 'create_date', 'approver_id',
                 'approved_date', 'fulfilment', 'executor_user_id')
    def _compute_track_html(self):
        icons = {'done': 'fa-check-circle', 'current': 'fa-hand-o-right', 'todo': 'fa-circle-o'}
        labels = dict(self._fields['state']._description_selection(self.env))
        team = self.env.su or self.env.user.has_group(TEAM)
        for t in self:
            if not t.id or t.state in ('withdrawn', 'refused'):
                t.x_track_html = False
                continue
            order = ['new', 'progress', 'resolved']
            if t.approver_id:
                order.insert(0, 'approval')
            # Who carries it out is HR's business: the requester sees it With Handler.
            shown_handed = (t.state == 'handed' or t.fulfilment != 'hr') and (
                team or t.executor_user_id == self.env.user)
            if shown_handed:
                order.insert(order.index('resolved'), 'handed')
            if t.state == 'waiting' or t.waiting_since:
                order.insert(order.index('resolved'), 'waiting')
            current = order.index('progress' if t.state == 'handed' and not shown_handed else t.state)
            meta = {
                'approval': t.approver_id.name or '',
                'new': format_date(self.env, t.approved_date or t.create_date, date_format='d MMM'),
                'progress': t.user_id.name or '',
                'handed': t.executor_user_id.name if t.fulfilment == 'colleague' else (
                    _('External agent') if t.fulfilment == 'external' else ''),
                'waiting': t.x_waiting_on or '',
                'resolved': format_date(self.env, t.resolved_date, date_format='d MMM') if t.resolved_date else '',
            }
            rows = Markup('')
            for i, key in enumerate(order):
                state = 'done' if i < current or t.state == 'resolved' else ('current' if i == current else 'todo')
                if key == 'handed' and t.state != 'handed' and t.fulfilment != 'hr':
                    state = 'done'  # handed over and back with the handler
                rows += Markup('<div class="o_ksw_track_step is_%(s)s"><i class="fa %(i)s"/>'
                               '<div><b>%(l)s</b><span>%(m)s</span></div></div>') % {
                    's': state, 'i': icons[state], 'l': labels[key], 'm': meta[key]}
            t.x_track_html = Markup('<div class="o_ksw_track">%s</div>') % rows

    # ------------------------------------------------------------------ scope
    @api.model
    def _reporter_employees(self):
        """Yourself, your direct reports, and as a Manager Assistant the
        teams of the managers you assist (the existing delegation helper)."""
        employees = super()._reporter_employees()
        managers = self.env.user._ksw_assisted_manager_ids()
        if managers:
            Emp = self.env['hr.employee'].sudo()
            employees |= Emp.search(['|', ('parent_id.user_id', 'in', managers),
                                     ('leave_manager_id', 'in', managers)])
        return employees

    def _domain_employee_id(self):
        if self.env.su or self.env.user.has_group(TEAM):
            return []
        return [('id', 'in', self._reporter_employees().ids)]

    def _check_employee_scope(self, employee_id):
        if not employee_id or self.env.su or self.env.user.has_group(TEAM):
            return
        if employee_id not in self._reporter_employees().ids:
            raise UserError(_('You can raise HR requests for yourself, and for your team as their '
                              'manager or Manager Assistant.'))

    # ------------------------------------------------------------------ CRUD
    def _check_about(self, category, vals, trusted):
        """The request names what it is about, and the requester answers for it."""
        if category.kind == 'renewal':
            return
        about = category.about
        Category = self.env['ksw.hr.desk.category']
        if about == 'employee':
            if not vals.get('employee_id'):
                raise ValidationError(_('Choose the employee the request is for.'))
            self._check_employee_scope(vals['employee_id'])
            return
        # For a vehicle, a facility or a department, the employee is who asked.
        if not vals.get('employee_id'):
            vals['employee_id'] = self._reporter_own_employees()[:1].id
        elif not trusted and vals['employee_id'] not in self._reporter_own_employees().ids:
            raise UserError(_('A request about a vehicle, a facility or a department is raised in your own name.'))
        field = {'vehicle': 'vehicle_id', 'facility': 'facility_id', 'department': 'department_id'}[about]
        if about == 'department' and not vals.get('department_id'):
            employee = self.env['hr.employee'].sudo().browse(vals.get('employee_id'))
            vals['department_id'] = employee.department_id.id
        if not vals.get(field):
            raise ValidationError(_('Choose the %s the request is about.',
                                    dict(self._fields['about']._description_selection(self.env))[about].lower()))
        if trusted:
            return
        scope = Category._ksw_scope()
        allowed = {'vehicle_id': scope['vehicles'], 'facility_id': scope['facilities'],
                   'department_id': scope['departments'] | scope['own_departments']}[field]
        if vals[field] not in allowed:
            raise UserError(_('You can raise this only for what you answer for.'))

    def _check_switches(self, category, vals):
        labels = {'needed_by': _('Needed By'), 'amount': _('Amount'), 'reference': _('Number or Reference'),
                  'location': _('Location')}
        for field, label in labels.items():
            if category['f_' + field] == 'required' and not vals.get(field):
                raise ValidationError(_('Fill in %s: this request needs it.', label))

    @api.model_create_multi
    def create(self, vals_list):
        step = self.env.su or self.env.context.get('ksw_hr_step') is HR_STEP
        is_team = self.env.su or self.env.user.has_group(TEAM)
        Category = self.env['ksw.hr.desk.category']
        available = None
        for vals in vals_list:
            if not step:
                self._drop_default_workflow_values(vals)
            category = Category.browse(vals.get('category_id'))
            if category.kind == 'redirect':
                raise UserError(_('"%s" has its own request: start it from the catalogue.', category.name))
            if category.kind == 'renewal' and not step:
                raise UserError(_('Licence renewals are raised by the document register.'))
            if not step and not is_team:
                available = Category._available_ids() if available is None else available
                if category.id not in available:
                    raise UserError(_('"%s" is not for your department.', category.name))
            self._check_about(category, vals, trusted=step or is_team)
            self._check_switches(category, vals)
            employee = self.env['hr.employee'].sudo().browse(vals.get('employee_id'))
            if not is_team or not vals.get('channel'):
                vals['channel'] = 'self' if employee.user_id == self.env.user else (
                    'walk_in' if is_team else 'team')
            if not is_team:
                vals.pop('priority', None)
                vals.pop('deadline', None)
            if category.details_required and not (vals.get('description') or '').strip():
                raise ValidationError(_('Describe the request in Details: HR needs it to act.'))
            vals['name'] = self.env['ir.sequence'].next_by_code('ksw.hr.ticket') or '/'
            if category.letter_type and not vals.get('addressed_to'):
                vals['addressed_to'] = _('To Whom It May Concern')
        tickets = super().create(vals_list)
        tickets._relink_orphan_attachments()
        for t in tickets:
            if t.category_id.f_attachment == 'required' and not t.attachment_ids:
                raise at_field(ValidationError(_('Attach the document this request needs.')), t, 'attachment_ids')
            reply = t.employee_id.sudo().user_id
            if not reply and t.raised_by_id and not t.raised_by_id.has_group(TEAM) \
                    and not t.raised_by_id._is_superuser():
                reply = t.raised_by_id
            t._step_write({'x_reply_user_id': reply.id or False})
            if reply:
                t.message_subscribe(partner_ids=reply.partner_id.ids)
        tickets._start()
        tickets._send_template('KSW_hr_helpdesk.mail_template_hr_ticket_received')
        return tickets

    def _ksw_approver(self):
        """Who approves before HR acts, by the category: the employee's manager
        or the business unit's GM (the department's effective GM)."""
        self.ensure_one()
        if self.category_id.approval == 'manager':
            return self.employee_id.sudo().parent_id.user_id
        if self.category_id.approval == 'unit_gm':
            dept = self._ksw_request_department()
            return dept.x_effective_gm_id.user_id or self.business_unit_id.gm_id.user_id
        return self.env['res.users']

    def _start(self):
        """Approval first when the category asks for it, then routing. A request
        raised by its own approver is approved by being raised."""
        to_route = self.browse()
        for t in self:
            if t.category_id.approval == 'none':
                to_route |= t
                continue
            approver = t._ksw_approver()
            if not approver:
                t.message_post(body=_('No approver found for this department: sent straight to HR.'),
                               subtype_xmlid='mail.mt_note')
                to_route |= t
            elif approver == t.raised_by_id:
                t._step_write({'approver_id': approver.id, 'approved_by_id': approver.id,
                               'approved_date': fields.Datetime.now()})
                t.message_post(body=_('Raised by its approver, %s: approved by raising it.', approver.name),
                               subtype_xmlid='mail.mt_note')
                to_route |= t
            else:
                t._step_write({'state': 'approval', 'approver_id': approver.id,
                               'x_step_since': fields.Datetime.now()})
                t._notify(approver.partner_id, Markup(_('Request <b>%(ref)s</b> (%(cat)s) waits for your '
                                                        'approval before HR acts.')) % {
                    'ref': t.name, 'cat': t._safe_category()})
        to_route._route()

    def write(self, vals):
        if not self.env.su and self.env.context.get('ksw_hr_step') is not HR_STEP:
            self._check_manual_write(vals)
        if 'deadline' in vals:
            vals = dict(vals, escalated_date=False)
        return super().write(vals)

    def _check_manual_write(self, vals):
        keys = set(vals)
        if keys & WORKFLOW_FIELDS:
            raise UserError(_('Use the buttons on the request to move it: assign, ask, resolve, withdraw.'))
        for t in self:
            changed = {k for k in keys & FROZEN if t._fields[k].convert_to_write(t[k], t) != vals[k]}
            if changed:
                raise UserError(_('Who the request is for, who raised it and how it came in do not change. '
                                  'Withdraw it and raise a new one.'))
            if keys & COORDINATOR_FIELDS and not (t.x_is_coordinator and not t.is_closed
                                                  and (not t.x_confidential or self.env.user.has_group(MANAGER))):
                raise UserError(_('Only a coordinator changes the category, priority or due date.'))
            if 'response' in keys and not t.x_can_work:
                raise UserError(_('Only the handler writes the response, while the request is open.'))
            if keys & REQUEST_FIELDS and not t.x_can_edit_request:
                raise UserError(_('The request can be changed while HR waits for it, or by HR.'))
            if 'attachment_ids' in keys and not (not t.is_closed and (t.x_is_mine or t.x_is_team)):
                raise UserError(_('Files are added while the request is open.'))
            if keys & HANDLER_FIELDS and not (not t.is_closed and (t.x_can_work or t.x_is_coordinator)):
                raise UserError(_('Only the handler records the agent and the fees, while the request is open.'))
            if 'satisfaction' in keys and not (t.x_is_mine and t.state == 'resolved'):
                raise UserError(_('The employee rates a request once it is resolved.'))
            if 'active' in keys and not self.env.user.has_group(MANAGER):
                raise UserError(_('Only the HR Desk Manager archives requests.'))

    def _drop_default_workflow_values(self, vals):
        """A form sends every field it shows, the invisible ones too (Status =
        Received, Carried Out By = HR...). Those defaults are dropped; any other
        workflow value on a new request is refused."""
        keys = (WORKFLOW_FIELDS | {'raised_by_id'}) & set(vals)
        if not keys:
            return
        defaults = self.default_get(list(keys))
        for key in keys:
            if not vals[key] or vals[key] == defaults.get(key):
                vals.pop(key)
            else:
                raise UserError(_('A new request starts as Received; HR assigns it.'))

    def _step_write(self, vals):
        return self.with_context(ksw_hr_step=HR_STEP).sudo().write(vals)

    def copy(self, default=None):
        raise UserError(_('Raise a new request instead of duplicating one.'))

    # ------------------------------------------------------------------ routing
    def _route(self):
        """The category's default handler, or the coordinators' To Assign list."""
        for t in self:
            handler = t.category_id.default_user_id
            if handler and handler.active and handler.has_group(TEAM) \
                    and handler != t.employee_id.sudo().user_id:
                t._assign_to(handler, by_rule=True)
            else:
                coordinators = self.env['ksw.hr.desk']._managers() if t.x_confidential \
                    else self.env['ksw.hr.desk']._coordinators(t.company_id)
                coordinators -= t.employee_id.sudo().user_id
                if coordinators:
                    t._notify(coordinators.partner_id, Markup(_('New HR request <b>%(ref)s</b> (%(cat)s) '
                                                                'waits to be assigned.')) % {
                        'ref': t.name, 'cat': t._safe_category()})

    def _assign_to(self, user, reason=None, by_rule=False):
        self.ensure_one()
        if user == self.employee_id.sudo().user_id:
            raise UserError(_('%s is the employee of this request: choose someone else.', user.name))
        if not user.has_group(TEAM):
            raise UserError(_('%s is not on the HR Desk Team.', user.name))
        previous = self.user_id
        vals = {'user_id': user.id, 'x_step_since': fields.Datetime.now()}
        if self.state == 'new':
            vals['state'] = 'progress'
        self._step_write(vals)
        self.sudo().message_subscribe(partner_ids=user.partner_id.ids)
        if by_rule:
            body = Markup(_('Assigned to <b>%(who)s</b> by the category rule.')) % {'who': user.name}
        else:
            body = Markup(_('Assigned to <b>%(who)s</b> by %(by)s.')) % {'who': user.name, 'by': self.env.user.name}
        if reason:
            body += Markup('<br/>') + Markup(_('Reason: %s')) % reason
        self._notify(user.partner_id, body + Markup('<br/>') + Markup(_('Due %s.')) % format_datetime(
            self.env, self.x_due_date, dt_format='EEE d MMM, HH:mm'))
        if previous and previous != user:
            self._ksw_count('x_reassign_count')
            self.sudo().message_post(body=Markup(_('No longer with you: reassigned to %s.')) % user.name,
                                     partner_ids=previous.partner_id.ids, subtype_xmlid='mail.mt_note')

    def _notify(self, partners, body):
        self.sudo().message_post(body=body, partner_ids=partners.ids, subtype_xmlid='mail.mt_note',
                                 message_type='comment')

    def _safe_category(self):
        return _('confidential') if self.x_confidential else self.category_id.name

    # ------------------------------------------------------------------ employee emails
    def _ksw_employee_email(self):
        emp = self.employee_id.sudo()
        return emp.work_email or emp.user_id.email or emp.private_email or ''

    def _ksw_employee_lang(self):
        emp = self.employee_id.sudo()
        return emp.user_id.lang or emp.work_contact_id.lang or self.env.lang

    def _send_template(self, xmlid, attachments=None):
        template = self.env.ref(xmlid, raise_if_not_found=False)
        if not template:
            return
        for t in self:
            if t._ksw_employee_email():
                template.sudo().send_mail(t.id, force_send=False, email_values={
                    'attachment_ids': [(4, a.id) for a in (attachments or [])]} if attachments else None)

    # ------------------------------------------------------------------ guards
    def _check_right(self, field, message):
        for t in self:
            if not t[field]:
                raise UserError(message)

    # ------------------------------------------------------------------ actions
    def action_take(self):
        self._check_right('x_can_take', _('Only the HR Desk Team takes a request that is not assigned yet.'))
        for t in self:
            t._assign_to(self.env.user)

    def action_submit(self):
        """The new request form's Submit: the client saves the record first, and
        create() has already routed it; this only confirms it to the requester."""
        self.ensure_one()
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'sticky': False,
            'message': _('%s is sent to HR. Follow it in HR Desk, My HR Requests.', self.name)}}

    def action_open_assign(self):
        self.ensure_one()
        self._check_right('x_can_assign', _('Only the HR Desk Manager and the Coordinators assign requests.'))
        return self._wizard('ksw.hr.ticket.assign.wizard', _('Assign HR Request'))

    def action_open_ask(self):
        self.ensure_one()
        self._check_right('x_can_work', _('Only the handler asks the employee.'))
        return self._wizard('ksw.hr.ticket.ask.wizard', _('Ask the Employee'))

    def action_open_resolve(self):
        self.ensure_one()
        self._check_right('x_can_work', _('Only the handler resolves the request.'))
        return self._wizard('ksw.hr.ticket.resolve.wizard', _('Resolve HR Request'))

    def action_open_withdraw(self):
        self.ensure_one()
        self._check_right('x_can_withdraw', _('Only the employee or whoever raised it withdraws a request.'))
        return self._wizard('ksw.hr.ticket.withdraw.wizard', _('Withdraw HR Request'))

    def _wizard(self, model, name):
        return {'type': 'ir.actions.act_window', 'res_model': model, 'name': name, 'view_mode': 'form',
                'target': 'new', 'context': {'default_ticket_id': self.id}}

    def action_answer_received(self):
        self._check_right('x_can_work', _('Only the handler records the answer.'))
        for t in self:
            if t.state != 'waiting':
                continue
            t._step_write({'state': 'progress', 'x_step_since': fields.Datetime.now()})
            t.message_post(body=_('Answer received by phone or in person, recorded by %s.', self.env.user.name),
                           subtype_xmlid='mail.mt_note')

    def action_reopen(self):
        self._check_right('x_can_reopen', _('Only the handler or a coordinator reopens a request.'))
        for t in self:
            t._step_write({'state': 'progress' if t.user_id else 'new', 'resolved_date': False,
                           'resolved_by_id': False, 'x_step_since': fields.Datetime.now(),
                           'x_reopen_count': t.x_reopen_count + 1})
            t.message_post(body=_('Reopened by %s.', self.env.user.name), subtype_xmlid='mail.mt_note')

    def action_preview_certificate(self):
        self.ensure_one()
        if not self.letter_type or not self.x_is_team:
            raise UserError(_('This request issues no certificate.'))
        return self.env.ref(self._certificate_report_xmlid()).report_action(self)

    def action_open_certificate(self):
        self.ensure_one()
        if not self.letter_attachment_id:
            raise UserError(_('No certificate was issued for this request.'))
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': '/web/content/%s?download=false' % self.letter_attachment_id.id}

    def _certificate_report_xmlid(self):
        return {'salary': 'KSW_hr_helpdesk.action_report_salary_certificate',
                'employment': 'KSW_hr_helpdesk.action_report_employment_certificate'}[self.letter_type]

    # ------------------------------------------------------------------ the steps, called by the dialogs
    def _do_ask(self, question):
        self.ensure_one()
        self._check_right('x_can_work', _('Only the handler asks the employee.'))
        self._step_write({'state': 'waiting', 'question': question, 'waiting_since': fields.Datetime.now(),
                          'x_step_since': fields.Datetime.now()})
        body = Markup(_('<b>Question from HR:</b> %s')) % question
        if self.x_reply_user_id:
            self.sudo().message_post(body=body, partner_ids=self.x_reply_user_id.partner_id.ids,
                                     subtype_xmlid='mail.mt_comment', message_type='comment',
                                     author_id=self.env.user.partner_id.id)
        else:
            self.message_post(body=body, subtype_xmlid='mail.mt_note')
        if self.x_reply_user_id != self.employee_id.sudo().user_id or not self.x_reply_user_id:
            self._send_template('KSW_hr_helpdesk.mail_template_hr_ticket_question')

    def _do_resolve(self, response):
        self.ensure_one()
        self._check_right('x_can_work', _('Only the handler resolves the request.'))
        if is_html_empty(response):
            raise UserError(_('Write the response before resolving: it is what the employee receives.'))
        attachments = self.env['ir.attachment']
        vals = {'state': 'resolved', 'response': response, 'resolved_date': fields.Datetime.now(),
                'resolved_by_id': self.env.user.id, 'x_step_since': fields.Datetime.now()}
        if self.letter_type:
            attachments = self._issue_certificate()
            vals['letter_attachment_id'] = attachments.id
        self._step_write(vals)
        emailed = bool(self._ksw_employee_email())
        self.message_post(body=Markup(_('<b>Resolved</b> by %(who)s.<br/>%(resp)s')) % {
            'who': self.env.user.name, 'resp': self.response or ''}, subtype_xmlid='mail.mt_note',
            attachment_ids=[] if emailed else attachments.ids)
        self._send_template('KSW_hr_helpdesk.mail_template_hr_ticket_resolved', attachments)

    def _issue_certificate(self):
        report = self.env.ref(self._certificate_report_xmlid()).sudo()
        content, kind = report._render_qweb_pdf(report.report_name, res_ids=self.ids)
        return self.env['ir.attachment'].sudo().create({
            'name': '%s - %s.%s' % (self.category_id.name, self.employee_id.sudo().name, kind),
            'raw': content, 'res_model': self._name, 'res_id': self.id,
            'mimetype': 'application/pdf' if kind == 'pdf' else 'text/html',
        })

    def _do_withdraw(self, reason):
        self.ensure_one()
        self._check_right('x_can_withdraw', _('Only the employee or whoever raised it withdraws a request.'))
        self._step_write({'state': 'withdrawn', 'withdraw_reason': reason})
        if self.user_id:
            self._notify(self.user_id.partner_id, Markup(_('Withdrawn by %(who)s: %(why)s')) % {
                'who': self.env.user.name, 'why': reason})
        else:
            self.message_post(body=_('Withdrawn by %(who)s: %(why)s', who=self.env.user.name, why=reason),
                              subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------ approval before HR acts
    def action_approve(self):
        self._check_right('x_can_approve', _('Only the approver named on the request approves it.'))
        for t in self:
            t._step_write({'state': 'new', 'approved_by_id': self.env.user.id,
                           'approved_date': fields.Datetime.now(), 'x_step_since': fields.Datetime.now()})
            t.message_post(body=_('Approved by %s.', self.env.user.name), subtype_xmlid='mail.mt_note')
        self._route()

    def action_open_refuse(self):
        self.ensure_one()
        self._check_right('x_can_approve', _('Only the approver named on the request refuses it.'))
        return self._wizard('ksw.hr.ticket.refuse.wizard', _('Refuse Request'))

    def _do_refuse(self, reason):
        self.ensure_one()
        self._check_right('x_can_approve', _('Only the approver named on the request refuses it.'))
        self._step_write({'state': 'refused', 'refuse_reason': reason, 'x_step_since': fields.Datetime.now()})
        self.message_post(body=_('Refused by %(who)s: %(why)s', who=self.env.user.name, why=reason),
                          subtype_xmlid='mail.mt_note')
        self._send_template('KSW_hr_helpdesk.mail_template_hr_ticket_refused')

    # ------------------------------------------------------------------ Hand Over: HR decides how
    def action_open_hand_over(self):
        self.ensure_one()
        self._check_right('x_can_hand_over', _('Only the handler hands the work over.'))
        return self._wizard('ksw.hr.ticket.handover.wizard', _('Hand Over'))

    def _do_hand_over(self, mode, note, user=None, partner=None, reference=None, fee=None, expected=None):
        self.ensure_one()
        user = user or self.env['res.users']  # _() reads a local named `user` as the uid
        self._check_right('x_can_hand_over', _('Only the handler hands the work over.'))
        if mode == 'colleague':
            if not user or user.share:
                raise UserError(_('Choose the colleague who carries it out.'))
            if user == self.user_id:
                raise UserError(_('You already handle it: hand it to someone else, or carry on yourself.'))
            if user == self.employee_id.sudo().user_id:
                raise UserError(_('%s is the employee of this request: choose someone else.', user.name))
        elif not partner:
            raise UserError(_('Choose the external agent.'))
        vals = {'state': 'handed', 'fulfilment': mode, 'handed_note': note, 'x_step_since': fields.Datetime.now(),
                'x_handover_count': self.x_handover_count + 1,
                'executor_user_id': user.id if mode == 'colleague' else False,
                'agent_partner_id': partner.id if mode == 'external' else False,
                'agent_expected_date': expected or False}
        if mode == 'external':
            vals.update({'agent_reference': reference or False, 'agent_fee': fee or 0.0})
        self._step_write(vals)
        if mode == 'colleague':
            self.sudo().message_subscribe(partner_ids=user.partner_id.ids)
            self._notify(user.partner_id, Markup(_('%(by)s handed you request <b>%(ref)s</b> (%(cat)s):'
                                                   '<br/>%(note)s<br/>Click Work Done on the request when it is done.'))
                         % {'by': self.env.user.name, 'ref': self.name, 'cat': self._safe_category(), 'note': note})
        else:
            # The agent's name stays out of the message: every internal user reads
            # the chatter, and the agent is HR's business (HR-only field, shown in
            # How It Is Done).
            self.message_post(body=Markup(_('Handed to an external agent, expected back %(date)s.<br/>%(note)s')) % {
                'date': format_date(self.env, expected) if expected else '-', 'note': note},
                subtype_xmlid='mail.mt_note')

    def action_open_work_done(self):
        self.ensure_one()
        self._check_right('x_can_work_done', _('Only the colleague it was handed to reports the work done.'))
        return self._wizard('ksw.hr.ticket.work.done.wizard', _('Work Done'))

    def _do_work_done(self, note):
        self.ensure_one()
        self._check_right('x_can_work_done', _('Only the colleague it was handed to reports the work done.'))
        self._step_write({'state': 'progress', 'x_step_since': fields.Datetime.now()})
        self._notify(self.user_id.partner_id, Markup(_('%(who)s finished the work on <b>%(ref)s</b>:<br/>%(note)s'))
                     % {'who': self.env.user.name, 'ref': self.name, 'note': note})

    def action_take_back(self):
        self._check_right('x_can_take_back', _('Only the handler or a coordinator takes the work back.'))
        for t in self:
            colleague = t.executor_user_id if t.fulfilment == 'colleague' else self.env['res.users']
            t._step_write({'state': 'progress', 'x_step_since': fields.Datetime.now()})
            if colleague:
                t._notify(colleague.partner_id, Markup(_('%(who)s took <b>%(ref)s</b> back: nothing more is needed '
                                                         'from you.')) % {'who': self.env.user.name, 'ref': t.name})
            else:
                t.message_post(body=_('Back from the external agent, recorded by %s.', self.env.user.name),
                               subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------ the reply ends the wait
    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        if kwargs.get('message_type') == 'comment' and not self.env.context.get('ksw_hr_step'):
            author = message.author_id
            back = self.filtered(lambda t: t.state == 'waiting' and t.x_reply_user_id
                                 and t.x_reply_user_id.partner_id == author)
            for t in back:
                t._step_write({'state': 'progress', 'x_step_since': fields.Datetime.now()})
                if t.user_id:
                    t._notify(t.user_id.partner_id, Markup(_('%s answered: the request is back with you.'))
                              % author.name)
        return message

    # ------------------------------------------------------------------ overdue, once a day
    @api.model
    def _cron_report_overdue(self):
        """Every open request past its due date that was not reported yet:
        all of them, not only yesterday's (gotcha #36). A new due date set by a
        coordinator clears the stamp, so it is reported again if missed."""
        Desk = self.env['ksw.hr.desk'].sudo()
        overdue = self.sudo().search([('is_closed', '=', False), ('x_due_date', '<', fields.Datetime.now()),
                                      ('escalated_date', '=', False)])
        for company in overdue.company_id:
            batch = overdue.filtered(lambda t: t.company_id == company)
            desk = Desk._get_desk(company)
            plain = batch.filtered(lambda t: not t.x_confidential)
            confidential = batch - plain
            if plain:
                desk._post_digest(Desk._coordinators(company).partner_id,
                                  _('%s HR requests are past their due date', len(plain)), plain)
            if confidential:
                desk._post_digest(Desk._managers().partner_id,
                                  _('%s confidential HR requests are past their due date', len(confidential)),
                                  confidential)
            batch._step_write({'escalated_date': fields.Datetime.now()})
        return True

    # ------------------------------------------------------------------ certificates
    def _ksw_certificate_data(self):
        """The figures a certificate states, read with sudo after the role
        check (wage and ID are HR-gated fields; gotcha #5)."""
        self.ensure_one()
        emp = self.employee_id.sudo()
        versions = emp.version_ids.filtered('contract_date_start')
        joined = min(versions.mapped('contract_date_start')) if versions else False
        ver = emp.current_version_id
        basic = ver.wage or 0.0
        housing = getattr(ver, 'hra', 0.0) or 0.0
        transport = getattr(ver, 'travel_allowance', 0.0) or 0.0
        other = sum(getattr(ver, f, 0.0) or 0.0 for f in (
            'da', 'meal_allowance', 'medical_allowance', 'other_allowance',
            'mobile_allowance', 'collection_commission_allowance'))
        return {
            'emp': emp,
            'company': self.company_id,
            'id_no': ver.ssnid or emp.ssnid or '',
            'employee_no': getattr(emp, 'x_employee_no', '') or '',
            'nationality_en': emp.country_id.with_context(lang='en_US').name or '',
            'nationality_ar': emp.country_id.with_context(lang='ar_001').name or '',
            'job': emp.job_id.with_context(lang='en_US').name or emp.job_title or '',
            'job_ar': emp.job_id.with_context(lang='ar_001').name or emp.job_title or '',
            'joined': joined,
            'joined_txt': joined.strftime('%d/%m/%Y') if joined else '',
            'basic': basic, 'housing': housing, 'transport': transport, 'other': other,
            'total': basic + housing + transport + other,
            'currency': self.company_id.currency_id,
            'issued': fields.Date.context_today(self).strftime('%d/%m/%Y'),
            'addressed_to': self.addressed_to or 'To Whom It May Concern',
        }
