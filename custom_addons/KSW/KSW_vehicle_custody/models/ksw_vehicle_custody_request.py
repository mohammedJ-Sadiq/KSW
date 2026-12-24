from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools import format_date
from odoo.fields import Domain
from odoo.exceptions import RedirectWarning, UserError, ValidationError

from odoo.addons.KSW_documents.models.ksw_document_import import LICENCE_CLASSES, licence_classes_for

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
OPEN_STATES = ('draft', 'workshop')
WORKSHOP_GROUP = 'KSW_workshop.group_workshop_technician'
CLOSED_STATES = ('done', 'refused', 'cancelled')
# A receipt still on its way (vehicle_receipt.py): it will issue a handover.
RECEIPT_OPEN_STEPS = ('arrival', 'check', 'inspection')
# Moved only by the buttons (and the flows that open the forms).
# Who held the vehicle: set by the system when the form opens, never typed.
PREVIOUS_FIELDS = ('previous_employee_id', 'previous_holder', 'previous_name', 'previous_emp_no',
                   'previous_iqama', 'previous_phone')
PROTECTED_FIELDS = ('state', 'workshop_request_id', 'workshop_id', 'inspection_id', 'handover_by_id', 'done_date',
                    'x_waiting_receipt_id', 'x_waits_for_vehicle_id', 'x_awaited_employee_id',
                    'gov_update_required', 'logisti_done', 'logisti_by_id', 'logisti_date', 'tamm_done', 'tamm_by_id',
                    'tamm_date', 'x_step_since', 'x_escalated_on')


