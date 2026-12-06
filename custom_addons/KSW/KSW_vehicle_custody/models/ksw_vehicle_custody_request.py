from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.exceptions import RedirectWarning, UserError, ValidationError

from odoo.addons.KSW_documents.models.ksw_document_import import LICENCE_FOR

# Employee details the form records. Copied onto the form when the employee is
# chosen, never computed: the paper is a record of that day, and a later
# change of phone or iqama must not rewrite a signed form.
_EMPLOYEE_SNAPSHOT = ('name', 'emp_no', 'iqama', 'phone')

KINDS = [
    # Flow 1: the vehicle leaves its department; the custodian hands it in
    # and the workshop receives it. Part of a release request (one GM decision).
    ('hand_in', 'Hand In (Release)'),
    # Flow 2: a department receives a vehicle and names its new custodian.
    ('receive', 'Receive (New Driver)'),
    # Flow 3: one vehicle, two drivers, same department (vacation, suspension…).
    ('driver_change', 'Driver Change'),
    # Flow 4: the custodian goes on vacation; a relief driver holds the
    # vehicle until his return is confirmed, then it goes back to him.
    ('relief', 'Vacation Relief'),
    ('relief_return', 'Return from Vacation'),
]
# Kinds that hand the vehicle to a named new user.
TO_NEW_USER = ('receive', 'driver_change', 'relief', 'relief_return')

DOCUMENT_TYPES = [
    ('traffic_license', 'Traffic License'),
    ('insurance', 'Insurance Letter'),
    ('inspection_card', 'Periodic Inspection'),
    ('operation_card', 'Operation Card'),
    ('driver_card', 'Driver Card'),
    ('other', 'Other'),
]
# Papers of public transport (Naql) only, as in the documents register: a
# vehicle registered private or private transport has none to hand over.
PUBLIC_ONLY_DOCUMENTS = ('operation_card', 'driver_card')

HR_GROUP = 'KSW_vehicle_custody.group_custody_hr'
ACCOUNTING_GROUP = 'KSW_vehicle_custody.group_custody_accounting'
# A form still on its way: its new user is spoken for, its vehicle is busy.
OPEN_STATES = ('draft', 'workshop', 'inspection')
WORKSHOP_GROUP = 'KSW_workshop.group_workshop_technician'
CLOSED_STATES = ('done', 'refused', 'cancelled')
# Moved only by the buttons (and the flows that open the forms).
# Who held the vehicle: set by the system when the form opens, never typed.
PREVIOUS_FIELDS = ('previous_employee_id', 'previous_holder', 'previous_name', 'previous_emp_no',
                   'previous_iqama', 'previous_phone')
PROTECTED_FIELDS = ('state', 'workshop_request_id', 'workshop_id', 'inspection_id', 'handover_by_id', 'done_date',
                    'gov_update_required', 'logisti_done', 'logisti_by_id', 'logisti_date', 'tamm_done', 'tamm_by_id',
                    'tamm_date', 'x_step_since', 'x_escalated_on')


