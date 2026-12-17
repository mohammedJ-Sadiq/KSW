from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from .plates import plate_arabic, plate_english


class KswFleetVehicle(models.Model):
    _name = 'ksw.fleet.vehicle'
    _description = 'Vehicle'
    _order = 'name'

    name = fields.Char(string='Fleet No.', required=True)
    # A client is a res.partner carrying the customer role, exactly as in
    # Odoo core (sale/repair/pos) and in KSW_commissions. The company's own
    # partner is stamped customer_rank=1 by _post_init_hook / the 19.0.2.1.0
    # migration so the default below stays inside this domain.
    client_id = fields.Many2one(
        'res.partner', string='Client', required=True,
        domain="[('customer_rank', '>', 0)]",
        default=lambda self: self.env.company.partner_id,
    )
    vehicle_type = fields.Selection([
        # The truck head, T###. Called "Trailer" (تريلا) because that is what
        # the workshop and the supervisors call it (a "Tractor Unit" label was
        # tried on 2026-10-14 and got mixed up with the tedder within hours).
        ('trailer', 'Trailer (تريلا)'),
        ('isuzu', 'Isuzu'),
        # The tanker semi-trailer the head pulls, carrying the 32 m³ tank:
        # «تيدر 68», the name BAS and the workshop both use.
        ('tank', 'Tedder (تيدر)'),
        ('other', 'Other'),
    ], string='Vehicle Type')

    tank_number = fields.Char(string='Tank Number')
    # The plate in both scripts: Absher, Muqeem and the istimara write it in
    # Arabic, the workshop and BAS often in English. Typing either fills the
    # other (_sync_plate); a value that is not a real plate stays as typed.
    plate_number = fields.Char(string='Plate (Arabic)')
    x_plate_en = fields.Char(string='Plate (English)', index=True)
    # «نوع التسجيل» on the istimara / in Absher: a public-transport vehicle
    # needs a Naql operation card, a private one does not.
    x_registration_type = fields.Selection([
        ('public', 'Public Transport (نقل عام)'),
        ('private_transport', 'Private Transport (نقل خاص)'),
        ('private', 'Private (خاص)'),
    ], string='Registration Type', index=True)
    # The chassis number (VIN) on the istimara: the one identifier that never
    # changes, so documents can find their vehicle by it.
    x_vin = fields.Char(string='Chassis No. (VIN)', index=True)
    x_color = fields.Char(string='Colour')

    driver_id = fields.Many2one('hr.employee', string='Default Driver')
    driver_name = fields.Char(
        string='Driver Name', compute='_compute_driver_name', store=True, readonly=False,
    )

    brand = fields.Char()
    model = fields.Char()
    year = fields.Integer()

    state = fields.Selection([
        ('draft', 'Draft'),
        ('confirmed', 'Confirmed'),
    ], default='confirmed', copy=False, required=True)

    active = fields.Boolean(default=True)
    # Home ▸ Waiting for you (Dec 2026). Empty here; KSW_fleet_allocation (the
    # GM: held over 14 days) and KSW_vehicle_custody (supervisors: nobody
    # answers for it) extend _pending_domain.
    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action', string='Waiting for Me')

    @api.model
    def _pending_domain(self):
        return Domain.FALSE

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(self._pending_domain()).ids) if self.ids else set()
        for vehicle in self:
            vehicle.x_is_pending_my_action = vehicle.id in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain
    # Registered under the company in Absher, but run by another entity
    # («عبوات», user 2026-12-06): we only hold its papers. Hidden from every
    # vehicle list and picker the way an archived record is (_search below);
    # the Documents app asks for it with ksw_with_documents_only.
    x_documents_only = fields.Boolean(
        string='Held for Another Entity', index=True, copy=False,
        help='Registered under the company for its papers only; another entity runs it. '
             'It appears only in Documents.')
    # Serviced outside our workshop (user, 2026-12-14: 20 VO Isuzus): no
    # workshop request is raised for it, and the custody flows skip every
    # workshop step (receipt, condition check, inspection, workshop handover):
    # a driver change passes at once, a vacation leaves it with its driver.
    x_no_workshop = fields.Boolean(
        string='Not Serviced by the Workshop', index=True, copy=False,
        help='No workshop requests for this vehicle. A driver change passes custody at once, '
             'without a receipt, inspection or workshop handover; a vacation leaves it with its driver.')

    _name_uniq = models.Constraint(
        'unique(client_id, name)',
        'A vehicle with this fleet number already exists for this client.',
    )

    @api.depends('name', 'brand', 'model')
    def _compute_display_name(self):
        for vehicle in self:
            label = ' '.join(part for part in (vehicle.brand, vehicle.model) if part)
            vehicle.display_name = f'{vehicle.name} — {label}' if label else vehicle.name

    @api.depends('driver_id')
    def _compute_driver_name(self):
        for vehicle in self:
            if vehicle.driver_id:
                vehicle.driver_name = vehicle.driver_id.name
            # else: leave whatever was typed manually untouched

    @api.model_create_multi
    def create(self, vals_list):
        # The fleet is a fixed list (Oct 2026): a requester typing "141" into
        # the vehicle picker created a second T141 that nobody could tell
        # apart. Only the system administrator adds vehicles; everyone else
        # picks. The ACL says the same; this gives the reason in words.
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(_(
                'Only the system administrator can add a vehicle. Pick it from the '
                'list, or ask the administrator to add it.'))
        for vals in vals_list:
            if not vals.get('state'):
                vals['state'] = 'confirmed'
            self._sync_plate(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._sync_plate(vals)
        if 'x_documents_only' in vals:
            self._ksw_check_documents_only(vals['x_documents_only'])
        if 'x_no_workshop' in vals:
            if not self.env.su and not self.env.user.has_group('base.group_system'):
                raise UserError(_('Only the system administrator takes a vehicle out of the workshop.'))
            if vals['x_no_workshop']:
                self._ksw_check_no_workshop()
        return super().write(vals)

    def _ksw_check_no_workshop(self):
        """Hook: refuse while the vehicle still has a workshop step open
        (KSW_workshop, KSW_vehicle_custody name theirs)."""
        return True

    def _ksw_check_documents_only(self, value):
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(_('Only the system administrator marks a vehicle as held for another entity.'))
        held = self.filtered('x_custodian_id') if value else self.browse()
        if held:
            raise UserError(_('%s is in someone\'s custody: end the custody first.',
                              ', '.join(held.mapped('name'))))

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        # Left out like an archived record: unless asked for by name or with
        # the context key, and never when archived ones are wanted too
        # (active_test=False: many2one paths, imports, history lookups).
        domain = Domain(domain)
        if (active_test and self.env.context.get('active_test', True)
                and not self.env.context.get('ksw_with_documents_only')
                and not any(leaf.field_expr == 'x_documents_only' for leaf in domain.iter_conditions())):
            domain &= Domain('x_documents_only', '=', False)
        return super()._search(domain, offset, limit, order, active_test=active_test,
                               bypass_access=bypass_access)

    @api.model
    def _sync_plate(self, vals):
        """Whichever script was typed, store both."""
        if 'plate_number' in vals:
            typed = vals['plate_number'] or ''
            arabic = plate_arabic(typed)
            vals['plate_number'] = arabic or typed or False
            vals['x_plate_en'] = plate_english(typed) or False
        elif vals.get('x_plate_en'):
            typed = vals['x_plate_en']
            vals['plate_number'] = plate_arabic(typed) or False
            vals['x_plate_en'] = plate_english(typed) or typed

    def action_confirm(self):
        if not self.env.su and not (self.env.user.has_group('hr.group_hr_user')
                                    or self.env.user.has_group('KSW_fleet.group_vehicle_confirm')):
            raise UserError(_('Only a fleet/workshop manager can confirm a draft vehicle.'))
        for vehicle in self:
            if vehicle.state != 'draft':
                raise UserError(_('Only draft vehicles can be confirmed.'))
        self.write({'state': 'confirmed'})
