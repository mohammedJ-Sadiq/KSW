from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Unset (the default): a driver's vacation raises no vehicle request.
VACATION_RELIEF_PARAM = 'KSW_vehicle_custody.vacation_relief'


class KswFleetRequest(models.Model):
    """A request is an intent (release these / we need these) and only the
    GM decides it. The handover form executes his decision, so the forms are
    opened when he decides, never before."""
    _inherit = 'ksw.fleet.request'

    x_custody_request_ids = fields.One2many('ksw.vehicle.custody.request', 'fleet_request_id',
                                            string='Handover Forms')
    # Whole sentence for the banner (a sentence cut around fields does not translate).
    x_replacement_summary = fields.Char(string='Replacement During a Repair', compute='_compute_replacement_summary',
                                        compute_sudo=True)

    @api.depends('addition_line_ids.x_for_employee_id', 'release_line_ids.vehicle_id')
    def _compute_replacement_summary(self):
        """The other half of a Replacement Vehicle, so the GM decides each
        request knowing what it belongs to."""
        Line = self.env['ksw.fleet.addition.line']
        Form = self.env['ksw.vehicle.custody.request']
        for request in self:
            line = request.addition_line_ids.filtered('x_for_employee_id')[:1]
            if line.x_repair_request_id:
                summary = _('Replacement vehicle for %(e)s while %(v)s is under repair (%(r)s). The vehicle you give '
                            'is checked and inspected at the workshop and handed over to him there; it stays in '
                            '%(d)s afterwards.', e=line.x_for_employee_id.name, v=line.x_replaces_vehicle_id.name,
                            r=line.x_repair_request_id.name, d=request.department_id.name)
            elif line:
                summary = _('Another vehicle for %(e)s, who gives %(v)s back for good (its release is requested '
                            'apart). The vehicle you give is handed over to him once he has handed %(v)s in.',
                            e=line.x_for_employee_id.name, v=line.x_replaces_vehicle_id.name)
            else:
                vehicles = request.release_line_ids.vehicle_id
                asked = Line.search([('x_replaces_vehicle_id', 'in', vehicles.ids), ('open_quantity', '>', 0),
                                     ('request_id.state', '=', 'submitted')], limit=1) if vehicles else Line
                waiting = Form.search([('x_waits_for_vehicle_id', 'in', vehicles.ids),
                                       ('state', '=', 'draft')], limit=1) if vehicles else Form
                if asked:
                    summary = _('%(e)s gives %(v)s back for good and asked for another vehicle: %(q)s.',
                                e=asked.x_for_employee_id.name, v=asked.x_replaces_vehicle_id.name,
                                q=asked.request_id.name)
                elif waiting:
                    summary = _('%(e)s gives %(v)s back for good and gets %(o)s of the department instead (%(f)s), '
                                'once %(v)s is handed in.', e=waiting.new_employee_id.name,
                                v=waiting.x_waits_for_vehicle_id.name, o=waiting.vehicle_id.name, f=waiting.name)
                else:
                    summary = False
            request.x_replacement_summary = summary

    def action_cancel(self):
        res = super().action_cancel()
        self.sudo().x_custody_request_ids._ksw_cancel(_('The release request was cancelled.'))
        self.env['ksw.vehicle.custody.request']._ksw_cancel_waiting(
            self.sudo().release_line_ids.vehicle_id, _('The release of the vehicle he was to hand in was cancelled.'))
        return res


class KswFleetAdditionLine(models.Model):
    _inherit = 'ksw.fleet.addition.line'

    # Another vehicle asked of the GM for a driver (Replacement Vehicle, user
    # 2026-12-10): it goes to him once he hands his own in. His own is under
    # repair (the same receipt and inspection as a department's replacement)
    # or released for good.
    x_for_employee_id = fields.Many2one('hr.employee', string='For Driver', readonly=True, copy=False)
    x_replaces_vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Instead of', readonly=True, copy=False,
                                            index=True, ondelete='set null')
    x_repair_request_id = fields.Many2one('ksw.workshop.request', string='Replacement During Repair', readonly=True,
                                          copy=False, index=True, ondelete='set null')