class KswVehicleCustodyRequest(models.Model):
    """Vehicle Handover Form «نموذج تسليم واستلام المركبة» (was HR-12):
    executing a decision, never carrying it (the GM decides a vehicle
    request, a supervisor decides a driver change in his department).

    One sequence for every kind (user, 2026-12-06):
        Supervisor (or the GM's decision) → Workshop
        → [Vehicle Inspection Form: the workshop's findings, Accounting's
           values, then back to the workshop]
        → Workshop confirms the handover = Done: custody passes, HR updates
          logisti.sa and TAMM.
    The inspection comes BEFORE the handover, always for an Isuzu, for any
    other vehicle only when the workshop reports misuse. No HR step, no
    signature, no scan.
    """
    _name = 'ksw.vehicle.custody.request'
    _description = 'Vehicle Handover Form'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(default='New', copy=False, readonly=True)
    kind = fields.Selection(KINDS, string='Request Type', required=True, readonly=True, tracking=True)
    state = fields.Selection([
        ('draft', 'Supervisor'),
        ('workshop', 'Workshop: Handover'),
        ('inspection', 'Vehicle Inspection'),
        ('done', 'Done'),
        ('refused', 'Refused'),
        ('cancelled', 'Cancelled'),
    ], default='draft', required=True, tracking=True, copy=False, index=True)
    form_date = fields.Date(string='Date', required=True, default=fields.Date.context_today)

    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', required=True, index=True,
                                 ondelete='restrict',
                                 domain="[('x_is_own_fleet', '=', True), ('x_department_id', 'in', allowed_department_ids)]")
    plate_number = fields.Char(related='vehicle_id.plate_number', string='Plate Number')
    vehicle_type = fields.Selection(related='vehicle_id.vehicle_type', string='Vehicle Type')
    department_id = fields.Many2one('hr.department', string='Requesting Department', index=True,
                                    domain="[('id', 'in', allowed_department_ids)]")
    allowed_department_ids = fields.Many2many('hr.department', compute='_compute_allowed_department_ids')
    # The workshop that handles this form: workshop staff see and act on
    # their own workshop's forms only, as with workshop requests. Set when the
    # form is opened (its checkup's workshop, or the receiving department's
    # home workshop); a plain field, so it does not move afterwards.
    workshop_id = fields.Many2one('ksw.workshop', string='Workshop', index=True, readonly=True)
    workshop_request_id = fields.Many2one('ksw.workshop.request', string='Workshop Request',
                                          readonly=True, index=True, ondelete='set null', copy=False)
    # Stored so the "waiting for me" search does not depend on the user
    # reading workshop requests (HR cannot).
    workshop_state = fields.Selection(related='workshop_request_id.state', string='Workshop Request Status',
                                      store=True)
    origin = fields.Char(readonly=True, help='The release request or transfer this form belongs to.')
    fleet_request_id = fields.Many2one('ksw.fleet.request', string='Release Request', readonly=True,
                                       index=True, ondelete='set null', copy=False)
    move_id = fields.Many2one('ksw.fleet.move', string='Transfer', readonly=True, index=True,
                              ondelete='set null', copy=False)

    # Previous vehicle user / بيانات المستخدم القديم: never typed. It is who
    # holds the vehicle when the form opens (its custodian, or the driver the
    # workshop holds it for); with nobody, the label says why (stopped, in the
    # holding pool, at the workshop). User, 2026-12-06.
    previous_employee_id = fields.Many2one('hr.employee', string='Previous User', readonly=True)
    previous_holder = fields.Char(string='Held By', readonly=True,
                                  help='Who held the vehicle when the form was opened.')
    previous_name = fields.Char(string='Previous User Name')
    previous_emp_no = fields.Char(string='Previous User Emp. No')
    previous_iqama = fields.Char(string='Previous User ID #')
    previous_phone = fields.Char(string='Previous User Phone')
    # New vehicle user / بيانات المستخدم الجديد
    new_employee_id = fields.Many2one('hr.employee', string='New User',
                                      domain="[('id', 'in', allowed_new_employee_ids)]")
    # The public model, same ids: a supervisor reads no hr.employee rows.
    allowed_new_employee_ids = fields.Many2many('hr.employee.public', compute='_compute_allowed_new_employee_ids')
    new_name = fields.Char(string='New User Name')
    new_emp_no = fields.Char(string='New User Emp. No')
    new_iqama = fields.Char(string='New User ID #')
    new_phone = fields.Char(string='New User Phone')

    # Vacation relief: the leave behind it, whose driver gets the vehicle back.
    leave_id = fields.Many2one('hr.leave', string='Vacation', readonly=True, index=True, ondelete='set null')
    owner_employee_id = fields.Many2one('hr.employee', string='Driver on Vacation', readonly=True, index=True)
    leave_date_from = fields.Date(related='leave_id.request_date_from', string='Away From')
    leave_date_to = fields.Date(related='leave_id.request_date_to', string='Away Until')
    relief_parked = fields.Boolean(string='Parked', readonly=True, copy=False,
                                   help='No relief driver: the vehicle waits for its driver.')
    change_reason = fields.Selection([
        ('vacation', 'Vacation'),
        ('suspension', 'Suspension'),
        ('other', 'Other'),
    ], string='Reason for User Change')
    change_reason_note = fields.Char(string='Reason Details')
    workshop_reason = fields.Text(string='Reason to Hand Over to the Workshop')
    supervisor_id = fields.Many2one('hr.employee', string='Supervisor')

    # The paper documents once ticked at the handover. Vehicle documents are
    # electronic (register checked at Submit), so no new lines since
    # 2026-12-06; kept for the old forms.
    document_ids = fields.One2many('ksw.vehicle.custody.document', 'request_id', string='Documents')
    new_position = fields.Char(string='Position')
    license_type = fields.Char(string='License Type')
    license_expiry = fields.Date(string='License Expiry')

    # The workshop's handover / تسليم الورشة
    handover_datetime = fields.Datetime(string='Handed Over On', copy=False)
    handover_by_id = fields.Many2one('res.users', string='Handover Confirmed By', readonly=True, copy=False)
    # Any vehicle but an Isuzu is inspected only when the workshop reports
    # misuse (an Isuzu always is: its checklist exists for it).
    misuse_detected = fields.Boolean(string='Any Misuse Detected?', copy=False)
    misuse_note = fields.Text(string='Misuse Details', copy=False)
    # The vehicle inspection form, a separate document (user, 2026-12-06).
    inspection_id = fields.Many2one('ksw.vehicle.inspection', string='Vehicle Inspection Form', readonly=True,
                                    copy=False, index=True, ondelete='set null')
    inspection_state = fields.Selection(related='inspection_id.state', string='Inspection Status')
    inspection_total = fields.Float(related='inspection_id.total_value', string='Total Value')
    done_date = fields.Datetime(string='Done On', readonly=True, copy=False, index=True)
    # After the handover HR updates the government systems: the shipping
    # lines on logisti.sa and the actual user on TAMM. Old forms (before this
    # step existed) are not asked for it.
    gov_update_required = fields.Boolean(readonly=True, copy=False)
    logisti_done = fields.Boolean(string='logisti.sa Updated', readonly=True, copy=False)
    logisti_by_id = fields.Many2one('res.users', string='logisti.sa Updated By', readonly=True, copy=False)
    logisti_date = fields.Datetime(string='logisti.sa Updated On', readonly=True, copy=False)
    tamm_done = fields.Boolean(string='TAMM Updated', readonly=True, copy=False)
    tamm_by_id = fields.Many2one('res.users', string='TAMM Updated By', readonly=True, copy=False)
    tamm_date = fields.Datetime(string='TAMM Updated On', readonly=True, copy=False)
    # Maintenance while the user handing the vehicle over held it (display only).
    history_start = fields.Date(string='Custodian Since', compute='_compute_history', compute_sudo=True)
    history_html = fields.Html(string='Maintenance History', compute='_compute_history', compute_sudo=True,
                               sanitize=False)
    receiver_name = fields.Char(string='Vehicle Receiver')
    deliverer_name = fields.Char(string='Vehicle Handed Over By')
    workshop_official_name = fields.Char(string='Workshop Official')

    refuse_reason = fields.Text(readonly=True, copy=False)

    # Home ▸ Waiting for you, and the "Waiting for Me" filter.
    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action', string='Waiting for Me')
    x_can_supervisor = fields.Boolean(compute='_compute_permissions')
    # Who the form waits for now, in one word, for the list.
    x_waiting_on = fields.Selection([
        ('supervisor', 'Waiting for Supervisor'),
        ('workshop', 'Waiting for Workshop'),
        ('inspection', 'Waiting for Workshop (Inspection)'),
        ('accounting', 'Waiting for Accounting'),
        ('handover', 'Waiting for Workshop (Handover)'),
        ('gov_update', 'Done · logisti.sa / TAMM to Update'),
        ('done', 'Done'),
        ('refused', 'Refused'),
        ('cancelled', 'Cancelled'),
    ], string='Status', compute='_compute_waiting_on')
    x_can_workshop = fields.Boolean(compute='_compute_permissions')
    x_can_gov = fields.Boolean(compute='_compute_permissions')
    # TAMM updated through the TAMM module (KSW_tamm): the tick follows its
    # request, and the manual button is not offered (one home, user 2026-12-06).
    x_tamm_auto = fields.Boolean(compute='_compute_tamm_auto')
    # Age of the current step: shown on the lists and Home, and the reason a
    # step waiting too long is escalated (user, 2026-12-06).
    x_step_since = fields.Datetime(string='At This Step Since', readonly=True, copy=False,
                                   default=fields.Datetime.now)
    x_step_days = fields.Integer(string='Days Waiting', compute='_compute_step_days')
    x_escalated_on = fields.Date(string='Escalated On', readonly=True, copy=False)
    x_needs_inspection = fields.Boolean(compute='_compute_needs_inspection')
    # Inspected and valued: the workshop may hand the vehicle over now.
    x_inspection_ready = fields.Boolean(compute='_compute_needs_inspection')
    # The system administrator: may act on any open step to unblock a form
    # (a fallback, not a role: the steps stay in their owners' inbox).
    x_is_admin = fields.Boolean(compute='_compute_permissions')

    @api.depends('vehicle_id.vehicle_type', 'misuse_detected', 'inspection_id.state')
    def _compute_needs_inspection(self):
        for form in self:
            form.x_needs_inspection = form.vehicle_type == 'isuzu' or form.misuse_detected
            form.x_inspection_ready = form.inspection_id.state == 'done'

    @api.depends('vehicle_id', 'department_id', 'kind', 'previous_employee_id')
    def _compute_allowed_new_employee_ids(self):
        """Who may be offered as the new user: only people who could take it."""
        for form in self:
            vehicle = form.vehicle_id.sudo()
            department = form._new_user_department()
            if not (vehicle and department):
                form.allowed_new_employee_ids = False
                continue
            allowed = self._ksw_driver_candidates(vehicle, department, form=form) - form.previous_employee_id.sudo()
            form.allowed_new_employee_ids = self.env['hr.employee.public'].sudo().browse(allowed.ids)

    def _new_user_department(self):
        """A receipt's driver is the receiving department's; any other the vehicle's."""
        self.ensure_one()
        return self.department_id if self.kind == 'receive' else self.vehicle_id.sudo().x_department_id

    # ------------------------------------------------------------------
    # Who may take a vehicle: one place, read by the picker, by Submit, by
    # the release's vehicle plan, and (in part) by the custody move itself.
    # ------------------------------------------------------------------
    @api.model
    def _ksw_driver_candidates(self, vehicle, department, form=None):
        Employee = self.env['hr.employee'].sudo()
        people = Employee.search([('department_id', 'child_of', department.id)])
        if vehicle._ksw_is_driven():
            held = self.env['ksw.fleet.vehicle'].sudo().search([
                ('x_custodian_id', 'in', people.ids), ('vehicle_type', '!=', 'tank'), ('id', '!=', vehicle.id)])
            counts = {}
            for other in held:
                counts[other.x_custodian_id.id] = counts.get(other.x_custodian_id.id, 0) + 1
            people = people.filtered(lambda e: counts.get(e.id, 0) < max(e.x_vehicle_limit, 1))
        reserved = self._ksw_driver_reservations(people, vehicle, form=form)
        return people.filtered(lambda e: e.id not in reserved)

    @api.model
    def _ksw_driver_reservations(self, employees, vehicle, form=None):
        """{employee id: where he is already spoken for}. Extended by the
        bridges that plan handovers of their own (a release's vehicles)."""
        found = {}
        # A driver change still in draft is an intention (it is done at
        # submit); a receipt in draft comes from a GM decision and binds.
        for other in self.sudo().search([('new_employee_id', 'in', employees.ids), ('kind', '!=', 'hand_in'),
                                         ('id', '!=', form.id if form else 0), '|',
                                         ('state', 'in', ('workshop', 'inspection')),
                                         '&', ('state', '=', 'draft'), ('kind', '=', 'receive')]):
            found.setdefault(other.new_employee_id.id, _('%(e)s is already the new user of %(v)s on %(f)s.',
                                                         e=other.new_employee_id.name, v=other.vehicle_id.name,
                                                         f=other.name))
        return found

    @api.model
    def _ksw_driver_problems(self, employee, vehicle, department, form=None):
        """Why this employee cannot take this vehicle ([] when he can). The
        licence is checked apart: it is the one HR can fix."""
        employee, vehicle = employee.sudo(), vehicle.sudo()
        problems = []
        if not employee.active:
            problems.append(_('%s is archived.', employee.name))
        if not vehicle._ksw_is_driven():
            problems.append(_('%s is a Tedder: whoever drives its head answers for it.', vehicle.name))
        other = vehicle._ksw_custody_full(employee) if vehicle._ksw_is_driven() else vehicle.browse()
        if other:
            problems.append(_('%(e)s already answers for %(o)s, as many vehicles as he may hold (%(n)s).',
                              e=employee.name, o=', '.join(other.mapped('name')),
                              n=max(employee.x_vehicle_limit, 1)))
        if department and employee.department_id not in self.env['hr.department'].sudo().search(
                [('id', 'child_of', department.id)]):
            problems.append(_('%(e)s is not in %(d)s.', e=employee.name, d=department.name))
        reserved = self._ksw_driver_reservations(employee, vehicle, form=form).get(employee.id)
        if reserved:
            problems.append(reserved)
        return problems

    @api.model
    def _ksw_licence_problem(self, employee, vehicle):
        """A licence of the wrong class: HR cannot fix it by registering it."""
        employee, vehicle = employee.sudo(), vehicle.sudo()
        licence = self._ksw_register_licence(employee)
        allowed = LICENCE_FOR.get(vehicle.vehicle_type)
        known = {c for classes in LICENCE_FOR.values() for c in classes} | {'خاصة'}
        if licence and allowed and licence.license_class in known and licence.license_class not in allowed:
            return _('%(e)s holds a %(c)s licence; %(v)s needs %(n)s.', e=employee.name, c=licence.license_class,
                     v=vehicle.name, n=_(' or ').join(allowed))
        return False

    @api.model
    def _ksw_document_gaps(self, employee, vehicle):
        """[(owner, type, 'missing' | 'expired')]: what the register lacks for
        this handover. The vehicle's papers, and the new driver's as the
        custodian he is about to be; only the types HR checks at a handover."""
        gaps = []
        vehicle = vehicle.sudo()
        for doc_type, status in vehicle._ksw_handover_gaps().get(vehicle.id, []):
            gaps.append((vehicle, doc_type, status))
        if employee:
            employee = employee.sudo().with_context(ksw_as_custodian=True)
            for doc_type, status in employee._ksw_handover_gaps().get(employee.id, []):
                gaps.append((employee, doc_type, status))
        return gaps

    @api.model
    def _ksw_gap_label(self, owner, doc_type, status):
        return _('%(o)s: %(t)s (%(s)s)', o=owner.name, t=doc_type.name,
                 s=_('missing') if status == 'missing' else _('expired'))

    @api.model
    def _ksw_request_documents(self, employee, vehicle, reason, origin):
        """Document requests to HR for every gap (reusing the open ones)."""
        Request = self.env['ksw.document.request']
        requests = Request
        for owner, doc_type, _status in self._ksw_document_gaps(employee, vehicle):
            request = Request._ksw_open_for(owner, doc_type)
            if not request:
                request = Request.create({'type_id': doc_type.id, owner._name == 'ksw.fleet.vehicle' and
                                          'vehicle_id' or 'employee_id': owner.id,
                                          'reason': reason, 'origin': origin})
            requests |= request
        return requests

    @api.model
    def _ksw_documents_requested_note(self, requests):
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'title': _('Requested from HR'),
            'message': _('%s: HR registers them. Follow them in My Document Requests; you are told as each is '
                         'registered, then submit again.', ', '.join(requests.mapped('name')))}}

    @api.model
    def _ksw_check_documents(self, employee, vehicle, action_xmlid, context, can_request):
        """Refuse the handover while the register lacks a checked document;
        when the caller may ask HR, the message carries the button."""
        wrong_class = self._ksw_licence_problem(employee, vehicle) if employee else False
        if wrong_class:
            raise UserError(wrong_class)
        gaps = self._ksw_document_gaps(employee, vehicle)
        if not gaps:
            return
        Request = self.env['ksw.document.request']
        lines, unrequested = [], False
        for owner, doc_type, status in gaps:
            open_request = Request._ksw_open_for(owner, doc_type)
            label = self._ksw_gap_label(owner, doc_type, status)
            if open_request:
                label += ' ' + _('[HR has %(r)s since %(d)s]', r=open_request.name,
                                 d=fields.Date.to_date(open_request.create_date))
            else:
                unrequested = True
            lines.append('• ' + label)
        message = _('%s cannot change hands until the documents register holds:', vehicle.sudo().name) \
            + '\n' + '\n'.join(lines)
        if unrequested and can_request:
            raise RedirectWarning(message, action_xmlid, _('Request Them from HR'), context)
        raise UserError(message)

    def _check_new_driver(self):
        """Submit and HR: the new user may take the vehicle, and the register
        holds what the handover needs (his and the vehicle's)."""
        for form in self.filtered(lambda f: f.kind in TO_NEW_USER):
            employee, vehicle = form.new_employee_id.sudo(), form.vehicle_id.sudo()
            problems = self._ksw_driver_problems(employee, vehicle, form._new_user_department(), form=form)
            if problems:
                raise UserError('\n'.join(problems))
            self._ksw_check_documents(
                employee, vehicle, 'KSW_vehicle_custody.action_request_new_user_licence',
                {'active_model': form._name, 'active_id': form.id, 'active_ids': [form.id]},
                can_request=form.state == 'draft')

    def action_cancel_draft(self):
        """The supervisor drops a driver change he has not confirmed."""
        for form in self:
            if form.kind != 'driver_change' or not form.x_can_supervisor:
                raise UserError(_('Only a driver change still with its supervisor is cancelled here.'))
        self._ksw_cancel(_('Cancelled by %s before it was confirmed.', self.env.user.name))
        return True

    def action_request_documents(self):
        self.ensure_one()
        if not self.x_can_supervisor:
            raise UserError(_('%s is not waiting for the supervisor.', self.name))
        requests = self._ksw_request_documents(
            self.new_employee_id.sudo(), self.vehicle_id.sudo(),
            _('Handover of %(v)s', v=self.vehicle_id.sudo().name), self.name)
        if not requests:
            raise UserError(_('The register already holds what this handover needs.'))
        return self._ksw_documents_requested_note(requests)

    @api.depends_context('uid')
    def _compute_allowed_department_ids(self):
        Department = self.env['hr.department']
        domain = [('x_fleet_holder', '=', True)]
        if not self._is_hr() and not self.env['ksw.fleet.request']._ksw_fleet_is_gm():
            domain.append(('id', 'in', self.env.user._ksw_fleet_department_ids()))
        allowed = Department.search(domain)
        for form in self:
            form.allowed_department_ids = allowed

    @api.depends('state', 'inspection_id.state', 'gov_update_required', 'logisti_done', 'tamm_done')
    def _compute_waiting_on(self):
        for form in self:
            if form.state == 'draft':
                form.x_waiting_on = 'supervisor'
            elif form.state == 'workshop':
                form.x_waiting_on = 'handover' if form.inspection_id.state == 'done' else 'workshop'
            elif form.state == 'inspection':
                form.x_waiting_on = 'accounting' if form.inspection_id.state == 'accounting' else 'inspection'
            elif form.state == 'done':
                form.x_waiting_on = 'gov_update' if form._gov_update_open() else 'done'
            else:
                form.x_waiting_on = form.state

    @api.depends('x_step_since', 'state')
    def _compute_step_days(self):
        now = fields.Datetime.now()
        for form in self:
            open_step = form.state in OPEN_STATES or form._gov_update_open()
            form.x_step_days = (now - form.x_step_since).days if open_step and form.x_step_since else 0

    def _compute_tamm_auto(self):
        self.x_tamm_auto = False

    def _gov_update_open(self):
        self.ensure_one()
        return self.state == 'done' and self.gov_update_required and not (self.logisti_done and self.tamm_done)

    @api.depends_context('uid')
    @api.depends('state', 'department_id', 'gov_update_required', 'logisti_done', 'tamm_done')
    def _compute_permissions(self):
        is_admin = self._is_admin()
        is_hr = self._is_hr() or is_admin
        is_workshop = is_admin or self.env.user.has_group(WORKSHOP_GROUP)
        workshops = set(self.env.user._ksw_workshop_scope_ids()) if not is_admin else None
        scope = set(self.env.user._ksw_fleet_department_ids())
        for form in self:
            form.x_is_admin = is_admin
            form.x_can_supervisor = form.state == 'draft' and (form.department_id.id in scope or is_hr)
            form.x_can_workshop = is_workshop and form.state == 'workshop' \
                and (workshops is None or form.workshop_id.id in workshops)
            form.x_can_gov = is_hr and form._gov_update_open()

    @api.model
    def _pending_domain(self):
        """Forms waiting for the current user, whatever his role. The
        inspection step lives on the inspection form (its own Home item)."""
        user = self.env.user
        scope = user._ksw_fleet_department_ids()
        mine = [['&', ('state', '=', 'draft'), '|',
                 '&', ('kind', 'in', ('receive', 'relief')), ('department_id', 'in', scope),
                 '&', ('kind', '=', 'driver_change'), ('create_uid', '=', user.id)]]
        if self._is_hr():
            mine.append(['&', '&', ('state', '=', 'done'), ('gov_update_required', '=', True),
                         '|', ('logisti_done', '=', False), ('tamm_done', '=', False)])
        if user.has_group(WORKSHOP_GROUP):
            mine.append(['&', ('state', '=', 'workshop'), ('workshop_id', 'in', user._ksw_workshop_scope_ids())])
        return Domain.OR(mine)

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(self._pending_domain()).ids)
        for form in self:
            form.x_is_pending_my_action = form.id in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain

    def action_open_fleet_request(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.fleet.request',
                'res_id': self.fleet_request_id.id, 'view_mode': 'form'}

    @api.model
    def _is_hr(self):
        return self.env.su or self.env.user.has_group(HR_GROUP)

    @api.model
    def _is_admin(self):
        return self.env.su or self.env.user.has_group('base.group_system')

    # ------------------------------------------------------------------
    # Employee snapshot
    # ------------------------------------------------------------------
    @api.model
    def _employee_snapshot(self, employee, prefix):
        employee = employee.sudo()
        if not employee:
            return {f'{prefix}_{key}': False for key in _EMPLOYEE_SNAPSHOT}
        # x_employee_no comes from KSW_payroll; this module does not depend on it.
        emp_no = employee['x_employee_no'] if 'x_employee_no' in employee._fields else False
        return {
            f'{prefix}_name': employee.name,
            f'{prefix}_emp_no': emp_no or employee.barcode or False,
            f'{prefix}_iqama': employee.identification_id or False,
            f'{prefix}_phone': employee.mobile_phone or employee.work_phone or False,
        }


    @api.onchange('new_employee_id')
    def _onchange_new_employee_id(self):
        self.update(self._employee_snapshot(self.new_employee_id, 'new'))
        employee = self.new_employee_id.sudo()
        if employee and not self.new_position:
            self.new_position = employee.job_title or employee.job_id.name

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        if self.vehicle_id and self.kind == 'driver_change':
            vals = self._ksw_previous_holder(self.vehicle_id)
            self.update(dict(vals, **self._employee_snapshot(
                self.env['hr.employee'].browse(vals['previous_employee_id']), 'previous')))
            self.department_id = self.vehicle_id.sudo().x_department_id

    def _fill_snapshots(self, vals):
        for prefix in ('previous', 'new'):
            field = f'{prefix}_employee_id'
            if field in vals and f'{prefix}_name' not in vals:
                vals.update(self._employee_snapshot(self.env['hr.employee'].browse(vals[field]), prefix))
        return vals

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') or vals['name'] == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('ksw.vehicle.custody.request') or 'New'
            # `kind` is readonly on the form, so the client never sends it: it
            # arrives as the action's default_kind, which super() would only
            # apply after the guard below.
            if 'kind' not in vals and self.env.context.get('default_kind'):
                vals['kind'] = self.env.context['default_kind']
            if not self.env.su:
                # Only a supervisor's driver change is raised by hand; the
                # other kinds come from the release, transfer and leave flows.
                if vals.get('kind') != 'driver_change':
                    raise UserError(_('Only a driver change is raised by hand. Hand-ins, receipts and '
                                      'vacation reliefs come from vehicle releases, transfers and leaves.'))
                for key in PROTECTED_FIELDS + PREVIOUS_FIELDS:
                    vals.pop(key, None)
            vehicle = self.env['ksw.fleet.vehicle'].sudo().browse(vals.get('vehicle_id'))
            if vals.get('kind') in ('driver_change', 'relief', 'relief_return') and vehicle:
                vals.update(self._ksw_previous_holder(vehicle))
                vals.setdefault('department_id', vehicle.x_department_id.id)
            elif vals.get('previous_employee_id') and not vals.get('previous_holder'):
                vals['previous_holder'] = self.env['hr.employee'].sudo().browse(vals['previous_employee_id']).name
            self._fill_snapshots(vals)
        forms = super().create(vals_list)
        forms._check_driver_change_scope()
        forms._check_one_open_form()
        forms._sync_activities()
        return forms

    def write(self, vals):
        if not self.env.su and self.filtered(lambda f: f.state in CLOSED_STATES) \
                and set(vals) - {'message_main_attachment_id'}:
            raise UserError(_('A done, refused or cancelled handover form cannot be changed.'))
        if not self.env.su and set(PROTECTED_FIELDS + ('kind',)) & set(vals):
            raise UserError(_('Use the buttons to move a handover form on.'))
        if not self.env.su and set(PREVIOUS_FIELDS) & set(vals):
            raise UserError(_('The previous user is who holds the vehicle; it is not typed.'))
        if 'vehicle_id' in vals:
            vals = dict(vals)
            for form in self.filtered(lambda f: f.kind == 'driver_change'):
                vehicle = self.env['ksw.fleet.vehicle'].sudo().browse(vals['vehicle_id'])
                super(KswVehicleCustodyRequest, form.sudo()).write(
                    self._fill_snapshots(self._ksw_previous_holder(vehicle)))
        res = super().write(self._fill_snapshots(dict(vals)))
        if 'department_id' in vals or 'vehicle_id' in vals:
            self._check_driver_change_scope()
        return res

    @api.model
    def _ksw_previous_holder(self, vehicle):
        """Who holds the vehicle now: its custodian; else the driver an open
        workshop visit holds it for; else why nobody does."""
        vehicle = vehicle.sudo()
        employee = vehicle.x_custodian_id
        # Visits started before 2026-12-06 took the vehicle from its driver.
        visit = self.env['ksw.workshop.request'].sudo().search(
            [('vehicle_id', '=', vehicle.id), ('state', 'in', ('new', 'in_progress')),
             ('x_custodian_on_hold_id', '!=', False)], limit=1) if not employee else False
        at_workshop = vehicle.x_at_workshop_request_id if employee else False
        if employee and at_workshop:
            label = _('%(e)s (at the workshop, %(r)s)', e=employee.name, r=at_workshop.name)
        elif employee:
            label = employee.name
        elif visit:
            employee = visit.x_custodian_on_hold_id
            label = _('%(e)s (at the workshop, %(r)s)', e=employee.name, r=visit.name)
        elif 'x_is_stopped' in vehicle._fields and vehicle.x_is_stopped:
            label = _('Nobody: the vehicle is stopped')
        elif vehicle.x_allocation_state == 'holding':
            label = _('Nobody: held by the workshop (holding pool)')
        else:
            label = _('Nobody')
        return {'previous_employee_id': employee.id or False, 'previous_holder': label}

    @api.model
    def _applicable_document_types(self, vehicle):
        """The papers this vehicle is handed over with. Its registration
        decides; an unrecorded one keeps every line (HR unticks what is not
        there)."""
        keys = [key for key, _label in DOCUMENT_TYPES]
        if vehicle and vehicle.sudo().x_registration_type in ('private', 'private_transport'):
            keys = [key for key in keys if key not in PUBLIC_ONLY_DOCUMENTS]
        return keys

    def _sync_document_lines(self):
        """An open form's checklist follows its vehicle: lines that do not
        apply go (unless HR already ticked them), missing ones come back."""
        Line = self.env['ksw.vehicle.custody.document'].sudo()
        for form in self.sudo().filtered(lambda f: f.state in OPEN_STATES):
            applicable = self._applicable_document_types(form.vehicle_id)
            form.document_ids.filtered(lambda d: d.document_type not in applicable and not d.present).unlink()
            have = set(form.document_ids.mapped('document_type'))
            Line.create([{'request_id': form.id, 'sequence': i, 'document_type': key}
                         for i, (key, _label) in enumerate(DOCUMENT_TYPES)
                         if key in applicable and key not in have])

    def unlink(self):
        if not self.env.su:
            raise UserError(_('A handover form is cancelled, never deleted.'))
        return super().unlink()

    def _check_driver_change_scope(self):
        if self._is_hr() or self._is_admin():
            return
        scope = set(self.env.user._ksw_fleet_department_ids())
        for form in self.filtered(lambda f: f.kind == 'driver_change'):
            vehicle = form.vehicle_id.sudo()
            if vehicle.x_department_id.id not in scope:
                raise UserError(_('%s is not a vehicle of your departments.', vehicle.name))

    def _check_one_open_form(self):
        """One handover form on its way per vehicle, whatever its kind."""
        for form in self.filtered(lambda f: f.state in OPEN_STATES):
            other = self.sudo().search([('vehicle_id', '=', form.vehicle_id.id), ('state', 'in', OPEN_STATES),
                                        ('id', '!=', form.id)], limit=1)
            if other:
                raise UserError(_('%(v)s already has %(f)s open: finish or cancel it first.',
                                  v=form.vehicle_id.sudo().name, f=other.name))

    def _check_lines_editable(self):
        if not self.env.su and self.filtered(lambda f: f.state in CLOSED_STATES):
            raise UserError(_('A done, refused or cancelled handover form cannot be changed.'))

    @api.depends_context('lang')
    @api.depends('vehicle_id', 'previous_employee_id', 'form_date', 'workshop_request_id', 'state')
    def _compute_history(self):
        """The vehicle's workshop visits from the day the user handing it over
        became its custodian (to the day he stopped, on a done form): repairs
        and the spare parts fitted, without oil and filters (items ticked
        Routine Service). sudo: shown to the department and HR, who do not
        read workshop requests; a failed read would take the form down."""
        Custody = self.env['ksw.fleet.vehicle.custody']
        Request = self.env['ksw.workshop.request']
        today = fields.Date.context_today(self)
        for form in self:
            form.history_start, form.history_html = False, False
            employee, vehicle = form.previous_employee_id, form.vehicle_id
            if not (employee and vehicle):
                continue
            custody = Custody.search([('vehicle_id', '=', vehicle.id), ('employee_id', '=', employee.id),
                                      ('date_from', '<=', form.form_date or today)],
                                     order='date_from desc, id desc', limit=1)
            if not custody:
                form.history_html = Markup('<p class="text-muted">%s</p>') % _(
                    'No custody record for %(e)s on %(v)s.', e=employee.name, v=vehicle.name)
                continue
            start, end = custody.date_from, custody.date_to or today
            form.history_start = start
            since = fields.Datetime.to_datetime(start)
            until = fields.Datetime.to_datetime(end) + timedelta(days=1)
            requests = Request.search([
                ('vehicle_id', '=', vehicle.id), ('state', '!=', 'rejected'),
                ('id', '!=', form.workshop_request_id.id or 0), '|',
                '&', ('entry_datetime', '>=', since), ('entry_datetime', '<', until),
                '&', '&', ('entry_datetime', '=', False), ('create_date', '>=', since), ('create_date', '<', until),
            ])
            requests = requests.sorted(lambda r: r.entry_datetime or r.create_date, reverse=True)
            form.history_html = form._history_table(employee, start, custody.date_to, requests)

    @api.model
    def _history_table(self, employee, start, end, requests):
        rows, routine_only, parts_count, total = [], 0, 0, 0.0
        oil = self.env.ref('KSW_workshop.request_type_oil_filters', raise_if_not_found=False)
        for request in requests:
            routine = request.part_line_ids.filtered(lambda l: l.part_id.x_routine_service)
            parts = request.part_line_ids - routine
            # An oil / filter service: tagged only Oil & Filters (most of the
            # history, typed as "Change oil" with no itemised parts), or every
            # itemised part on it is a routine item.
            only_oil = oil and request.request_type_ids and request.request_type_ids <= oil
            if not parts and (only_oil or (routine and not request.parts_cost)):
                routine_only += 1
                continue
            cost = request.total_cost - sum(routine.mapped('subtotal'))
            parts_count += len(parts)
            total += cost
            fitted = ' · '.join('%s × %g' % (l.description or l.part_id.display_name or '', l.quantity)
                                for l in parts) or (request.repairs_parts or '')
            when = request.entry_datetime or request.create_date
            rows.append(Markup(
                '<tr><td>%(d)s</td><td><a href="/odoo/ksw.workshop.request/%(id)s">%(n)s</a></td>'
                '<td>%(w)s</td><td>%(p)s</td><td class="text-end">%(c)s</td></tr>') % {
                'd': fields.Date.to_string(when.date()), 'id': request.id, 'n': request.name,
                'w': request.x_work_summary or request.description or '', 'p': fitted,
                'c': '{:,.2f}'.format(cost) if cost else ''})
        period = _('from %(s)s to %(e)s', s=start, e=end) if end else _('since %s', start)
        head = Markup('<p>%s</p>') % (Markup(_('<b>%(e)s</b>, %(p)s: %(v)s, %(n)s, %(t)s SAR.')) % {
            'e': employee.name, 'p': period,
            'v': _('%s workshop visits', len(rows)), 'n': _('%s itemised spare parts', parts_count),
            't': '{:,.2f}'.format(total)})
        if routine_only:
            head += Markup('<p class="text-muted">%s</p>') % _(
                'Not listed: %s oil / filter services.', routine_only)
        if not rows:
            return head
        return head + Markup(
            '<table class="table table-sm o_ksw_custody_history"><thead><tr><th>%(d)s</th><th>%(r)s</th>'
            '<th>%(w)s</th><th>%(p)s</th><th class="text-end">%(c)s</th></tr></thead><tbody>%(rows)s'
            '</tbody></table>') % {
            'd': _('Date'), 'r': _('Request'), 'w': _('Work Done'), 'p': _('Spare Parts'), 'c': _('Cost'),
            'rows': Markup('').join(rows)}

    # ------------------------------------------------------------------
    # The route: Supervisor → Workshop (handover) → [Inspection] → Done
    # ------------------------------------------------------------------
    def _advance(self, state, **vals):
        self.sudo().write(dict(vals, state=state, x_step_since=fields.Datetime.now(), x_escalated_on=False))
        self._sync_activities()

    def action_submit(self):
        """Supervisor: the form goes to the workshop, which hands the
        vehicle over. Every check on the new user runs here, so the workshop
        never receives a form that cannot be completed."""
        for form in self:
            if not form.x_can_supervisor:
                raise UserError(_('%s is not waiting for the supervisor.', form.name))
            if not form.new_employee_id:
                raise UserError(_('Choose the new user of the vehicle.'))
            if form.kind in ('driver_change', 'relief') and form.new_employee_id == form.previous_employee_id:
                raise UserError(_('The new user is the current custodian.'))
            if form.kind == 'driver_change':
                if not form.change_reason:
                    raise UserError(_('Give the reason for the user change.'))
                if form.vehicle_id.sudo().x_is_released:
                    raise UserError(_('%s is on a release request; its department is giving it up.',
                                      form.vehicle_id.name))
                if form.vehicle_id.sudo().x_allocation_state != 'assigned':
                    raise UserError(_('%s is being moved; a driver change waits until it is back '
                                      'in its department.', form.vehicle_id.name))
        self._check_one_open_form()
        self._check_new_driver()
        for form in self:
            form._fill_licence_from_register()
            form._advance('workshop')
            form._ensure_checkup()
        return True

    def _fill_licence_from_register(self):
        """The new user's licence as the register holds it, copied onto the
        form (the register was checked at Submit)."""
        for form in self.sudo().filtered(lambda f: f.new_employee_id and not f.license_expiry):
            doc = self._ksw_register_licence(form.new_employee_id)
            if doc:
                form.write({'license_type': doc.license_class or form.license_type,
                            'license_expiry': doc.expiry_date})

    @api.model
    def _ksw_register_licence(self, employee):
        """The employee's confirmed driving licence in the documents register."""
        return self.env['ksw.document'].sudo().search([
            ('employee_id', '=', employee.id), ('type_id.code', '=', 'driving_licence'),
            ('state', '=', 'confirmed')], limit=1)

    def action_start_inspection(self):
        """Workshop: an Isuzu, or a vehicle with misuse reported, is
        inspected and valued before it is handed over."""
        for form in self:
            if not form.x_can_workshop:
                raise UserError(_('Only the workshop inspects %s.', form.vehicle_id.name))
            if not form.x_needs_inspection:
                raise UserError(_('%s needs no inspection: confirm the handover.', form.vehicle_id.name))
            if form.misuse_detected and not form.misuse_note:
                raise UserError(_('Describe the misuse found on %s.', form.vehicle_id.name))
            if form.inspection_id and form.inspection_id.state != 'cancelled':
                raise UserError(_('%s already has its inspection form.', form.name))
        for form in self.sudo():
            inspection = self.env['ksw.vehicle.inspection'].sudo()._ksw_open_for(form)
            form._advance('inspection', inspection_id=inspection.id)
        return self.action_open_inspection() if len(self) == 1 else True

    def action_confirm_handover(self):
        """Workshop: the vehicle has changed hands. The request is done and
        the custody passes now; an inspection, when one is needed, is done
        first (findings and values)."""
        for form in self:
            if not form.x_can_workshop:
                raise UserError(_('Only the workshop confirms the handover of %s.', form.name))
            if form.x_needs_inspection and not form.x_inspection_ready:
                raise UserError(_('Inspect %s first: its inspection form must be done (findings and values) '
                                  'before the handover.', form.vehicle_id.name))
            if form.kind != 'hand_in':
                form._check_new_driver()
        for form in self.sudo():
            form.write({'handover_datetime': form.handover_datetime or fields.Datetime.now(),
                        'handover_by_id': self.env.user.id,
                        'workshop_official_name': form.workshop_official_name or self.env.user.name})
            form._finish()
        return True

    def _ksw_inspection_done(self):
        """The inspection is valued: back to the workshop for the handover."""
        forms = self.sudo().filtered(lambda f: f.state == 'inspection')
        forms._advance('workshop')

    def _finish(self):
        """Done: custody passes, and HR is asked to update logisti.sa and TAMM."""
        for form in self.sudo():
            form._advance('done', done_date=fields.Datetime.now(), gov_update_required=True)
            form._apply_custody()
            form._send_notifications()
            if form.kind == 'hand_in' and form.previous_employee_id:
                # An exchange: his new vehicle's receipt waited for this one.
                self.sudo().search([('kind', '=', 'receive'), ('state', '=', 'draft'),
                                    ('new_employee_id', '=', form.previous_employee_id.id)])._ksw_try_submit()

    def _ksw_try_submit(self):
        """Submit a receipt filled by the system for the driver of an
        exchange; while he still holds his old vehicle it waits, with a note."""
        for form in self.sudo():
            try:
                with self.env.cr.savepoint():
                    form.with_context(ksw_exchange_submit=True).action_submit()
            except (UserError, RedirectWarning) as error:
                form.message_post(body=_('Not submitted yet for %(d)s: %(e)s', d=form.new_employee_id.name,
                                         e=str(error)), subtype_xmlid='mail.mt_note')

    def action_gov_logisti(self):
        return self._gov_stamp('logisti')

    def action_gov_tamm(self):
        return self._gov_stamp('tamm')

    def _gov_stamp(self, system):
        for form in self:
            if system == 'tamm' and form.x_tamm_auto:
                raise UserError(_('TAMM is updated through its TAMM update request; it ticks this by itself.'))
            if not form.x_can_gov:
                raise UserError(_('Only HR records the government updates of %s, once it is done.', form.name))
        now = fields.Datetime.now()
        for form in self.sudo():
            form.write({f'{system}_done': True, f'{system}_by_id': self.env.user.id, f'{system}_date': now})
            form.message_post(body=Markup(_('<b>%(s)s updated</b> by %(u)s.')) % {
                's': 'logisti.sa' if system == 'logisti' else 'TAMM', 'u': self.env.user.name},
                subtype_xmlid='mail.mt_note')
        self._sync_activities()
        return True

    def action_open_inspection(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.vehicle.inspection',
                'res_id': self.inspection_id.id, 'view_mode': 'form'}

    def action_open_refuse(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Refuse %s', self.name),
            'res_model': 'ksw.vehicle.custody.refuse.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_request_id': self.id},
        }

    def _refuse(self, reason):
        """A supervisor's driver change can be refused by the workshop (the
        driver did not come, the vehicle is not fit). A hand-in or receipt
        executes the GM's decision: it is changed on the vehicle request."""
        for form in self:
            if form.kind != 'driver_change':
                raise UserError(_('A hand-in or receipt is part of a GM decision: the GM '
                                  'changes it on the vehicle request, not here.'))
            if not form.x_can_workshop:
                raise UserError(_('%s cannot be refused at this step.', form.name))
        self._advance('refused', refuse_reason=reason)
        for form in self:
            form.sudo().message_post(body=Markup(_('Refused: %s')) % reason,
                                     partner_ids=form.create_uid.partner_id.ids,
                                     subtype_xmlid='mail.mt_comment')
            checkup = form.sudo().workshop_request_id
            if checkup and checkup.state not in ('completed', 'rejected'):
                checkup.message_post(body=Markup(_('Driver change %(f)s was refused: %(r)s')) % {
                    'f': form.name, 'r': reason}, subtype_xmlid='mail.mt_note')

    def _ensure_checkup(self):
        """A driver change is handed over at the workshop of the vehicle's
        department: its workshop request is raised at Submit."""
        for form in self.sudo().filtered(lambda f: f.kind in ('driver_change', 'relief', 'relief_return')
                                         and not f.workshop_request_id):
            vehicle = form.vehicle_id
            requester = form.create_uid.employee_id or form.supervisor_id or form.previous_employee_id
            checkup = self.env['ksw.workshop.request'].sudo().create({
                'employee_id': requester.id,
                'client_id': vehicle.client_id.id,
                'vehicle_type': vehicle.vehicle_type,
                'vehicle_id': vehicle.id,
                'driver_id': (form.previous_employee_id or requester).id,
                'workshop_id': self.env['ksw.workshop']._for_department(form.department_id).id,
                'description': _('Handover (%(f)s, %(k)s): %(a)s → %(b)s', f=form.name,
                                 k=dict(form._fields['kind']._description_selection(self.env))[form.kind],
                                 a=form.previous_name or '-', b=form.new_name or '-'),
            })
            form.write({'workshop_request_id': checkup.id, 'workshop_id': checkup.workshop_id.id})
            form._sync_activities()

    def _apply_custody(self):
        """What a done form changes. A hand-in leaves the vehicle in nobody's
        custody (it stays at the workshop); a receipt or a driver change
        gives it to the new user, who also becomes its operating driver. A
        receipt is the arrival: the vehicle now belongs to the department."""
        self.ensure_one()
        vehicle = self.vehicle_id.sudo()
        if self.kind == 'hand_in':
            if vehicle.x_custodian_id:
                vehicle._ksw_set_custodian(self.env['hr.employee'], source=self.name)
            return
        if vehicle.x_custodian_id != self.new_employee_id:
            vehicle._ksw_set_custodian(self.new_employee_id, source=self.name)
        vehicle.write({'driver_id': self.new_employee_id.id})
        if self.kind == 'receive' and self.move_id.state == 'in_transfer':
            self.move_id.sudo()._ksw_fleet_complete({})

    def _ksw_open_handover_request(self, move):
        """An addition's handover is a workshop request too: the vehicle is
        handed over to the new driver at the workshop."""
        self.ensure_one()
        vehicle = self.vehicle_id.sudo()
        requester = self.env.user.employee_id or move.addition_line_id.request_id.user_id.employee_id
        if not requester or self.workshop_request_id:
            return  # no one to name as requester: the form alone hands over
        request = self.env['ksw.workshop.request'].sudo().create({
            'employee_id': requester.id,
            'client_id': vehicle.client_id.id,
            'vehicle_type': vehicle.vehicle_type,
            'vehicle_id': vehicle.id,
            'driver_id': requester.id,
            'workshop_id': self.workshop_id.id or self.env['ksw.workshop']._for_department(
                move.to_department_id).id,
            'description': _('Handover to %(d)s (%(f)s)', d=move.to_department_id.name, f=self.name),
        })
        self.write({'workshop_request_id': request.id, 'workshop_id': request.workshop_id.id})
        return request

    def _send_notifications(self):
        """The department is told the handover is done."""
        for form in self.sudo():
            partners = form.department_id._ksw_fleet_users().partner_id - self.env.user.partner_id
            body = Markup(_('<b>%(n)s done</b>: %(k)s, %(v)s. %(p)s → %(w)s.')) % {
                'n': form.name, 'k': dict(form._fields['kind']._description_selection(self.env))[form.kind],
                'v': form.vehicle_id.name, 'p': form.previous_name or '-', 'w': form.new_name or '-'}
            if form.inspection_id:
                body += Markup(_(' Inspection %(i)s, total value %(t)s.')) % {
                    'i': form.inspection_id.name, 't': '{:,.2f}'.format(form.inspection_total)}
            form.message_post(body=body, partner_ids=partners.ids, subtype_xmlid='mail.mt_comment')

    def action_print(self):
        return self.env.ref('KSW_vehicle_custody.action_report_vehicle_custody').report_action(self)

    def action_open_workshop_request(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.workshop.request',
                'res_id': self.workshop_request_id.id, 'view_mode': 'form'}

    def _ksw_cancel(self, reason):
        for form in self.sudo().filtered(lambda f: f.state not in CLOSED_STATES):
            form.state = 'cancelled'
            form.inspection_id.filtered(lambda i: i.state != 'done').write({'state': 'cancelled'})
            form.message_post(body=reason, subtype_xmlid='mail.mt_note')
        self._sync_activities()

    # ------------------------------------------------------------------
    # Vacation relief (user, 2026-12-06)
    # ------------------------------------------------------------------
    @api.model
    def _cron_escalate(self):
        """Steps waiting longer than the limit: the department's supervisors
        and the GM are told, again every `limit` days while it waits."""
        limit = int(self.env['ir.config_parameter'].sudo().get_param(
            'KSW_vehicle_custody.escalation_days', 3) or 3)
        today = fields.Date.context_today(self)
        cutoff = fields.Datetime.now() - timedelta(days=limit)
        gm = self.env.ref('KSW_fleet_allocation.group_fleet_allocation_gm', raise_if_not_found=False)
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        gm_users = (gm.all_user_ids.filtered(lambda u: u.active and not u.share) - technical) if gm else self.env['res.users']
        stuck = self.sudo().search(['&', ('x_step_since', '<', cutoff), '|', ('state', 'in', OPEN_STATES),
                                    '&', '&', ('state', '=', 'done'), ('gov_update_required', '=', True),
                                    '|', ('logisti_done', '=', False), ('tamm_done', '=', False)])
        for form in stuck.filtered(lambda f: not f.x_escalated_on or (today - f.x_escalated_on).days >= limit):
            labels = dict(form._fields['x_waiting_on']._description_selection(self.env))
            partners = (form.department_id._ksw_fleet_users() | gm_users).partner_id
            form.message_post(body=Markup(_('<b>Waiting %(d)s days</b>: %(w)s. Please follow it up.')) % {
                'd': form.x_step_days, 'w': labels.get(form.x_waiting_on, '')},
                partner_ids=partners.ids, subtype_xmlid='mail.mt_comment')
            form.x_escalated_on = today
        self.env['ksw.vehicle.inspection']._cron_escalate(limit, gm_users)

    @api.model
    def _ksw_open_reliefs(self, leaves):
        """A driver goes on vacation: each vehicle he holds gets a relief
        form, waiting for his supervisor to name a relief driver (or park it)."""
        Vehicle = self.env['ksw.fleet.vehicle'].sudo()
        created = self.browse()
        for leave in leaves.sudo():
            for vehicle in Vehicle.search([('x_custodian_id', '=', leave.employee_id.id), ('vehicle_type', '!=', 'tank')]):
                if self.sudo().search_count([('leave_id', '=', leave.id), ('vehicle_id', '=', vehicle.id),
                                             ('state', '!=', 'cancelled')], limit=1):
                    continue
                if self.sudo().search_count([('vehicle_id', '=', vehicle.id), ('state', 'in', OPEN_STATES)], limit=1):
                    continue  # already on its way somewhere: no second form
                created |= self.sudo().create({
                    'kind': 'relief', 'vehicle_id': vehicle.id, 'department_id': vehicle.x_department_id.id,
                    'leave_id': leave.id, 'owner_employee_id': leave.employee_id.id,
                    'origin': leave.display_name, 'change_reason': 'vacation',
                    'change_reason_note': _('%(e)s on vacation, %(f)s → %(t)s', e=leave.employee_id.name,
                                            f=leave.request_date_from, t=leave.request_date_to),
                })
        return created

    @api.model
    def _ksw_return_reliefs(self, leaves, note):
        """The driver is back (or the vacation did not happen): a relief not
        handed over yet is cancelled; a vehicle the relief driver holds goes
        back to him through the workshop."""
        returns = self.browse()
        for leave in leaves.sudo():
            reliefs = self.sudo().search([('leave_id', '=', leave.id), ('kind', '=', 'relief')])
            reliefs.filtered(lambda f: f.state in OPEN_STATES)._ksw_cancel(note)
            for relief in reliefs.filtered(lambda f: f.state == 'done'):
                vehicle = relief.vehicle_id
                if vehicle.x_custodian_id != relief.new_employee_id or self.sudo().search_count(
                        [('leave_id', '=', leave.id), ('vehicle_id', '=', vehicle.id), ('kind', '=', 'relief_return')],
                        limit=1):
                    continue  # changed hands since, or already on its way back
                if self.sudo().search_count([('vehicle_id', '=', vehicle.id), ('state', 'in', OPEN_STATES)], limit=1):
                    relief.message_post(body=_('%s is back, but the vehicle has another form open: hand it back '
                                               'once that is finished.', leave.employee_id.name))
                    continue
                form = self.sudo().create({
                    'kind': 'relief_return', 'vehicle_id': vehicle.id, 'department_id': vehicle.x_department_id.id,
                    'leave_id': leave.id, 'owner_employee_id': leave.employee_id.id,
                    'new_employee_id': leave.employee_id.id, 'origin': relief.name, 'change_reason': 'vacation',
                    'change_reason_note': note,
                })
                # Decided by the return itself: straight to the workshop.
                form._fill_licence_from_register()
                form._advance('workshop')
                form._ensure_checkup()
                returns |= form
        return returns

    def action_park(self):
        """Supervisor: no relief driver; the vehicle waits for its driver."""
        for form in self:
            if form.kind != 'relief' or not form.x_can_supervisor:
                raise UserError(_('Only a vacation relief waiting for its supervisor can be parked.'))
        self.sudo().write({'relief_parked': True})
        self._ksw_cancel(_('Parked by %s: no relief driver, the vehicle waits for its driver.', self.env.user.name))
        return True

    def action_change_relief_driver(self):
        """Supervisor: another relief driver for the rest of the vacation."""
        self.ensure_one()
        scope = set(self.env.user._ksw_fleet_department_ids())
        if self.kind != 'relief' or self.state != 'done' or not (
                self.department_id.id in scope or self._is_hr() or self._is_admin()):
            raise UserError(_('Only a vacation relief already handed over can change its relief driver.'))
        if self.vehicle_id.sudo().x_custodian_id != self.new_employee_id:
            raise UserError(_('%s has changed hands since this relief.', self.vehicle_id.name))
        leave = self.leave_id.sudo()
        if 'x_return_state' in leave._fields and leave.x_return_state != 'on_vacation':
            raise UserError(_('%s is back from vacation.', self.owner_employee_id.name))
        form = self.sudo().create({
            'kind': 'relief', 'vehicle_id': self.vehicle_id.id, 'department_id': self.department_id.id,
            'leave_id': self.leave_id.id, 'owner_employee_id': self.owner_employee_id.id,
            'origin': self.name, 'change_reason': 'vacation', 'change_reason_note': self.change_reason_note,
        })
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': form.id, 'view_mode': 'form'}

    # ------------------------------------------------------------------
    # To-dos: whoever the form waits for
    # ------------------------------------------------------------------
    def _sync_activities(self):
        todo = self.env.ref('KSW_vehicle_custody.mail_activity_custody')
        # admin and OdooBot hold these roles for system access, not as people
        # who do the work (same rule as KSW_workshop's notifications).
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        hr_users = self.env.ref(HR_GROUP).sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share) - technical
        for form in self.sudo().exists():
            wanted = {}
            if form.state == 'draft':
                users = form.department_id._ksw_fleet_users() if form.kind in ('receive', 'relief') \
                    else form.create_uid
                for user in users:
                    if form.kind == 'receive':
                        wanted[user.id] = _('Name the new driver: %s', form.vehicle_id.name)
                    elif form.kind == 'relief':
                        wanted[user.id] = _('Name a relief driver: %(v)s (%(e)s on vacation)',
                                            v=form.vehicle_id.name, e=form.owner_employee_id.name)
                    else:
                        wanted[user.id] = _('Submit to the workshop: %s', form.vehicle_id.name)
            elif form.state == 'workshop':
                managers = self.env.ref('KSW_workshop.group_workshop_manager').sudo().all_user_ids
                workshop = form.workshop_id
                todo_text = _('Confirm the handover: %s', form.vehicle_id.name) \
                    if not form.x_needs_inspection or form.x_inspection_ready \
                    else _('Inspect, then hand over: %s', form.vehicle_id.name)
                for user in (managers - technical).filtered(lambda u: u.active and not u.share and (
                        not workshop or workshop.id in u._ksw_workshop_scope_ids())):
                    wanted[user.id] = todo_text
            elif form._gov_update_open():
                for user in hr_users:
                    wanted[user.id] = _('Update logisti.sa and TAMM: %s', form.vehicle_id.name)
            mine = form.activity_ids.filtered(lambda a: a.activity_type_id == todo)
            for activity in mine:
                if wanted.get(activity.user_id.id) == activity.summary:
                    wanted.pop(activity.user_id.id)
                else:
                    activity.unlink()
            for user_id, summary in wanted.items():
                form.activity_schedule(activity_type_id=todo.id, user_id=user_id, summary=summary)


