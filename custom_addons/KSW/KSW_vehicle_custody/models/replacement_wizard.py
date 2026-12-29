from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.KSW_fleet_allocation.models.ksw_fleet_request import VEHICLE_TYPES
from odoo.addons.KSW_form_guide import at_field

from .ksw_vehicle_custody_request import OPEN_STATES


class KswVehicleReplacementWizard(models.TransientModel):
    """Replacement Vehicle: a driver gets another vehicle (user, 2026-12-08;
    2026-12-10: one entry for every case, replacing "Exchange a Vehicle").

    Nothing here is a process of its own: two questions, and each answer
    raises the request that already does the job, which then runs as usual.
    - His vehicle: fixed at the workshop and back (the repair: the open
      workshop request, or one raised here), or released for good (a Vehicle
      Allocation release, which the GM decides).
    - The other vehicle: a free one of his department, or one asked of the
      GM (a Vehicle Allocation request for the type wanted).
    He never holds both: the other vehicle's handover waits until he has
    handed his own in (to the workshop for its repair, or on its release).

    For a repair, the replacement comes in to the workshop (a receipt: the
    inspection form for an Isuzu, the condition check for any other vehicle), is handed over to him there, and
    stays in the department afterwards; when the repair is done the repaired
    vehicle comes in again (checked the same way) and its supervisor names
    its driver: him back, giving the replacement back, someone else, or
    nobody for now."""
    _name = 'ksw.vehicle.replacement.wizard'
    _description = 'Replacement Vehicle'

    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string="Driver's Vehicle", required=True,
                                 domain="[('id', 'in', allowed_vehicle_ids)]")
    allowed_vehicle_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_allowed_vehicle_ids')
    department_id = fields.Many2one(related='vehicle_id.x_department_id', string='Department')
    # Names only: a supervisor reads neither employees nor repair requests.
    driver_name = fields.Char(string='Driver', compute='_compute_repair')
    repair_name = fields.Char(string='Repair Request', compute='_compute_repair')
    outcome = fields.Selection([('fix', 'Fix It at the Workshop, Then Back'), ('release', 'Release It for Good')],
                               string='His Vehicle', required=True, default='fix')
    repair_description = fields.Text(string='What Needs Fixing',
                                     help='No workshop request is open for this vehicle: one is raised with this.')
    source = fields.Selection([('department', 'A Free Vehicle of My Department'), ('gm', 'Ask the GM')],
                              string='The Other Vehicle', required=True, default='department')
    # Only who raises vehicle requests may release or ask the GM (HR gives a
    # free vehicle during a repair only).
    can_request = fields.Boolean(compute='_compute_can_request')
    replacement_id = fields.Many2one('ksw.fleet.vehicle', string='Free Vehicle',
                                     domain="[('id', 'in', allowed_replacement_ids)]")
    allowed_replacement_ids = fields.Many2many('ksw.fleet.vehicle', string='Free Vehicles',
                                               compute='_compute_allowed_replacement_ids')
    replacement_type = fields.Selection(related='replacement_id.vehicle_type', string='Its Type')
    vehicle_type = fields.Selection(VEHICLE_TYPES, string='Vehicle Type Wanted', compute='_compute_vehicle_type',
                                    store=True, readonly=False)
    note = fields.Char(string='Reason')

    @api.model
    def _repair_of(self, vehicle):
        """The vehicle's open repair (not a receipt): in already, or raised
        and waiting for it to come in."""
        return self.env['ksw.workshop.request'].sudo().search(
            [('vehicle_id', '=', vehicle.id), ('x_receipt_reason', '=', False),
             ('state', 'in', ('new', 'in_progress'))], order='id desc', limit=1)

    @api.model
    def _is_busy(self, vehicle):
        """On its way somewhere already: a receipt or a handover open."""
        vehicle = vehicle.sudo()
        return bool(self.env['ksw.workshop.request']._ksw_open_receipt_for(vehicle)
                    or vehicle.x_received_request_id
                    or self.env['ksw.vehicle.custody.request'].sudo().search_count(
                        [('vehicle_id', '=', vehicle.id), ('state', 'in', OPEN_STATES)], limit=1))

    @api.model
    def _usable(self, vehicles):
        vehicles = vehicles.sudo()
        if 'x_is_stopped' in vehicles._fields:
            vehicles = vehicles.filtered(lambda v: not v.x_is_stopped)
        # Both vehicles go through the workshop: none it does not service.
        return vehicles.filtered(lambda v: not v.x_is_released and not v.x_no_workshop and v._ksw_is_driven()
                                 and not self._is_busy(v))

    @api.depends_context('uid')
    def _compute_can_request(self):
        allowed = self.env['ksw.fleet.request'].has_access('create')
        for wizard in self:
            wizard.can_request = allowed

    @api.depends_context('uid')
    def _compute_allowed_vehicle_ids(self):
        """His departments' vehicles with a driver, not already given a
        replacement or asked one of the GM."""
        Form = self.env['ksw.vehicle.custody.request']
        domain = [('x_is_own_fleet', '=', True), ('x_allocation_state', '=', 'assigned'),
                  ('vehicle_type', '!=', 'tank'), ('x_custodian_id', '!=', False)]
        if not (Form._is_hr() or Form._is_admin()):
            # Named on him, as in Change a Driver: not the departments under them.
            domain.append(('x_department_id', 'in', self.env.user.sudo().x_fleet_department_ids.ids))
        vehicles = self._usable(self.env['ksw.fleet.vehicle'].sudo().search(domain))
        vehicles = vehicles.filtered(lambda v: not self._repair_of(v).x_replacement_vehicle_id
                                     and not (self._repair_of(v) and self._repair_of(v)._ksw_waiting_gm_replacement()))
        for wizard in self:
            wizard.allowed_vehicle_ids = vehicles

    @api.depends('vehicle_id')
    def _compute_vehicle_type(self):
        for wizard in self:
            wizard.vehicle_type = wizard.vehicle_id.vehicle_type or wizard.vehicle_type

    @api.onchange('vehicle_id')
    def _onchange_vehicle_source(self):
        # Nothing free in the department: the GM is the only place left.
        if self.vehicle_id and not self.allowed_replacement_ids and self.can_request:
            self.source = 'gm'

    @api.depends('vehicle_id')
    def _compute_repair(self):
        for wizard in self:
            vehicle = wizard.vehicle_id.sudo()
            wizard.driver_name = vehicle.x_custodian_id.name or False
            wizard.repair_name = self._repair_of(vehicle).name or False if vehicle else False

    @api.depends('vehicle_id')
    def _compute_allowed_replacement_ids(self):
        Vehicle = self.env['ksw.fleet.vehicle'].sudo()
        for wizard in self:
            vehicle = wizard.vehicle_id.sudo()
            if not vehicle.x_department_id:
                wizard.allowed_replacement_ids = False
                continue
            free = Vehicle.search([('x_is_own_fleet', '=', True), ('x_allocation_state', '=', 'assigned'),
                                   ('x_department_id', '=', vehicle.x_department_id.id),
                                   ('vehicle_type', '!=', 'tank'), ('x_custodian_id', '=', False),
                                   ('id', '!=', vehicle.id)])
            wizard.allowed_replacement_ids = self._usable(free).filtered(lambda v: not v.x_at_workshop_request_id)

    def action_confirm(self):
        self.ensure_one()
        vehicle = self.vehicle_id.sudo()
        if vehicle not in self.allowed_vehicle_ids:
            raise UserError(_('%s is not a vehicle of your departments with its driver.', vehicle.name))
        if (self.outcome == 'release' or self.source == 'gm') and not self.can_request:
            raise UserError(_('Releasing a vehicle or asking the GM for one is the department supervisor\'s, on '
                              'Vehicle Allocation.'))
        driver = vehicle.x_custodian_id
        replacement = self.replacement_id.sudo()
        if self.source == 'department':
            if not replacement:
                raise at_field(
                    UserError(_('Choose the free vehicle, or ask the GM for one.')), self, 'replacement_id')
            if replacement not in self.allowed_replacement_ids:
                raise at_field(
                    UserError(_('%(r)s is not a free vehicle of %(d)s.', r=replacement.name,
                                d=vehicle.x_department_id.name)), self, 'replacement_id')
        elif not (self.vehicle_type and self.note):
            raise at_field(
                UserError(_('Give the vehicle type wanted and the reason, so the GM knows why.')),
                self, 'note' if self.vehicle_type else 'vehicle_type')
        if self.outcome == 'fix':
            repair = self._repair_of(vehicle) or self._raise_repair(vehicle)
            if self.source == 'gm':
                raised = [repair, self._ask_gm(vehicle, driver, repair=repair)]
            else:
                raised = [repair, repair._ksw_give_replacement(replacement, driver, note=self.note)]
        else:
            if self.source == 'department':
                Form = self.env['ksw.vehicle.custody.request'].sudo()
                problems = Form._ksw_driver_problems(driver, replacement, vehicle.x_department_id,
                                                     giving_back=vehicle)
                if problems:
                    raise at_field(UserError('\n'.join(problems)), self, 'replacement_id')
                Form._ksw_check_documents(driver, replacement, False, {}, can_request=False)
            raised = [self._release(vehicle, driver)]
            if self.source == 'gm':
                raised.append(self._ask_gm(vehicle, driver))
            else:
                raised.append(self.env['ksw.vehicle.custody.request'].sudo()._ksw_start_driver_change(
                    replacement, driver, 'other', note=self.note or _('Instead of %s, released', vehicle.name),
                    requester=self.env.user.employee_id or None, waits_for=vehicle))
        return self._open_raised(raised)

    def _raise_repair(self, vehicle):
        """No workshop request open for it: the supervisor's own, as he would
        raise it in the workshop app (his rights, its routing)."""
        Repair = self.env['ksw.workshop.request']
        if not Repair.has_access('create'):
            raise UserError(_('No workshop request is open for %s, and you may not raise one: ask the workshop.',
                              vehicle.name))
        if not self.repair_description:
            raise at_field(
                UserError(_('No workshop request is open for %s: say what needs fixing.', vehicle.name)),
                self, 'repair_description')
        return Repair.create({
            'vehicle_id': vehicle.id, 'vehicle_type': vehicle.vehicle_type, 'client_id': vehicle.client_id.id,
            'description': self.repair_description,
        }).sudo()

    def _release(self, vehicle, driver):
        request = self.env['ksw.fleet.request'].create({
            'request_type': 'release', 'department_id': vehicle.x_department_id.id,
            'reason': _('%(e)s gives %(v)s back for good: %(n)s', e=driver.name, v=vehicle.name,
                        n=self.note or '-'),
            'release_line_ids': [(0, 0, {'vehicle_id': vehicle.id, 'note': self.note})],
        })
        request.action_submit()
        return request

    def _ask_gm(self, vehicle, driver, repair=None):
        """A vehicle request for one vehicle of the type wanted, for this
        driver; nothing moves until the GM gives one."""
        Form = self.env['ksw.vehicle.custody.request']
        problems = Form._ksw_driver_problems(driver, vehicle, vehicle.x_department_id, giving_back=vehicle)
        if problems:
            raise UserError('\n'.join(problems))
        if repair:
            reason = _('Replacement for %(e)s while %(v)s is under repair (%(r)s): %(n)s', e=driver.name,
                       v=vehicle.name, r=repair.name, n=self.note)
        else:
            reason = _('Another vehicle for %(e)s, instead of %(v)s released for good: %(n)s', e=driver.name,
                       v=vehicle.name, n=self.note)
        request = self.env['ksw.fleet.request'].create({
            'request_type': 'addition', 'department_id': vehicle.x_department_id.id, 'reason': reason,
            'addition_line_ids': [(0, 0, {'vehicle_type': self.vehicle_type, 'quantity': 1, 'need': 'vehicle',
                                          'note': _('For %s', driver.name)})],
        })
        line = request.addition_line_ids.sudo()
        line.write({'x_for_employee_id': driver.id, 'x_replaces_vehicle_id': vehicle.id,
                    'x_repair_request_id': repair.id if repair else False})
        if repair:
            repair.write({'x_replacement_line_id': line.id})
            repair.message_post(body=Markup(_('<b>Replacement asked of the GM</b> (%(q)s) for %(e)s. He keeps '
                                              '%(v)s until the GM gives one.')) % {
                'q': request.name, 'e': driver.name, 'v': vehicle.name}, subtype_xmlid='mail.mt_note')
        request.action_submit()
        return request

    def _open_raised(self, records):
        """Every request this raised, in Open Requests: each one is followed
        there on its own."""
        names = [r.name for r in records if r]
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_vehicle_custody.action_ksw_vehicle_request_overview')
        action.update({'domain': [('name', 'in', names)], 'context': {}, 'target': 'current',
                       'name': _('Replacement Vehicle: %s', self.vehicle_id.name)})
        return action
