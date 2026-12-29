from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field


class KswVehicleDriverChangeWizard(models.TransientModel):
    """Change a Driver: the supervisor's decision for a vehicle of his
    department (user, 2026-12-07). Every vehicle type goes through the
    workshop. The decision runs every check on the new driver here, then
    raises only the requests it needs: a vehicle someone holds comes in first
    (a receipt), and the handover to the new driver is issued once it is
    received; a vehicle nobody holds is only handed over."""
    _name = 'ksw.vehicle.driver.change.wizard'
    _description = 'Change a Driver'

    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', required=True,
                                 domain="[('id', 'in', allowed_vehicle_ids)]")
    allowed_vehicle_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_allowed_vehicle_ids')
    vehicle_type = fields.Selection(related='vehicle_id.vehicle_type', string='Vehicle Type')
    department_id = fields.Many2one(related='vehicle_id.x_department_id', string='Department')
    holder = fields.Char(string='Held By', compute='_compute_holder')
    route = fields.Char(string='What Happens', compute='_compute_holder')
    document_warning = fields.Char(string='Goes On Without', compute='_compute_document_warning')
    new_employee_id = fields.Many2one('hr.employee', string='New Driver', required=True,
                                      domain="[('id', 'in', allowed_new_employee_ids)]",
                                      help="Employees of the department whose driving licence in the documents "
                                           "register drives this vehicle: a Trailer heavy transport, an Isuzu "
                                           "light or heavy, a private car any licence. Someone missing: HR "
                                           "registers his licence under Documents.")
    # The public model, same ids: a supervisor reads no hr.employee rows.
    allowed_new_employee_ids = fields.Many2many('hr.employee.public', compute='_compute_allowed_new_employee_ids')
    change_reason = fields.Selection([
        ('permanent', 'Permanent Reassignment'),
        ('vacation', 'Vacation'),
        ('suspension', 'Suspension'),
        ('other', 'Other'),
    ], string='Reason for User Change', required=True, default='permanent')
    change_reason_note = fields.Char(string='Reason Details')

    @api.depends_context('uid')
    def _compute_allowed_vehicle_ids(self):
        Form = self.env['ksw.vehicle.custody.request']
        domain = [('x_is_own_fleet', '=', True), ('x_allocation_state', '=', 'assigned'),
                  ('vehicle_type', '!=', 'tank')]
        if not (Form._is_hr() or Form._is_admin()):
            # The departments named on him, not the vehicle departments under
            # them (user, 2026-12-29): Sales' own 6, not the 109 of Tariq,
            # Disouky and VO (their own supervisors change those, or HR).
            domain.append(('x_department_id', 'in', self.env.user.sudo().x_fleet_department_ids.ids))
        vehicles = self.env['ksw.fleet.vehicle'].sudo().search(domain)
        if 'x_is_stopped' in vehicles._fields:
            vehicles = vehicles.filtered(lambda v: not v.x_is_stopped)
        vehicles = vehicles.filtered(lambda v: not v.x_is_released)
        for wizard in self:
            wizard.allowed_vehicle_ids = vehicles

    @api.depends('vehicle_id')
    def _compute_holder(self):
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        for wizard in self:
            vehicle = wizard.vehicle_id.sudo()
            if not vehicle:
                wizard.holder = wizard.route = False
                continue
            holder = Form._ksw_previous_holder(vehicle)
            wizard.holder = holder['previous_holder']
            if vehicle.x_no_workshop:
                wizard.route = _('Not serviced by the workshop: the vehicle passes to the new driver as soon as '
                                 'you confirm; HR then updates logisti.sa and TAMM.')
            elif holder['previous_employee_id'] and not vehicle.x_received_request_id:
                wizard.route = _('The vehicle comes in to the workshop first (a receipt); once received, the '
                                 'workshop hands it over to the new driver.')
            else:
                wizard.route = _('Nobody holds the vehicle: the workshop only hands it over to the new driver.')

    @api.depends('vehicle_id', 'new_employee_id')
    def _compute_document_warning(self):
        """Told before he confirms; it does not stop him (HR's choice, per
        document, under Documents ▸ Required Documents)."""
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        for wizard in self:
            wizard.document_warning = wizard.vehicle_id and Form._ksw_document_warnings(
                wizard.new_employee_id.sudo(), wizard.vehicle_id.sudo())

    @api.depends('vehicle_id')
    def _compute_allowed_new_employee_ids(self):
        Form = self.env['ksw.vehicle.custody.request']
        for wizard in self:
            vehicle = wizard.vehicle_id.sudo()
            if not (vehicle and vehicle.x_department_id):
                wizard.allowed_new_employee_ids = False
                continue
            current = Form._ksw_previous_holder(vehicle)['previous_employee_id']
            allowed = Form._ksw_driver_candidates(vehicle, vehicle.x_department_id).filtered(
                lambda e: e.id != current)
            wizard.allowed_new_employee_ids = self.env['hr.employee.public'].sudo().browse(allowed.ids)

    def _check(self):
        self.ensure_one()
        Form = self.env['ksw.vehicle.custody.request']
        vehicle, employee = self.vehicle_id.sudo(), self.new_employee_id.sudo()
        if vehicle not in self.allowed_vehicle_ids:
            raise UserError(_('%s is not a vehicle of your departments that can change drivers now (it is being '
                              'moved, released, stopped, or a Tedder).', vehicle.name))
        if employee.id == Form._ksw_previous_holder(vehicle)['previous_employee_id']:
            raise at_field(UserError(_('The new driver is the current custodian.')), self, 'new_employee_id')
        problems = Form._ksw_driver_problems(employee, vehicle, vehicle.x_department_id)
        if problems:
            raise at_field(UserError('\n'.join(problems)), self, 'new_employee_id')
        Form._ksw_check_documents(
            employee, vehicle, 'KSW_vehicle_custody.action_request_driver_change_documents',
            {'active_model': self._name, 'active_id': self.id, 'active_ids': [self.id]}, can_request=True)

    def action_confirm(self):
        self._check()
        record = self.env['ksw.vehicle.custody.request'].sudo()._ksw_start_driver_change(
            self.vehicle_id, self.new_employee_id, self.change_reason, note=self.change_reason_note,
            requester=self.env.user.employee_id or None)
        return {'type': 'ir.actions.act_window', 'res_model': record._name, 'res_id': record.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'name': record.name}

    def action_request_documents(self):
        self.ensure_one()
        Form = self.env['ksw.vehicle.custody.request']
        requests = Form._ksw_request_documents(
            self.new_employee_id.sudo(), self.vehicle_id.sudo(),
            _('Driver change of %(v)s', v=self.vehicle_id.sudo().name), _('Change a Driver'))
        if not requests:
            raise UserError(_('The register already holds what this handover needs.'))
        return Form._ksw_documents_requested_note(requests)
