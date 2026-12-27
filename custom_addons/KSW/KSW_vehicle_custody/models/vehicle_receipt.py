from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from .ksw_vehicle_custody_request import OPEN_STATES, RECEIPT_OPEN_STEPS

# Why the vehicle comes in. Each reason decides what follows the receipt
# (user, 2026-12-07): nothing (the GM keeps it at the workshop), the transfer
# the GM decided, or a handover to the new user.
HANDOVER_ONLY = 'handover'
RECEIPT_REASONS = [
    ('workshop', 'Sent to Workshop: Check then Hold'),
    # Its driver leaves and the department keeps it, nobody's, at the
    # workshop (user, 2026-12-08): not the GM's holding pool, which only a
    # release reaches. Nothing follows the receipt; its supervisor gives it.
    ('spare', 'Department Spare: Check then Keep'),
    ('transfer', 'Before a Transfer'),
    ('driver_change', 'Driver Change'),
    ('relief', 'Vacation Relief'),
    ('relief_return', 'Return from Vacation'),
    # A driver's vehicle is under repair (user, 2026-12-08): a free vehicle of
    # his department comes in for him, the repaired one comes in again for
    # whoever the supervisor names, and the replacement may come back.
    ('replacement', 'Replacement Vehicle'),
    ('after_repair', 'After Repair: Driver to Name'),
    ('replacement_return', 'Replacement Given Back'),
    # No receipt: a handover form of a vehicle nobody holds (the pool, a
    # spare). Its card on All Requests, so everything that waits for the
    # workshop manager is on that page (user, 2026-12-24).
    (HANDOVER_ONLY, 'Handover Only: Nothing to Receive'),
]
RECEIPT_STEPS = [
    ('arrival', 'Waiting for the Vehicle'),
    ('check', 'Workshop: Vehicle Condition'),
    ('inspection', 'Vehicle Inspection'),
    ('handover', 'Waiting for Handover'),
    ('done', 'Received'),
]
# The handover a finished receipt issues (a transfer's comes from Vehicle
# Allocation, which starts the move).
HANDOVER_FOR = {'driver_change': 'driver_change', 'relief': 'relief', 'relief_return': 'relief_return',
                'replacement': 'driver_change', 'after_repair': 'driver_change'}
# Set by the system and the receipt's buttons only.
RECEIPT_FIELDS = ('x_receipt_reason', 'x_receipt_step', 'x_receipt_department_id', 'x_outgoing_employee_id',
                  'x_outgoing_holder', 'x_new_employee_id', 'x_change_reason', 'x_change_reason_note', 'x_leave_id',
                  'x_owner_employee_id', 'x_inspection_id', 'x_receipt_since', 'x_receipt_escalated_on',
                  'x_repair_request_id', 'x_replacement_vehicle_id', 'x_replaced_driver_id',
                  'x_replacement_line_id')
MANAGER_GROUP = 'KSW_workshop.group_workshop_manager'


