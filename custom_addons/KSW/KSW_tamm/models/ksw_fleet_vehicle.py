from odoo import fields, models


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    x_tamm_request_ids = fields.One2many('ksw.tamm.request', 'vehicle_id', string='TAMM Updates')
    x_tamm_request_count = fields.Integer(compute='_compute_tamm_request_count')

    def _compute_tamm_request_count(self):
        counts = dict(self.env['ksw.tamm.request'].sudo()._read_group(
            [('vehicle_id', 'in', self.ids)], ['vehicle_id'], ['__count']))
        for vehicle in self:
            vehicle.x_tamm_request_count = counts.get(vehicle, 0)

    def _ksw_set_custodian(self, employee, source=False, date=False, note=False):
        # Every custody route ends here (HR-12, transfers, stopped vehicles),
        # so TAMM follows custody whichever way it changed. Compare before and
        # after: an override may skip some vehicles (a stopped one takes nobody).
        before = {vehicle.id: vehicle.x_custodian_id for vehicle in self.sudo()}
        res = super()._ksw_set_custodian(employee, source=source, date=date, note=note)
        changed = self.sudo().filtered(lambda v: before[v.id] != v.x_custodian_id)
        if changed:
            self.env['ksw.tamm.request'].sudo()._ksw_queue(changed, before, source=source)
        return res

    def action_open_tamm_requests(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_tamm.action_ksw_tamm_request')
        action['domain'] = [('vehicle_id', '=', self.id)]
        action['context'] = {}
        return action
