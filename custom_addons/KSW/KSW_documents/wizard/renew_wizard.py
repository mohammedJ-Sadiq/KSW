from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field

from ..models.ksw_document import OFFICER_GROUP
from ..models.ksw_document_import import LICENCE_CLASSES

# Documents a government export records without a number.
NUMBERLESS = ('mvpi', 'insurance')
# The classes Absher prints, as the register stores them (the picker of a new
# driver reads them: a trailer needs heavy, an Isuzu light or heavy).
LICENCE_CLASS_SELECTION = list(zip(LICENCE_CLASSES, ('Private', 'Light Transport', 'Heavy Transport')))
# Saudi driving licences carry the holder's ID / iqama number.
NUMBER_FROM_ID = ('driving_licence', 'iqama')


class KswDocumentRenewWizard(models.TransientModel):
    """HR types a document in: the one dialog for adding, recording and
    renewing (Dec 2026). Saved, it is confirmed at once (HR is the one who
    confirms) and replaces the current one of that type and owner.

    - From an expired (or expiring) document: renews it; owner and type known.
    - From a Renewals row with no document: records the missing one.
    - From Add Document (Documents app, the employee or the vehicle, a
      document request): HR picks whose and which document."""
    _name = 'ksw.document.renew.wizard'
    _description = 'Add or Renew a Document'

    document_id = fields.Many2one('ksw.document', string='Current Document', readonly=True,
                                  ondelete='cascade')
    requirement_id = fields.Many2one('ksw.document.requirement', readonly=True, ondelete='cascade')
    request_id = fields.Many2one('ksw.document.request', readonly=True, ondelete='cascade')
    applies_to = fields.Selection([('employee', 'Employee'), ('vehicle', 'Vehicle')], string='For',
                                  compute='_compute_owner', store=True, readonly=False)
    employee_id = fields.Many2one('hr.employee', string='Employee', compute='_compute_owner', store=True,
                                  readonly=False)
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', string='Vehicle', compute='_compute_owner', store=True,
                                 readonly=False)
    # Its own compute, never _compute_owner's: the dialog sends the owner fields
    # but not this readonly one, and create() skips a whole compute group when
    # any of its fields is given, so a shared compute left the type empty.
    type_id = fields.Many2one('ksw.document.type', string='Document', compute='_compute_type', store=True,
                              readonly=False, domain="[('applies_to', '=', applies_to)]")
    owner_locked = fields.Boolean(compute='_compute_flags')
    owner_name = fields.Char(string='For', compute='_compute_flags')
    is_new = fields.Boolean(compute='_compute_flags')
    has_class = fields.Boolean(compute='_compute_flags')
    has_expiry = fields.Boolean(compute='_compute_flags')
    current_id = fields.Many2one('ksw.document', string='Replaces', compute='_compute_current')
    current_expiry = fields.Date(related='current_id.expiry_date', string='Valid To')
    old_number = fields.Char(related='document_id.number', string='Current Number')
    old_expiry = fields.Date(related='document_id.expiry_date', string='Current Expiry')
    number_required = fields.Boolean(compute='_compute_number_required')
    number_from_id = fields.Boolean(compute='_compute_number_required')
    number = fields.Char(string='Number')
    issue_date = fields.Date(string='Issue Date')
    expiry_date = fields.Date(string='New Expiry Date')
    license_class = fields.Selection(LICENCE_CLASS_SELECTION, string='Class')
    attachment_ids = fields.Many2many('ir.attachment', 'ksw_document_renew_attachment_rel', 'wizard_id',
                                      'attachment_id', string='Scan (optional)')

    @api.depends('document_id', 'requirement_id')
    def _compute_owner(self):
        for wizard in self:
            source = wizard.document_id or wizard.requirement_id
            if not source:
                # Add Document: whatever HR (or the caller's defaults) chose.
                wizard.applies_to = wizard.applies_to or 'employee'
                wizard.employee_id = wizard.employee_id
                wizard.vehicle_id = wizard.vehicle_id
                continue
            wizard.employee_id = source.employee_id
            wizard.vehicle_id = source.vehicle_id
            wizard.applies_to = 'vehicle' if source.vehicle_id else 'employee'

    @api.depends('document_id', 'requirement_id')
    def _compute_type(self):
        for wizard in self:
            source = wizard.document_id or wizard.requirement_id
            # Add Document: whatever HR (or the caller's defaults) chose.
            wizard.type_id = source.type_id if source else wizard.type_id

    @api.depends('document_id', 'requirement_id', 'request_id', 'type_id', 'employee_id', 'vehicle_id')
    def _compute_flags(self):
        for wizard in self:
            doc_type = wizard.type_id
            owner = wizard.employee_id or wizard.vehicle_id or wizard.document_id.company_id or (
                wizard.requirement_id._owner() if wizard.requirement_id else wizard.requirement_id)
            wizard.owner_name = owner.sudo().display_name or ''
            wizard.owner_locked = bool(wizard.document_id or wizard.requirement_id or wizard.request_id)
            wizard.is_new = not wizard.document_id
            wizard.has_class = doc_type.has_class
            wizard.has_expiry = doc_type.has_expiry

    @api.depends('document_id', 'type_id', 'employee_id', 'vehicle_id', 'applies_to')
    def _compute_current(self):
        Document = self.env['ksw.document'].sudo()
        for wizard in self:
            owner = wizard._owner()
            current = Document
            if not wizard.document_id and owner and wizard.type_id:
                current = Document.search([(wizard._owner_field(), '=', owner.id),
                                           ('type_id', '=', wizard.type_id.id), ('state', '=', 'confirmed')],
                                          order='expiry_date desc nulls last, id desc', limit=1)
            wizard.current_id = current

    @api.depends('document_id', 'type_id')
    def _compute_number_required(self):
        # A government export gives no number for some documents (Absher's
        # periodic inspection, insurance): a renewal of one needs none either.
        for wizard in self:
            code = wizard.type_id.code
            wizard.number_from_id = code in NUMBER_FROM_ID
            if wizard.document_id:
                wizard.number_required = bool(wizard.document_id.number)
            else:
                wizard.number_required = bool(code) and code not in NUMBERLESS

    @api.onchange('applies_to')
    def _onchange_applies_to(self):
        if self.owner_locked:
            return
        if self.applies_to != 'employee':
            self.employee_id = False
        if self.applies_to != 'vehicle':
            self.vehicle_id = False
        if self.type_id.applies_to != self.applies_to:
            self.type_id = False

    @api.onchange('type_id', 'employee_id')
    def _onchange_number_from_id(self):
        """A driving licence and an iqama are numbered by the holder's ID: it
        is filled in from the employee (Absher records them the same way)."""
        if self.document_id or self.number or self.type_id.code not in NUMBER_FROM_ID:
            return
        self.number = self.employee_id.sudo().ssnid or False

    def _owner_field(self):
        self.ensure_one()
        return 'vehicle_id' if self.applies_to == 'vehicle' else 'employee_id'

    def _owner(self):
        self.ensure_one()
        return self[self._owner_field()]

    # ------------------------------------------------------------------
    @api.model
    def _clean_class(self, value):
        """Only the classes Absher prints fit the choice; an old free-text
        value is left for HR to choose again."""
        return value if value in LICENCE_CLASSES else False

    @api.model
    def _open_for(self, document):
        return {
            'type': 'ir.actions.act_window', 'name': _('Renew %s', document.name),
            'res_model': self._name, 'view_mode': 'form', 'target': 'new',
            'context': {'default_document_id': document.id, 'default_number': document.number,
                        'default_license_class': self._clean_class(document.license_class)},
        }

    @api.model
    def _open_for_requirement(self, requirement):
        if requirement.document_id:
            return self._open_for(requirement.document_id)
        if not requirement.type_id:
            # "Nationality not recorded": the answer is on the employee.
            return requirement.action_open_owner()
        context = {'default_requirement_id': requirement.id}
        if requirement.type_id.code in NUMBER_FROM_ID and requirement.employee_id:
            context['default_number'] = requirement.employee_id.sudo().ssnid or False
        return {
            'type': 'ir.actions.act_window', 'name': _('Record %s', requirement.name),
            'res_model': self._name, 'view_mode': 'form', 'target': 'new', 'context': context,
        }

    @api.model
    def _open_new(self, employee=None, vehicle=None, doc_type=None, request=None):
        """Add Document: owner and type pre-filled when the caller knows them."""
        context = {'default_applies_to': 'vehicle' if vehicle else 'employee'}
        if employee:
            context['default_employee_id'] = employee.id
        if vehicle:
            context['default_vehicle_id'] = vehicle.id
        if doc_type:
            context['default_type_id'] = doc_type.id
            if doc_type.code in NUMBER_FROM_ID and employee:
                context['default_number'] = employee.sudo().ssnid or False
        if request:
            context['default_request_id'] = request.id
        return {
            'type': 'ir.actions.act_window', 'name': _('Add Document'),
            'res_model': self._name, 'view_mode': 'form', 'target': 'new', 'context': context,
        }

    def action_renew(self):
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group(OFFICER_GROUP)):
            raise UserError(_('Only HR records a document.'))
        old = self.document_id
        if old and old.state != 'confirmed':
            raise UserError(_('%s is no longer the current document.', old.name))
        req = self.requirement_id
        # A Renewals row knows its owner, of whatever kind (a facility too).
        owner = req._owner() if req else self._owner()
        if not (old or owner):
            raise UserError(_('Choose whose document it is.'))
        doc_type = self.type_id
        if not doc_type:
            raise UserError(_('Choose the document to record.'))
        today = fields.Date.context_today(self)
        # The date comes from the card or the portal: a renewal without one renews nothing.
        if doc_type.has_expiry and doc_type.expiry_on_document and not self.expiry_date:
            raise at_field(UserError(_('Fill in the expiry date.')), self, 'expiry_date')
        if old and self.expiry_date and self.expiry_date <= today:
            raise UserError(_('%s has already passed: a renewal is valid after today.', self.expiry_date))
        reference = old or self.current_id
        if self.expiry_date and reference.expiry_date and self.expiry_date <= reference.expiry_date:
            raise UserError(_('%(o)s already holds %(d)s valid to %(e)s: a new one must expire later.',
                              o=self.owner_name, d=doc_type.name, e=reference.expiry_date))
        if self.number_required and not self.number:
            raise at_field(UserError(_('Fill in the document number.')), self, 'number')
        if doc_type.has_class and not old and not self.license_class:
            raise at_field(UserError(_('Choose the class of the licence.')), self, 'license_class')
        if old:
            owner_vals = {'vehicle_id': old.vehicle_id.id, 'employee_id': old.employee_id.id,
                          'company_id': old.company_id.id, 'registration_id': old.registration_id.id}
            owner_vals.update({f: old[f].id for f in ('facility_id',) if f in old._fields and old[f]})
        else:
            owner_vals = {req._owner_field() if req else self._owner_field(): owner.id}
        new = self.env['ksw.document'].create(dict(owner_vals, **{
            'type_id': doc_type.id, 'applies_to': doc_type.applies_to,
            'number': self.number, 'issue_date': self.issue_date, 'expiry_date': self.expiry_date,
            'license_class': self.license_class if doc_type.has_class else False,
            'source': 'upload' if self.attachment_ids else 'manual',
            'attachment_ids': [(6, 0, self.attachment_ids.ids)],
        }))
        if self.request_id:
            new.message_post(body=_('Requested by %(u)s (%(r)s): %(n)s', u=self.request_id.requested_by_id.name,
                                    r=self.request_id.name, n=self.request_id.reason),
                             subtype_xmlid='mail.mt_note')
        new.with_context(ksw_document_number_optional=not self.number_required).action_confirm()
        if new.state != 'confirmed':
            raise UserError(_('%s was not recorded as current: a newer one is already there.', new.name))
        expiry = new.expiry_date or _('(no expiry)')
        if old:
            old.sudo().message_post(
                body=_('Renewed by %(u)s: %(n)s, valid to %(e)s.', u=self.env.user.name, n=new.name, e=expiry),
                subtype_xmlid='mail.mt_note')
            message, kind = _('%(n)s renewed, valid to %(e)s.', n=new.name, e=expiry), 'success'
        elif new.expiry_date and new.expiry_date < today:
            message, kind = _('%(n)s recorded. It expired on %(e)s: it still needs renewing.',
                              n=new.name, e=expiry), 'warning'
        else:
            message, kind = _('%(n)s recorded, valid to %(e)s.', n=new.name, e=expiry), 'success'
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': kind, 'sticky': False, 'message': message,
                       'next': {'type': 'ir.actions.act_window_close'}},
        }
