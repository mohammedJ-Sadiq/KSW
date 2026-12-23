"""Home ▸ Waiting for you for Water Delivery (Dec 2026).

Nothing in the app reached anyone: on KSWCO five client locations waited from
5–19 November for a supervisor who was never told. Each record waits on the
person whose button moves it; the searches run as the user, so the
supervisor's team record rules decide which drivers' records are his.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError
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


class _WaterReview(models.AbstractModel):
    """Who reviews a driver's record (Dec 2026): the nearest Supervisor up the
    driver's reporting line, and the Supervisors who assist him. Nobody else,
    though the record rules let more people read it: the supervisor's own
    manager and the GM read his team's work, they do not review it (KSWCO
    2026-12-22, a held AD58 delivery was emailed to the GM and to Murtada).
    A record with no supervisor in its line waits on the Settings
    administrator, who fixes the line. One helper for Waiting for Me, the
    buttons and the guard, so they cannot disagree."""
    _name = 'ksw.water.review.mixin'
    _inherit = 'ksw.water.pending.mixin'
    _description = 'Water Delivery: Reviewed by the Supervisor'

    _review_states = ()

    def _water_review_supervisor(self):
        """res.users of the supervisor who reviews this record, or empty."""
        return self.env['res.users']

    def _water_nearest_supervisor(self, employee, skip_user=None):
        """The nearest active Supervisor above `employee`, three levels (the
        reach of the team record rules), never `skip_user`."""
        manager = employee.sudo().parent_id
        for _level in range(3):
            if not manager:
                break
            user = manager.user_id
            if user.active and user != skip_user and user.has_group(SUPERVISOR):
                return user
            manager = manager.parent_id
        return self.env['res.users']

    def _water_is_my_review(self, user):
        self.ensure_one()
        if not user.has_group(SUPERVISOR):
            return False
        supervisor = self._water_review_supervisor()
        if not supervisor:
            return user.has_group('base.group_system')
        return supervisor.id in [user.id] + user._ksw_assisted_manager_ids()

    def _water_check_my_review(self):
        if self.env.su:
            return
        user = self.env.user
        for rec in self:
            if not rec._water_is_my_review(user):
                supervisor = rec._water_review_supervisor()
                raise UserError(_(
                    '%(name)s is reviewed by %(supervisor)s or his assistant.',
                    name=rec.display_name,
                    supervisor=supervisor.name or _('the Settings administrator')))

    @api.model
    def _pending_domain(self):
        user = self.env.user
        if not user.has_group(SUPERVISOR):
            return Domain.FALSE
        waiting = self.sudo().search([('state', 'in', list(self._review_states))])
        return Domain('id', 'in', waiting.filtered(lambda r: r._water_is_my_review(user)).ids)


class KswWaterCapture(models.Model):
    _name = 'ksw.water.capture'
    _inherit = ['ksw.water.capture', 'ksw.water.review.mixin']

    _review_states = ('held',)

    def _water_review_supervisor(self):
        self.ensure_one()
        return self._water_nearest_supervisor(self.sudo().driver_id)


class KswWaterLocationRequest(models.Model):
    _name = 'ksw.water.location.request'
    _inherit = ['ksw.water.location.request', 'ksw.water.review.mixin']

    _review_states = ('pending',)

    def _water_review_supervisor(self):
        """Never the sender himself: he may not approve his own pin."""
        self.ensure_one()
        return self._water_nearest_supervisor(self.sudo().employee_id, self.sudo().user_id)

    def _water_is_my_review(self, user):
        # Never his own pin, even as the assistant of its supervisor.
        return self.user_id != user and super()._water_is_my_review(user)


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
