from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field


class KswFleetAllocateWizard(models.TransientModel):
    _name = 'ksw.fleet.allocate.wizard'
    _description = 'Decide an Additional Vehicles Request'

    addition_line_id = fields.Many2one('ksw.fleet.addition.line', required=True, readonly=True)
    department_id = fields.Many2one(related='addition_line_id.department_id', string='For')
    vehicle_type = fields.Selection(related='addition_line_id.vehicle_type')
    quantity = fields.Integer(related='addition_line_id.quantity', string='Asked For')
    open_quantity = fields.Integer(related='addition_line_id.open_quantity')
    external_quantity = fields.Integer(related='addition_line_id.external_quantity', string='Decided External')
    external_received_quantity = fields.Integer(related='addition_line_id.external_received_quantity')
    external_waiting = fields.Integer(compute='_compute_external_waiting')

    mode = fields.Selection([
        ('internal', 'Give vehicles we already have'),
        ('external', 'Obtain outside (purchase / rent)'),
        ('external_arrival', 'Allocate an obtained vehicle that arrived'),
        ('refuse', 'Refuse'),
    ], required=True, default='internal')
    available_vehicle_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_available_vehicle_ids')
    # Offered too, but they move only once their checkup is completed.
    after_checkup_vehicle_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_available_vehicle_ids')
    vehicle_ids = fields.Many2many('ksw.fleet.vehicle', string='Vehicles',
                                   domain="[('id', 'in', available_vehicle_ids)]")
    decide_quantity = fields.Integer(string='How Many', default=1)
    external_method = fields.Selection([('purchase', 'Purchase'), ('rent', 'Rent'), ('other', 'Other')],
                                       default='purchase')
    note = fields.Text()

    @api.depends('external_quantity', 'external_received_quantity')
    def _compute_external_waiting(self):
        for wizard in self:
            wizard.external_waiting = wizard.external_quantity - wizard.external_received_quantity

    @api.depends('addition_line_id', 'mode')
    def _compute_available_vehicle_ids(self):
        """Vehicles only come from a release or the pool (never from a
        department that did not release them), and must fit the need: a pool
        vehicle has no driver, a released one comes with or without its own.
        A held vehicle still in its checkup is offered as well: given, it
        waits for the checkup and then moves by itself."""
        Vehicle = self.env['ksw.fleet.vehicle']
        Release = self.env['ksw.fleet.release.line'].sudo()
        for wizard in self:
            line = wizard.addition_line_id
            wizard.after_checkup_vehicle_ids = Vehicle
            if not line:
                wizard.available_vehicle_ids = Vehicle
                continue
            base = [('x_is_own_fleet', '=', True), ('vehicle_type', '=', line.vehicle_type),
                    ('state', '=', 'confirmed'), ('x_reserved_department_id', '=', False)]
            if wizard.mode == 'external_arrival':
                # A newly obtained vehicle is registered without a department.
                wizard.available_vehicle_ids = Vehicle.search(
                    base + [('x_checkup_open', '=', False), ('x_allocation_state', '=', 'unassigned')])
                continue
            found = Vehicle
            if line._ksw_accepts(False):
                found |= Vehicle.search(base + [('x_allocation_state', 'in', ('holding', 'unassigned'))])
            released = Release.search([('decision', '=', 'pending'), ('request_id.state', '=', 'submitted'),
                                       ('vehicle_type', '=', line.vehicle_type),
                                       ('department_id', '!=', line.department_id.id)])
            found |= released.filtered(lambda r: line._ksw_accepts(r.x_with_driver)).vehicle_id
            # Business units: only the vehicles this user may give to this request.
            found = found.filtered(lambda v: wizard._ksw_may_give(v))
            wizard.available_vehicle_ids = found
            wizard.after_checkup_vehicle_ids = found.filtered('x_checkup_open')

    def _ksw_vehicle_unit_department(self, vehicle):
        """The department whose unit owns this vehicle for giving: the one
        that released it, else its own; empty for the pool (default unit)."""
        release = self.env['ksw.fleet.release.line'].sudo().search(
            [('vehicle_id', '=', vehicle.id), ('decision', '=', 'pending'),
             ('request_id.state', '=', 'submitted')], limit=1)
        return release.department_id or vehicle.sudo().x_department_id

    def _ksw_may_give(self, vehicle):
        """The requesting unit's GM gives his own unit's vehicles; another
        unit's vehicle needs that unit's GM, unless that unit switched the
        step off (Business Units ▸ Vehicle Allocation)."""
        if self.env.su:
            return True
        Request = self.env['ksw.fleet.request']
        Unit = self.env['ksw.business.unit']
        line = self.addition_line_id.sudo()
        take_dept = line.department_id
        give_dept = self._ksw_vehicle_unit_department(vehicle)
        take_unit = take_dept.x_effective_business_unit_id
        give_unit = give_dept.x_effective_business_unit_id if give_dept else Unit._ksw_default_unit()
        if give_dept and Request._ksw_fleet_is_gm(give_dept):
            return True
        if not give_dept and give_unit and self.env.user in (give_unit.gm_id | give_unit.gm_acting_ids).sudo().user_id:
            return True
        if not Request._ksw_fleet_is_gm(take_dept):
            return False
        return give_unit == take_unit or not give_unit._ksw_step_enabled('fleet', 'giver')

    def action_confirm(self):
        self.ensure_one()
        Request = self.env['ksw.fleet.request']
        line = self.addition_line_id.sudo()
        if self.mode in ('internal', 'external_arrival'):
            refused = self.vehicle_ids.filtered(lambda v: not self._ksw_may_give(v))
            if refused:
                raise UserError(_('%s belongs to another unit: its GM gives it (he chooses this request).',
                                  ', '.join(refused.mapped('name'))))
        elif not Request._ksw_fleet_is_gm(line.department_id):
            raise UserError(_('Only the GM of the requesting unit refuses or orders vehicles for it.'))
        request = line.request_id
        if request.state != 'submitted':
            raise UserError(_('%s is not waiting for a decision.', request.name))
        note_part = Markup('<br/><i>%s</i>') % self.note if self.note else Markup('')
        moves = self.env['ksw.fleet.move']
        if self.mode in ('internal', 'external_arrival'):
            if not self.vehicle_ids:
                raise at_field(UserError(_('Choose the vehicles to give.')), self, 'vehicle_ids')
            limit = line.open_quantity if self.mode == 'internal' else self.external_waiting
            if len(self.vehicle_ids) > limit:
                raise UserError(_('Only %s more can be given on this line.', limit))
            outside = self.vehicle_ids - self.available_vehicle_ids
            if outside:
                raise UserError(_('Not available: %s.', ', '.join(outside.mapped('name'))))
            source = 'internal' if self.mode == 'internal' else 'external'
            vehicles = self.vehicle_ids.sudo().with_context(ksw_fleet_batch=True)
            waiting = vehicles.filtered('x_checkup_open')
            for vehicle in waiting:
                vehicle._ksw_fleet_reserve_after_checkup(line.department_id, self.note,
                                                        addition_line=line, source=source)
            if waiting:
                checkups = waiting._ksw_fleet_open_checkups()
                request._ksw_fleet_post(Markup(_(
                    '<b>%(v)s</b> given to <b>%(d)s</b>: still in the workshop checkup (%(w)s), '
                    'it moves by itself once the checkup is completed.%(n)s')) % {
                    'v': ', '.join(waiting.mapped('name')), 'd': line.department_id.name,
                    'w': ', '.join(checkups[v.id].name for v in waiting if v.id in checkups),
                    'n': note_part})
            vehicles -= waiting
            releases = vehicles._open_release_lines()
            if releases:
                moves |= releases.with_context(ksw_fleet_batch=True)._ksw_execute_transfer(line, self.note)
            for vehicle in vehicles - releases.vehicle_id:
                moves |= vehicle._ksw_fleet_start_transfer(line.department_id, self.note,
                                                           addition_line=line, source=source)
            moves._ksw_fleet_post_summary(self.note)
        elif self.mode == 'external':
            if not 0 < self.decide_quantity <= line.open_quantity:
                raise UserError(_('Between 1 and %s.', line.open_quantity))
            line.write({
                'external_quantity': line.external_quantity + self.decide_quantity,
                'external_method': self.external_method,
                'external_note': '\n'.join(filter(None, [line.external_note, self.note])),
            })
            request._ksw_fleet_post(Markup(
                _('%(q)s × %(t)s to be obtained outside (%(m)s). Each one is allocated to '
                '%(d)s when it arrives.%(n)s')) % {
                'q': self.decide_quantity, 't': dict(line._fields['vehicle_type']._description_selection(self.env))[line.vehicle_type],
                'm': dict(self._fields['external_method']._description_selection(self.env))[self.external_method],
                'd': line.department_id.name, 'n': note_part})
        else:
            if not 0 < self.decide_quantity <= line.open_quantity:
                raise UserError(_('Between 1 and %s.', line.open_quantity))
            if not self.note:
                raise at_field(UserError(_('Give the reason, so the department knows why.')), self, 'note')
            line.write({
                'refused_quantity': line.refused_quantity + self.decide_quantity,
                'refuse_reason': '\n'.join(filter(None, [line.refuse_reason, self.note])),
            })
            request._ksw_fleet_post(Markup(_('%(q)s × %(t)s refused.%(n)s')) % {
                'q': self.decide_quantity,
                't': dict(line._fields['vehicle_type']._description_selection(self.env))[line.vehicle_type], 'n': note_part})
        # A vehicle taken from a release settles that request too.
        (request | moves.release_line_id.request_id)._ksw_fleet_sync_state()
        return {'type': 'ir.actions.act_window_close'}
