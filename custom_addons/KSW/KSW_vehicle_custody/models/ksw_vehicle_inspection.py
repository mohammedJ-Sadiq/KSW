import base64
import binascii
import io
from datetime import timedelta

from markupsafe import Markup
from PIL import Image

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
    """Vehicle Inspection Form «نموذج فحص المركبة» (user, 2026-12-06).

    Part of the vehicle receipt (user, 2026-12-07): opened when the workshop
    receives the vehicle, always for an Isuzu (its checklist, lines
    prefilled), for any other vehicle only when the workshop reports misuse
    (a blank form, lines typed by the workshop).
        Workshop records the findings → the receipt is done (the vehicle may
        be handed over) → Accounting enters the values → Done: the outgoing
        driver is charged. Accounting does not hold the vehicle.
    An Isuzu's form is signed by the new user at the handover.
    """
    _name = 'ksw.vehicle.inspection'
    _description = 'Vehicle Inspection Form'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(default='New', copy=False, readonly=True)
    # The receipt it belongs to. Forms before 2026-12-07 hung on the
    # handover form instead (handover_id), kept for them.
    workshop_request_id = fields.Many2one('ksw.workshop.request', string='Vehicle Receipt', readonly=True,
                                          index=True, ondelete='set null', copy=False)
    handover_id = fields.Many2one('ksw.vehicle.custody.request', string='Vehicle Handover Form (old)',
                                  readonly=True, index=True, ondelete='set null')
    # Set when the form opens, never typed.
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', readonly=True, index=True)
    vehicle_type = fields.Selection(related='vehicle_id.vehicle_type', string='Vehicle Type')
    department_id = fields.Many2one('hr.department', string='Department', readonly=True, index=True)
    workshop_id = fields.Many2one('ksw.workshop', string='Workshop', readonly=True, index=True)
    # The outgoing driver: who handed the vehicle in, and who is charged.
    previous_employee_id = fields.Many2one('hr.employee', string='Previous User (Employee)', readonly=True,
                                           index=True)
    previous_name = fields.Char(string='Previous User', compute='_compute_users', compute_sudo=True)
    # The incoming driver: whoever the vehicle is handed over to after it
    # (named on the handover; may not be known yet).
    new_employee_id = fields.Many2one('hr.employee', string='New User (Employee)', compute='_compute_users',
                                      compute_sudo=True)
    new_name = fields.Char(string='New User', compute='_compute_users', compute_sudo=True)
    kind = fields.Selection([
        ('checklist', 'Checklist'),
        ('misuse', 'Misuse Reported'),
    ], string='Inspection Type', required=True, readonly=True)
    misuse_note = fields.Text(string='Misuse Details', readonly=True)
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
    x_missing_names = fields.Char(string='Still to Fill', compute='_compute_missing_names')
    # What comes after this form, for the workshop: the handover it leads to
    # (open: a blue button), one still to be issued, or none (kept at the
    # workshop). sudo: the receipt and the handover are read for the labels only.
    x_next_step = fields.Selection([
        ('handover_coming', 'Handover after the findings'),
        ('handover_open', 'Handover waiting'),
        ('handover_done', 'Handed over'),
        ('kept', 'Kept at the workshop'),
        ('spare', "Kept as the department's spare"),
        ('none', 'Nothing'),
    ], compute='_compute_next_step', compute_sudo=True)
    x_next_handover_name = fields.Char(compute='_compute_next_step', compute_sudo=True)
    x_next_user_name = fields.Char(compute='_compute_next_step', compute_sudo=True)

    @api.depends('state', 'workshop_request_id.x_receipt_reason', 'workshop_request_id.x_custody_request_ids.state')
    def _compute_next_step(self):
        for inspection in self:
            receipt = inspection.workshop_request_id
            handover = inspection._ksw_handovers()[:1] if inspection.id else self.env['ksw.vehicle.custody.request']
            inspection.x_next_handover_name = handover.name or False
            inspection.x_next_user_name = handover.new_name or receipt.x_new_employee_id.name or False
            if handover:
                inspection.x_next_step = 'handover_open' if handover.state in ('draft', 'workshop') else 'handover_done'
            elif receipt.x_receipt_reason == 'workshop':
                inspection.x_next_step = 'kept'
            elif receipt.x_receipt_reason == 'spare':
                inspection.x_next_step = 'spare'
            elif receipt.x_receipt_reason:
                inspection.x_next_step = 'handover_coming'
            else:
                inspection.x_next_step = 'none'

    @api.depends('line_ids.x_missing', 'state')
    def _compute_missing_names(self):
        for inspection in self:
            inspection.x_missing_names = ', '.join(inspection.line_ids.filtered('x_missing').mapped('name')) or False

    # The paper signed by the outgoing driver, the incoming driver and the
    # inspector (user, 2026-12-07), scanned from the phone (Scan Signed Copy)
    # and uploaded as one PDF. Optional: nothing waits for it. Written only by
    # action_upload_signed_scan; a new scan replaces the copy, the chatter
    # keeps every one.
    signed_scan_ids = fields.Many2many('ir.attachment', 'ksw_vehicle_inspection_signed_scan_rel',
                                       'inspection_id', 'attachment_id', string='Signed Copy',
                                       readonly=True, copy=False)
    signed_scan_date = fields.Datetime(string='Signed Copy Uploaded On', readonly=True, copy=False)
    signed_scan_by_id = fields.Many2one('res.users', string='Signed Copy Uploaded By', readonly=True, copy=False)
    refused_to_sign = fields.Boolean(string='Outgoing Driver Refused to Sign', readonly=True, copy=False)
    refusal_reason = fields.Text(string='Refusal Details', readonly=True, copy=False)
    x_can_scan = fields.Boolean(compute='_compute_permissions')

    def _ksw_handovers(self):
        """The handover forms that hand over the vehicle this form inspected."""
        self.ensure_one()
        return self.env['ksw.vehicle.custody.request'].sudo().search(
            ['|', ('inspection_id', '=', self.id), ('id', '=', self.handover_id.id), ('state', '!=', 'cancelled')],
            order='id desc')

    def _ksw_print_emp_no(self, employee):
        """The employee number the printout shows under a driver's name."""
        if not employee:
            return False
        return self.env['ksw.vehicle.custody.request']._employee_snapshot(employee, 'x')['x_emp_no']

    @api.depends('previous_employee_id', 'workshop_request_id.x_new_employee_id', 'handover_id')
    def _compute_users(self):
        for inspection in self:
            handover = inspection._ksw_handovers()[:1] if inspection.id else inspection.handover_id
            receipt = inspection.workshop_request_id
            inspection.previous_name = inspection.previous_employee_id.name or receipt.x_outgoing_holder \
                or inspection.handover_id.previous_name or False
            new = handover.new_employee_id if handover and handover.kind != 'hand_in' else receipt.x_new_employee_id
            inspection.new_employee_id = new
            inspection.new_name = new.name or (handover.new_name if handover else False) or False

    @api.depends('line_ids.value')
    def _compute_total_value(self):
        for inspection in self:
            inspection.total_value = sum(inspection.line_ids.mapped('value'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(_('An inspection form opens when the workshop receives the vehicle.'))
        for vals in vals_list:
            vehicle = self.env['ksw.fleet.vehicle'].sudo().browse(vals.get('vehicle_id') or [])
            if vehicle.x_no_workshop:
                raise UserError(_('%s is not serviced by the workshop: it is not inspected there.', vehicle.name))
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
        if not self.env.su and {'state', 'handover_id', 'workshop_request_id', 'vehicle_id', 'department_id',
                                'workshop_id', 'previous_employee_id', 'misuse_note', 'kind', 'inspected_by_id',
                                'valued_by_id',
                                'valued_date', 'baseline_id', 'signed_scan_ids', 'signed_scan_date',
                                'signed_scan_by_id', 'refused_to_sign', 'refusal_reason'} & set(vals):
            raise UserError(_('Use the buttons to move an inspection form on.'))
        if not self.env.su and 'inspection_datetime' in vals and self.filtered(lambda i: i.state != 'workshop'):
            raise UserError(_('The inspection time is the workshop\'s, while the form is with it.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(_('An inspection form is never deleted.'))
        return super().unlink()

    @api.model
    def _ksw_open_for_receipt(self, receipt):
        """The form for this receipt: the checklist (an Isuzu), or a blank
        one for the misuse the workshop reported. Checklist items apply to every type unless set to one."""
        receipt = receipt.sudo()
        vehicle_type = receipt.vehicle_id.vehicle_type
        checklist = receipt._ksw_takes_checklist()
        inspection = self.sudo().create({
            'workshop_request_id': receipt.id, 'kind': 'checklist' if checklist else 'misuse',
            'vehicle_id': receipt.vehicle_id.id, 'department_id': receipt.x_receipt_department_id.id,
            'workshop_id': receipt.workshop_id.id, 'previous_employee_id': receipt.x_outgoing_employee_id.id,
            'misuse_note': receipt.x_misuse_note or False,
            'inspection_datetime': fields.Datetime.now(),
        })
        last = inspection._ksw_last_inspection()
        lines = []
        if checklist:
            previous = {l.item_id.id: l.percent for l in last.line_ids if l.item_id and l.line_type == 'percent'}
            items = self.env['ksw.vehicle.custody.checklist'].search([
                '|', ('vehicle_type', '=', False), ('vehicle_type', '=', vehicle_type)])
            for item in items:
                start = previous.get(item.id, 0.0)
                # An untouched item starts AT the last reading: only what got
                # worse (or was repaired) is changed, and no change reads 0.
                lines.append((0, 0, {'sequence': item.sequence, 'item_id': item.id, 'name': item.name,
                                     'line_type': item.line_type, 'is_optional': item.is_optional,
                                     'previous_percent': start, 'percent': start}))
        inspection.write({'line_ids': lines, 'baseline_id': last.id})
        inspection._sync_activities()
        return inspection

    @api.model
    def _ksw_held_inspection(self, vehicle):
        """The inspection a vehicle sitting at the workshop was received
        with (the holding pool, or kept there): its next user signs it."""
        receipt = self.env['ksw.vehicle.custody.request']._ksw_last_receipt(vehicle)
        if not receipt or vehicle.sudo().x_custodian_id:
            return self.browse()
        if receipt.x_custody_request_ids.filtered(lambda f: f.state == 'done'):
            return self.browse()  # already handed over since
        return receipt.x_inspection_id.filtered(lambda i: i.state != 'cancelled')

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
            # Signed by the outgoing driver at the receipt and by the new user
            # at the handover: any time but cancelled, by the workshop that
            # holds the vehicle.
            inspection.x_can_scan = is_workshop and inspection.state != 'cancelled' and (
                workshops is None or inspection.workshop_id.id in workshops)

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
            missing = inspection.line_ids.filtered(lambda l: l._ksw_missing())
            if missing:
                raise ValidationError(_('Fill in the lines marked "To fill" (in red): %s.',
                                        ', '.join(missing.mapped('name'))))
        for inspection in self.sudo():
            inspection.write({'state': 'accounting', 'inspected_by_id': self.env.user.id})
        # The findings are in: the vehicle is received (Accounting's values
        # follow without holding it).
        self.sudo().workshop_request_id.filtered(lambda r: r.x_receipt_step == 'inspection')._ksw_receipt_finished(
            _('Inspection findings recorded (%s); Accounting enters the values.', ', '.join(self.mapped('name'))))
        self._sync_activities()
        return True

    def action_condition_good(self):
        """Workshop: Report Misuse was pressed, but there is nothing to find
        (VIF/2026/0007, user 2026-12-13). The form is cancelled and the
        receipt finishes as Condition Good would have; one click, no trip back
        to the check. An Isuzu's checklist is never skipped."""
        for inspection in self:
            if not inspection.x_can_workshop or inspection.kind != 'misuse' \
                    or inspection.workshop_request_id.sudo().x_receipt_step != 'inspection':
                raise UserError(_('Only the workshop withdraws a misuse report it has not sent on (%s).',
                                  inspection.name))
        for inspection in self.sudo():
            receipt = inspection.workshop_request_id
            inspection.write({'state': 'cancelled'})
            inspection.message_post(body=Markup(_('<b>No misuse found</b> by %(u)s: condition good, form cancelled.'))
                                    % {'u': self.env.user.name}, subtype_xmlid='mail.mt_note')
            receipt.write({'x_inspection_id': False})
            receipt._ksw_receipt_finished(_('Condition good, no misuse (%(u)s); misuse report %(f)s withdrawn.',
                                            u=self.env.user.name, f=inspection.name))
        self._sync_activities()
        return self[:1].action_open_receipt()

    def action_confirm_values(self):
        for inspection in self:
            if not inspection.x_can_accounting:
                raise UserError(_('Only Accounting enters the values of %s.', inspection.name))
            undated = inspection.line_ids.filtered(lambda l: l._ksw_missing())
            if undated:
                raise ValidationError(_('Enter the date of the last change on the lines marked "To fill" (in red): '
                                        '%s.', ', '.join(undated.mapped('name'))))
        for inspection in self.sudo():
            inspection.write({'state': 'done', 'valued_by_id': self.env.user.id,
                              'valued_date': fields.Datetime.now()})
            inspection.message_post(body=Markup(_('<b>Values entered</b> by %(u)s: total %(t)s.')) % {
                'u': self.env.user.name, 't': '{:,.2f}'.format(inspection.total_value)},
                subtype_xmlid='mail.mt_note')
            inspection._ksw_charge()
        self._sync_activities()
        return True

    def _ksw_charge(self):
        """Record who pays for the damage and how. The deduction itself is
        created by the deduction bridge (KSW_vehicle_custody_deduction)."""
        self.ensure_one()
        employee = self.previous_employee_id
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
        handover = self._ksw_handovers()[:1]
        if not handover:
            raise UserError(_('%s has not been handed over yet.', self.vehicle_id.name))
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.vehicle.custody.request',
                'res_id': handover.id, 'view_mode': 'form'}

    def action_open_receipt(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.workshop.request',
                'res_id': self.workshop_request_id.id, 'view_mode': 'form'}

    def action_print(self):
        return self.env.ref('KSW_vehicle_custody.action_report_vehicle_inspection').report_action(self)

    # ------------------------------------------------------------------
    # Signed copy, scanned from the phone
    # ------------------------------------------------------------------
    _SCAN_MAX_PAGES = 12
    _SCAN_MAX_BYTES = 15 * 1024 * 1024  # per page, as sent

    def action_scan_signed_copy(self):
        self.ensure_one()
        self._check_can_scan()
        return {
            'type': 'ir.actions.client',
            'tag': 'ksw_vehicle_custody.document_scanner',
            'name': _('Scan Signed Copy'),
            'target': 'new',
            'params': {'res_model': self._name, 'res_id': self.id, 'title': self.name,
                       'refused_to_sign': self.refused_to_sign, 'refusal_reason': self.refusal_reason or ''},
        }

    def _check_can_scan(self):
        if not all(self.mapped('x_can_scan')):
            raise UserError(_('The signed copy is uploaded by the workshop that holds the vehicle.'))

    def action_upload_signed_scan(self, pages, refused_to_sign=False, refusal_reason=False):
        """`pages`: data URLs from the scanner, JPEG/PNG pages joined into one
        PDF here, or a single PDF uploaded as it is."""
        self.ensure_one()
        self._check_can_scan()
        if not pages:
            raise UserError(_('Scan at least one page.'))
        if len(pages) > self._SCAN_MAX_PAGES:
            raise UserError(_('At most %s pages.', self._SCAN_MAX_PAGES))
        refusal_reason = (refusal_reason or '').strip()
        if refused_to_sign and not refusal_reason:
            raise UserError(_('Say why the outgoing driver did not sign.'))
        decoded = []
        for page in pages:
            head, _sep, data = (page or '').partition(',')
            if len(data) > self._SCAN_MAX_BYTES * 4 // 3:
                raise UserError(_('A page is too large.'))
            try:
                decoded.append((head, base64.b64decode(data, validate=True)))
            except (binascii.Error, ValueError):
                raise UserError(_('A page could not be read.'))
        if decoded[0][0].startswith('data:application/pdf'):
            if len(decoded) > 1 or not decoded[0][1].startswith(b'%PDF'):
                raise UserError(_('Upload one PDF, or scanned pages.'))
            pdf, n_pages = decoded[0][1], None
        else:
            images = []
            for _head, raw in decoded:
                try:
                    images.append(Image.open(io.BytesIO(raw)).convert('RGB'))
                except Exception:  # noqa: BLE001 - anything PIL cannot open is not a page
                    raise UserError(_('A page could not be read.'))
            buf = io.BytesIO()
            # Sized as an A4 width at whatever resolution the page came in.
            images[0].save(buf, 'PDF', save_all=True, append_images=images[1:],
                           resolution=max(72.0, images[0].width / 8.27))
            pdf, n_pages = buf.getvalue(), len(images)
        attachment = self.env['ir.attachment'].sudo().create({
            'name': '%s signed.pdf' % self.name.replace('/', '-'),
            'raw': pdf, 'mimetype': 'application/pdf',
            'res_model': self._name, 'res_id': self.id,
        })
        self.sudo().write({
            'signed_scan_ids': [(6, 0, attachment.ids)],
            'signed_scan_date': fields.Datetime.now(),
            'signed_scan_by_id': self.env.uid,
            'refused_to_sign': bool(refused_to_sign),
            'refusal_reason': refusal_reason if refused_to_sign else False,
        })
        body = Markup(_('<b>Signed copy uploaded</b>'))
        if n_pages:
            body += Markup(_(' (%(n)s page(s), scanned)')) % {'n': n_pages}
        if refused_to_sign:
            body += Markup('<br/>') + Markup(_('<b>The outgoing driver refused to sign:</b> %(r)s')) % {'r': refusal_reason}
        self.sudo().message_post(body=body, attachment_ids=attachment.ids, subtype_xmlid='mail.mt_note')
        return True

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
    # Copied from the checklist item when the form opens (the plate is optional,
    # user 2026-12-07); a line the workshop adds itself must be filled.
    is_optional = fields.Boolean(string='Optional', readonly=True)
    # What the step waiting on this line still lacks: the row turns red and
    # the form lists it, so the workshop (or Accounting) sees where to write.
    x_missing = fields.Boolean(string='To Fill', compute='_compute_missing')
    x_todo = fields.Char(string='Status', compute='_compute_missing')
    # Optional evidence (misuse, damage), taken by the workshop.
    photo = fields.Image(string='Photo', max_width=1280, max_height=1280, attachment=True)

    @api.depends('line_type', 'tank_state', 'text_value', 'remark', 'last_change_date', 'is_optional',
                 'inspection_id.state')
    def _compute_missing(self):
        for line in self:
            line.x_missing = line._ksw_missing()
            line.x_todo = _('To fill') if line.x_missing else False

    def _ksw_missing(self):
        """True when the step the form is at needs something on this line."""
        self.ensure_one()
        state = self.inspection_id.state
        if state == 'workshop':
            if self.line_type == 'tank':
                return not self.tank_state
            if self.line_type == 'text':
                return not self.is_optional and not (self.text_value or self.remark)
        elif state == 'accounting':
            return self.line_type == 'accounting' and not self.last_change_date
        return False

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
                # Only what is filled counts: the form sends every column of a
                # new line, Accounting's empty date included (VIF/2026/0768,
                # "Add a finding" refused, 2026-12-07).
                filled = {key for key, value in vals.items() if value}
                line._check_who_writes(filled - {'inspection_id'} | {'name'})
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