class KswWorkshopRequest(models.Model):
    """The vehicle receipt «استلام المركبة»: a workshop request raised by
    itself whenever a vehicle comes in to change hands (user, 2026-12-07):
    the GM sends it to the workshop, a driver change in a department, a
    transfer between departments, a vacation relief and its return.

        Waiting for the Vehicle → Start: the vehicle is in, out of the
        driver's custody and in the workshop's
        → an Isuzu: its inspection form, always; any other vehicle: Condition
          Good, or Report Misuse (an inspection form)
        → Received. Sent to the workshop only: the request completes. A
          change of hands: the handover is issued, and the request waits for
          it (Waiting for Handover), completing once it is done.

    The inspection's values are Accounting's and do not hold the vehicle:
    the receipt finishes when the workshop has recorded its findings.

    An ordinary visit moves no custody: the custodian keeps the vehicle and it
    shows "At the workshop" (user, 2026-12-06)."""
    _inherit = 'ksw.workshop.request'

    x_custodian_on_hold_id = fields.Many2one('hr.employee', string='Driver Until Back', readonly=True, copy=False,
                                             help='Ordinary visit: the driver the vehicle goes back to when done.')

    x_receipt_reason = fields.Selection(RECEIPT_REASONS, string='Vehicle Receipt', readonly=True, copy=False,
                                        index=True, help='Why the vehicle comes in to change hands.')
    x_receipt_step = fields.Selection(RECEIPT_STEPS, string='Receipt Step', readonly=True, copy=False, index=True)
    x_receipt_department_id = fields.Many2one('hr.department', string='Vehicle Department', readonly=True,
                                              copy=False, index=True)
    # Who handed it in: set when the receipt opens, never typed.
    x_outgoing_employee_id = fields.Many2one('hr.employee', string='Handed In By', readonly=True, copy=False,
                                             index=True)
    x_outgoing_holder = fields.Char(string='Held By', readonly=True, copy=False)
    # Decided before the vehicle came in: a driver change's new user, the
    # driver back from vacation. Empty: named on the handover.
    x_new_employee_id = fields.Many2one('hr.employee', string='Goes To', readonly=True, copy=False, index=True)
    x_change_reason = fields.Selection([
        ('permanent', 'Permanent Reassignment'),
        ('vacation', 'Vacation'),
        ('suspension', 'Suspension'),
        ('repair', 'Workshop Repair'),
        ('other', 'Other'),
    ], string='Reason for User Change', readonly=True, copy=False)
    x_change_reason_note = fields.Char(string='Reason Details', readonly=True, copy=False)
    x_leave_id = fields.Many2one('hr.leave', string='Vacation', readonly=True, copy=False, index=True,
                                 ondelete='set null')
    x_owner_employee_id = fields.Many2one('hr.employee', string='Driver on Vacation', readonly=True, copy=False)
    x_misuse_note = fields.Text(string='Misuse Found', copy=False)
    # A replacement while a vehicle is under repair (user, 2026-12-08). On the
    # repair: the vehicle its driver was given meanwhile; the repair then ends
    # in an after-repair receipt. On the receipts: the repair they belong to.
    x_replacement_vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Replacement Vehicle', readonly=True,
                                               copy=False, index=True, ondelete='set null')
    x_replaced_driver_id = fields.Many2one('hr.employee', string='Driver Given a Replacement', readonly=True,
                                           copy=False)
    x_repair_request_id = fields.Many2one('ksw.workshop.request', string='Repair', readonly=True, copy=False,
                                          index=True, ondelete='set null')
    # On the repair: the replacement asked of the GM (user, 2026-12-10); the
    # driver keeps his vehicle until the GM gives one.
    x_replacement_line_id = fields.Many2one('ksw.fleet.addition.line', string='Replacement Asked of the GM',
                                            readonly=True, copy=False, index=True, ondelete='set null')
    x_replacement_note = fields.Char(string='Replacement Meanwhile', compute='_compute_replacement_note',
                                     compute_sudo=True)

    @api.depends('x_replacement_vehicle_id', 'x_replaced_driver_id', 'x_replacement_line_id.open_quantity',
                 'x_replacement_line_id.request_id.state')
    def _compute_replacement_note(self):
        for request in self:
            if not request.x_replacement_vehicle_id and request._ksw_waiting_gm_replacement():
                line = request.x_replacement_line_id
                request.x_replacement_note = _(
                    '%(e)s asked the GM for a replacement (%(q)s) and keeps this vehicle until the GM gives one. '
                    'If this repair is completed first, the request is withdrawn.',
                    e=line.x_for_employee_id.name or '-', q=line.request_id.name)
                continue
            if request.x_replacement_vehicle_id and not request.x_receipt_reason \
                    and not request._ksw_replacement_taken():
                request.x_replacement_note = _(
                    '%(v)s is on its way to its driver %(e)s. If this repair is completed before he takes it, it is '
                    'withdrawn and he keeps this vehicle.', e=request.x_replaced_driver_id.name or '-',
                    v=request.x_replacement_vehicle_id.name)
                continue
            request.x_replacement_note = _(
                'Its driver %(e)s has %(v)s meanwhile. When this repair is completed, the vehicle comes in as a '
                'receipt (checked and inspected) and its supervisor names its driver.',
                e=request.x_replaced_driver_id.name or '-', v=request.x_replacement_vehicle_id.name) \
                if request.x_replacement_vehicle_id else False
    # Shown on the receipt's own layout (the repair's vehicle fields are hidden there).
    x_receipt_plate = fields.Char(related='vehicle_id.plate_number', string='Plate Number')
    x_receipt_vehicle_type = fields.Selection(related='vehicle_id.vehicle_type', string='Vehicle Type')
    x_inspection_id = fields.Many2one('ksw.vehicle.inspection', string='Vehicle Inspection Form', readonly=True,
                                      copy=False, index=True, ondelete='set null')
    x_inspection_state = fields.Selection(related='x_inspection_id.state', string='Inspection Status')
    x_receipt_since = fields.Datetime(string='At This Step Since', readonly=True, copy=False)
    # Waiting for a vehicle that is already in, under repair (KSWCO T132 and
    # T133: nine days "waiting for the vehicle", eighteen under repair).
    x_receipt_repair_id = fields.Many2one('ksw.workshop.request', string='Already In for Repair',
                                          compute='_compute_receipt_repair', compute_sudo=True)

    @api.depends('x_receipt_reason', 'x_receipt_step', 'state', 'vehicle_id', 'workshop_id')
    def _compute_receipt_repair(self):
        for request in self:
            waiting = request.x_receipt_reason and request.state == 'new' and request.vehicle_id
            request.x_receipt_repair_id = self.sudo().search([
                ('vehicle_id', '=', request.vehicle_id.id), ('x_receipt_reason', '=', False),
                ('state', '=', 'in_progress'), ('workshop_id', '=', request.workshop_id.id)], limit=1) if waiting else False
    x_receipt_escalated_on = fields.Date(readonly=True, copy=False)

    # The handovers this receipt issued.
    x_custody_request_ids = fields.One2many('ksw.vehicle.custody.request', 'workshop_request_id',
                                            string='Handover Forms')
    # sudo: shown to workshop staff on the request form; a failed o2m read
    # would take the whole form down.
    x_custody_count = fields.Integer(compute='_compute_custody', compute_sudo=True)
    x_custody_pending = fields.Boolean(compute='_compute_custody', compute_sudo=True)
    x_can_return_handover = fields.Boolean(compute='_compute_custody', compute_sudo=True)
    x_can_receipt = fields.Boolean(compute='_compute_receipt_permissions')
    x_can_cancel_receipt = fields.Boolean(compute='_compute_receipt_permissions')
    # Lists: what kind of request it is, and one status column that is the
    # receipt's step for a receipt and the repair's state otherwise.
    x_request_kind = fields.Selection([('repair', 'Repair'), ('receipt', 'Vehicle Receipt')], string='Kind',
                                      compute='_compute_list_status')
    # The board's columns (user, 2026-12-07: receipts in columns of their
    # own, not spread over New and In Progress): a repair's state, a
    # receipt's step. Stored, so the board groups by it; the workshop's own
    # `state` keeps its meaning for every rule and button that reads it.
    x_list_status = fields.Selection([
        ('new', 'New'),
        ('in_progress', 'In Progress'),
        ('arrival', 'Receipt: Waiting for the Vehicle'),
        ('check', 'Receipt: Vehicle Condition'),
        ('inspection', 'Receipt: Vehicle Inspection'),
        ('handover', 'Receipt: Waiting for Handover'),
        ('returned', 'Returned to Requester'),
        ('completed', 'Completed'),
        ('done', 'Receipt: Received'),
        ('rejected', 'Rejected'),
    ], string='Stage', compute='_compute_list_status', store=True, index=True,
        group_expand='_group_expand_list_status')

    # The columns shown even when empty: the open ones.
    _BOARD_OPEN = ('new', 'in_progress', 'arrival', 'check', 'inspection', 'handover')

    @api.model
    def _group_expand_list_status(self, values, domain):
        return list(self._BOARD_OPEN) + [v for v in values if v not in self._BOARD_OPEN]

    @api.model
    def _web_read_group_format(self, groupby, aggregates, groups):
        """An empty board column is folded (user, 2026-12-07): Odoo folds
        only columns of a relational grouping, from its comodel's fold field."""
        result = super()._web_read_group_format(groupby, aggregates, groups)
        if groupby and groupby[0] == 'x_list_status' and '__count' in aggregates:
            for group in result:
                if not group.get('__count'):
                    group['__fold'] = True
        return result

    @api.depends('x_receipt_reason', 'x_receipt_step', 'state')
    def _compute_list_status(self):
        for request in self:
            receipt = bool(request.x_receipt_reason)
            request.x_request_kind = 'receipt' if receipt else 'repair'
            # A dropped receipt reads as the request's own state (rejected).
            request.x_list_status = request.x_receipt_step if receipt and request.state != 'rejected' \
                else request.state

    # Who the request waits for, for the Open Requests overview.
    x_waiting_on = fields.Selection(RECEIPT_STEPS, string='Status', compute='_compute_waiting_on')

    @api.depends('x_custody_request_ids.state')
    def _compute_custody(self):
        for request in self:
            request.x_can_return_handover = bool(request.x_custody_request_ids.filtered(
                lambda f: f.state == 'workshop' and f.kind not in ('hand_in', 'relief_return')))
            forms = request.x_custody_request_ids.filtered(lambda f: f.state not in ('cancelled', 'refused'))
            request.x_custody_count = len(forms)
            request.x_custody_pending = bool(forms.filtered(lambda f: f.state in OPEN_STATES))

    @api.depends('x_receipt_step', 'state')
    def _compute_waiting_on(self):
        for request in self:
            request.x_waiting_on = request.x_receipt_step if request.x_receipt_reason else False

    @api.depends_context('uid')
    @api.depends('x_receipt_step', 'state', 'workshop_id')
    def _compute_receipt_permissions(self):
        user = self.env.user
        is_admin = self.env.su or user.has_group('base.group_system')
        is_manager = is_admin or user.has_group(MANAGER_GROUP)
        workshops = None if is_admin else set(user._ksw_workshop_scope_ids())
        scope = set(user._ksw_fleet_department_ids())
        for request in self:
            in_scope = workshops is None or request.workshop_id.id in workshops
            request.x_can_receipt = bool(request.x_receipt_reason) and is_manager and in_scope \
                and request.state == 'in_progress' and request.x_receipt_step == 'check'
            # A department's own decision may be dropped before the vehicle
            # comes in; a GM decision is changed on the vehicle request.
            request.x_can_cancel_receipt = request.x_receipt_reason in ('driver_change', 'relief', 'replacement') \
                and request.state == 'new' and (is_admin or request.x_receipt_department_id.id in scope)

    def _ksw_completion_exempt(self):
        """A vehicle receipt completes with its inspection / handover, not a
        repair report."""
        return super()._ksw_completion_exempt() or bool(self.x_receipt_reason)

    @api.model
    def _pending_domain(self):
        """KSW_workshop's queue, less the receipts past their check: those
        wait on their inspection or handover form, which carry their own
        Home items."""
        return super()._pending_domain() & ~Domain([
            ('x_receipt_reason', '!=', False), ('state', '=', 'in_progress'),
            ('x_receipt_step', '!=', 'check')])

    def write(self, vals):
        if not self.env.su and set(RECEIPT_FIELDS) & set(vals):
            raise UserError(_('Use the buttons to move a vehicle receipt on.'))
        if not self.env.su and 'x_misuse_note' in vals and not all(self.mapped('x_can_receipt')):
            raise UserError(_('The misuse is recorded by the workshop while it checks the vehicle.'))
        if 'x_receipt_step' in vals:
            vals = dict(vals, x_receipt_since=fields.Datetime.now(), x_receipt_escalated_on=False)
        if vals.get('state') == 'rejected' and not self.env.su:
            # KSWCO T123 (26 Dec 2026): the request was closed "not received"
            # and its handover form stayed open, waiting for nobody.
            forms = self.sudo()._ksw_open_handovers()
            if forms:
                raise UserError(_('%(r)s still has its handover form open (%(f)s): they close together.',
                                  r=', '.join(forms.workshop_request_id.mapped('name')),
                                  f=', '.join(forms.mapped('name'))))
        dropped = self.browse()
        if vals.get('state') == 'rejected':
            dropped = self.filtered(lambda r: r.state != 'rejected')
        res = super().write(vals)
        dropped._ksw_repair_over()
        return res

    # ------------------------------------------------------------------
    # The request and its handover form close together (user, 2026-12-26)
    # ------------------------------------------------------------------
    def _ksw_open_handovers(self):
        return self.x_custody_request_ids.filtered(lambda f: f.state in OPEN_STATES)

    def _ksw_not_handed_over(self):
        """The workshop cannot hand the vehicle over (the driver did not
        come): not the workshop's to drop, someone else named him. The form
        that goes back to its supervisor, or why it cannot."""
        self.ensure_one()
        form = self.sudo()._ksw_open_handovers()[:1].sudo(False)
        if form.sudo().state != 'workshop':
            raise UserError(_('%s is with its supervisor, who names the driver or keeps the vehicle at the workshop. '
                              'This request closes with it.', form.sudo().name))
        return form

    def action_open_close_wizard(self):
        self._check_manager()
        self.ensure_one()
        if self.sudo()._ksw_open_handovers():
            return self._ksw_not_handed_over().action_open_refuse()
        return super().action_open_close_wizard()

    def action_close_no_work(self, reason, note=False):
        waiting = self.filtered(lambda r: r.sudo()._ksw_open_handovers())
        if waiting:
            self._check_manager()
            labels = dict(self._fields['x_close_reason']._description_selection(self.env))
            for request in waiting:
                request._ksw_not_handed_over()._refuse((note or '').strip() or labels.get(reason) or reason)
        rest = self - waiting
        if rest:
            super(KswWorkshopRequest, rest).action_close_no_work(reason, note)

    # ------------------------------------------------------------------
    # Opening a receipt
    # ------------------------------------------------------------------
    @api.model
    def _ksw_open_receipt_for(self, vehicle):
        """The vehicle's receipt still on its way, if any."""
        return self.sudo().search([('vehicle_id', '=', vehicle.id), ('x_receipt_reason', '!=', False),
                                   ('state', 'in', ('new', 'in_progress')), ('x_receipt_step', '!=', 'done')],
                                  limit=1)

    @api.model
    def _ksw_receipt_holder(self, vehicle):
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        holder = Form._ksw_previous_holder(vehicle)
        return {'x_outgoing_employee_id': holder['previous_employee_id'],
                'x_outgoing_holder': holder['previous_holder']}

    @api.model
    def _ksw_open_receipt(self, vehicle, reason, vals, description, requester=None):
        """Raise the receipt at the home workshop of the vehicle's department."""
        vehicle = vehicle.sudo()
        if self._ksw_open_receipt_for(vehicle):
            raise UserError(_('%s is already on its way to the workshop.', vehicle.name))
        holder = self._ksw_receipt_holder(vehicle)
        department = self.env['hr.department'].browse(vals.get('x_receipt_department_id')) or vehicle.x_department_id
        outgoing = self.env['hr.employee'].browse(holder['x_outgoing_employee_id'])
        requester = requester or self.env.user.employee_id or outgoing
        if not requester:
            raise UserError(_('Your user has no employee record, so the workshop request cannot name who raised '
                              'it. Ask the administrator to link one.'))
        request = self.sudo().with_context(ksw_receipt_notice=True).create({
            'employee_id': requester.id,
            'client_id': vehicle.client_id.id,
            'vehicle_type': vehicle.vehicle_type,
            'vehicle_id': vehicle.id,
            'driver_id': (outgoing or requester).id,
            'workshop_id': self.env['ksw.workshop']._for_department(department).id,
            'description': description,
        })
        request.write(dict(holder, **dict(vals, x_receipt_reason=reason, x_receipt_step='arrival',
                                         x_receipt_department_id=department.id)))
        request._ksw_tell_receipt()
        return request

    @api.model
    def _ksw_open_for_handover(self, forms):
        """Handover forms that reached the workshop with no receipt behind
        them get their card, at Waiting for Handover. Nothing to press on it:
        it completes with its form (_ksw_handover_closed)."""
        for form in forms.sudo().filtered(lambda f: f.state == 'workshop'):
            card = form.workshop_request_id
            if card:
                # Returned to the supervisor, who named someone else.
                if card.x_receipt_reason == HANDOVER_ONLY and card.x_new_employee_id != form.new_employee_id:
                    card.write({'x_new_employee_id': form.new_employee_id.id})
                continue
            vehicle = form.vehicle_id
            requester = self.env.user.employee_id or form.create_uid.employee_id or form.new_employee_id \
                or form.previous_employee_id
            form.workshop_request_id = self.sudo().create({
                'employee_id': requester.id,
                'client_id': vehicle.client_id.id,
                'vehicle_type': vehicle.vehicle_type,
                'vehicle_id': vehicle.id,
                'driver_id': (form.new_employee_id or requester).id,
                'workshop_id': form.workshop_id.id,
                'description': _('Handover: %(v)s to %(e)s (%(f)s)', v=vehicle.name, e=form.new_name or '-',
                                 f=form.name),
                'state': 'in_progress',
                'x_receipt_reason': HANDOVER_ONLY,
                'x_receipt_step': 'handover',
                'x_receipt_since': form.x_step_since,
                'x_receipt_department_id': form.department_id.id,
                'x_outgoing_employee_id': form.previous_employee_id.id,
                'x_outgoing_holder': form.previous_holder,
                'x_new_employee_id': form.new_employee_id.id,
                'x_change_reason': form.change_reason,
                'x_change_reason_note': form.change_reason_note,
            })
        self._ksw_tell_handover(forms)

    # ------------------------------------------------------------------
    # Telling the workshop (user, 2026-12-24)
    # ------------------------------------------------------------------
    # A receipt arrived titled "New workshop request", like a repair, and a
    # handover only as an email from its form: the workshop's managers read
    # their requests inside Odoo. Both are told on the workshop's own
    # request, in words that say the step.
    def _ksw_workshop_managers(self):
        self.ensure_one()
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        managers = self.env.ref(MANAGER_GROUP).sudo().all_user_ids - technical
        return managers.filtered(lambda u: u.active and not u.share
                                 and self.workshop_id.id in u._ksw_workshop_scope_ids())

    def _ksw_tell_workshop(self, title, detail=False):
        for request in self.sudo():
            partners = request._ksw_workshop_managers().partner_id
            if partners:
                body = Markup('<b>%s</b>') % title + (Markup('<br/>%s') % detail if detail else Markup(''))
                # A note to the people named: the requester who follows the
                # request is not sent the workshop's instructions.
                request.message_post(body=body, partner_ids=partners.ids, subtype_xmlid='mail.mt_note')

    def _ksw_tell_receipt(self):
        reasons = dict(self._fields['x_receipt_reason']._description_selection(self.env))
        for request in self.sudo():
            detail = Markup(_('%(r)s. From: %(h)s (%(d)s).')) % {
                'r': reasons.get(request.x_receipt_reason, ''), 'h': request.x_outgoing_holder or '-',
                'd': request.x_receipt_department_id.name or '-'}
            if request.x_new_employee_id:
                detail += Markup(' ') + Markup(_('Goes to: %s.')) % request.x_new_employee_id.name
            detail += Markup('<br/>') + (
                _('It is already at the workshop: check its condition.') if request.x_receipt_reason == 'after_repair'
                else _('It is already at the workshop under repair (%s): open this request and press Vehicle Received.',
                       request.x_receipt_repair_id.name) if request.x_receipt_repair_id
                else _('When it reaches the workshop, open this request and press Vehicle Received.'))
            request._ksw_tell_workshop(_('Vehicle to receive: %s', request.vehicle_id.name), detail)

    @api.model
    def _ksw_tell_handover(self, forms):
        for form in forms.sudo().filtered(lambda f: f.state == 'workshop' and f.workshop_request_id):
            form.workshop_request_id._ksw_tell_workshop(
                _('Vehicle to hand over: %(v)s to %(e)s', v=form.vehicle_id.name, e=form.new_name or '-'),
                _('Handover form %s: open it and press Handed Over once he has the vehicle.', form.name))

    # A receipt and a handover are told in their own words (above); the
    # department is told by the form when the handover is done.
    def _notify_workshop_managers(self, resubmitted=False):
        if self.env.context.get('ksw_receipt_notice') or self.x_receipt_reason == HANDOVER_ONLY:
            return
        return super()._notify_workshop_managers(resubmitted=resubmitted)

    def _notify_requester(self, instruction, reason=None):
        if self.x_receipt_reason == HANDOVER_ONLY:
            return
        return super()._notify_requester(instruction, reason=reason)

    def _ksw_mark_receipt(self, reason, holder):
        """A workshop request opened elsewhere (Vehicle Allocation, for the
        GM's decision) becomes this vehicle's receipt."""
        for request in self.sudo():
            request.write({
                'x_receipt_reason': reason, 'x_receipt_step': 'arrival',
                'x_receipt_department_id': request.vehicle_id.x_department_id.id,
                'x_outgoing_employee_id': holder.get('previous_employee_id') or False,
                'x_outgoing_holder': holder.get('previous_holder') or False,
            })
            request._ksw_tell_receipt()

    def _ksw_drop_receipt(self, reason):
        """A receipt whose vehicle never came in and is no longer wanted."""
        for request in self.sudo().filtered(lambda r: r.state == 'new'):
            request.write({'state': 'rejected', 'rejection_reason': reason})
            request.message_post(body=Markup(_('<b>No longer needed:</b> %s')) % reason,
                                 subtype_xmlid='mail.mt_note')

    def action_cancel_receipt(self):
        """Department: drop its own driver change before the vehicle comes in."""
        for request in self:
            if not request.x_can_cancel_receipt:
                raise UserError(_('Only a driver change or a relief whose vehicle has not come in yet is cancelled '
                                  'here, by its department.'))
        self._ksw_drop_receipt(_('Cancelled by %s before the vehicle came in.', self.env.user.name))
        return True

    # ------------------------------------------------------------------
    # The receipt's steps
    # ------------------------------------------------------------------
    def action_start(self):
        res = super().action_start()
        self.sudo().filtered('x_receipt_reason')._ksw_receive()
        for repair in self.sudo().filtered(lambda r: not r.x_receipt_reason and r.x_replaced_driver_id):
            # In for its repair: out of its driver's custody, so the vehicle
            # given to him meanwhile can be handed over.
            if repair.vehicle_id.x_custodian_id == repair.x_replaced_driver_id:
                repair.vehicle_id._ksw_set_custodian(
                    self.env['hr.employee'], source=repair.name,
                    note=_('Under repair; %s given meanwhile.', repair.x_replacement_vehicle_id.name or '-'))
        return res

    def _ksw_receive(self):
        """The vehicle is in: it leaves its driver's custody for the
        workshop's. An Isuzu is inspected at once; any other vehicle waits for
        the workshop's word on its condition."""
        Inspection = self.env['ksw.vehicle.inspection'].sudo()
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        for request in self.sudo():
            vehicle = request.vehicle_id
            if vehicle.x_custodian_id:
                vehicle._ksw_set_custodian(self.env['hr.employee'], source=request.name,
                                           note=_('Received by the workshop.'))
            if request._ksw_takes_checklist():
                request.write({'x_receipt_step': 'inspection',
                               'x_inspection_id': Inspection._ksw_open_for_receipt(request).id})
            else:
                request.write({'x_receipt_step': 'check'})
            request.message_post(body=Markup(_('<b>Vehicle received</b> by the workshop: out of %(e)s\'s custody.'))
                                 % {'e': request.x_outgoing_holder or '-'}, subtype_xmlid='mail.mt_note')
            # A repaired vehicle going back to its driver waited for his
            # replacement to come in (one that cannot go is back with its
            # supervisor, with the reason on it).
            waiting = Form.search([('x_waiting_receipt_id', '=', request.id), ('state', '=', 'draft')])
            waiting.write({'x_waiting_receipt_id': False})
            waiting._ksw_try_submit()
            waiting._sync_activities()

    def action_receipt_good(self):
        """Workshop: the vehicle is in good condition, no misuse: received."""
        for request in self:
            if not request.x_can_receipt:
                raise UserError(_('%s is not waiting for the workshop to check the vehicle.', request.name))
        self.sudo()._ksw_receipt_finished(_('Condition good, no misuse (%s).', self.env.user.name))
        return True

    def action_receipt_misuse(self):
        """Workshop: misuse found: straight to the inspection form, where the
        workshop records what it found and Accounting values it."""
        self.ensure_one()
        if not self.x_can_receipt:
            raise UserError(_('%s is not waiting for the workshop to check the vehicle.', self.name))
        # Nothing to type here (user, 2026-12-07): the findings are recorded on
        # the inspection form it opens.
        inspection = self.env['ksw.vehicle.inspection'].sudo()._ksw_open_for_receipt(self)
        self.sudo().write({'x_receipt_step': 'inspection', 'x_inspection_id': inspection.id})
        return self.action_open_receipt_inspection()

    def _ksw_receipt_finished(self, note=False):
        """Received: what follows depends on why the vehicle came in."""
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        for request in self.sudo().filtered(lambda r: r.x_receipt_step in ('check', 'inspection')):
            request.write({'x_receipt_step': 'handover'})
            request.message_post(body=Markup(_('<b>Received.</b> %s')) % (note or ''), subtype_xmlid='mail.mt_note')
            if request.x_receipt_reason == 'transfer':
                request.with_context(ksw_receipt_id=request.id)._ksw_fleet_start_reserved_transfer()
            elif request.x_receipt_reason in HANDOVER_FOR:
                move = request._ksw_transfer_in_progress()
                extra = {'kind': 'receive', 'move_id': move.id, 'department_id': move.to_department_id.id} \
                    if move else {'kind': HANDOVER_FOR[request.x_receipt_reason]}
                if request.x_receipt_reason == 'replacement':
                    # His own may not be in for its repair yet.
                    extra['waits_for'] = request.x_repair_request_id.vehicle_id
                Form._ksw_issue(request.vehicle_id, extra.pop('kind'), receipt=request,
                                new_employee_id=request.x_new_employee_id.id or False, **extra)
            request._ksw_handover_closed()

    def _ksw_takes_checklist(self):
        """The full checklist inspection, not the usual condition check: an
        Isuzu only, whatever brings it in. Any other vehicle, a replacement
        too, gets the condition check, which is its inspection; Report Misuse
        opens the form (user, 2026-12-10, WS20039 reversing 2026-12-08)."""
        self.ensure_one()
        return self.vehicle_id.sudo().vehicle_type == 'isuzu'

    def _ksw_transfer_in_progress(self):
        """A replacement the GM gave comes from the holding pool: its handover
        to the driver is the transfer's arrival."""
        self.ensure_one()
        if self.x_receipt_reason != 'replacement' or self.vehicle_id.x_allocation_state != 'in_transfer':
            return self.env['ksw.fleet.move']
        return self.env['ksw.fleet.move'].sudo().search(
            [('vehicle_id', '=', self.vehicle_id.id), ('state', '=', 'in_transfer')], limit=1)

    def _ksw_handover_closed(self):
        """Nothing left to hand over: the receipt is done and the request
        completes."""
        # A request raised before 2026-12-07 carries its handover form without
        # being marked a receipt (WS48645 / HR12/2026/0672 stayed In Progress
        # after its form was done): it completes the same way.
        for request in self.sudo().filtered(lambda r: r.x_receipt_step == 'handover'
                                            or (not r.x_receipt_reason and r.x_custody_request_ids)):
            if request.x_custody_request_ids.filtered(lambda f: f.state in OPEN_STATES):
                continue
            if request.x_receipt_reason:
                request.write({'x_receipt_step': 'done'})
            if request.state != 'in_progress':
                continue
            try:
                with self.env.cr.savepoint():
                    request.with_context(ksw_receipt_completing=True).action_complete()
            except UserError as error:
                request.message_post(body=_('Received and handed over, but the request could not complete by '
                                            'itself: %s. Complete it from the request.', error),
                                     subtype_xmlid='mail.mt_note')

    def action_open_receipt_inspection(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.vehicle.inspection',
                'res_id': self.x_inspection_id.id, 'view_mode': 'form'}

    # ------------------------------------------------------------------
    # Guards on the workshop's own buttons
    # ------------------------------------------------------------------
    def action_open_return_wizard(self):
        if self.filtered('x_receipt_reason'):
            raise UserError(_('A vehicle receipt carries out a decision; it is not returned to its requester.'))
        return super().action_open_return_wizard()

    def action_return(self, reason):
        if self.filtered('x_receipt_reason'):
            raise UserError(_('A vehicle receipt carries out a decision; it is not returned to its requester.'))
        return super().action_return(reason)

    def action_complete(self):
        if not self.env.context.get('ksw_receipt_completing'):
            for request in self.sudo():
                if request.x_receipt_reason and request.x_receipt_step in ('check', 'inspection'):
                    raise UserError(_('Receive %s first: confirm its condition, or finish its inspection findings.',
                                      request.vehicle_id.name))
                pending = request.x_custody_request_ids.filtered(lambda f: f.state in OPEN_STATES)
                if pending:
                    raise UserError(_('Hand the vehicle over first, on %s.', ', '.join(pending.mapped('name'))))
        res = super().action_complete()
        for request in self.sudo():
            request._ksw_custody_on_complete()
        self._ksw_repair_over()
        self.sudo().filtered(lambda r: r._ksw_waiting_gm_replacement())._ksw_withdraw_gm_replacement()
        return res

    # ------------------------------------------------------------------
    # A replacement while the vehicle is under repair (user, 2026-12-08;
    # asked of the GM too, 2026-12-10)
    # ------------------------------------------------------------------
    def _ksw_waiting_gm_replacement(self):
        """Its driver asked the GM for a replacement and the GM has not given
        or refused it yet."""
        self.ensure_one()
        line = self.sudo().x_replacement_line_id
        return bool(line) and not self.x_replacement_vehicle_id and line.request_id.state == 'submitted' \
            and line.open_quantity > 0

    def _ksw_withdraw_gm_replacement(self):
        """Repaired before the GM gave a replacement: not needed any more."""
        for repair in self.sudo():
            request = repair.x_replacement_line_id.request_id
            request.action_cancel()
            request._ksw_fleet_post(Markup(_('<b>Withdrawn:</b> %(v)s was repaired (%(r)s) before a replacement was '
                                             'given; %(e)s keeps it.')) % {
                'v': repair.vehicle_id.name, 'r': repair.name, 'e': repair.x_replacement_line_id.x_for_employee_id.name})

    def _ksw_give_replacement(self, replacement, driver, note=False, receipt=None, move=None):
        """The driver of this repair takes `replacement` meanwhile: he leaves
        the repaired vehicle's custody now (it stays in the department), and
        the replacement is checked and inspected at the workshop and handed
        over to him there. A department's own free vehicle, or the one the GM
        gave (`move`): from the holding pool it comes in on a receipt of its
        own; already received before its transfer (`receipt`), it is handed
        over from that receipt. A repair not started yet (the vehicle is not
        in): he keeps it until the workshop starts the repair, and the
        replacement's handover waits for that. Every check runs before
        anything is opened, so a refusal rolls everything back."""
        self.ensure_one()
        repair, vehicle, replacement = self.sudo(), self.vehicle_id.sudo(), replacement.sudo()
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        department = vehicle.x_department_id
        repair.write({'x_replacement_vehicle_id': replacement.id, 'x_replaced_driver_id': driver.id})
        # In already: out of his custody now. Not in yet: when the workshop
        # starts the repair, and the replacement's handover waits until then.
        started = repair.state == 'in_progress'
        if started and vehicle.x_custodian_id == driver:
            vehicle._ksw_set_custodian(self.env['hr.employee'], source=repair.name,
                                       note=_('Under repair; %s given meanwhile.', replacement.name))
        problems = Form._ksw_driver_problems(driver, replacement, department,
                                             giving_back=None if started else vehicle)
        if problems:
            raise UserError('\n'.join(problems))
        Form._ksw_check_documents(driver, replacement, False, {}, can_request=False)
        reason = note or _('%(v)s under repair (%(r)s)', v=vehicle.name, r=repair.name)
        if receipt:
            follow = Form._ksw_issue(
                replacement, 'receive', receipt=receipt, department_id=department.id, move_id=move.id,
                workshop_id=receipt.workshop_id.id, origin=move.addition_line_id.request_id.name,
                new_employee_id=driver.id, change_reason='repair', change_reason_note=reason, waits_for=vehicle)
        else:
            follow = self._ksw_open_receipt(replacement, 'replacement', {
                'x_new_employee_id': driver.id, 'x_change_reason': 'repair', 'x_repair_request_id': repair.id,
                'x_change_reason_note': reason, 'x_receipt_department_id': department.id,
            }, description=_('Replacement vehicle: %(r)s for %(e)s while %(v)s is under repair (%(w)s)',
                             r=replacement.name, e=driver.name, v=vehicle.name, w=repair.name),
                requester=self.env.user.employee_id or repair.employee_id)
        repair.message_post(body=Markup(_('<b>Replacement vehicle:</b> %(e)s takes %(r)s meanwhile (%(n)s). When '
                                          'this repair is completed, %(v)s comes in for the driver its supervisor '
                                          'names.')) % {'e': driver.name, 'r': replacement.name, 'n': follow.name,
                                                        'v': vehicle.name}, subtype_xmlid='mail.mt_note')
        return follow

    def _ksw_repair_over(self):
        """A repair whose driver was given a replacement is over, completed or
        closed. He took the replacement: his supervisor names who drives the
        repaired vehicle. He did not: the reason for it is gone, so it is
        withdrawn and he has his own vehicle back, nobody asked (user,
        2026-12-26, T151: repaired the day its driver had not taken T123,
        then 11 days in nobody's custody)."""
        for repair in self.sudo().filtered(lambda r: r.x_replacement_vehicle_id and not r.x_receipt_reason):
            if repair._ksw_replacement_taken() or self._ksw_open_receipt_for(repair.vehicle_id):
                repair._ksw_after_repair()
                continue
            repair._ksw_withdraw_replacement()
            if not repair._ksw_back_to_replaced_driver():
                repair._ksw_after_repair()

    def _ksw_replacement_taken(self):
        self.ensure_one()
        driver, replacement = self.x_replaced_driver_id, self.x_replacement_vehicle_id
        return replacement.x_custodian_id == driver or bool(
            self.env['ksw.vehicle.custody.request'].sudo().search_count([
                ('vehicle_id', '=', replacement.id), ('new_employee_id', '=', driver.id), ('state', '=', 'done'),
                ('create_date', '>=', self.create_date)], limit=1))

    def _ksw_withdraw_replacement(self):
        """What was still on its way to this driver. The department's own
        vehicle: dropped with its request, free again. One the GM gave the
        department still comes: his decision, so its supervisor names another
        driver. A handover the supervisor already gave to someone else goes
        on."""
        self.ensure_one()
        driver, replacement = self.x_replaced_driver_id, self.x_replacement_vehicle_id
        note = _('The repair of %(v)s (%(r)s) ended before %(e)s took %(n)s: he keeps his own vehicle.',
                 v=self.vehicle_id.name, r=self.name, e=driver.name, n=replacement.name)
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        forms = Form.search([
            ('vehicle_id', '=', replacement.id), ('state', 'in', OPEN_STATES),
            '|', ('x_awaited_employee_id', '=', driver.id),
            '&', ('new_employee_id', '=', driver.id), ('x_awaited_employee_id', '=', False)])
        given = forms.filtered(lambda f: f.move_id.state == 'in_transfer')
        for form in given:
            form._advance('draft', new_employee_id=False, x_awaited_employee_id=False, x_waits_for_vehicle_id=False,
                          refuse_reason=note)
            form.workshop_request_id.write({'x_new_employee_id': False})
        (forms - given)._ksw_cancel(note)
        receipts = self.sudo().search([
            ('x_repair_request_id', '=', self.id), ('x_receipt_reason', '=', 'replacement'),
            ('vehicle_id', '=', replacement.id), ('state', 'in', ('new', 'in_progress')),
            ('x_receipt_step', 'in', RECEIPT_OPEN_STEPS)])
        for receipt in receipts:
            if receipt._ksw_transfer_in_progress():
                receipt.write({'x_new_employee_id': False})
            elif receipt.state == 'new':
                receipt._ksw_drop_receipt(note)
            else:
                # In already: its check is finished, then it is the department's spare.
                receipt.write({'x_receipt_reason': 'spare', 'x_new_employee_id': False})
                receipt.message_post(body=note, subtype_xmlid='mail.mt_note')
        others = Form.search([('vehicle_id', '=', replacement.id), ('state', 'in', OPEN_STATES)]) - forms
        after = _('%(n)s goes on to %(e)s (%(f)s), as its supervisor decided.', n=replacement.name,
                  e=others[:1].new_name or '-', f=others[:1].name) if others \
            else _('%s was given by the GM: name its driver.', replacement.name) \
            if given or any(r._ksw_transfer_in_progress() for r in receipts) \
            else _('%s is free in the department.', replacement.name)
        self.message_post(
            body=Markup(_('<b>Replacement withdrawn.</b> %(n)s %(a)s')) % {'n': note, 'a': after},
            partner_ids=self.vehicle_id.x_department_id._ksw_fleet_users().partner_id.ids if
            self.vehicle_id.x_department_id else [], subtype_xmlid='mail.mt_note')

    def _ksw_back_to_replaced_driver(self):
        """He answers for his own vehicle again; False when he cannot (he
        left, or holds another meanwhile): its supervisor is asked."""
        self.ensure_one()
        vehicle, driver = self.vehicle_id, self.x_replaced_driver_id
        if vehicle.x_custodian_id:
            return True  # never handed in, or given to someone since
        problems = self.env['ksw.vehicle.custody.request'].sudo()._ksw_driver_problems(
            driver, vehicle, vehicle.x_department_id)
        if 'x_is_stopped' in vehicle._fields and vehicle.x_is_stopped:
            problems.append(_('%s is stopped.', vehicle.name))
        if problems:
            self.message_post(body='\n'.join(problems), subtype_xmlid='mail.mt_note')
            return False
        vehicle._ksw_set_custodian(driver, source=self.name, note=_('Back from its repair; he had not taken %s.',
                                                                    self.x_replacement_vehicle_id.name))
        return True

    def _ksw_after_repair(self):
        """A repair whose driver was given a replacement is done: the vehicle,
        still at the workshop, comes in at once as a receipt (check and
        inspection), and its supervisor names its driver on the handover."""
        for repair in self.sudo():
            vehicle = repair.vehicle_id
            if self._ksw_open_receipt_for(vehicle):
                repair.message_post(body=_('Repaired, but %s already has a vehicle receipt open: its driver is named '
                                           'there.', vehicle.name), subtype_xmlid='mail.mt_note')
                continue
            receipt = self._ksw_open_receipt(vehicle, 'after_repair', {
                'x_repair_request_id': repair.id, 'x_change_reason': 'repair',
                'x_change_reason_note': _('Repaired on %(r)s; %(e)s has %(v)s meanwhile.', r=repair.name,
                                          e=repair.x_replaced_driver_id.name or '-',
                                          v=repair.x_replacement_vehicle_id.name)
                if repair.x_replacement_vehicle_id.x_custodian_id == repair.x_replaced_driver_id
                else _('Repaired on %(r)s; %(e)s drove it before.', r=repair.name,
                       e=repair.x_replaced_driver_id.name or '-'),
            }, description=_('After repair (%(r)s): %(v)s comes in for the driver its supervisor names', r=repair.name,
                             v=vehicle.name), requester=repair.employee_id)
            receipt.action_start()
            repair.message_post(body=Markup(_('<b>Repaired.</b> %(v)s comes in as %(r)s: checked and inspected, then '
                                              'its supervisor names its driver.')) % {
                'v': vehicle.name, 'r': receipt.name}, subtype_xmlid='mail.mt_note')

    def _ksw_custody_on_complete(self):
        # Visits started before 2026-12-06 still hold their driver: give the
        # vehicle back to him.
        vehicle = self.vehicle_id.sudo()
        if not vehicle:
            return
        if not self.x_receipt_reason and not self.x_custody_request_ids and self.x_custodian_on_hold_id \
                and not vehicle.x_custodian_id and not ('x_is_stopped' in vehicle._fields and vehicle.x_is_stopped):
            vehicle.with_context(ksw_custody_unchecked=True)._ksw_set_custodian(
                self.x_custodian_on_hold_id, source=self.name, note=_('Back from the workshop.'))
        self.x_custodian_on_hold_id = False

    @api.model
    def _custody_driver(self, vehicle):
        """The custodian is the driver, unless he is away on leave: then the
        one who actually brings the vehicle in may be named."""
        custodian = super()._custody_driver(vehicle)
        if custodian and custodian.sudo()._ksw_is_away():
            return self.env['hr.employee']
        return custodian

    def action_open_custody_forms(self):
        self.ensure_one()
        forms = self.sudo().x_custody_request_ids.filtered(lambda f: f.state != 'cancelled')
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_vehicle_custody.action_ksw_vehicle_custody')
        action['context'] = {}
        if len(forms) == 1:
            action.update({'res_id': forms.id, 'view_mode': 'form', 'views': [(False, 'form')]})
        else:
            action['domain'] = [('workshop_request_id', '=', self.id)]
        return action


