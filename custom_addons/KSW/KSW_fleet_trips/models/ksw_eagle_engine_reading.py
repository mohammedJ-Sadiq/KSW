from odoo import api, fields, models


class KswEagleEngineReading(models.Model):
    _inherit = 'ksw.eagle.engine.reading'

    # Whoever answers a department's diesel events reads the readings behind
    # them ("Diesel Around the Event"). The record rule compares this field with
    # the same departments as the event's own rule. Not stored: a truck changes
    # department, and its readings follow it at once.
    x_department_id = fields.Many2one(
        'hr.department', string='Department', compute='_compute_x_department_id',
        search='_search_x_department_id', compute_sudo=True)

    @api.model
    def _ksw_tracked_vehicles(self, domain):
        return self.env['ksw.fleet.vehicle'].sudo().with_context(active_test=False).search(
            [('x_eagle_asset_id', '!=', False)] + domain)

    @api.depends('asset_id')
    def _compute_x_department_id(self):
        vehicles = self._ksw_tracked_vehicles([('x_eagle_asset_id', 'in', self.asset_id.ids)])
        department = {vehicle.x_eagle_asset_id.id: vehicle.x_department_id for vehicle in vehicles}
        for reading in self:
            reading.x_department_id = department.get(reading.asset_id.id, False)

    def _search_x_department_id(self, operator, value):
        # Odoo hands `=` over as `in` (CLAUDE.md gotcha 24).
        if operator not in ('in', 'not in'):
            return NotImplemented
        vehicles = self._ksw_tracked_vehicles([('x_department_id', 'in', list(value))])
        return [('asset_id', operator, vehicles.x_eagle_asset_id.ids)]