class KswVehicleCustodyRequest(models.Model):
    """Vehicle Handover Form «نموذج تسليم واستلام المركبة» (was HR-12):
    handing a vehicle to its new user, nothing else (user, 2026-12-07).

    Receiving a vehicle is its own request: the workshop request raised for
    the exchange (see vehicle_receipt.py), where the workshop takes the
    vehicle in, checks it and inspects it. A handover is issued from a
    finished receipt when the vehicle goes to a new user, or stands alone
    when the vehicle is already free (the holding pool, nobody's custody).
        [Supervisor names the new user, when nobody has yet]
        → Workshop: Handed Over = Done, custody passes. An Isuzu with an
          inspection form is signed by the new user first (print, sign,
          upload the signed copy).
    HR then updates logisti.sa and TAMM.
    """
    _name = 'ksw.vehicle.custody.request'
    _description = 'Vehicle Handover Form'
    # The Manager Assistant prepares the supervisor's step, the supervisor
    # confirms it (Dec 2026).
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ksw.assistant.review.mixin']
    _order = 'id desc'

    name = fields.Char(default='New', copy=False, readonly=True)
    kind = fields.Selection(KINDS, string='Request Type', required=True, readonly=True, tracking=True)
    state = fields.Selection([
        ('draft', 'Supervisor'),
        ('workshop', 'Workshop: Hand Over'),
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
    # Header facts: the department's own name (its display name is the whole
    # tree), the inspection's number, and the new user's licence in one line.
    department_name = fields.Char(related='department_id.name', string='Department Name')
    inspection_name = fields.Char(related='inspection_id.name', string='Inspection Number')
    x_licence_label = fields.Char(string='Licence', compute='_compute_licence_label')
    x_licence_state = fields.Selection([('valid', 'Valid'), ('expiring', 'Expiring Soon'), ('expired', 'Expired')],
                                       string='Licence Status', compute='_compute_licence_label')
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
        ('permanent', 'Permanent Reassignment'),
        ('vacation', 'Vacation'),
        ('suspension', 'Suspension'),
        ('repair', 'Workshop Repair'),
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

    # After a repair (user, 2026-12-08): the driver the vehicle was taken from
    # when he got a replacement, offered back in one click; while his
    # replacement comes back in, the form waits for that receipt.
    x_back_to_driver_id = fields.Many2one('hr.employee', string='Driver Before the Repair',
                                          compute='_compute_back_to_driver', compute_sudo=True)
    x_back_returns_vehicle = fields.Char(string='Replacement He Gives Back', compute='_compute_back_to_driver',
                                         compute_sudo=True)
    # Whole sentences for the banners (a sentence cut around fields does not translate).
    x_back_summary = fields.Char(string='Before the Repair', compute='_compute_back_to_driver', compute_sudo=True)
    x_waiting_receipt_id = fields.Many2one('ksw.workshop.request', string='Waits for', readonly=True, copy=False,
                                           index=True, ondelete='set null')
    x_waiting_summary = fields.Char(string='Waiting', compute='_compute_back_to_driver', compute_sudo=True)
    # A driver given another vehicle keeps his own until he hands it in (to
    # the workshop for a repair, or on its release): his new vehicle's form
    # waits, and goes to the workshop by itself then (user, 2026-12-10).
    x_waits_for_vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Waits for the Hand-in of', readonly=True,
                                             copy=False, index=True, ondelete='set null')
    x_hand_in_summary = fields.Char(string='Hand-in', compute='_compute_hand_in_summary', compute_sudo=True)

    @api.depends('x_waits_for_vehicle_id', 'new_employee_id')
    def _compute_hand_in_summary(self):
        for form in self:
            form.x_hand_in_summary = _(
                'Waits for %(e)s to hand in %(v)s (to the workshop for its repair, or on its release); then this '
                'form goes to the workshop by itself.', e=form.new_employee_id.name or '-',
                v=form.x_waits_for_vehicle_id.name) if form.x_waits_for_vehicle_id else False

    @api.depends('state', 'workshop_request_id', 'x_waiting_receipt_id')
    def _compute_back_to_driver(self):
        for form in self:
            repair = form.workshop_request_id.x_repair_request_id \
                if form.workshop_request_id.x_receipt_reason == 'after_repair' else False
            driver = repair.x_replaced_driver_id if repair and form.state == 'draft' \
                and not form.x_waiting_receipt_id else self.env['hr.employee']
            form.x_back_to_driver_id = driver
            replacement = repair.x_replacement_vehicle_id if driver else False
            form.x_back_returns_vehicle = replacement.name \
                if replacement and replacement.x_custodian_id == driver else False
            if not driver:
                form.x_back_summary = False
            elif form.x_back_returns_vehicle:
                form.x_back_summary = _('%(e)s drove it before the repair; he has %(v)s meanwhile.',
                                        e=driver.name, v=form.x_back_returns_vehicle)
            else:
                form.x_back_summary = _('%s drove it before the repair.', driver.name)
            form.x_waiting_summary = _(
                'Waits for %s: the replacement comes back in first, then this form goes to the workshop by '
                'itself.', form.x_waiting_receipt_id.name) if form.x_waiting_receipt_id else False

    # Papers HR does not stop a handover for (Documents ▸ Required
    # Documents, "Warn Only") and this one goes on without.
    x_document_warning = fields.Char(string='Goes On Without', compute='_compute_document_warning', compute_sudo=True)

    # Home ▸ Waiting for you, and the "Waiting for Me" filter.
    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action', string='Waiting for Me')
    x_can_supervisor = fields.Boolean(compute='_compute_permissions')
    # A Manager Assistant fills the supervisor's step and submits it for his
    # supervisor's confirmation; the steps that act at once (back to the
    # driver, keep at the workshop) stay the supervisor's (Dec 2026).
    x_can_prepare = fields.Boolean(compute='_compute_permissions')
    # Who the form waits for now, in one word, for the list.
    x_waiting_on = fields.Selection([
        ('supervisor', 'Waiting for Supervisor'),
        ('documents', 'Waiting for HR: Driver Documents'),
        ('handover', 'Waiting for Workshop (Handover)'),
        ('gov_update', 'Done · logisti.sa / TAMM to Update'),
        ('done', 'Done'),
        ('refused', 'Refused'),
        ('cancelled', 'Cancelled'),
    ], string='Status', compute='_compute_waiting_on')
    x_can_workshop = fields.Boolean(compute='_compute_permissions')
    x_can_gov = fields.Boolean(compute='_compute_permissions')
    # The driver the supervisor wants, while HR registers what the documents
    # register lacks for him (user, 2026-12-24: VHF/2026/0030 offered nobody
    # for 14 days and said nothing). He is named and the form sent on by
    # itself once it is there; until then the step is HR's, not his.
    x_awaited_employee_id = fields.Many2one('hr.employee', string='Driver Waiting for Documents', readonly=True,
                                            copy=False, index=True, ondelete='set null')
    x_awaited_summary = fields.Char(compute='_compute_awaited_summary')
    # Why the people of the department who are not offered cannot be named.
    x_unlisted_html = fields.Html(compute='_compute_unlisted_html', sanitize=False)
    x_listed_count = fields.Integer(compute='_compute_unlisted_html')
    # TAMM updated through the TAMM module (KSW_tamm): the tick follows its
    # request, and the manual button is not offered (one home, user 2026-12-06).
    x_tamm_auto = fields.Boolean(compute='_compute_tamm_auto')
    # Age of the current step: shown on the lists and Home, and the reason a
    # step waiting too long is escalated (user, 2026-12-06).
    x_step_since = fields.Datetime(string='At This Step Since', readonly=True, copy=False,
                                   default=fields.Datetime.now)
    x_step_days = fields.Integer(string='Days Waiting', compute='_compute_step_days')
    x_escalated_on = fields.Date(string='Escalated On', readonly=True, copy=False)
    # An Isuzu handed over with an inspection form: the new user signs that
    # form (the condition he takes it in), and the workshop uploads the
    # signed copy before the handover can be confirmed (user, 2026-12-07).
    x_needs_signed_copy = fields.Boolean(compute='_compute_signed_copy')
    x_signed_copy_ok = fields.Boolean(compute='_compute_signed_copy')
    # The system administrator: may act on any open step to unblock a form
    # (a fallback, not a role: the steps stay in their owners' inbox).
    x_is_admin = fields.Boolean(compute='_compute_permissions')

    @api.depends('vehicle_id.vehicle_type', 'inspection_id.state', 'inspection_id.signed_scan_date', 'x_step_since')
    def _compute_signed_copy(self):
        for form in self:
            inspection = form.inspection_id.sudo()
            form.x_needs_signed_copy = form.vehicle_type == 'isuzu' and bool(inspection) \
                and inspection.state != 'cancelled' and form.kind != 'hand_in'
            # Uploaded once the form reached the workshop for the handover: a
            # copy scanned at the receipt (the outgoing driver's) does not
            # carry the new user's signature.
            form.x_signed_copy_ok = bool(inspection.signed_scan_date) and form.state == 'workshop' \
                and bool(form.x_step_since) and inspection.signed_scan_date >= form.x_step_since

    @api.depends('license_type', 'license_expiry')
    def _compute_licence_label(self):
        today = fields.Date.context_today(self)
        for form in self:
            if not form.license_expiry:
                form.x_licence_label, form.x_licence_state = form.license_type or False, False
                continue
            form.x_licence_label = _('%(t)s, valid until %(d)s', t=form.license_type or _('Licence'),
                                     d=format_date(self.env, form.license_expiry))
            form.x_licence_state = 'expired' if form.license_expiry < today else (
                'expiring' if form.license_expiry < today + timedelta(days=30) else 'valid')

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
        allowed = licence_classes_for(vehicle)
        if allowed and self._ksw_licence_rule() == 'block':
            # Only who may drive it: a confirmed licence of a class that does
            # (user, 2026-12-10; Mishal was offered himself for a trailer).
            # A class the register could not read is left to HR's check. When
            # HR does not block on the licence (Documents ▸ Required
            # Documents), nobody is hidden for want of one.
            licences = self.env['ksw.document'].sudo().search([
                ('employee_id', 'in', people.ids), ('type_id.code', '=', 'driving_licence'),
                ('state', '=', 'confirmed')])
            drivers = licences.filtered(
                lambda d: d.license_class in allowed or d.license_class not in LICENCE_CLASSES).employee_id
            people &= drivers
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
        # A handover on its way speaks for its new user, and so does a
        # receipt that will issue one to him (a driver change decided, a
        # return from vacation).
        for other in self.sudo().search([('new_employee_id', 'in', employees.ids), ('kind', '!=', 'hand_in'),
                                         ('id', '!=', form.id if form else 0), ('state', 'in', OPEN_STATES)]):
            found.setdefault(other.new_employee_id.id, _('%(e)s is already the new user of %(v)s on %(f)s.',
                                                         e=other.new_employee_id.name, v=other.vehicle_id.name,
                                                         f=other.name))
        receipt_id = self.env.context.get('ksw_receipt_id') or (form.workshop_request_id.id if form else 0)
        for receipt in self.env['ksw.workshop.request'].sudo().search([
                ('x_new_employee_id', 'in', employees.ids), ('x_receipt_step', 'in', RECEIPT_OPEN_STEPS),
                ('state', 'in', ('new', 'in_progress')), ('id', '!=', receipt_id or 0)]):
            found.setdefault(receipt.x_new_employee_id.id, _('%(e)s is already the new user of %(v)s (%(r)s).',
                                                             e=receipt.x_new_employee_id.name,
                                                             v=receipt.vehicle_id.name, r=receipt.name))
        return found

    @api.model
    def _ksw_driver_problems(self, employee, vehicle, department, form=None, giving_back=None):
        """Why this employee cannot take this vehicle ([] when he can). The
        licence is checked apart: it is the one HR can fix. `giving_back`: a
        vehicle he hands in first, which does not count against his limit."""
        employee, vehicle = employee.sudo(), vehicle.sudo()
        problems = []
        if not employee.active:
            problems.append(_('%s is archived.', employee.name))
        if not vehicle._ksw_is_driven():
            problems.append(_('%s is a Tedder: whoever drives its head answers for it.', vehicle.name))
        other = vehicle._ksw_custody_full(employee) if vehicle._ksw_is_driven() else vehicle.browse()
        if other and giving_back:
            rest = vehicle._ksw_other_driven(employee) - giving_back
            other = rest if len(rest) >= max(employee.x_vehicle_limit, 1) else rest.browse()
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
    def _ksw_licence_rule(self):
        """What HR set for the driving licence: 'block', 'warn' or 'none'."""
        return self.env['ksw.document.type']._ksw_handover_rule_of('driving_licence')

    @api.model
    def _ksw_licence_problem(self, employee, vehicle):
        """A licence of the wrong class: HR cannot fix it by registering it.
        It follows the driving licence's rule, like a missing one."""
        employee, vehicle = employee.sudo(), vehicle.sudo()
        licence = self._ksw_register_licence(employee)
        allowed = licence_classes_for(vehicle)
        if licence and allowed and licence.license_class in LICENCE_CLASSES and licence.license_class not in allowed:
            return _('%(e)s holds a %(c)s licence; %(v)s needs %(n)s.', e=employee.name, c=licence.license_class,
                     v=vehicle.name, n=_(' or ').join(allowed))
        return False

    @api.model
    def _ksw_document_gaps(self, employee, vehicle, rule='block'):
        """[(owner, type, 'missing' | 'expired')]: what the register lacks for
        this handover. The vehicle's papers, and the new driver's as the
        custodian he is about to be; only the types HR blocks a handover on
        (rule='warn': the ones it goes on without)."""
        gaps = []
        vehicle = vehicle.sudo()
        for doc_type, status in vehicle._ksw_handover_gaps(rule).get(vehicle.id, []):
            gaps.append((vehicle, doc_type, status))
        if employee:
            employee = employee.sudo().with_context(ksw_as_custodian=True)
            for doc_type, status in employee._ksw_handover_gaps(rule).get(employee.id, []):
                gaps.append((employee, doc_type, status))
        return gaps

    @api.model
    def _ksw_gap_label(self, owner, doc_type, status):
        return _('%(o)s: %(t)s (%(s)s)', o=owner.name, t=doc_type.name,
                 s=_('missing') if status == 'missing' else _('expired'))

    @api.model
    def _ksw_document_warnings(self, employee, vehicle):
        """What this handover goes on without, in words (False: nothing)."""
        found = [self._ksw_gap_label(*gap) for gap in self._ksw_document_gaps(employee, vehicle, rule='warn')]
        if employee and self._ksw_licence_rule() == 'warn':
            found.append(self._ksw_licence_problem(employee, vehicle))
        return ' · '.join(filter(None, found)) or False

    @api.depends('vehicle_id', 'new_employee_id', 'kind', 'state')
    def _compute_document_warning(self):
        for form in self:
            relevant = form.state in OPEN_STATES and form.kind in TO_NEW_USER and form.vehicle_id
            form.x_document_warning = relevant and self._ksw_document_warnings(form.new_employee_id, form.vehicle_id)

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
        if wrong_class and self._ksw_licence_rule() == 'block':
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

    def action_request_documents(self):
        self.ensure_one()
        if not (self.x_can_supervisor or self.x_can_prepare):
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
            domain.append(('id', 'in', self.env.user._ksw_fleet_department_ids()
                           + self.env.user._ksw_fleet_assisted_department_ids()))
        allowed = Department.search(domain)
        for form in self:
            form.allowed_department_ids = allowed

    @api.depends('state', 'gov_update_required', 'logisti_done', 'tamm_done', 'x_awaited_employee_id')
    def _compute_waiting_on(self):
        for form in self:
            if form.state == 'draft':
                form.x_waiting_on = 'documents' if form.x_awaited_employee_id else 'supervisor'
            elif form.state == 'workshop':
                form.x_waiting_on = 'handover'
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
    @api.depends('state', 'department_id', 'gov_update_required', 'logisti_done', 'tamm_done',
                 'x_waiting_receipt_id', 'x_waits_for_vehicle_id')
    def _compute_permissions(self):
        is_admin = self._is_admin()
        is_hr = self._is_hr() or is_admin
        is_workshop = is_admin or self.env.user.has_group(WORKSHOP_GROUP)
        workshops = set(self.env.user._ksw_workshop_scope_ids()) if not is_admin else None
        scope = set(self.env.user._ksw_fleet_department_ids())
        # The assistant prepares the supervisor's step; his Submit then
        # waits for the supervisor (action_submit).
        assisted = set(self.env.user._ksw_fleet_assisted_department_ids())
        for form in self:
            form.x_is_admin = is_admin
            form.x_can_supervisor = form.state == 'draft' and not form.x_waiting_receipt_id \
                and not form.x_waits_for_vehicle_id \
                and (form.department_id.id in scope or is_hr)
            form.x_can_prepare = not form.x_can_supervisor and form.state == 'draft' \
                and not form.x_waiting_receipt_id and not form.x_waits_for_vehicle_id \
                and not form.x_review_supervisor_id and form.department_id.id in assisted
            form.x_can_workshop = is_workshop and form.state == 'workshop' \
                and (workshops is None or form.workshop_id.id in workshops)
            form.x_can_gov = is_hr and form._gov_update_open()

    @api.model
    def _pending_domain(self):
        """Forms waiting for the current user, whatever his role. Receiving
        and inspecting are on the receipt and the inspection form (their own
        Home items)."""
        user = self.env.user
        scope = user._ksw_fleet_department_ids()
        # A form waits for the supervisor only to name its new user (a
        # receipt, a relief) or after the workshop returned it to him.
        mine = [['&', '&', '&', '&', ('state', '=', 'draft'), ('department_id', 'in', scope),
                 ('x_waiting_receipt_id', '=', False), ('x_waits_for_vehicle_id', '=', False),
                 # Asked HR for his driver's documents: HR's step (its document requests).
                 ('x_awaited_employee_id', '=', False)],
                # His assistant prepared it, or he sent it back to him.
                list(self._ksw_review_pending_domain())]
        assisted = user._ksw_fleet_assisted_department_ids()
        if assisted:
            # The assistant prepares the supervisor's step; once he submits,
            # it waits for the supervisor, not for him.
            mine.append(['&', '&', '&', '&', '&', '&', ('state', '=', 'draft'), ('department_id', 'in', assisted),
                         ('x_awaited_employee_id', '=', False),
                         ('x_waiting_receipt_id', '=', False), ('x_waits_for_vehicle_id', '=', False),
                         ('x_review_supervisor_id', '=', False), ('x_sent_back_reason', '=', False)])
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
                # Every handover is issued by the system: from a finished
                # receipt, a GM decision, a vacation, or Change a Driver.
                raise UserError(_('A handover form is not raised by hand: use Change a Driver, or it is issued '
                                  'from the receipt, the vehicle request or the vacation it belongs to.'))
            vehicle = self.env['ksw.fleet.vehicle'].sudo().browse(vals.get('vehicle_id'))
            if vehicle and 'previous_holder' not in vals:
                vals.update(self._ksw_previous_holder(vehicle))
            if vehicle:
                vals.setdefault('department_id', vehicle.x_department_id.id)
            if vals.get('previous_employee_id') and not vals.get('previous_holder'):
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
        elif vehicle.x_received_request_id:
            label = _('Nobody: received by the workshop (%s)', vehicle.x_received_request_id.name)
        elif vehicle.x_at_workshop_request_id.x_replacement_vehicle_id:
            repair = vehicle.x_at_workshop_request_id
            label = _('Nobody: under repair (%(r)s); %(e)s has %(v)s meanwhile', r=repair.name,
                      e=repair.x_replaced_driver_id.name or '-', v=repair.x_replacement_vehicle_id.name)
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

    # ------------------------------------------------------------------
    # Prepared by an assistant (ksw.assistant.review.mixin)
    # ------------------------------------------------------------------
    def _ksw_review_covers(self, user, department):
        """He does the supervisor's step himself: HR, or named on the
        department in Vehicle Allocation."""
        if user.has_group('KSW_vehicle_custody.group_custody_hr') or user.has_group('base.group_system'):
            return True
        return department.id in user._ksw_fleet_department_ids()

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
    # The route: [Supervisor names the new user] → Workshop hands over → Done
    # ------------------------------------------------------------------
    def _advance(self, state, **vals):
        self.sudo().write(dict(vals, state=state, x_step_since=fields.Datetime.now(), x_escalated_on=False))
        self._sync_activities()

    @api.model
    def _ksw_last_receipt(self, vehicle):
        """The vehicle's latest receipt (it may hold it since: the pool); a
        handover-only card received nothing."""
        return self.env['ksw.workshop.request'].sudo().search(
            [('vehicle_id', '=', vehicle.id), ('x_receipt_reason', 'not in', (False, 'handover')),
             ('state', '!=', 'rejected')],
            order='id desc', limit=1)

    @api.model
    def _ksw_start_driver_change(self, vehicle, employee, reason, note=False, origin=False, requester=None,
                                 waits_for=None):
        """One decision, only the steps it needs: a vehicle someone holds
        comes in to the workshop first (a receipt, which then issues the
        handover); a vehicle nobody holds is only handed over. The caller has
        checked the new user."""
        vehicle = vehicle.sudo()
        Receipt = self.env['ksw.workshop.request'].sudo()
        other = Receipt._ksw_open_receipt_for(vehicle) or self.sudo().search(
            [('vehicle_id', '=', vehicle.id), ('state', 'in', OPEN_STATES)], limit=1)
        if other:
            raise UserError(_('%(v)s already has %(f)s open: finish or cancel it first.', v=vehicle.name, f=other.name))
        holder = self._ksw_previous_holder(vehicle)
        repair = Receipt.search([('vehicle_id', '=', vehicle.id), ('x_replacement_vehicle_id', '!=', False),
                                 ('x_receipt_reason', '=', False), ('state', 'in', ('new', 'in_progress'))], limit=1)
        if repair:
            raise UserError(_('%(v)s is under repair (%(r)s) and its driver has a replacement: its driver is named '
                              'when the repair is done.', v=vehicle.name, r=repair.name))
        asked = Receipt.search([('vehicle_id', '=', vehicle.id), ('x_replacement_line_id', '!=', False),
                                ('x_receipt_reason', '=', False), ('state', 'in', ('new', 'in_progress'))]
                               ).filtered(lambda r: r._ksw_waiting_gm_replacement())[:1]
        if asked:
            raise UserError(_('%(v)s is under repair (%(r)s) and its driver asked the GM for a replacement (%(q)s): '
                              'cancel that request first.', v=vehicle.name, r=asked.name,
                              q=asked.x_replacement_line_id.request_id.name))
        if holder['previous_employee_id'] and not vehicle.x_received_request_id and not vehicle.x_no_workshop:
            return Receipt._ksw_open_receipt(vehicle, 'driver_change', {
                'x_new_employee_id': employee.id, 'x_change_reason': reason, 'x_change_reason_note': note,
            }, description=_('Driver change: %(v)s from %(a)s to %(b)s', v=vehicle.name, a=holder['previous_holder'],
                             b=employee.name), requester=requester)
        return self._ksw_issue(vehicle, 'driver_change', new_employee_id=employee.id, change_reason=reason,
                               change_reason_note=note, origin=origin, waits_for=waits_for)

    @api.model
    def _ksw_issue(self, vehicle, kind, receipt=None, waits_for=None, **vals):
        """Open a handover for this vehicle: issued by its finished receipt
        (which waits for it), or alone when the vehicle is already free. With
        its new user known it goes straight to the workshop, else it waits
        for the supervisor to name him. `waits_for`: the vehicle that new user
        gives up for this one; while he still holds it the form waits, and it
        is then submitted with every check on him (_ksw_hand_in_done)."""
        vehicle = vehicle.sudo()
        receipt = (receipt or self.env['ksw.workshop.request']).sudo()
        if receipt:
            holder = {'previous_employee_id': receipt.x_outgoing_employee_id.id or False,
                      'previous_holder': receipt.x_outgoing_holder
                      or receipt.x_outgoing_employee_id.name or _('Nobody')}
        else:
            holder = self._ksw_previous_holder(vehicle)
        department = vals.pop('department_id', False) or receipt.x_receipt_department_id.id \
            or vehicle.x_department_id.id
        workshop = vals.pop('workshop_id', False) or receipt.workshop_id.id \
            or self.env['ksw.workshop']._for_department(self.env['hr.department'].browse(department)).id
        inspection = receipt.x_inspection_id.filtered(lambda i: i.state != 'cancelled') if receipt \
            else self.env['ksw.vehicle.inspection']._ksw_held_inspection(vehicle)
        form = self.sudo().create(dict(holder, **dict({
            'kind': kind, 'vehicle_id': vehicle.id, 'department_id': department,
            'workshop_id': workshop, 'workshop_request_id': receipt.id or False,
            'inspection_id': inspection.id or False,
            'origin': receipt.name or vals.get('origin'),
            'leave_id': receipt.x_leave_id.id or False, 'owner_employee_id': receipt.x_owner_employee_id.id or False,
            'change_reason': receipt.x_change_reason or False, 'change_reason_note': receipt.x_change_reason_note or False,
        }, **vals)))
        if waits_for is not None and form.new_employee_id:
            if waits_for.sudo().x_custodian_id == form.new_employee_id:
                form.write({'x_waits_for_vehicle_id': waits_for.id})
                form._sync_activities()
                form.message_post(body=form.x_hand_in_summary, subtype_xmlid='mail.mt_note')
            else:
                form._ksw_try_submit()
        elif form.new_employee_id:
            form._fill_licence_from_register()
            form._ksw_send_on()
        else:
            form._sync_activities()
        return form

    @api.model
    def _ksw_hand_in_done(self, vehicles):
        """These vehicles changed hands: the forms waiting for their driver to
        hand one in go to the workshop (or back to their supervisor, with the
        reason, when a check on him fails)."""
        forms = self.sudo().search([('x_waits_for_vehicle_id', 'in', vehicles.ids), ('state', '=', 'draft')])
        forms = forms.filtered(lambda f: f.x_waits_for_vehicle_id.x_custodian_id != f.new_employee_id)
        if forms:
            forms.write({'x_waits_for_vehicle_id': False})
            forms._ksw_try_submit()
            forms._sync_activities()

    @api.model
    def _ksw_cancel_waiting(self, vehicles, reason):
        """The hand-in these forms wait for will not happen (the GM kept the
        vehicle, the release or the repair was dropped): the driver keeps his
        own and the other vehicle stays free in the department."""
        forms = self.sudo().search([('x_waits_for_vehicle_id', 'in', vehicles.ids), ('state', '=', 'draft')])
        forms._ksw_cancel(reason)

    def action_submit(self):
        """Supervisor: the new user is named; the workshop hands the vehicle
        over. Every check on the new user runs here, so the workshop never
        gets a form that cannot be completed."""
        for form in self:
            if not (form.x_can_supervisor or form.x_can_prepare):
                raise UserError(_('%s is not waiting for the supervisor.', form.name))
            if not form.new_employee_id:
                raise UserError(_('Choose the new user of the vehicle.'))
            if form.kind in ('driver_change', 'relief') and form.new_employee_id == form.previous_employee_id:
                raise UserError(_('The new user is the current custodian.'))
        self._check_one_open_form()
        self._check_new_driver()
        # Prepared by an assistant: it waits for his supervisor, who
        # confirms it by pressing Submit himself.
        for form in self - self._ksw_review_hold():
            form._fill_licence_from_register()
            form._ksw_send_on()
        return True

    def _ksw_send_on(self):
        """Submitted: the workshop hands the vehicle over. A vehicle the
        workshop does not service (x_no_workshop) has no workshop step: the
        supervisor's decision is the handover, custody passes at once."""
        for form in self.sudo():
            if form.x_awaited_employee_id:
                form.x_awaited_employee_id = False  # named, him or someone else
            if form.vehicle_id.x_no_workshop:
                form.write({'refuse_reason': False, 'handover_by_id': self.env.user.id,
                            'handover_datetime': form.handover_datetime or fields.Datetime.now()})
                form._finish()
            else:
                form._advance('workshop', refuse_reason=False)
                self.env['ksw.workshop.request']._ksw_open_for_handover(form)

    # ------------------------------------------------------------------
    # The driver is not in the list (user, 2026-12-24)
    # ------------------------------------------------------------------
    def _ksw_unlisted(self):
        """{employee id: (employee, why he is not offered, whether HR settles
        it by registering a document)} for the people of the department who
        cannot be named now. Same checks as the list and as Submit."""
        self.ensure_one()
        vehicle, department = self.vehicle_id.sudo(), self._new_user_department()
        if not (vehicle and department) or self.kind not in TO_NEW_USER:
            return {}
        people = self.env['hr.employee'].sudo().search([('department_id', 'child_of', department.id)]) \
            - self.previous_employee_id.sudo()
        listed = self._ksw_driver_candidates(vehicle, department, form=self)
        Request, found = self.env['ksw.document.request'], {}
        for employee in people - listed:
            problems = self._ksw_driver_problems(employee, vehicle, department, form=self)
            wrong = not problems and self._ksw_licence_problem(employee, vehicle)
            if problems or wrong:
                found[employee.id] = (employee, ' '.join(problems) or wrong, False)
                continue
            gaps = [gap for gap in self._ksw_document_gaps(employee, vehicle) if gap[0]._name == 'hr.employee']
            if not gaps:
                found[employee.id] = (employee, _('No confirmed driving licence in the documents register.'), False)
                continue
            parts = []
            for owner, doc_type, status in gaps:
                asked = Request._ksw_open_for(owner, doc_type)
                parts.append('%s (%s)' % (doc_type.name, _('HR has %s', asked.name) if asked else (
                    _('missing') if status == 'missing' else _('expired'))))
            found[employee.id] = (employee, _('Not in the documents register: %s', ', '.join(parts)), True)
        return found

    @api.depends('state', 'vehicle_id', 'department_id', 'x_awaited_employee_id')
    def _compute_unlisted_html(self):
        head = Markup('<thead><tr><th>%s</th><th>%s</th></tr></thead>') % (_('Employee'), _('Why he cannot be named'))
        for form in self:
            form.x_listed_count = len(form.allowed_new_employee_ids)
            unlisted = form._ksw_unlisted() if form.state == 'draft' else {}
            rows = Markup('')
            for employee, reason, fixable in sorted(unlisted.values(), key=lambda v: (not v[2], v[0].name)):
                rows += Markup('<tr><td>%s</td><td>%s%s</td></tr>') % (
                    employee.name, reason,
                    Markup(' <span class="badge text-bg-info">%s</span>') % _('HR can register it') if fixable else '')
            form.x_unlisted_html = Markup('<table class="table table-sm mb-0">%s<tbody>%s</tbody></table>') % (
                head, rows) if rows else False

    def _ksw_awaited_requests(self):
        """The open document requests this form waits for."""
        self.ensure_one()
        Request = self.env['ksw.document.request'].sudo()
        employee = self.x_awaited_employee_id.sudo()
        requests = Request.browse()
        for owner, doc_type, _status in (self._ksw_document_gaps(employee, self.vehicle_id.sudo()) if employee else []):
            requests |= Request._ksw_open_for(owner, doc_type)
        return requests

    @api.depends('x_awaited_employee_id')
    def _compute_awaited_summary(self):
        for form in self:
            employee = form.x_awaited_employee_id.sudo()
            form.x_awaited_summary = '%s: %s' % (employee.name, ', '.join(
                '%s (%s)' % (r.type_id.name, r.name) for r in form._ksw_awaited_requests())
                or _('being registered')) if employee else False

    def action_open_unlisted(self):
        self.ensure_one()
        if not (self.x_can_supervisor or self.x_can_prepare):
            raise UserError(_('%s is not waiting for the supervisor.', self.name))
        return {'type': 'ir.actions.act_window', 'name': _('Driver Not Listed'),
                'res_model': 'ksw.vehicle.custody.unlisted.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_request_id': self.id}}

    def _ksw_await_documents(self, employee):
        """Supervisor: this is the driver; HR is asked for what the register
        lacks for him, and the form waits on HR."""
        self.ensure_one()
        employee = employee.sudo()
        found = self._ksw_unlisted().get(employee.id)
        if not found:
            raise UserError(_('%s can be named: choose him as the new user.', employee.name))
        if not found[2]:
            raise UserError(found[1])
        requests = self._ksw_request_documents(employee, self.vehicle_id.sudo(),
                                               _('Handover of %(v)s', v=self.vehicle_id.sudo().name), self.name)
        self.sudo().write({'x_awaited_employee_id': employee.id, 'new_employee_id': False})
        self.sudo().message_post(body=Markup(_(
            '<b>%(e)s is to take the vehicle</b> (%(u)s). HR was asked for his documents: %(r)s. He is named and '
            'the form goes to the workshop by itself once they are registered.')) % {
            'e': employee.name, 'u': self.env.user.name, 'r': ', '.join(requests.mapped('name'))},
            subtype_xmlid='mail.mt_note')
        self._sync_activities()
        return requests

    def action_stop_awaiting(self):
        for form in self:
            if not (form.x_can_supervisor or form.x_can_prepare):
                raise UserError(_('%s is not waiting for the supervisor.', form.name))
        for form in self.sudo().filtered('x_awaited_employee_id'):
            form.message_post(body=_('%(u)s no longer waits for the documents of %(e)s: another driver is to be named.',
                                     u=self.env.user.name, e=form.x_awaited_employee_id.name),
                              subtype_xmlid='mail.mt_note')
            form.x_awaited_employee_id = False
        self._sync_activities()
        return True

    @api.model
    def _ksw_documents_arrived(self, employees, vehicles):
        """HR registered a document: the handovers waiting for it name their
        driver and go to the workshop (or stay with their supervisor, with
        the reason, when something else stops him)."""
        forms = self.sudo().search([('state', '=', 'draft'), ('x_awaited_employee_id', '!=', False), '|',
                                    ('x_awaited_employee_id', 'in', employees.ids),
                                    ('vehicle_id', 'in', vehicles.ids)])
        for form in forms:
            employee, vehicle = form.x_awaited_employee_id, form.vehicle_id
            if employee.id in form._ksw_unlisted() or self._ksw_document_gaps(employee, vehicle):
                continue  # something is still missing
            form.write({'new_employee_id': employee.id, 'x_awaited_employee_id': False})
            partners = form.department_id._ksw_fleet_users().partner_id
            form.message_post(body=Markup(_('<b>HR registered the documents of %s.</b> He is named as the new user.'))
                              % employee.name, partner_ids=partners.ids, subtype_xmlid='mail.mt_comment')
            form._ksw_try_submit()
            form._sync_activities()

    @api.model
    def _ksw_documents_dropped(self, employees):
        """A document request was cancelled: back to the supervisor."""
        Request = self.env['ksw.document.request']
        for form in self.sudo().search([('state', '=', 'draft'), ('x_awaited_employee_id', 'in', employees.ids)]):
            employee = form.x_awaited_employee_id
            gaps = self._ksw_document_gaps(employee, form.vehicle_id)
            if gaps and not all(Request._ksw_open_for(owner, doc_type) for owner, doc_type, _status in gaps):
                form.x_awaited_employee_id = False
                form.message_post(
                    body=_('The document request for %s was cancelled: name another driver, or ask HR again.',
                           employee.name),
                    partner_ids=form.department_id._ksw_fleet_users().partner_id.ids, subtype_xmlid='mail.mt_comment')
                form._sync_activities()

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

    def action_print_inspection(self):
        """Workshop: the inspection form the new user signs (an Isuzu)."""
        self.ensure_one()
        return self.inspection_id.action_print()

    def action_upload_signed_copy(self):
        """Workshop: scan the inspection form the new user signed."""
        self.ensure_one()
        if not self.x_can_workshop:
            raise UserError(_('Only the workshop handing %s over uploads its signed copy.', self.vehicle_id.name))
        return self.inspection_id.action_scan_signed_copy()

    def action_confirm_handover(self):
        """Workshop: Handed Over. The vehicle is in the new user's hands: the
        custody passes and the form is done. An Isuzu with an inspection form
        needs the copy the new user signed."""
        for form in self:
            if not form.x_can_workshop:
                raise UserError(_('Only the workshop confirms the handover of %s.', form.name))
            if form.x_needs_signed_copy and not form.x_signed_copy_ok:
                raise UserError(_('%(v)s is an Isuzu: print its inspection form (%(i)s), have %(e)s sign it, and '
                                  'upload the signed copy first.', v=form.vehicle_id.name,
                                  i=form.inspection_id.name, e=form.new_name or _('the new user')))
            if form.kind != 'hand_in':
                form._check_new_driver()
        for form in self.sudo():
            form.write({'handover_datetime': form.handover_datetime or fields.Datetime.now(),
                        'handover_by_id': self.env.user.id})
            form._finish()
        return True

    def _finish(self):
        """Done: custody passes, HR is asked to update logisti.sa and TAMM,
        and the receipt that issued the form is finished with it."""
        for form in self.sudo():
            # What the vehicle left without, as it stood on the day.
            without = form.kind in TO_NEW_USER and self._ksw_document_warnings(form.new_employee_id, form.vehicle_id)
            if without:
                form.message_post(body=Markup(_('<b>Handed over without a valid document:</b> %s')) % without,
                                  subtype_xmlid='mail.mt_note')
            form._advance('done', done_date=fields.Datetime.now(), gov_update_required=True)
            form._apply_custody()
            form._send_notifications()
        self.sudo().workshop_request_id._ksw_handover_closed()

    def _ksw_try_submit(self):
        """Submit a handover the system filled (a repaired vehicle back to its
        driver, once his replacement is in); one that cannot go yet stays
        with its supervisor, with the reason as a note."""
        for form in self.sudo().filtered(lambda f: f.state == 'draft'):
            try:
                with self.env.cr.savepoint():
                    form.action_submit()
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
            'type': 'ir.actions.act_window', 'name': _('Return %s to the Supervisor', self.name),
            'res_model': 'ksw.vehicle.custody.refuse.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_request_id': self.id},
        }

    def _refuse(self, reason):
        """Workshop: the vehicle cannot go to this new user (he did not come,
        his licence lapsed). The vehicle still has to go to someone, so the
        form goes back to the supervisor, who names another user or keeps the
        vehicle at the workshop. A receipt's new user is the receiving
        department's to name; a return from vacation has no one else."""
        for form in self:
            if form.kind in ('hand_in', 'relief_return'):
                raise UserError(_('%s goes back to its own driver: nothing to return to the supervisor.', form.name))
            if not form.x_can_workshop:
                raise UserError(_('%s cannot be returned at this step.', form.name))
        self._advance('draft', refuse_reason=reason)
        for form in self.sudo():
            partners = form.department_id._ksw_fleet_users().partner_id
            form.message_post(body=Markup(_('Returned to the supervisor: %s')) % reason,
                              partner_ids=partners.ids, subtype_xmlid='mail.mt_comment')

    def _apply_custody(self):
        """What a done form changes: the new user answers for the vehicle and
        becomes its operating driver. A receipt from a transfer is the
        arrival: the vehicle now belongs to the department. (A hand-in, before
        2026-12-07, left it in nobody's custody.)"""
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

    def _send_notifications(self):
        """The department is told the handover is done."""
        for form in self.sudo():
            partners = form.department_id._ksw_fleet_users().partner_id - self.env.user.partner_id
            body = Markup(_('<b>%(n)s done</b>: %(k)s, %(v)s. %(p)s → %(w)s.')) % {
                'n': form.name, 'k': dict(form._fields['kind']._description_selection(self.env))[form.kind],
                'v': form.vehicle_id.name, 'p': form.previous_name or form.previous_holder or '-',
                'w': form.new_name or '-'}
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
            form.message_post(body=reason, subtype_xmlid='mail.mt_note')
        self._sync_activities()
        # The vehicle stays with the workshop that received it, in nobody's custody.
        # A handover-only card has no receipt to keep: it closes with its form.
        requests = self.sudo().workshop_request_id
        if self.env.context.get('ksw_keep_receipt_open'):
            requests = requests.filtered(lambda r: r.x_receipt_reason == 'handover')
        requests._ksw_handover_closed()

    def action_back_to_driver(self):
        """Supervisor, after a repair: the vehicle goes back to the driver it
        was taken from. While he holds his replacement, it comes back in first
        (a receipt: check and inspection) and this form is sent to the workshop
        by itself once it is received; the replacement then stays in the
        department, free."""
        self.ensure_one()
        driver = self.x_back_to_driver_id
        if not (self.x_can_supervisor and driver):
            raise UserError(_('%s is not a repaired vehicle waiting for its supervisor.', self.name))
        repair = self.sudo().workshop_request_id.x_repair_request_id
        replacement = repair.x_replacement_vehicle_id
        Receipt = self.env['ksw.workshop.request'].sudo()
        holds_it = bool(replacement) and replacement.x_custodian_id == driver
        problems = self._ksw_driver_problems(driver, self.vehicle_id, self._new_user_department(), form=self,
                                             giving_back=replacement if holds_it else None)
        if problems:
            raise UserError('\n'.join(problems))
        self.sudo().write({'new_employee_id': driver.id})
        if not holds_it:
            return self.action_submit()
        receipt = Receipt._ksw_open_receipt_for(replacement)
        if receipt:
            raise UserError(_('%(v)s is already on its way to the workshop (%(r)s): bring it back once that is '
                              'finished.', v=replacement.name, r=receipt.name))
        receipt = Receipt._ksw_open_receipt(replacement, 'replacement_return', {
            'x_repair_request_id': repair.id, 'x_change_reason': 'repair',
            'x_change_reason_note': _('%(e)s gets %(v)s back after its repair.', e=driver.name, v=self.vehicle_id.name),
        }, description=_('Replacement given back: %(r)s from %(e)s, who gets %(v)s back', r=replacement.name,
                         e=driver.name, v=self.vehicle_id.name))
        self.sudo().write({'x_waiting_receipt_id': receipt.id})
        self._sync_activities()
        self.message_post(body=Markup(_('<b>Back to %(e)s.</b> %(r)s brings his replacement %(v)s back in first; '
                                        'this form goes to the workshop once it is received.')) % {
            'e': driver.name, 'r': receipt.name, 'v': replacement.name}, subtype_xmlid='mail.mt_note')
        return True

    def action_park(self):
        """Supervisor: nobody takes the vehicle now; it stays at the workshop
        in nobody's custody (a relief: it waits for its driver's return)."""
        for form in self:
            if form.kind not in ('relief', 'driver_change') or not form.x_can_supervisor:
                raise UserError(_('Only a driver change or a vacation relief waiting for its supervisor can be '
                                  'kept at the workshop.'))
        self.sudo().write({'relief_parked': True})
        self._ksw_cancel(_('Kept at the workshop by %s: nobody takes the vehicle for now.', self.env.user.name))
        return True

    # ------------------------------------------------------------------
    # Escalation
    # ------------------------------------------------------------------
    @api.model
    def _cron_escalate(self):
        """Steps waiting longer than the limit: the department's supervisors
        and the GM are told, again every `limit` days while it waits. HR's
        logisti.sa / TAMM step goes to HR alone, as one list (user,
        2026-12-10: the GM got eight emails for a step only HR can do)."""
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
        due = stuck.filtered(lambda f: not f.x_escalated_on or (today - f.x_escalated_on).days >= limit)
        gov = due.filtered(lambda f: f._gov_update_open())
        for form in due - gov:
            labels = dict(form._fields['x_waiting_on']._description_selection(self.env))
            partners = (form.department_id._ksw_fleet_users() | gm_users).partner_id
            if form.state == 'draft':
                # Whoever holds the step, by the rule that puts it on his Home:
                # the supervisor and his assistant, or HR once it was asked
                # for the driver's documents (never the supervisor who asked).
                holders = self.env['ksw.vehicle.request.overview']._ksw_waiting_users(form)[form.id]
                if holders:
                    partners = (holders | gm_users).partner_id
            form.message_post(body=Markup(_('<b>Waiting %(d)s days</b>: %(w)s. Please follow it up.')) % {
                'd': form.x_step_days, 'w': labels.get(form.x_waiting_on, '')},
                partner_ids=partners.ids, subtype_xmlid='mail.mt_comment')
            form.x_escalated_on = today
            if form.state == 'workshop':
                # The workshop reads its own requests inside Odoo, not the forms' emails.
                form.workshop_request_id._ksw_tell_workshop(
                    _('Waiting %(d)s days to be handed over: %(v)s to %(e)s', d=form.x_step_days,
                      v=form.vehicle_id.name, e=form.new_name or '-'),
                    _('Handover form %s: open it and press Handed Over once he has the vehicle.', form.name))
        gov._escalate_gov_update(today)
        self.env['ksw.vehicle.inspection']._cron_escalate(limit, gm_users)
        self.env['ksw.workshop.request']._ksw_receipt_escalate(limit, gm_users)

    def _escalate_gov_update(self, today):
        """One list to HR of every handover still to update on logisti.sa /
        TAMM, in each reader's language; the forms keep a note of it."""
        if not self:
            return
        hr = self._gov_update_users().partner_id
        forms = self.sorted(lambda f: (f.x_step_since, f.id))
        for lang in set(hr.mapped('lang')):
            forms.with_context(lang=lang or 'en_US')._notify_gov_update_list(
                hr.filtered(lambda p: p.lang == lang))
        for form in forms:
            form.message_post(body=Markup(_('<b>Waiting %(d)s days</b>: logisti.sa / TAMM to update. '
                                            'HR has been reminded.')) % {'d': form.x_step_days},
                              subtype_xmlid='mail.mt_note')
        self.x_escalated_on = today

    def _notify_gov_update_list(self, partners):
        rows = Markup('').join(
            Markup('<li><a href="/odoo/ksw.vehicle.custody.request/%(id)s">%(n)s</a>: %(r)s</li>') % {
                'id': form.id, 'n': form.name,
                'r': self.env._('%(v)s, waiting %(d)s days', v=form.vehicle_id.name or '-', d=form.x_step_days)}
            for form in self)
        self[0].message_notify(
            partner_ids=partners.ids, subject=_('logisti.sa and TAMM still to update'),
            body=Markup('<p><b>%(t)s</b></p><ul>%(rows)s</ul><p>%(h)s</p>') % {
                't': _('%s handovers are done but not yet updated on logisti.sa and TAMM:', len(self)),
                'rows': rows,
                'h': _('Update each vehicle on both, then press logisti.sa Updated and TAMM Updated on its form.')})

    @api.model
    def _gov_update_users(self):
        # admin and OdooBot hold these roles for system access, not as people
        # who do the work (same rule as KSW_workshop's notifications).
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        return self.env.ref(HR_GROUP).sudo().all_user_ids.filtered(lambda u: u.active and not u.share) - technical

    # ------------------------------------------------------------------
    # Vacation relief (user, 2026-12-06; through the workshop 2026-12-07)
    # ------------------------------------------------------------------
    @api.model
    def _ksw_open_reliefs(self, leaves):
        """A driver goes on vacation: each vehicle he holds comes in to the
        workshop (a receipt); once received, its supervisor names a relief
        driver on the handover it issues, or keeps it at the workshop."""
        Vehicle = self.env['ksw.fleet.vehicle'].sudo()
        Receipt = self.env['ksw.workshop.request'].sudo()
        created = Receipt
        for leave in leaves.sudo():
            # A vehicle the workshop does not service stays with its driver.
            for vehicle in Vehicle.search([('x_custodian_id', '=', leave.employee_id.id), ('vehicle_type', '!=', 'tank'),
                                           ('x_no_workshop', '=', False)]):
                if Receipt.search_count([('x_leave_id', '=', leave.id), ('vehicle_id', '=', vehicle.id),
                                         ('state', '!=', 'rejected')], limit=1):
                    continue
                if Receipt._ksw_open_receipt_for(vehicle) or self.sudo().search_count(
                        [('vehicle_id', '=', vehicle.id), ('state', 'in', OPEN_STATES)], limit=1):
                    continue  # already on its way somewhere
                created |= Receipt._ksw_open_receipt(vehicle, 'relief', {
                    'x_leave_id': leave.id, 'x_owner_employee_id': leave.employee_id.id,
                    'x_change_reason': 'vacation',
                    'x_change_reason_note': _('%(e)s on vacation, %(f)s → %(t)s', e=leave.employee_id.name,
                                              f=leave.request_date_from, t=leave.request_date_to),
                }, description=_('Vacation relief: %(e)s goes on vacation (%(f)s → %(t)s)', e=leave.employee_id.name,
                                 f=leave.request_date_from, t=leave.request_date_to))
        return created

    @api.model
    def _ksw_return_reliefs(self, leaves, note):
        """The driver is back (or the vacation did not happen): the vehicle
        goes back to him. Whatever step it is at decides the request:
        - still waiting to come in: that receipt is dropped;
        - at the workshop: its receipt hands it back to him instead;
        - with a relief driver: it comes in again (a receipt), then goes to him;
        - kept at the workshop, nobody's: a handover to him alone."""
        Receipt = self.env['ksw.workshop.request'].sudo()
        done = self.browse()
        for leave in leaves.sudo():
            owner = leave.employee_id
            back = {'x_receipt_reason': 'relief_return', 'x_new_employee_id': owner.id, 'x_change_reason_note': note}
            for receipt in Receipt.search([('x_leave_id', '=', leave.id), ('x_receipt_reason', '=', 'relief'),
                                           ('state', 'in', ('new', 'in_progress'))]):
                if receipt.state == 'new':
                    receipt._ksw_drop_receipt(note)
                elif receipt.x_receipt_step in RECEIPT_OPEN_STEPS:
                    receipt.write(back)
                    receipt.message_post(body=_('%(e)s is back: the vehicle goes back to him. %(n)s',
                                                e=owner.name, n=note), subtype_xmlid='mail.mt_note')
                else:  # received, its relief handover still waiting for a name
                    receipt.write(back)
                    receipt.x_custody_request_ids.filtered(lambda f: f.state in OPEN_STATES and f.kind == 'relief')\
                        .with_context(ksw_keep_receipt_open=True)._ksw_cancel(note)
                    if not receipt.x_custody_request_ids.filtered(lambda f: f.state in OPEN_STATES):
                        done |= self._ksw_issue(receipt.vehicle_id, 'relief_return', receipt=receipt,
                                                new_employee_id=owner.id)
            for relief in self.sudo().search([('leave_id', '=', leave.id), ('kind', '=', 'relief')]):
                vehicle = relief.vehicle_id
                if relief.state in OPEN_STATES:
                    relief.with_context(ksw_keep_receipt_open=True)._ksw_cancel(note)
                    continue
                already = self.sudo().search_count([('leave_id', '=', leave.id), ('vehicle_id', '=', vehicle.id),
                                                    ('kind', '=', 'relief_return'), ('state', '!=', 'cancelled')],
                                                   limit=1) or Receipt.search_count(
                    [('x_leave_id', '=', leave.id), ('vehicle_id', '=', vehicle.id),
                     ('x_receipt_reason', '=', 'relief_return'), ('state', '!=', 'rejected')], limit=1)
                if already:
                    continue
                if relief.state == 'done' and vehicle.x_custodian_id == relief.new_employee_id:
                    if Receipt._ksw_open_receipt_for(vehicle) or self.sudo().search_count(
                            [('vehicle_id', '=', vehicle.id), ('state', 'in', OPEN_STATES)], limit=1):
                        relief.message_post(body=_('%s is back, but the vehicle has another request open: hand it '
                                                   'back once that is finished.', owner.name))
                        continue
                    Receipt._ksw_open_receipt(vehicle, 'relief_return', dict(back, **{
                        'x_leave_id': leave.id, 'x_owner_employee_id': owner.id, 'x_change_reason': 'vacation'}),
                        description=_('Return from vacation: %(v)s back to %(e)s', v=vehicle.name, e=owner.name))
                elif relief.state == 'cancelled' and relief.relief_parked and not vehicle.x_custodian_id:
                    done |= self._ksw_issue(vehicle, 'relief_return', new_employee_id=owner.id,
                                            department_id=relief.department_id.id,
                                            workshop_id=relief.workshop_id.id, leave_id=leave.id,
                                            owner_employee_id=owner.id, change_reason='vacation',
                                            change_reason_note=note, origin=relief.name)
        return done

    def action_change_relief_driver(self):
        """Supervisor: another relief driver for the rest of the vacation. The
        vehicle comes back to the workshop first, like any change of driver."""
        self.ensure_one()
        scope = set(self.env.user._ksw_fleet_department_ids())
        if self.kind != 'relief' or self.state != 'done' or not (
                self.department_id.id in scope or self._is_hr() or self._is_admin()):
            raise UserError(_('Only a vacation relief already handed over can change its relief driver.'))
        vehicle = self.vehicle_id.sudo()
        if vehicle.x_custodian_id != self.new_employee_id:
            raise UserError(_('%s has changed hands since this relief.', self.vehicle_id.name))
        leave = self.leave_id.sudo()
        if 'x_return_state' in leave._fields and leave.x_return_state != 'on_vacation':
            raise UserError(_('%s is back from vacation.', self.owner_employee_id.name))
        Receipt = self.env['ksw.workshop.request'].sudo()
        if Receipt._ksw_open_receipt_for(vehicle):
            raise UserError(_('%s is already on its way to the workshop.', vehicle.name))
        receipt = Receipt._ksw_open_receipt(vehicle, 'relief', {
            'x_leave_id': leave.id, 'x_owner_employee_id': self.owner_employee_id.id, 'x_change_reason': 'vacation',
            'x_change_reason_note': self.change_reason_note,
        }, description=_('Vacation relief: another relief driver for %s', vehicle.name))
        self.message_post(body=_('Another relief driver: %s brings the vehicle to the workshop first.', receipt.name),
                          subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'title': receipt.name,
            'message': _('%s comes back to the workshop; name the new relief driver once it is received.',
                         vehicle.name)}}

    # ------------------------------------------------------------------
    # To-dos: whoever the form waits for
    # ------------------------------------------------------------------
    def _sync_activities(self):
        todo = self.env.ref('KSW_vehicle_custody.mail_activity_custody')
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        hr_users = self._gov_update_users()
        for form in self.sudo().exists():
            wanted = {}
            if form.state == 'draft':
                users = form.department_id._ksw_fleet_users() if form.department_id else self.env['res.users']
                for user in users:
                    if form.x_waiting_receipt_id or form.x_waits_for_vehicle_id or form.x_awaited_employee_id:
                        continue
                    if form.kind == 'relief':
                        wanted[user.id] = _('Name a relief driver: %(v)s (%(e)s on vacation)',
                                            v=form.vehicle_id.name, e=form.owner_employee_id.name)
                    elif form.x_back_to_driver_id:
                        wanted[user.id] = _('Back from repair: who drives %s?', form.vehicle_id.name)
                    else:
                        wanted[user.id] = _('Name the new driver: %s', form.vehicle_id.name)
            elif form.state == 'workshop':
                managers = self.env.ref('KSW_workshop.group_workshop_manager').sudo().all_user_ids
                workshop = form.workshop_id
                todo_text = _('Hand over: %(v)s to %(e)s', v=form.vehicle_id.name, e=form.new_name or '-')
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

    @api.depends('request_id', 'document_type')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.request_id.display_name,
                dict(rec._fields['document_type']._description_selection(rec.env)).get(rec.document_type),
            ])) or str(rec.id)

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
    # Left empty without holding the form (the plate, user 2026-12-07).
    is_optional = fields.Boolean(string='Optional', help='The workshop may leave it empty.')
    active = fields.Boolean(default=True)