# HR-12's document lines and the register's types: the line shows what the
# register holds instead of HR re-checking it at every handover. The driver
# card belongs to the user who keeps (or receives) the vehicle.
_REGISTER_CODES = {
    'traffic_license': 'istimara', 'insurance': 'insurance', 'inspection_card': 'mvpi',
    'operation_card': 'operation_card', 'driver_card': 'driver_card',
}


class KswVehicleCustodyDocument(models.Model):
    _name = 'ksw.vehicle.custody.document'
    _description = 'Vehicle Handover Form: Document'
    _order = 'sequence, id'

    request_id = fields.Many2one('ksw.vehicle.custody.request', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    document_type = fields.Selection(DOCUMENT_TYPES, string='Type', required=True)
    present = fields.Boolean(string='Handed Over')
    remark = fields.Char()
    register_status = fields.Selection([
        ('valid', 'Valid'), ('expiring', 'Expiring Soon'), ('expired', 'Expired'),
        ('missing', 'Not in the Register'), ('none', ''),
    ], string='In the Register', compute='_compute_register', compute_sudo=True)
    register_expiry = fields.Date(string='Expires', compute='_compute_register', compute_sudo=True)

    @api.depends('document_type', 'request_id.vehicle_id', 'request_id.new_employee_id',
                 'request_id.previous_employee_id')
    def _compute_register(self):
        Document = self.env['ksw.document']
        for line in self:
            code = _REGISTER_CODES.get(line.document_type)
            form = line.request_id
            if not code:
                line.register_status, line.register_expiry = 'none', False
                continue
            if code == 'driver_card':
                domain = [('employee_id', '=', (form.new_employee_id or form.previous_employee_id).id)]
            else:
                domain = [('vehicle_id', '=', form.vehicle_id.id)]
            doc = Document.search(domain + [('type_id.code', '=', code), ('state', '=', 'confirmed')], limit=1)
            if not doc:
                line.register_status, line.register_expiry = 'missing', False
            else:
                line.register_status = 'valid' if doc.expiry_status == 'none' else doc.expiry_status
                line.register_expiry = doc.expiry_date

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.request_id._check_lines_editable()
        return lines

    def write(self, vals):
        self.request_id._check_lines_editable()
        return super().write(vals)

    def unlink(self):
        self.request_id._check_lines_editable()
        return super().unlink()


class KswVehicleCustodyInspection(models.Model):
    """Legacy: the inspection lines kept on the HR-12 itself until
    2026-12-06. The 19.0.1.13.0 migration copied them onto vehicle
    inspection forms; kept read-only so that history is not dropped."""
    _name = 'ksw.vehicle.custody.inspection'
    _description = 'Vehicle Handover Form: Inspection Item (legacy)'
    _order = 'sequence, id'

    request_id = fields.Many2one('ksw.vehicle.custody.request', required=True, index=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    item_id = fields.Many2one('ksw.vehicle.custody.checklist', string='Checklist Item', ondelete='set null')
    name = fields.Char(string='Item', required=True)
    previous_depreciation = fields.Float(string='At Last Inspection %', readonly=True)
    depreciation = fields.Float(string='Depreciation %')
    value = fields.Float(string='Value')
    remark = fields.Char()


LINE_TYPES = [
    ('percent', 'Percentage'),
    ('tank', 'Water Tank'),
    ('accounting', 'Accounting (Last Change Date)'),
    ('text', 'Text'),
]


class KswVehicleCustodyChecklist(models.Model):
    """The Isuzu inspection checklist. Configuration, not code. Each item's
    type sets how it is filled: a percentage (workshop), the water tank's
    condition (workshop), a last-change date (Accounting), or text."""
    _name = 'ksw.vehicle.custody.checklist'
    _description = 'Vehicle Inspection Checklist Item'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    line_type = fields.Selection(LINE_TYPES, string='Filled As', required=True, default='text')
    vehicle_type = fields.Selection([
        ('trailer', 'Trailer (تريلا)'),
        ('isuzu', 'Isuzu'),
        ('tank', 'Tedder (تيدر)'),
        ('other', 'Other'),
    ], string='Vehicle Type', help='Empty: checked on every vehicle type.')
    active = fields.Boolean(default=True)
