from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.KSW_fleet_allocation.models.ksw_fleet_request import VEHICLE_TYPES


class KswFleetAdditionLine(models.Model):
    _inherit = 'ksw.fleet.addition.line'

    # An exchange names the driver the vehicle is for: his receipt is filled
    # and submitted for him once his old vehicle is handed in.
    x_for_employee_id = fields.Many2one('hr.employee', string='For Driver', readonly=True, copy=False)


class KswFleetRequest(models.Model):
    _inherit = 'ksw.fleet.request'

    x_exchange_request_id = fields.Many2one('ksw.fleet.request', string='Exchange With', readonly=True, copy=False,
                                            help='The other half of a vehicle exchange: the release of the old '
                                                 'vehicle, or the request for the new one.')


class KswVehicleExchangeWizard(models.TransientModel):
    """A driver gives a vehicle back and gets another (user, 2026-12-06).
    Two tracks, each the usual one: the old vehicle is released to the
    workshop (GM: holding), a vehicle of the type asked is requested for the
    same driver (GM: from the pool). The GM decides each."""
    _name = 'ksw.vehicle.exchange.wizard'
    _description = 'Exchange a Vehicle'

    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle to Give Back', required=True,
                                 domain="[('id', 'in', allowed_vehicle_ids)]")
    allowed_vehicle_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_allowed_vehicle_ids')
    driver_id = fields.Many2one(related='vehicle_id.x_custodian_id', string='Driver')
    vehicle_type = fields.Selection(VEHICLE_TYPES, string='Vehicle Type Wanted', required=True)
    reason = fields.Text(required=True)

    @api.depends_context('uid')
    def _compute_allowed_vehicle_ids(self):
        Vehicle = self.env['ksw.fleet.vehicle'].sudo()
        domain = [('x_allocation_state', '=', 'assigned'), ('x_custodian_id', '!=', False)]
        if not (self.env.su or self.env.user.has_group('base.group_system')):
            domain.append(('x_department_id', 'in', self.env.user._ksw_fleet_department_ids()))
        allowed = Vehicle.search(domain)
        for wizard in self:
            wizard.allowed_vehicle_ids = allowed

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        if self.vehicle_id and not self.vehicle_type:
            self.vehicle_type = self.vehicle_id.vehicle_type

    def action_confirm(self):
        self.ensure_one()
        vehicle = self.vehicle_id.sudo()
        if vehicle not in self.allowed_vehicle_ids:
            raise UserError(_('%s is not a vehicle of your departments with a driver.', vehicle.name))
        driver = vehicle.x_custodian_id
        Request = self.env['ksw.fleet.request']
        department = vehicle.x_department_id
        release = Request.create({
            'request_type': 'release', 'department_id': department.id,
            'reason': _('Exchange for %(d)s: %(r)s', d=driver.name, r=self.reason),
            'release_line_ids': [(0, 0, {'vehicle_id': vehicle.id, 'note': self.reason})],
        })
        addition = Request.create({
            'request_type': 'addition', 'department_id': department.id,
            'reason': _('Exchange for %(d)s, instead of %(v)s: %(r)s', d=driver.name, v=vehicle.name, r=self.reason),
            'addition_line_ids': [(0, 0, {'vehicle_type': self.vehicle_type, 'quantity': 1, 'need': 'vehicle'})],
        })
        addition.addition_line_ids.sudo().x_for_employee_id = driver
        release.sudo().x_exchange_request_id = addition
        addition.sudo().x_exchange_request_id = release
        release.action_submit()
        addition.action_submit()
        for request, other in ((release, addition), (addition, release)):
            request.sudo().message_post(body=Markup(_('Vehicle exchange for <b>%(d)s</b>: the other half is %(o)s.')) % {
                'd': driver.name, 'o': other.name}, subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.fleet.request', 'view_mode': 'list,form',
                'name': _('Vehicle Exchange'), 'domain': [('id', 'in', (release | addition).ids)]}
