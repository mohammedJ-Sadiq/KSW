from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field


class KswVehicleCustodyUnlistedWizard(models.TransientModel):
    """The driver the supervisor wants is not offered on the handover form:
    he is told why, and when it is a document HR can register, HR is asked
    and the form waits on HR (user, 2026-12-24)."""
    _name = 'ksw.vehicle.custody.unlisted.wizard'
    _description = 'Vehicle Handover: Driver Not Listed'

    request_id = fields.Many2one('ksw.vehicle.custody.request', required=True, readonly=True)
    # The public model, same ids: a supervisor reads no hr.employee rows.
    allowed_employee_ids = fields.Many2many('hr.employee.public', compute='_compute_allowed_employee_ids')
    employee_id = fields.Many2one('hr.employee', string='Driver', domain="[('id', 'in', allowed_employee_ids)]")
    reason = fields.Text(string='Why He Is Not Listed', compute='_compute_reason')
    can_request = fields.Boolean(compute='_compute_reason')

    def _compute_display_name(self):
        for wizard in self:
            wizard.display_name = _('Driver Not Listed')

    @api.depends('request_id')
    def _compute_allowed_employee_ids(self):
        for wizard in self:
            ids = list(wizard.request_id._ksw_unlisted()) if wizard.request_id else []
            wizard.allowed_employee_ids = self.env['hr.employee.public'].sudo().browse(ids)

    @api.depends('request_id', 'employee_id')
    def _compute_reason(self):
        for wizard in self:
            found = wizard.request_id._ksw_unlisted().get(wizard.employee_id.id) if wizard.employee_id else None
            wizard.reason = found[1] if found else False
            wizard.can_request = bool(found and found[2])

    def action_confirm(self):
        self.ensure_one()
        form = self.request_id
        if not (form.x_can_supervisor or form.x_can_prepare):
            raise UserError(_('%s is not waiting for the supervisor.', form.name))
        if not self.employee_id:
            raise at_field(UserError(_('Choose the driver.')), self, 'employee_id')
        form._ksw_await_documents(self.employee_id)
        return {'type': 'ir.actions.act_window_close'}
