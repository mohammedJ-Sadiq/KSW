import re

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from odoo.addons.KSW_fleet.models.plates import _plate_parts

from .tamm_client import TammClient, TammError

# Registration type on the vehicle -> TAMM plate type (code, Arabic, English).
# Only "private = 1" is from TAMM's own example; the other two codes are the
# settings' defaults until Elm confirms them (Settings ▸ TAMM).
PLATE_TYPES = {
    'private': (1, 'خاص', 'Private'),
    'private_transport': (2, 'نقل خاص', 'Private Transport'),
    'public': (3, 'نقل عام', 'Public Transport'),
}
OPEN_STATES = ('queued', 'otp_sent', 'failed')
_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')

PATH_REMOVE_VERIFY = '/api/v1/actual-driver/removal/verify'
PATH_REMOVE = '/api/v1/actual-driver/removal/'
PATH_ADD_VEHICLE = '/api/v1/actual-driver/addition/verifyVehicle'
PATH_ADD_VERIFY = '/api/v1/actual-driver/addition/verify'
PATH_ADD = '/api/v1/actual-driver/addition/'


def _number(text):
    return re.sub(r'\D', '', (text or '').translate(_DIGITS))


def tamm_mobile(employee):
    """The driver's mobile as TAMM writes it (00966 5XXXXXXXX), or ''.
    The private phone first: TAMM's code goes to the driver's own phone."""
    for raw in (employee.private_phone, employee.mobile_phone):
        digits = _number(raw)
        for prefix in ('00966', '966'):
            if digits.startswith(prefix):
                digits = digits[len(prefix):]
                break
        digits = digits.lstrip('0')
        if len(digits) == 9 and digits.startswith('5'):
            return '00966' + digits
    return ''


