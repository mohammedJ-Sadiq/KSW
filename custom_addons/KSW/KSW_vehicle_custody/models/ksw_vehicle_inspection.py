from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain

from .ksw_vehicle_custody_request import ACCOUNTING_GROUP, LINE_TYPES, WORKSHOP_GROUP

# What each side fills (user, 2026-12-06): the workshop its findings, and it
# may propose the values; Accounting the last change dates and the final
# values.
ACCOUNTING_ONLY = {'last_change_date'}
SHARED = {'value'}

TANK_STATES = [
    ('sound', 'سليم'),
    ('leak', 'يوجد تهريب'),
]


class KswVehicleInspection(models.Model):
    """Vehicle Inspection Form «نموذج فحص المركبة», separate from the
    handover form it follows (user, 2026-12-06).

    Opened by the workshop before the handover: always for an Isuzu (its
    checklist, lines prefilled), for any other vehicle only when the workshop
    reports misuse (a blank form, lines typed by the workshop).
        Workshop fills it (and may propose values) → Accounting enters the
        values → Done, which sends the handover back to the workshop.
    """
    _name = 'ksw.vehicle.inspection'
    _description = 'Vehicle Inspection Form'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(default='New', copy=False, readonly=True)
    handover_id = fields.Many2one('ksw.vehicle.custody.request', string='Vehicle Handover Form', required=True,
                                  readonly=True, index=True, ondelete='cascade')
    vehicle_id = fields.Many2one(related='handover_id.vehicle_id', store=True, string='Vehicle')
    vehicle_type = fields.Selection(related='handover_id.vehicle_type', string='Vehicle Type')
    department_id = fields.Many2one(related='handover_id.department_id', store=True, string='Department')
    workshop_id = fields.Many2one(related='handover_id.workshop_id', store=True, string='Workshop')
    previous_name = fields.Char(related='handover_id.previous_name', string='Previous User')
    new_name = fields.Char(related='handover_id.new_name', string='New User')
    kind = fields.Selection([
        ('checklist', 'Isuzu Checklist'),
        ('misuse', 'Misuse Reported'),
    ], string='Inspection Type', required=True, readonly=True)
    misuse_note = fields.Text(related='handover_id.misuse_note', string='Misuse Details')
    state = fields.Selection([
        ('workshop', 'Workshop'),
        ('accounting', 'Accounting'),
        ('done', 'Done'),
        ('cancelled', 'Cancelled'),
    ], default='workshop', required=True, tracking=True, copy=False, index=True)
    inspection_datetime = fields.Datetime(string='Inspected On')
    inspected_by_id = fields.Many2one('res.users', string='Inspected By', readonly=True, copy=False)
    valued_by_id = fields.Many2one('res.users', string='Values By', readonly=True, copy=False)
    valued_date = fields.Datetime(string='Values Entered On', readonly=True, copy=False)
    line_ids = fields.One2many('ksw.vehicle.inspection.line', 'inspection_id', string='Inspection Items')
    total_value = fields.Float(string='Total Value', compute='_compute_total_value', store=True)
    # The reading the vehicle was handed over on: the last finished
    # inspection of this vehicle. Each percentage line keeps that reading as a
    # plain copy, so the change is what happened under the user handing it
    # over now.
    baseline_id = fields.Many2one('ksw.vehicle.inspection', string='Last Inspection', readonly=True, copy=False,
                                  ondelete='set null')
    baseline_datetime = fields.Datetime(related='baseline_id.inspection_datetime', string='Last Inspected On')

    # Who pays for the damage, decided when Accounting confirms the values
    # (user, 2026-12-06): an Isuzu's goes into the driver's leave clearance
    # balance (EOS, unpaid or annual leave settlement), never a loan or a
    # deduction; any other vehicle's becomes a spare parts deduction. A
    # receipt from the pool charges nobody (the hand-in did).
    charge_kind = fields.Selection([
        ('none', 'No Charge'),
        ('clearance', "Drivers' Deposits (أمانات)"),
        ('deduction', 'Spare Parts Deduction'),
    ], string='Charged As', readonly=True, copy=False)
    charge_employee_id = fields.Many2one('hr.employee', string='Charged To', readonly=True, copy=False)
    clearance_state = fields.Selection([
        ('pending', 'Awaiting Leave Clearance'),
        ('settled', 'Settled'),
    ], string='Clearance', readonly=True, copy=False, index=True)

    x_step_since = fields.Datetime(string='At This Step Since', readonly=True, copy=False,
                                   default=fields.Datetime.now)
    x_step_days = fields.Integer(string='Days Waiting', compute='_compute_step_days')
    x_escalated_on = fields.Date(string='Escalated On', readonly=True, copy=False)

    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action', string='Waiting for Me')
    x_can_workshop = fields.Boolean(compute='_compute_permissions')
    x_can_accounting = fields.Boolean(compute='_compute_permissions')

    @api.depends('line_ids.value')
    def _compute_total_value(self):
        for inspection in self:
            inspection.total_value = sum(inspection.line_ids.mapped('value'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(_('An inspection form opens from the workshop\'s handover confirmation.'))
        for vals in vals_list:
            if not vals.get('name') or vals['name'] == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('ksw.vehicle.inspection') or 'New'
        return super().create(vals_list)

    @api.depends('x_step_since', 'state')
    def _compute_step_days(self):
        now = fields.Datetime.now()
        for inspection in self:
            inspection.x_step_days = (now - inspection.x_step_since).days \
                if inspection.state in ('workshop', 'accounting') and inspection.x_step_since else 0

    @api.model
    def _cron_escalate(self, limit, gm_users):
        today = fields.Date.context_today(self)
        cutoff = fields.Datetime.now() - timedelta(days=limit)
        for inspection in self.sudo().search([('state', 'in', ('workshop', 'accounting')), ('x_step_since', '<', cutoff)]):
            if inspection.x_escalated_on and (today - inspection.x_escalated_on).days < limit:
                continue
            partners = (inspection.department_id._ksw_fleet_users() | gm_users).partner_id
            inspection.message_post(body=Markup(_('<b>Waiting %(d)s days</b> with %(w)s. Please follow it up.')) % {
                'd': inspection.x_step_days, 'w': dict(self._fields['state']._description_selection(self.env))[inspection.state]},
                partner_ids=partners.ids, subtype_xmlid='mail.mt_comment')
            inspection.x_escalated_on = today

    def write(self, vals):
        if 'state' in vals:
            vals = dict(vals, x_step_since=fields.Datetime.now(), x_escalated_on=False)
        if not self.env.su and {'state', 'handover_id', 'kind', 'inspected_by_id', 'valued_by_id',
                                'valued_date', 'baseline_id'} & set(vals):
            raise UserError(_('Use the buttons to move an inspection form on.'))
        if not self.env.su and 'inspection_datetime' in vals and self.filtered(lambda i: i.state != 'workshop'):
            raise UserError(_('The inspection time is the workshop\'s, while the form is with it.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(_('An inspection form is never deleted.'))
        return super().unlink()

    @api.model
    def _ksw_open_for(self, handover):
        """The form for this handover: the Isuzu checklist, or a blank one."""
        checklist = handover.vehicle_type == 'isuzu'
        inspection = self.sudo().create({
            'handover_id': handover.id, 'kind': 'checklist' if checklist else 'misuse',
            'inspection_datetime': fields.Datetime.now(),
        })
        last = inspection._ksw_last_inspection()
        lines = []
        if checklist:
            previous = {l.item_id.id: l.percent for l in last.line_ids if l.item_id and l.line_type == 'percent'}
            items = self.env['ksw.vehicle.custody.checklist'].search([
                '|', ('vehicle_type', '=', False), ('vehicle_type', '=', 'isuzu')])
            for item in items:
                start = previous.get(item.id, 0.0)
                # An untouched item starts AT the last reading: only what got
                # worse (or was repaired) is changed, and no change reads 0.
                lines.append((0, 0, {'sequence': item.sequence, 'item_id': item.id, 'name': item.name,
                                     'line_type': item.line_type, 'previous_percent': start, 'percent': start}))
        inspection.write({'line_ids': lines, 'baseline_id': last.id})
        inspection._sync_activities()
        return inspection

    def _ksw_last_inspection(self):
        self.ensure_one()
        return self.sudo().search([('vehicle_id', '=', self.vehicle_id.id), ('id', '!=', self.id),
                                   ('state', '=', 'done')], order='id desc', limit=1)

    # ------------------------------------------------------------------
    # Who may act
    # ------------------------------------------------------------------
    @api.model
    def _is_admin(self):
        return self.env.su or self.env.user.has_group('base.group_system')

    @api.depends_context('uid')
    @api.depends('state', 'workshop_id')
    def _compute_permissions(self):
        is_admin = self._is_admin()
        is_workshop = is_admin or self.env.user.has_group(WORKSHOP_GROUP)
        is_accounting = is_admin or self.env.user.has_group(ACCOUNTING_GROUP)
        workshops = set(self.env.user._ksw_workshop_scope_ids()) if not is_admin else None
        for inspection in self:
            inspection.x_can_workshop = is_workshop and inspection.state == 'workshop' and (
                workshops is None or inspection.workshop_id.id in workshops)
            inspection.x_can_accounting = is_accounting and inspection.state == 'accounting'

    @api.model
    def _pending_domain(self):
        user = self.env.user
        mine = []
        if user.has_group(WORKSHOP_GROUP):
            mine.append(['&', ('state', '=', 'workshop'), ('workshop_id', 'in', user._ksw_workshop_scope_ids())])
        if user.has_group(ACCOUNTING_GROUP):
            mine.append([('state', '=', 'accounting')])
        return Domain.OR(mine) if mine else Domain.FALSE

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(self._pending_domain()).ids)
        for inspection in self:
            inspection.x_is_pending_my_action = inspection.id in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain

    # ------------------------------------------------------------------
    # The route: Workshop → Accounting → Done
    # ------------------------------------------------------------------
    def action_send_to_accounting(self):
        for inspection in self:
            if not inspection.x_can_workshop:
                raise UserError(_('Only the workshop sends %s on.', inspection.name))
            if not inspection.inspection_datetime:
                raise ValidationError(_('Fill in when the vehicle was inspected.'))
            if not inspection.line_ids:
                raise ValidationError(_('Record what was found: add at least one line.'))
            missing = inspection.line_ids.filtered(
                lambda l: (l.line_type == 'tank' and not l.tank_state)
                or (l.line_type == 'text' and not (l.text_value or l.remark)))
            if missing:
                raise ValidationError(_('Fill in: %s.', ', '.join(missing.mapped('name'))))
        for inspection in self.sudo():
            inspection.write({'state': 'accounting', 'inspected_by_id': self.env.user.id})
        self._sync_activities()
        return True

    def action_confirm_values(self):
        for inspection in self:
            if not inspection.x_can_accounting:
                raise UserError(_('Only Accounting enters the values of %s.', inspection.name))
            undated = inspection.line_ids.filtered(lambda l: l.line_type == 'accounting' and not l.last_change_date)
            if undated:
                raise ValidationError(_('Enter the date of the last change: %s.', ', '.join(undated.mapped('name'))))
        for inspection in self.sudo():
            inspection.write({'state': 'done', 'valued_by_id': self.env.user.id,
                              'valued_date': fields.Datetime.now()})
            inspection.message_post(body=Markup(_('<b>Values entered</b> by %(u)s: total %(t)s.')) % {
                'u': self.env.user.name, 't': '{:,.2f}'.format(inspection.total_value)},
                subtype_xmlid='mail.mt_note')
            inspection._ksw_charge()
            inspection.handover_id._ksw_inspection_done()
        self._sync_activities()
        return True

    def _ksw_charge(self):
        """Record who pays for the damage and how. The deduction itself is
        created by the deduction bridge (KSW_vehicle_custody_deduction)."""
        self.ensure_one()
        handover = self.handover_id
        employee = handover.previous_employee_id if handover.kind != 'receive' else self.env['hr.employee']
        if self.total_value <= 0:
            self.write({'charge_kind': 'none'})
            return
        if self.vehicle_type == 'isuzu':
            # The drivers' deposits (أمانات): booked by the ledger bridge, the
            # balance closed at the driver's leave clearance. A receipt from
            # the pool charges nobody but still credits the new driver.
            self.write({'charge_kind': 'clearance', 'charge_employee_id': employee.id or False,
                        'clearance_state': 'pending' if employee else False})
            if employee:
                self.message_post(body=Markup(_('<b>%(t)s</b> charged to the deposits (أمانات) of %(e)s, '
                                                'settled with his leave clearance.')) % {
                    't': '{:,.2f}'.format(self.total_value), 'e': employee.name}, subtype_xmlid='mail.mt_note')
        elif not employee:
            self.write({'charge_kind': 'none'})
        else:
            self.write({'charge_kind': 'deduction', 'charge_employee_id': employee.id})

    def action_open_handover(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.vehicle.custody.request',
                'res_id': self.handover_id.id, 'view_mode': 'form'}

    def action_print(self):
        return self.env.ref('KSW_vehicle_custody.action_report_vehicle_inspection').report_action(self)

    def _sync_activities(self):
        todo = self.env.ref('KSW_vehicle_custody.mail_activity_custody')
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        accountants = self.env.ref(ACCOUNTING_GROUP).sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share) - technical
        managers = self.env.ref('KSW_workshop.group_workshop_manager').sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share) - technical
        for inspection in self.sudo().exists():
            wanted = {}
            if inspection.state == 'workshop':
                workshop = inspection.workshop_id
                for user in managers.filtered(lambda u: not workshop or workshop.id in u._ksw_workshop_scope_ids()):
                    wanted[user.id] = _('Fill the inspection: %s', inspection.vehicle_id.name)
            elif inspection.state == 'accounting':
                for user in accountants:
                    wanted[user.id] = _('Enter the values: %s', inspection.vehicle_id.name)
            for activity in inspection.activity_ids.filtered(lambda a: a.activity_type_id == todo):
                if wanted.get(activity.user_id.id) == activity.summary:
                    wanted.pop(activity.user_id.id)
                else:
                    activity.unlink()
            for user_id, summary in wanted.items():
                inspection.activity_schedule(activity_type_id=todo.id, user_id=user_id, summary=summary)


class KswVehicleInspectionLine(models.Model):
    """One item. Its type says who fills what: a percentage (workshop, items
    1-6 of the Isuzu checklist), the water tank's condition (workshop), the
    date of the last change (Accounting, water motor and batteries), or text
    (the plate and every line added later). The value is Accounting's."""
    _name = 'ksw.vehicle.inspection.line'
    _description = 'Vehicle Inspection Form: Item'
    _order = 'sequence, id'

    inspection_id = fields.Many2one('ksw.vehicle.inspection', required=True, index=True, ondelete='cascade')
    state = fields.Selection(related='inspection_id.state')
    sequence = fields.Integer(default=10)
    item_id = fields.Many2one('ksw.vehicle.custody.checklist', string='Checklist Item', ondelete='set null')
    name = fields.Char(string='Item', required=True)
    line_type = fields.Selection(LINE_TYPES, string='Filled As', required=True, default='text')
    previous_percent = fields.Float(string='At Last Inspection %', readonly=True)
    percent = fields.Float(string='Depreciation %')
    percent_change = fields.Float(string='Change Since %', compute='_compute_percent_change')
    tank_state = fields.Selection(TANK_STATES, string='Tank Condition')
    last_change_date = fields.Date(string='Last Changed On')
    text_value = fields.Char(string='Finding')
    value = fields.Float(string='Value')
    remark = fields.Char()
    # Optional evidence (misuse, damage), taken by the workshop.
    photo = fields.Image(string='Photo', max_width=1280, max_height=1280, attachment=True)

    @api.depends('percent', 'previous_percent', 'line_type')
    def _compute_percent_change(self):
        for line in self:
            line.percent_change = line.percent - line.previous_percent if line.line_type == 'percent' else 0.0

    @api.constrains('percent')
    def _check_percent(self):
        for line in self:
            if not 0 <= line.percent <= 100:
                raise ValidationError(_('Depreciation is a percentage between 0 and 100.'))

    def _check_who_writes(self, fields_written):
        """The workshop fills its columns while the form is with it,
        Accounting the last-change date while it is with Accounting; the value
        by whichever of the two has the form. Nobody edits a done form."""
        if self.env.su:
            return
        inspections = self.inspection_id
        if inspections.filtered(lambda i: i.state in ('done', 'cancelled')):
            raise UserError(_('A done inspection form cannot be changed.'))
        accounting_part = fields_written & ACCOUNTING_ONLY
        shared_part = fields_written & SHARED
        workshop_part = fields_written - ACCOUNTING_ONLY - SHARED
        if accounting_part and not all(i.x_can_accounting for i in inspections):
            raise UserError(_('The last change date is entered by Accounting, at its step.'))
        if shared_part and not all(i.x_can_accounting or i.x_can_workshop for i in inspections):
            raise UserError(_('The values are entered by the workshop or Accounting, while the form is with them.'))
        if workshop_part and not all(i.x_can_workshop for i in inspections):
            raise UserError(_('The findings are recorded by the workshop, at its step.'))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line, vals in zip(lines, vals_list):
            if not self.env.su:
                # Added by the workshop: a free line (the plate onwards is text).
                line._check_who_writes(set(vals) - {'inspection_id'} | {'name'})
        return lines

    def write(self, vals):
        self._check_who_writes(set(vals))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            if self.filtered('item_id'):
                raise UserError(_('Checklist items stay on the form; added lines can be removed.'))
            self._check_who_writes({'name'})
        return super().unlink()
