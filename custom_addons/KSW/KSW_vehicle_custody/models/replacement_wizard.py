from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .ksw_vehicle_custody_request import OPEN_STATES


class KswVehicleReplacementWizard(models.TransientModel):
    """Replacement Vehicle: a driver's vehicle is under repair and he takes a
    free vehicle of his department meanwhile (user, 2026-12-08).

    The repaired vehicle leaves his custody now and stays in the department;
    the replacement comes in to the workshop (a receipt: check and
    inspection, whatever its type) and is handed over to him there. When the
    repair is done the repaired vehicle comes in again (checked and
    inspected) and its supervisor names its driver: him back, giving the
    replacement back, someone else, or nobody for now. Only the department's
    own free vehicles: the holding pool stays the GM's."""
    _name = 'ksw.vehicle.replacement.wizard'
    _description = 'Replacement Vehicle'

    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle Under Repair', required=True,
                                 domain="[('id', 'in', allowed_vehicle_ids)]")
    allowed_vehicle_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_allowed_vehicle_ids')
    department_id = fields.Many2one(related='vehicle_id.x_department_id', string='Department')
    # Names only: a supervisor reads neither employees nor repair requests.
    driver_name = fields.Char(string='Driver', compute='_compute_repair')
    repair_name = fields.Char(string='Repair Request', compute='_compute_repair')
    replacement_id = fields.Many2one('ksw.fleet.vehicle', string='Replacement Vehicle', required=True,
                                     domain="[('id', 'in', allowed_replacement_ids)]")
    allowed_replacement_ids = fields.Many2many('ksw.fleet.vehicle', string='Free Vehicles',
                                               compute='_compute_allowed_replacement_ids')
    replacement_type = fields.Selection(related='replacement_id.vehicle_type', string='Replacement Type')
    note = fields.Char(string='Reason Details')

    @api.model
    def _repair_of(self, vehicle):
        """The repair the vehicle is at the workshop for (not a receipt)."""
        request = vehicle.sudo().x_at_workshop_request_id
        return request if request and not request.x_receipt_reason else request.browse()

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
        return vehicles.filtered(lambda v: not v.x_is_released and v._ksw_is_driven() and not self._is_busy(v))

    @api.depends_context('uid')
    def _compute_allowed_vehicle_ids(self):
        Form = self.env['ksw.vehicle.custody.request']
        domain = [('x_is_own_fleet', '=', True), ('x_allocation_state', '=', 'assigned'),
                  ('vehicle_type', '!=', 'tank'), ('x_custodian_id', '!=', False)]
        if not (Form._is_hr() or Form._is_admin()):
            domain.append(('x_department_id', 'in', self.env.user._ksw_fleet_department_ids()))
        vehicles = self._usable(self.env['ksw.fleet.vehicle'].sudo().search(domain))
        vehicles = vehicles.filtered(lambda v: self._repair_of(v) and not self._repair_of(v).x_replacement_vehicle_id)
        for wizard in self:
            wizard.allowed_vehicle_ids = vehicles

    @api.depends('vehicle_id')
    def _compute_repair(self):
        for wizard in self:
            vehicle = wizard.vehicle_id.sudo()
            wizard.driver_name = vehicle.x_custodian_id.name or False
            wizard.repair_name = self._repair_of(vehicle).name or False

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
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        Receipt = self.env['ksw.workshop.request'].sudo()
        vehicle, replacement = self.vehicle_id.sudo(), self.replacement_id.sudo()
        if vehicle not in self.allowed_vehicle_ids:
            raise UserError(_('%s is not a vehicle of your departments under repair with its driver.', vehicle.name))
        if replacement not in self.allowed_replacement_ids:
            raise UserError(_('%(r)s is not a free vehicle of %(d)s.', r=replacement.name,
                              d=vehicle.x_department_id.name))
        repair, driver = self._repair_of(vehicle), vehicle.x_custodian_id
        # Out of his custody now (the vehicle is at the workshop): he may
        # answer for the replacement. Rolled back with the rest if he cannot.
        vehicle._ksw_set_custodian(self.env['hr.employee'], source=repair.name,
                                   note=_('Under repair; %s given meanwhile.', replacement.name))
        repair.write({'x_replacement_vehicle_id': replacement.id, 'x_replaced_driver_id': driver.id})
        problems = Form._ksw_driver_problems(driver, replacement, vehicle.x_department_id)
        if problems:
            raise UserError('\n'.join(problems))
        Form._ksw_check_documents(driver, replacement, False, {}, can_request=False)
        receipt = Receipt._ksw_open_receipt(replacement, 'replacement', {
            'x_new_employee_id': driver.id, 'x_change_reason': 'repair', 'x_repair_request_id': repair.id,
            'x_change_reason_note': self.note or _('%(v)s under repair (%(r)s)', v=vehicle.name, r=repair.name),
        }, description=_('Replacement vehicle: %(r)s for %(e)s while %(v)s is under repair (%(w)s)',
                         r=replacement.name, e=driver.name, v=vehicle.name, w=repair.name),
            requester=self.env.user.employee_id or None)
        repair.message_post(body=Markup(_('<b>Replacement vehicle:</b> %(e)s takes %(r)s meanwhile (%(n)s). When '
                                          'this repair is completed, %(v)s comes in for the driver its supervisor '
                                          'names.')) % {'e': driver.name, 'r': replacement.name, 'n': receipt.name,
                                                        'v': vehicle.name}, subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window', 'res_model': receipt._name, 'res_id': receipt.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'name': receipt.name}
