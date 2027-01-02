from odoo import _, api, fields, models
from odoo.exceptions import UserError

DISPATCHER_GROUP = 'KSW_water_delivery.group_water_dispatcher'

# What a dispatcher may change on a vehicle from Water Delivery > Tankers. The
# vehicle record itself (fleet no., plate, client, type) belongs to fleet/HR,
# and who drives it to Vehicle Custody (the handover form sets driver_id);
# out of which branch, for which clients and how much a trip holds is dispatch's.
_DISPATCH_FIELDS = {'x_picking_type_id', 'x_capacity_m3', 'x_driver_client_ids'}


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    # Which branch's note numbering this tanker writes into. The branch follows
    # the truck rather than the driver: a driver can be lent to another branch
    # for a day, the tanker belongs where it is based. Left empty, the wizard
    # falls back to the module's default operation type, which is how the
    # single-branch pilot runs.
    x_picking_type_id = fields.Many2one(
        'stock.picking.type', string='Delivery Note Type',
        domain="[('x_is_water_delivery', '=', True)]",
        help='Operation type (and therefore branch and note numbering) used '
             'for delivery notes issued from this tanker.',
    )

    # A "trip" is not a fixed volume: a trailer carries 32 m³ and an Isuzu far
    # less, which is why this is a property of the truck rather than a unit of
    # measure. A UoM factor is a global constant; this one varies per vehicle,
    # so the conversion happens when the note is issued.
    # No total: the trip volumes of a branch added up are not a figure.
    x_capacity_m3 = fields.Float(
        string='Trip Volume (m³)', digits='Product Unit', aggregator=None,
        help='How many cubic metres one full trip of this tanker delivers. '
             'Used when the driver enters a quantity in trips instead of m³.',
    )

    # The driver's client list (`hr.employee.x_water_client_ids`), shown and
    # edited from the tanker. Dispatch has no HR rights, so the employee form
    # is out of reach for them, and Tankers is where they see who drives what.
    # The list belongs to the DRIVER, not the truck: hand him another tanker
    # and his clients go with him. No `groups=` (gotcha #31).
    x_driver_client_ids = fields.Many2many(
        'res.partner', string="Driver's Clients",
        compute='_compute_driver_client_ids', inverse='_inverse_driver_client_ids',
        domain="[('customer_rank', '>', 0)]",
        help="The clients this tanker's driver normally serves. Leave empty "
             "to let him deliver to every client his branch serves.",
    )

    @api.depends('driver_id', 'driver_id.x_water_client_ids')
    def _compute_driver_client_ids(self):
        for vehicle in self:
            vehicle.x_driver_client_ids = vehicle.driver_id.sudo().x_water_client_ids

    def _inverse_driver_client_ids(self):
        if not self.env.su and not (
                self.env.user.has_group(DISPATCHER_GROUP)
                or self.env.user.has_group('KSW_water_delivery.group_water_billing')):
            raise UserError(_("Only a supervisor can change a driver's clients."))
        for vehicle in self:
            if not vehicle.driver_id:
                if vehicle.x_driver_client_ids:
                    raise UserError(_(
                        '%s has no driver. The driver is handed the vehicle in '
                        'Vehicle Custody; then set his clients here.', vehicle.name))
                continue
            # sudo(): authority was checked above, and write() has already
            # limited a non-HR user to the dispatch fields.
            vehicle.driver_id.sudo().x_water_client_ids = vehicle.x_driver_client_ids

    x_tanker_group_ids = fields.Many2many(
        'ksw.water.tanker.group', 'ksw_water_tanker_group_vehicle_rel',
        'vehicle_id', 'group_id', string='Tanker Groups')
    # "Is this tanker in one of MY groups": what Water Delivery > Tankers
    # filters on. A search method rather than an ir.rule, because a rule on
    # ksw.fleet.vehicle would also hide vehicles from a supervisor's Workshop
    # work; this screen is the only place the narrowing belongs.
    x_in_my_tanker_groups = fields.Boolean(
        compute='_compute_in_my_tanker_groups', search='_search_in_my_tanker_groups')

    def _my_tanker_group_vehicle_ids(self):
        """None = no narrowing (administrators); otherwise the tanker ids."""
        user = self.env.user
        if self.env.su or user.has_group('base.group_system'):
            return None
        employee = user.sudo().employee_id
        return employee.x_water_tanker_group_ids.filtered('active').vehicle_ids.ids

    @api.depends_context('uid')
    def _compute_in_my_tanker_groups(self):
        allowed = self._my_tanker_group_vehicle_ids()
        for vehicle in self:
            vehicle.x_in_my_tanker_groups = allowed is None or vehicle.id in allowed

    def _search_in_my_tanker_groups(self, operator, value):
        # Odoo 19 hands a boolean condition over as in/not in (gotcha #24).
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        allowed = self._my_tanker_group_vehicle_ids()
        if allowed is None:
            return [] if wanted else [('id', '=', False)]
        return [('id', 'in' if wanted else 'not in', allowed)]

    # KSW_fleet also holds workshop clients' vehicles; no driver of ours
    # delivers water in those. Searchable, not stored: "is the client one of
    # our companies" has nothing to depend on when a company is added.
    x_is_own_vehicle = fields.Boolean(
        compute='_compute_is_own_vehicle', search='_search_is_own_vehicle')

    def _own_partner_ids(self):
        return self.env['res.company'].sudo().search([]).partner_id.ids

    def _compute_is_own_vehicle(self):
        own = set(self._own_partner_ids())
        for vehicle in self:
            vehicle.x_is_own_vehicle = vehicle.client_id.id in own

    def _search_is_own_vehicle(self, operator, value):
        # Odoo 19 hands a boolean condition over as in/not in (gotcha #24).
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        return [('client_id', 'in' if wanted else 'not in', self._own_partner_ids())]

    def write(self, vals):
        # «Edit Tedder Data» (KSW_fleet) keeps the tedders' own data; KSW_fleet
        # already confines it to tedders, so dispatch's limit is not its limit.
        tedder_editor = self.env.user.has_group('KSW_fleet.group_tedder_editor') and all(
            v.vehicle_type == 'tank' for v in self)
        if not self.env.su and not self.env.user.has_group('hr.group_hr_user') and not tedder_editor:
            # The dispatcher's ACL row is what lets this write through at all;
            # the row cannot say which fields, so this does.
            extra = set(vals) - _DISPATCH_FIELDS
            if extra:
                raise UserError(_(
                    'From Water Delivery you can only change the clients, the '
                    'branch and the trip volume of a tanker. The driver changes '
                    'in Vehicle Custody; ask fleet/HR to change anything else.'))
        if self.env.context.get('ksw_water_tanker_assign'):
            # Dec 2026: who drives a vehicle is Vehicle Custody's (handover,
            # inspection, TAMM); Tankers only shows it, for everyone.
            if 'driver_id' in vals and not self.env.su:
                raise UserError(_(
                    'The driver of a tanker changes in Vehicle Custody (Change a '
                    'Driver), not from Water Delivery.'))
            self._water_check_team(vals)
        return super().write(vals)

    @api.model
    def _water_team_user_ids(self, user):
        """The user and the supervisors he assists. An assistant has no team
        of his own (the drivers report to his supervisor), yet keeping their
        tankers' clients and branch is the work he is there to do (KSWCO, Dec
        2026: Ahmed Moftah for Mishal). Also client locations, by the same reach
        in their record rule; deliveries stay with the supervisor, whose
        decisions they are."""
        return [user.id] + user._ksw_assisted_manager_ids()

    @api.model
    def _water_team_domain(self, user):
        """The drivers whose tankers he keeps: up to three levels below him,
        or below a supervisor he assists, in hr.employee.parent_id."""
        ids = self._water_team_user_ids(user)
        return ['|', '|', ('parent_id.user_id', 'in', ids),
                ('parent_id.parent_id.user_id', 'in', ids),
                ('parent_id.parent_id.parent_id.user_id', 'in', ids)]

    def _water_check_team(self, vals):
        """From Water Delivery > Tankers a supervisor edits only the tankers
        in his tanker groups, and sets clients only for his own team's drivers.
        Administrators are exempt."""
        user = self.env.user
        if self.env.su or user.has_group('base.group_system'):
            return
        allowed = self._my_tanker_group_vehicle_ids()
        if allowed is not None:
            foreign = self.filtered(lambda v: v.id not in allowed)
            if foreign:
                raise UserError(_(
                    '%s is not in your tanker groups. Ask the Employees '
                    'administrator to add it to one of your groups.',
                    ', '.join(foreign.mapped('name'))))
        if 'x_driver_client_ids' not in vals:
            return
        team = self.env['hr.employee'].sudo().search(self._water_team_domain(user))
        outside = self.sudo().driver_id - team
        if outside:
            raise UserError(_(
                '%s is not in your team, so you cannot change his clients. Ask '
                'his own supervisor.', ', '.join(outside.mapped('name'))))