class KswTammRequest(models.Model):
    """One custody change, as TAMM must see it: the vehicle's actual driver
    removed, and (when someone took custody) the new one added. Adding needs
    the one-time code TAMM sends to the driver, so that half waits for a
    TAMM Operator; a bare removal is sent by the scheduler."""
    _name = 'ksw.tamm.request'
    _description = 'TAMM Actual Driver Update'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(readonly=True, copy=False, default=lambda self: _('New'))
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', required=True, readonly=True,
                                 index=True, ondelete='cascade')
    employee_from_id = fields.Many2one('hr.employee', string='Previous Custodian', readonly=True)
    employee_to_id = fields.Many2one('hr.employee', string='New Actual Driver', readonly=True,
                                     help='Empty: the vehicle is in nobody\'s custody, TAMM only removes.')
    source = fields.Char(string='Document', readonly=True, help='The custody change behind this update.')
    kind = fields.Selection([('remove', 'Remove Actual Driver'), ('change', 'Set Actual Driver')],
                            compute='_compute_kind', store=True)
    state = fields.Selection([
        ('queued', 'To Send'),
        ('otp_sent', 'Waiting for Code'),
        ('done', 'Done'),
        ('failed', 'Failed'),
        ('cancelled', 'Replaced'),
    ], default='queued', required=True, readonly=True, tracking=True, index=True)
    removal_done = fields.Boolean(readonly=True, copy=False,
                                  help='TAMM no longer holds the previous actual driver.')
    conversation_id = fields.Char(readonly=True, copy=False)
    otp_id = fields.Char(string='Code Reference', readonly=True, copy=False)
    price = fields.Char(string='TAMM Fee', readonly=True, copy=False)
    last_error = fields.Text(string='TAMM Error', readonly=True, copy=False)
    missing_data = fields.Text(compute='_compute_missing_data',
                               help='What TAMM needs and Odoo does not have yet.')
    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action')

    @api.depends('employee_to_id')
    def _compute_kind(self):
        for req in self:
            req.kind = 'change' if req.employee_to_id else 'remove'

    @api.depends('state', 'vehicle_id', 'employee_to_id')
    def _compute_missing_data(self):
        for req in self:
            req.missing_data = '\n'.join(req._tamm_missing()) if req.state in OPEN_STATES else False

    # ------------------------------------------------------------------
    # Waiting for you (Home)
    # ------------------------------------------------------------------
    def _pending_domain(self):
        """A TAMM Operator acts on every update that needs a person: one
        adding a driver (the code), and any TAMM refused."""
        if not self.env.user.has_group('KSW_tamm.group_tamm_operator'):
            return Domain.FALSE
        return Domain('state', 'in', ('otp_sent', 'failed')) | (
            Domain('state', '=', 'queued') & Domain('employee_to_id', '!=', False))

    @api.depends_context('uid')
    @api.depends('state', 'employee_to_id')
    def _compute_is_pending_my_action(self):
        pending = self.filtered_domain(self._pending_domain()) if self.ids else self.browse()
        for req in self:
            req.x_is_pending_my_action = req in pending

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
    # Queue (called from the vehicle's custody change)
    # ------------------------------------------------------------------
    @api.model
    def _tamm_enabled(self):
        return self.env['ir.config_parameter'].sudo().get_param('ksw_tamm.enabled') in ('True', '1')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('ksw.tamm.request') or _('New')
        return super().create(vals_list)

    @api.model
    def _ksw_queue(self, vehicles, before, source=False):
        """One update per vehicle whose custodian changed. TAMM ends where
        custody ends: an update still open for the vehicle is replaced."""
        if not self._tamm_enabled():
            return self.browse()
        created = self.browse()
        for vehicle in vehicles:
            older = self.search([('vehicle_id', '=', vehicle.id), ('state', 'in', OPEN_STATES)])
            req = self.create({
                'vehicle_id': vehicle.id,
                'employee_from_id': before.get(vehicle.id, self.env['hr.employee']).id,
                'employee_to_id': vehicle.x_custodian_id.id,
                'source': source,
            })
            for old in older:
                old.write({'state': 'cancelled'})
                old.message_post(body=Markup(_('Replaced by %(n)s: the custody changed again before '
                                               'this update was done.')) % {'n': req.name})
            created |= req
        return created

    # ------------------------------------------------------------------
    # What TAMM is sent
    # ------------------------------------------------------------------
    def _tamm_missing(self):
        self.ensure_one()
        missing = []
        vehicle = self.vehicle_id.sudo()
        if not vehicle:
            return missing
        letters, digits = _plate_parts(vehicle.plate_number or vehicle.x_plate_en)
        if not digits:
            missing.append(_('Vehicle %s: no plate TAMM can read (Plate (Arabic) like «أ ص ل 5743»).',
                             vehicle.name))
        if not vehicle.x_registration_type:
            missing.append(_('Vehicle %s: Registration Type is not set.', vehicle.name))
        if self.employee_to_id:
            employee = self.employee_to_id.sudo()
            if not _number(employee.ssnid):
                missing.append(_('%s: SSN No. (iqama / national ID) is empty.', employee.name))
            if not employee.birthday:
                missing.append(_('%s: date of birth is empty.', employee.name))
            if not tamm_mobile(employee):
                missing.append(_('%s: no Saudi mobile (05XXXXXXXX) in Private Phone or Work Mobile.',
                                 employee.name))
        return missing

    def _tamm_plate_type(self, registration):
        code, name_ar, name_en = PLATE_TYPES[registration]
        param = self.env['ir.config_parameter'].sudo().get_param('ksw_tamm.plate_code_%s' % registration)
        return {'code': int(param) if param else code, 'nameAr': name_ar, 'nameEn': name_en}

    def _tamm_plate(self):
        vehicle = self.vehicle_id.sudo()
        letters, digits = _plate_parts(vehicle.plate_number or vehicle.x_plate_en)
        letters = (list(letters) + ['', '', ''])[:3]
        return {'text1': letters[0], 'text2': letters[1], 'text3': letters[2], 'number': int(digits),
                'type': self._tamm_plate_type(vehicle.x_registration_type)}

    def _tamm_driver(self):
        employee = self.employee_to_id.sudo()
        id_number = int(_number(employee.ssnid))
        # TAMM's example: type "3" = individual, cross-validated (1) by the
        # sponsored ID, the driver's own ID in both number fields.
        return {'idNumber': id_number, 'residentIqamaId': id_number, 'type': '3', 'crossValidationBy': 1,
                'birthYear': employee.birthday.year, 'mobileNumber': tamm_mobile(employee)}

    def _tamm_client(self):
        return TammClient(self.env)

    # ------------------------------------------------------------------
    # Sending. Nothing may raise once TAMM has acted, or the rollback would
    # forget what TAMM already did: each step writes its result at once.
    # ------------------------------------------------------------------
    def _check_operator(self):
        if not self.env.su and not self.env.user.has_group('KSW_tamm.group_tamm_operator'):
            raise UserError(_('Only a TAMM Operator sends vehicle changes to TAMM.'))

    def action_send(self):
        self._check_operator()
        for req in self:
            if req.state not in OPEN_STATES:
                raise UserError(_('%s is already %s.', req.name,
                                  dict(req._fields['state'].selection)[req.state]))
            req._tamm_run()
        return True

    def _tamm_run(self):
        self.ensure_one()
        missing = self._tamm_missing()
        if missing:
            self._tamm_fail('\n'.join(missing))
            return False
        client = self._tamm_client()
        try:
            if not self.removal_done and self._tamm_remove(client):
                self._tamm_done(_('%s is already the actual driver in TAMM: nothing to add.',
                                  self.employee_to_id.name))
                return True
            if not self.employee_to_id:
                self._tamm_done(_('The vehicle has no actual driver in TAMM now.'))
                return True
            self._tamm_ask_code(client)
        except TammError as e:
            self._tamm_fail(str(e))
            return False
        return True

    def _tamm_remove(self, client):
        """Remove TAMM's current actual driver. True when he already is the
        new one (then nothing is removed or added)."""
        try:
            res = client.call('POST', PATH_REMOVE_VERIFY, {'plateDto': self._tamm_plate()})
        except TammError as e:
            if e.status != 404:
                raise
            res = {}
        current = (res.get('deleteActualDriverDtoWithVehicleDto') or {}).get('actualDriverDto') or {}
        if not current or current.get('isRemoved'):
            self.write({'removal_done': True})
            self.message_post(body=_('TAMM had no actual driver on this vehicle.'))
            return False
        if self.employee_to_id and str(current.get('idNumber')) == _number(self.employee_to_id.sudo().ssnid):
            self.write({'removal_done': True})
            return True
        move = self.env['ir.config_parameter'].sudo().get_param('ksw_tamm.move_to_current_branch') in ('True', '1')
        client.call('DELETE', PATH_REMOVE, conversation=res.get('id'),
                    params={'moveVehicleToCurrentBranch': 'true' if move else 'false'})
        self.write({'removal_done': True, 'last_error': False})
        self.message_post(body=Markup(_('Removed from TAMM: %(name)s (%(id)s).')) % {
            'name': current.get('name') or '', 'id': current.get('idNumber') or ''})
        return False

    def _tamm_ask_code(self, client):
        res = client.call('POST', PATH_ADD_VEHICLE, {'plateDto': self._tamm_plate()})
        conversation = res.get('id')
        if not conversation:
            raise TammError(_('TAMM did not open the request (no conversation id).'))
        driver = self._tamm_driver()
        res = client.call('POST', PATH_ADD_VERIFY, driver, conversation=conversation)
        info = res.get('actualDriverDtoWithPrice') or {}
        self.write({'state': 'otp_sent', 'conversation_id': res.get('id') or conversation,
                    'otp_id': info.get('otpId'), 'price': info.get('price'), 'last_error': False})
        self.message_post(body=Markup(_('TAMM sent the code to %(mobile)s. Fee: %(price)s.')) % {
            'mobile': driver['mobileNumber'], 'price': info.get('price') or '-'})

    def _tamm_confirm_code(self, otp):
        self.ensure_one()
        self._check_operator()
        if self.state != 'otp_sent':
            raise UserError(_('%s is not waiting for a code.', self.name))
        try:
            self._tamm_client().call('POST', PATH_ADD, {'otp': (otp or '').strip()},
                                     conversation=self.conversation_id)
        except TammError as e:
            # TAMM added nothing: the operator retypes, or asks for a new code.
            raise UserError(str(e)) from e
        self._tamm_done(_('Added in TAMM: %s is the actual driver.', self.employee_to_id.name))
        return True

    def _tamm_done(self, message):
        self.write({'state': 'done', 'last_error': False})
        self.message_post(body=message)

    def _tamm_fail(self, message):
        self.write({'state': 'failed', 'last_error': message})
        self.message_post(body=Markup(_('TAMM not updated: %s')) % message)

    def action_enter_code(self):
        self.ensure_one()
        self._check_operator()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'ksw.tamm.otp.wizard', 'view_mode': 'form',
            'target': 'new', 'name': _('TAMM Code'), 'context': {'default_request_id': self.id},
        }

    def action_mark_done(self):
        """The change was made on TAMM's own site: close it here."""
        self._check_operator()
        for req in self.filtered(lambda r: r.state in OPEN_STATES):
            req._tamm_done(_('Marked done by %s: changed directly on TAMM.', self.env.user.name))
        return True

    @api.model
    def _cron_send_removals(self, commit=False):
        """Removals need no code: send them without waiting for anyone."""
        if not self._tamm_enabled():
            return
        for req in self.search([('state', '=', 'queued'), ('employee_to_id', '=', False)], limit=50):
            req._tamm_run()
            if commit:
                self.env.cr.commit()
