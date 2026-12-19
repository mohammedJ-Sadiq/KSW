"""Home ▸ Waiting for you for Water Delivery (Dec 2026).

Nothing in the app reached anyone: on KSWCO five client locations waited from
5–19 November for a supervisor who was never told. Each record waits on the
person whose button moves it; the searches run as the user, so the
supervisor's team record rules decide which drivers' records are his.
"""
from odoo import api, fields, models
from odoo.fields import Domain

SUPERVISOR = 'KSW_water_delivery.group_water_dispatcher'
DISPATCHER = 'KSW_water_delivery.group_water_dispatch'


class _WaterPending(models.AbstractModel):
    _name = 'ksw.water.pending.mixin'
    _description = 'Water Delivery: Waiting for Me'

    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action', string='Waiting for Me')

    @api.model
    def _pending_domain(self):
        return Domain.FALSE

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(self._pending_domain()).ids) if self.ids else set()
        for rec in self:
            rec.x_is_pending_my_action = rec.id in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain


class KswWaterCapture(models.Model):
    _name = 'ksw.water.capture'
    _inherit = ['ksw.water.capture', 'ksw.water.pending.mixin']

    @api.model
    def _pending_domain(self):
        """A delivery held for review waits on the supervisors of its driver."""
        if not self.env.user.has_group(SUPERVISOR):
            return Domain.FALSE
        return Domain('state', '=', 'held')


class KswWaterLocationRequest(models.Model):
    _name = 'ksw.water.location.request'
    _inherit = ['ksw.water.location.request', 'ksw.water.pending.mixin']

    @api.model
    def _pending_domain(self):
        """A client location waits on a supervisor other than the one who sent it."""
        if not self.env.user.has_group(SUPERVISOR):
            return Domain.FALSE
        return Domain([('state', '=', 'pending'), ('user_id', '!=', self.env.uid)])


class KswWaterDispatch(models.Model):
    _name = 'ksw.water.dispatch'
    _inherit = ['ksw.water.dispatch', 'ksw.water.pending.mixin']

    @api.model
    def _pending_domain(self):
        """A draft dispatch waits on the dispatcher who started it; one the
        driver sent back ("Can't deliver") waits on every dispatcher of its
        branch, since whoever is at the desk re-sends it."""
        if not self.env.user.has_group(DISPATCHER):
            return Domain.FALSE
        uid = self.env.uid
        return Domain('state', '=', 'draft') & (
            Domain('create_uid', '=', uid)
            | (Domain('x_returned_reason', '!=', False)
               & Domain('picking_type_id.x_dispatcher_user_ids', 'in', [uid])))


MAP_URL = 'https://www.google.com/maps/search/?api=1&query=%.7f,%.7f'


class StockPickingWaterMap(models.Model):
    """Where the note was issued, as a map link (Dec 2026): the location
    request had one, the note only raw coordinates."""
    _inherit = 'stock.picking'

    x_map_url = fields.Char(compute='_compute_water_map_url', string='Map')

    @api.depends('x_gps_latitude', 'x_gps_longitude')
    def _compute_water_map_url(self):
        for picking in self:
            picking.x_map_url = MAP_URL % (picking.x_gps_latitude, picking.x_gps_longitude) \
                if picking.x_gps_latitude or picking.x_gps_longitude else False


class KswWaterCaptureMap(models.Model):
    _inherit = 'ksw.water.capture'

    map_url = fields.Char(compute='_compute_capture_map_url', string='Map')

    @api.depends('gps_latitude', 'gps_longitude')
    def _compute_capture_map_url(self):
        for capture in self:
            capture.map_url = MAP_URL % (capture.gps_latitude, capture.gps_longitude) \
                if capture.gps_latitude or capture.gps_longitude else False