class KswFleetReleaseLine(models.Model):
    _inherit = 'ksw.fleet.release.line'

    x_custody_request_id = fields.Many2one('ksw.vehicle.custody.request', string='Handover Form', readonly=True,
                                           copy=False)
    x_custody_state = fields.Selection(related='x_custody_request_id.state', string='Handover Status')

    def write(self, vals):
        res = super().write(vals)
        if vals.get('decision') == 'keep':
            self.env['ksw.vehicle.custody.request']._ksw_cancel_waiting(
                self.sudo().vehicle_id, _('The GM kept the vehicle he was to hand in.'))
        return res

    def _check_vehicles(self):
        """A vehicle with a handover form on its way (a driver change, a
        receipt) is not released until that form is finished or cancelled."""
        super()._check_vehicles()
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        Receipt = self.env['ksw.workshop.request'].sudo()
        for line in self:
            open_form = Form.search([('vehicle_id', '=', line.vehicle_id.id),
                                     ('state', 'in', ('draft', 'workshop'))], limit=1) \
                or Receipt._ksw_open_receipt_for(line.vehicle_id)
            if open_form:
                raise UserError(_('%(v)s has %(f)s open: finish or cancel it before releasing the vehicle.',
                                  v=line.vehicle_id.sudo().name, f=open_form.name))


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    def _ksw_check_no_workshop(self):
        super()._ksw_check_no_workshop()
        busy = self.env['ksw.vehicle.custody.request'].sudo().search(
            [('vehicle_id', 'in', self.ids), ('state', '=', 'workshop')]).mapped('name') \
            + self.env['ksw.vehicle.inspection'].sudo().search(
                [('vehicle_id', 'in', self.ids), ('state', 'in', ('workshop', 'accounting'))]).mapped('name')
        if busy:
            raise UserError(_('Finish or cancel what is open at the workshop first: %s.', ', '.join(busy)))

    def _ksw_fleet_after_holding(self, move, workshop_request, release_line):
        """The GM sent the vehicle to the workshop (to hold it, or on its way
        to a department that asked): the workshop request is its receipt.
        Kept at the workshop, nothing follows it; for a transfer, the move
        starts once it is received (user, 2026-12-07)."""
        res = super()._ksw_fleet_after_holding(move, workshop_request, release_line)
        if not workshop_request:
            return res  # not serviced by the workshop: no checkup, no receipt
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        for vehicle in self:
            holder = Form._ksw_previous_holder(vehicle)
            current = vehicle._ksw_fleet_current_driver()
            if current and not holder['previous_employee_id']:
                holder = {'previous_employee_id': current.id, 'previous_holder': current.name}
            workshop_request._ksw_mark_receipt('transfer' if move.reserved_department_id else 'workshop', holder)
            if release_line:
                workshop_request.message_post(body=_('Released by %(d)s (%(r)s): %(n)s', d=release_line.request_id.department_id.name,
                                                     r=release_line.request_id.name, n=release_line.note or '-'),
                                              subtype_xmlid='mail.mt_note')
        return res

    def _ksw_fleet_after_reserved(self, move, workshop_request):
        """Given by the GM while its checkup is still open: the receipt now
        ends in the transfer, as for a vehicle taken in use."""
        res = super()._ksw_fleet_after_reserved(move, workshop_request)
        receipt = workshop_request.sudo()
        if receipt.x_receipt_reason == 'workshop' and receipt.x_receipt_step not in ('handover', 'done'):
            receipt.write({'x_receipt_reason': 'transfer'})
            receipt.message_post(body=_('Given to %(d)s by the GM: once received, the vehicle goes there.',
                                        d=move.reserved_department_id.name), subtype_xmlid='mail.mt_note')
        return res

    def _ksw_fleet_after_transfer_started(self, move):
        """The vehicle is on its way to a department that asked for it: a
        handover to the new driver that department names. Issued by the
        receipt the vehicle just went through, or alone for a vehicle that
        was already in the holding pool. That handover is the arrival."""
        res = super()._ksw_fleet_after_transfer_started(move)
        if self.env.context.get('ksw_fleet_with_driver'):
            # The vehicle moves together with its custodian: nobody new to name.
            return res
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        receipt = self.env['ksw.workshop.request'].sudo().browse(self.env.context.get('ksw_receipt_id') or [])
        for vehicle in self:
            line = move.addition_line_id.sudo()
            repair = line.x_repair_request_id
            if repair.state in ('new', 'in_progress'):
                # A replacement for a vehicle under repair: its driver's.
                repair._ksw_give_replacement(vehicle, line.x_for_employee_id, receipt=receipt, move=move)
                continue
            held = receipt or Form._ksw_last_receipt(vehicle)
            extra = {}
            if not receipt:
                # From the pool: nobody holds it; say who last did.
                last = held.x_outgoing_holder if held else False
                extra = {'previous_employee_id': False,
                         'previous_holder': _('Nobody: from the holding pool (last: %s)', last) if last
                         else _('Nobody: from the holding pool')}
            if line.x_for_employee_id and not repair:
                # Instead of a vehicle he gives back for good: his, once he has.
                extra.update(new_employee_id=line.x_for_employee_id.id, waits_for=line.x_replaces_vehicle_id)
            form = Form._ksw_issue(
                vehicle, 'receive', receipt=receipt, department_id=move.to_department_id.id, move_id=move.id,
                origin=move.addition_line_id.request_id.name or move.display_name,
                workshop_id=(held.workshop_id or self.env['ksw.workshop']._for_department(move.to_department_id)).id,
                **extra)
            # A repair finished before the GM gave its replacement: the
            # vehicle is the department's; its supervisor names the driver.
            if repair:
                form.message_post(body=_('Asked as a replacement during %s, which is completed: name its driver.',
                                         repair.name), subtype_xmlid='mail.mt_note')
        return res


