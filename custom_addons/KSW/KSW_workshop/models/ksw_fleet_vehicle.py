from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain


class KswFleetVehicle(models.Model):
    """Workshop-side extension of the fleet vehicle.

    Lives in KSW_workshop, not KSW_fleet: the dependency runs
    KSW_workshop -> KSW_fleet, so the vehicle module must not know about
    workshop requests.
    """
    _inherit = 'ksw.fleet.vehicle'

    # Narrowed to registered workshop clients, from this side of the
    # dependency: ksw.workshop.client is this module's model, so KSW_fleet
    # cannot express the domain itself. It must stay byte-identical to
    # ksw.workshop.request.client_id's — vehicle_id's domain joins on
    # client_id, so a client offered on one form and not the other would be a
    # picker that leads nowhere. A test asserts the equality.
    client_id = fields.Many2one(
        domain="[('customer_rank', '>', 0), ('x_workshop_client_ids.active', '=', True)]",
    )

    workshop_request_count = fields.Integer(
        string='Workshop Visits', compute='_compute_workshop_request_count',
    )
    # The vehicles whose whole workshop history the current user reads (Dec
    # 2026): a supervisor's trucks, and his Manager Assistant's. Named by the
    # supervisor-vehicles record rules. A search method is resolved when the
    # query is built, so a custody change applies at once; a list of ids in the
    # rule would sit in the per-user rule cache until a restart. KSW_workshop
    # knows nobody's trucks: KSW_workshop_tanker fills the hook.
    x_workshop_report_mine = fields.Boolean(
        string='My Vehicle (Workshop Reports)',
        compute='_compute_workshop_report_mine', search='_search_workshop_report_mine')

    def _workshop_report_vehicle_ids(self):
        """Ids of the vehicles whose workshop history the current user reads.

        Must not look at env.su: the record rule runs this search sudo'd, so
        su says nothing about who is asking (gotcha #42). Reads env.user."""
        return set()

    @api.depends_context('uid')
    def _compute_workshop_report_mine(self):
        mine = self._workshop_report_vehicle_ids()
        for vehicle in self:
            vehicle.x_workshop_report_mine = vehicle.id in mine

    def _search_workshop_report_mine(self, operator, value):
        # Odoo 19 hands a boolean condition over as in/not in (gotcha #24).
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = Domain('id', 'in', list(self._workshop_report_vehicle_ids()))
        return domain if wanted else ~domain

    def _ksw_check_no_workshop(self):
        super()._ksw_check_no_workshop()
        open_requests = self.env['ksw.workshop.request'].sudo().search(
            [('vehicle_id', 'in', self.ids), ('state', 'in', ('new', 'in_progress'))])
        if open_requests:
            raise UserError(_('Finish or reject the open workshop requests first: %s.',
                              ', '.join(open_requests.mapped('name'))))

    def _compute_workshop_request_count(self):
        # read_group in one query rather than a search_count per record —
        # the vehicle list is opened with 300+ rows.
        counts = self.env['ksw.workshop.request']._read_group(
            [('vehicle_id', 'in', self.ids)], ['vehicle_id'], ['__count'],
        )
        count_map = {vehicle.id: count for vehicle, count in counts}
        for vehicle in self:
            vehicle.workshop_request_count = count_map.get(vehicle.id, 0)

    def action_view_workshop_requests(self):
        """This vehicle's workshop history: the Vehicle History report, by year."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'KSW_workshop.action_ksw_workshop_report_vehicle')
        action.update({
            'display_name': _('Workshop Visits — %s', self.display_name),
            'domain': [('vehicle_id', '=', self.id)],
            # no default vehicle_id: the request form derives it from the
            # client/vehicle-type cascade, and forcing it here would fight
            # _compute_vehicle_id.
            'context': {'group_by': ['create_date:year'], 'create': False},
        })
        return action

    def action_workshop_history_report(self):
        """Open the Vehicle History report already set to this vehicle."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'KSW_workshop.action_ksw_workshop_report_wizard_vehicle')
        action['context'] = {'default_report_type': 'vehicle', 'default_vehicle_id': self.id}
        return action
