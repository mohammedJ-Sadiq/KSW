"""Vehicles waiting for a decision (Dec 2026).

The holding pool showed no age and nothing reminded the GM: on KSWCO IS271
had waited since 26 Nov, six more since 6 Dec. A vehicle held more than 14
days waits on the GM. KSW_vehicle_custody adds the vehicles nobody answers
for, which wait on their department's supervisors.
"""
from odoo import api, fields, models
from odoo.fields import Domain

HOLDING_DAYS = 14


class KswFleetVehiclePending(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    x_holding_since = fields.Date(compute='_compute_holding_since', string='Held Since')
    x_holding_days = fields.Integer(compute='_compute_holding_since', string='Days Held')

    def _compute_holding_since(self):
        held = self.filtered(lambda v: v.x_allocation_state == 'holding')
        dates = {}
        if held:
            self.env.cr.execute("""
                SELECT vehicle_id, max(date) FROM ksw_fleet_move
                 WHERE kind = 'holding' AND state = 'done' AND vehicle_id = ANY(%s)
                 GROUP BY vehicle_id""", [held.ids])
            dates = dict(self.env.cr.fetchall())
        today = fields.Date.context_today(self)
        for vehicle in self:
            since = dates.get(vehicle.id)
            vehicle.x_holding_since = since and since.date() if hasattr(since, 'date') else since
            vehicle.x_holding_days = (today - vehicle.x_holding_since).days if vehicle.x_holding_since else 0

    @api.model
    def _ksw_holding_overdue_ids(self):
        limit = fields.Datetime.subtract(fields.Datetime.now(), days=HOLDING_DAYS)
        self.env.cr.execute("""
            SELECT v.id FROM ksw_fleet_vehicle v
             WHERE v.active AND v.x_allocation_state = 'holding'
               AND (SELECT max(m.date) FROM ksw_fleet_move m
                     WHERE m.vehicle_id = v.id AND m.kind = 'holding' AND m.state = 'done') < %s""", [limit])
        return [r[0] for r in self.env.cr.fetchall()]

    @api.model
    def _pending_domain(self):
        domain = super()._pending_domain()
        if self.env.user.has_group('KSW_fleet_allocation.group_fleet_allocation_gm'):
            domain |= Domain('id', 'in', self._ksw_holding_overdue_ids())
        return domain