class KswFleetMove(models.Model):
    _inherit = 'ksw.fleet.move'

    x_custody_request_ids = fields.One2many('ksw.vehicle.custody.request', 'move_id', string='Handover Forms')

    @api.model
    def _ksw_receipt_by_department(self):
        # The workshop's handover to the new driver is the arrival.
        return False

    def _ksw_fleet_on_cancel(self):
        res = super()._ksw_fleet_on_cancel()
        self.sudo().x_custody_request_ids._ksw_cancel(_('The transfer was cancelled by the GM.'))
        # The workshop was told to expect the vehicle (_ksw_tell_receipt).
        for move in self.sudo().filtered(lambda m: m.kind == 'holding' and m.workshop_request_id):
            move.workshop_request_id._ksw_tell_workshop(
                _('Vehicle no longer coming: %s', move.vehicle_id.name),
                _('The GM cancelled it before the vehicle came in: nothing to receive.'))
        return res

    def action_open_custody_form(self):
        self.ensure_one()
        form = self.sudo().x_custody_request_ids.filtered(lambda f: f.state != 'cancelled')[:1]
        if not form:
            raise UserError(_('This transfer has no handover form.'))
        return {'type': 'ir.actions.act_window', 'name': form.name,
                'res_model': 'ksw.vehicle.custody.request', 'res_id': form.id, 'view_mode': 'form'}


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    x_handover_count = fields.Integer(compute='_compute_handover_count', compute_sudo=True,
                                      string='Handover Forms', groups='hr.group_hr_user')

    def _compute_handover_count(self):
        Form = self.env['ksw.vehicle.custody.request']
        for emp in self:
            emp.x_handover_count = Form.search_count(
                ['|', ('previous_employee_id', '=', emp.id), ('new_employee_id', '=', emp.id)]) if emp.id else 0

    def action_open_handover_forms(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_vehicle_custody.action_ksw_vehicle_custody')
        action.update({'domain': ['|', ('previous_employee_id', '=', self.id), ('new_employee_id', '=', self.id)],
                       'context': {'create': False}})
        return action

    def _ksw_is_away(self):
        """On leave today (approved), or still marked on vacation because
        his return was not confirmed yet."""
        self.ensure_one()
        today = fields.Date.context_today(self)
        Leave = self.env['hr.leave'].sudo()
        domain = [('employee_id', '=', self.id), ('state', 'not in', ('refuse', 'cancel', 'draft'))]
        if 'x_return_state' in Leave._fields and Leave.search_count(domain + [('x_return_state', '=', 'on_vacation')], limit=1):
            return True
        return bool(Leave.search_count(domain + [('state', '=', 'validate'), ('request_date_from', '<=', today),
                                                 ('request_date_to', '>=', today)], limit=1))

    x_custody_history_ids = fields.One2many('ksw.fleet.vehicle.custody', 'employee_id',
                                            string='Vehicle Custody', groups='hr.group_hr_user')
    # Driven vehicles he answers for now (a tedder is its head's, not his).
    x_vehicles_held_ids = fields.Many2many('ksw.fleet.vehicle', compute='_compute_vehicles_held', compute_sudo=True,
                                           string='Vehicles Currently Held', groups='hr.group_hr_user')
    x_vehicles_held_count = fields.Integer(compute='_compute_vehicles_held', compute_sudo=True,
                                           string='Vehicles Held', groups='hr.group_hr_user')
    x_holds_several = fields.Boolean(compute='_compute_vehicles_held', compute_sudo=True,
                                     search='_search_holds_several', string='Holds Several Vehicles',
                                     groups='hr.group_hr_user')
    x_over_vehicle_limit = fields.Boolean(compute='_compute_vehicles_held', compute_sudo=True,
                                          search='_search_over_vehicle_limit', string='More Vehicles Than Allowed',
                                          groups='hr.group_hr_user')
    x_vehicles_pending_my_action = fields.Boolean(compute='_compute_vehicles_pending', search='_search_vehicles_pending',
                                                  string='Vehicles Waiting for Me', groups='hr.group_hr_user')

    def _ksw_announce_several(self, held):
        """Custody HR and his department's manager are told, on his record."""
        self.ensure_one()
        group = self.env.ref('KSW_vehicle_custody.group_custody_hr', raise_if_not_found=False)
        technical = self.env.ref('base.user_admin', raise_if_not_found=False) | self.env.ref('base.user_root')
        users = (group.user_ids - technical) if group else self.env['res.users']
        managers = held.mapped('x_department_id.manager_id.user_id') if 'x_department_id' in held._fields \
            else self.env['res.users']
        users |= managers | self.department_id.manager_id.user_id
        limit = max(self.x_vehicle_limit, 1)
        body = Markup(_('<b>%(e)s now holds %(n)s vehicles</b>: %(v)s. Allowed: %(l)s.%(over)s')) % {
            'e': self.name, 'n': len(held), 'v': ', '.join(held.mapped('name')), 'l': limit,
            'over': Markup(_(' <b>Over the limit: hand one over.</b>')) if len(held) > limit else ''}
        self.message_post(body=body, partner_ids=users.partner_id.ids, subtype_xmlid='mail.mt_comment')

    def _held_counts(self):
        rows = self.env['ksw.fleet.vehicle'].sudo()._read_group(
            [('x_custodian_id', '!=', False), ('vehicle_type', '!=', 'tank')], ['x_custodian_id'], ['__count'])
        return {emp.id: n for emp, n in rows}

    def _compute_vehicles_held(self):
        Vehicle = self.env['ksw.fleet.vehicle'].sudo()
        for emp in self:
            held = Vehicle.search([('x_custodian_id', '=', emp.id), ('vehicle_type', '!=', 'tank')]) if emp.id \
                else Vehicle
            emp.x_vehicles_held_ids = held
            emp.x_vehicles_held_count = len(held)
            emp.x_holds_several = len(held) > 1
            emp.x_over_vehicle_limit = len(held) > max(emp.sudo().x_vehicle_limit, 1)

    @staticmethod
    def _bool_search(operator, value):
        if operator in ('in', 'not in'):
            return (operator == 'in') == any(value)
        if operator in ('=', '!='):
            return (operator == '=') == bool(value)
        return None

    def _search_holds_several(self, operator, value):
        wanted = self._bool_search(operator, value)
        if wanted is None:
            return NotImplemented
        ids = [eid for eid, n in self._held_counts().items() if n > 1]
        return [('id', 'in' if wanted else 'not in', ids)]

    def _search_over_vehicle_limit(self, operator, value):
        wanted = self._bool_search(operator, value)
        if wanted is None:
            return NotImplemented
        counts = self._held_counts()
        limits = {e.id: max(e.x_vehicle_limit, 1) for e in self.sudo().browse(list(counts))}
        ids = [eid for eid, n in counts.items() if n > limits.get(eid, 1)]
        return [('id', 'in' if wanted else 'not in', ids)]

    @api.depends_context('uid')
    def _compute_vehicles_pending(self):
        mine = self.env.su or self.env.user.has_group('KSW_vehicle_custody.group_custody_hr')
        for emp in self:
            emp.x_vehicles_pending_my_action = mine and emp.x_over_vehicle_limit

    def _search_vehicles_pending(self, operator, value):
        wanted = self._bool_search(operator, value)
        if wanted is None:
            return NotImplemented
        if not (self.env.su or self.env.user.has_group('KSW_vehicle_custody.group_custody_hr')):
            return [('id', '=', False)] if wanted else []
        return self._search_over_vehicle_limit('=', wanted)


class KswFleetVehicleCustodyAlerts(models.Model):
    """Drivers holding more than one vehicle: allowed by exception
    (x_vehicle_limit), but always shown and announced (user, 2026-11-26)."""
    _inherit = 'ksw.fleet.vehicle'

    # The workshop request the vehicle is in now (In Progress): shown on the
    # vehicle; the custodian keeps it meanwhile.
    x_at_workshop_request_id = fields.Many2one('ksw.workshop.request', string='At the Workshop',
                                               compute='_compute_at_workshop', compute_sudo=True)
    x_handover_count = fields.Integer(compute='_compute_handover_counts', compute_sudo=True,
                                      string='Handover Forms')
    x_inspection_count = fields.Integer(compute='_compute_handover_counts', compute_sudo=True,
                                        string='Inspections')

    def _compute_handover_counts(self):
        forms = dict(self.env['ksw.vehicle.custody.request']._read_group(
            [('vehicle_id', 'in', self.ids)], ['vehicle_id'], ['__count']))
        inspections = dict(self.env['ksw.vehicle.inspection']._read_group(
            [('vehicle_id', 'in', self.ids)], ['vehicle_id'], ['__count']))
        for vehicle in self:
            vehicle.x_handover_count = forms.get(vehicle, 0)
            vehicle.x_inspection_count = inspections.get(vehicle, 0)

    def action_open_handover_forms(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_vehicle_custody.action_ksw_vehicle_custody')
        action.update({'domain': [('vehicle_id', '=', self.id)], 'context': {'create': False}})
        return action

    def action_open_inspections(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_vehicle_custody.action_ksw_vehicle_inspection')
        action.update({'domain': [('vehicle_id', '=', self.id)], 'context': {'create': False}})
        return action

    def _compute_at_workshop(self):
        rows = self.env['ksw.workshop.request'].sudo().search(
            [('vehicle_id', 'in', self.ids), ('state', '=', 'in_progress'), ('x_receipt_reason', '=', False)],
            order='id desc')
        by_vehicle = {}
        for request in rows:
            by_vehicle.setdefault(request.vehicle_id.id, request)
        for vehicle in self:
            vehicle.x_at_workshop_request_id = by_vehicle.get(vehicle.id, False)

    x_custodian_vehicle_count = fields.Integer(compute='_compute_custodian_vehicle_count', compute_sudo=True,
                                               string='Vehicles His Driver Holds')

    @api.depends('x_custodian_id')
    def _compute_custodian_vehicle_count(self):
        for vehicle in self:
            emp = vehicle.x_custodian_id
            vehicle.x_custodian_vehicle_count = self.sudo().search_count(
                [('x_custodian_id', '=', emp.id), ('vehicle_type', '!=', 'tank')]) if emp else 0

    def _ksw_set_custodian(self, employee, source=False, date=False, note=False):
        res = super()._ksw_set_custodian(employee, source=source, date=date, note=note)
        self.env['ksw.vehicle.custody.request']._ksw_hand_in_done(self)
        if employee:
            held = self.sudo().search([('x_custodian_id', '=', employee.id), ('vehicle_type', '!=', 'tank')])
            if len(held) > 1:
                employee.sudo()._ksw_announce_several(held)
        return res


class KswWorkshopPart(models.Model):
    _inherit = 'ksw.workshop.part'

    x_routine_service = fields.Boolean(
        string='Routine Service (Oil / Filter)',
        help='Oil and filters changed at every service. Left out of the maintenance history on the '
             'vehicle handover form, which lists the repairs and parts that matter.')


class HrLeave(models.Model):
    """A custodian's vacation raises nothing for the vehicles he holds (user,
    2026-12-26): they stay in his custody, and their supervisor decides:
    Change a Driver, a workshop request, or leave them with him.
    Until then each vehicle came in to the workshop by itself; that is off
    unless the system parameter KSW_vehicle_custody.vacation_relief is set.
    A relief already started is still finished: his confirmed return (or a
    vacation that does not happen) brings the vehicle back to him.
    The leave modules mark the vacation on `x_return_state`
    (KSW_annual_leave, KSW_unpaid_leave)."""
    _inherit = 'hr.leave'

    def write(self, vals):
        res = super().write(vals)
        if 'x_return_state' in vals and 'x_return_state' in self._fields:
            Form = self.env['ksw.vehicle.custody.request'].sudo()
            if vals['x_return_state'] == 'on_vacation':
                if self.env['ir.config_parameter'].sudo().get_param(VACATION_RELIEF_PARAM) in ('1', 'True', 'true'):
                    Form._ksw_open_reliefs(self)
            elif vals['x_return_state'] == 'hr_confirmed':
                Form._ksw_return_reliefs(self, _('Back from vacation: return confirmed.'))
        if vals.get('state') in ('refuse', 'cancel'):
            self.env['ksw.vehicle.custody.request'].sudo()._ksw_return_reliefs(
                self, _('The vacation was refused or cancelled.'))
        return res