class KswFleetVehicleReceipt(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    # The receipt holding the vehicle now: received, in nobody's custody,
    # until it is handed over (or the request completes).
    x_received_request_id = fields.Many2one('ksw.workshop.request', string='Received by the Workshop',
                                            compute='_compute_received_request', compute_sudo=True)

    def _compute_received_request(self):
        rows = self.env['ksw.workshop.request'].sudo().search(
            [('vehicle_id', 'in', self.ids), ('x_receipt_reason', '!=', False), ('state', '=', 'in_progress'),
             ('x_receipt_step', 'in', ('check', 'inspection', 'handover'))], order='id desc') if self.ids else []
        by_vehicle = {}
        for request in rows:
            by_vehicle.setdefault(request.vehicle_id.id, request)
        for vehicle in self:
            vehicle.x_received_request_id = by_vehicle.get(vehicle.id, False)

    def _ksw_fleet_open_checkups(self, every_vehicle=False):
        """A held vehicle's checkup is its receipt: once received, the vehicle
        may move on (the transfer starts from the receipt)."""
        found = super()._ksw_fleet_open_checkups(every_vehicle=every_vehicle)
        return {vid: request for vid, request in found.items()
                if not (request.x_receipt_reason and request.x_receipt_step in ('handover', 'done'))}


class KswFleetVehicleNoCustodian(models.Model):
    """Own Isuzu and trailers nobody answers for (Dec 2026): on KSWCO 38 of 134
    Isuzu and 22 of 105 trailers. They wait on their department's supervisors
    (Vehicle Departments) until a custodian is named with Change a Driver."""
    _inherit = 'ksw.fleet.vehicle'

    @api.model
    def _pending_domain(self):
        domain = super()._pending_domain()
        departments = self.env.user._ksw_fleet_department_ids()
        if departments:
            domain |= Domain([
                ('x_custodian_id', '=', False), ('x_is_own_fleet', '=', True),
                ('vehicle_type', 'in', ('isuzu', 'trailer')), ('x_allocation_state', '=', 'assigned'),
                ('x_department_id', 'in', departments), ('state', '=', 'confirmed'),
            ])
        return domain
