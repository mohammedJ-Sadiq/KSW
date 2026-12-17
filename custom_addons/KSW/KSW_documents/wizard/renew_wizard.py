from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.ksw_document import OFFICER_GROUP

# Documents a government export records without a number.
NUMBERLESS = ('mvpi', 'insurance')


class KswDocumentRenewWizard(models.TransientModel):
    """Record a renewal from the expired (or expiring) document itself: the
    owner and the type are known, HR types what changed. The renewal is
    confirmed at once (HR is the one who confirms) and replaces the old.

    Opened from a Renewals row with no current document, it records the
    missing one (Dec 2026): the same form, with nothing to replace."""
    _name = 'ksw.document.renew.wizard'
    _description = 'Renew a Document'

    document_id = fields.Many2one('ksw.document', string='Current Document', readonly=True,
                                  ondelete='cascade')
    requirement_id = fields.Many2one('ksw.document.requirement', readonly=True, ondelete='cascade')
    type_id = fields.Many2one('ksw.document.type', string='Document', compute='_compute_type')
    owner_name = fields.Char(string='For', compute='_compute_type')
    is_new = fields.Boolean(compute='_compute_type')
    has_class = fields.Boolean(compute='_compute_type')
    has_expiry = fields.Boolean(compute='_compute_type')
    old_number = fields.Char(related='document_id.number', string='Current Number')
    old_expiry = fields.Date(related='document_id.expiry_date', string='Current Expiry')
    number_required = fields.Boolean(compute='_compute_number_required')
    number = fields.Char(string='Number')
    issue_date = fields.Date(string='Issue Date')
    expiry_date = fields.Date(string='New Expiry Date')
    license_class = fields.Char(string='Class')
    attachment_ids = fields.Many2many('ir.attachment', 'ksw_document_renew_attachment_rel', 'wizard_id',
                                      'attachment_id', string='Scan (optional)')

    @api.depends('document_id', 'requirement_id')
    def _compute_type(self):
        for wizard in self:
            doc_type = wizard.document_id.type_id or wizard.requirement_id.type_id
            owner = wizard.document_id.employee_id or wizard.document_id.vehicle_id or (
                wizard.requirement_id._owner() if wizard.requirement_id else wizard.requirement_id)
            wizard.type_id = doc_type
            wizard.owner_name = owner.sudo().name or wizard.document_id.company_id.name or ''
            wizard.is_new = not wizard.document_id
            wizard.has_class = doc_type.has_class
            wizard.has_expiry = doc_type.has_expiry

    @api.depends('document_id', 'requirement_id')
    def _compute_number_required(self):
        # A government export gives no number for some documents (Absher's
        # periodic inspection, insurance): a renewal of one needs none either.
        for wizard in self:
            if wizard.document_id:
                wizard.number_required = bool(wizard.document_id.number)
            else:
                wizard.number_required = wizard.requirement_id.type_id.code not in NUMBERLESS

    @api.model
    def _open_for(self, document):
        return {
            'type': 'ir.actions.act_window', 'name': _('Renew %s', document.name),
            'res_model': self._name, 'view_mode': 'form', 'target': 'new',
            'context': {'default_document_id': document.id, 'default_number': document.number,
                        'default_license_class': document.license_class},
        }

    @api.model
    def _open_for_requirement(self, requirement):
        if requirement.document_id:
            return self._open_for(requirement.document_id)
        if not requirement.type_id:
            # "Nationality not recorded": the answer is on the employee.
            return requirement.action_open_owner()
        return {
            'type': 'ir.actions.act_window', 'name': _('Record %s', requirement.name),
            'res_model': self._name, 'view_mode': 'form', 'target': 'new',
            'context': {'default_requirement_id': requirement.id},
        }

    def action_renew(self):
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group(OFFICER_GROUP)):
            raise UserError(_('Only HR renews a document.'))
        old = self.document_id
        req = self.requirement_id
        if old and old.state != 'confirmed':
            raise UserError(_('%s is no longer the current document.', old.name))
        if not old and not req.type_id:
            raise UserError(_('Choose the document to record.'))
        doc_type = self.type_id
        today = fields.Date.context_today(self)
        # The date comes from the card or the portal: a renewal without one renews nothing.
        if doc_type.has_expiry and not self.expiry_date:
            raise UserError(_('Fill in the new expiry date.'))
        if self.expiry_date and self.expiry_date <= today:
            raise UserError(_('%s has already passed: a renewal is valid after today.', self.expiry_date))
        if self.expiry_date and old.expiry_date and self.expiry_date <= old.expiry_date:
            raise UserError(_('The new expiry must be later than the current one (%s).', old.expiry_date))
        if self.number_required and not self.number:
            raise UserError(_('Fill in the document number.'))
        if old:
            owner_vals = {'vehicle_id': old.vehicle_id.id, 'employee_id': old.employee_id.id,
                          'company_id': old.company_id.id, 'registration_id': old.registration_id.id}
            owner_vals.update({f: old[f].id for f in ('facility_id',) if f in old._fields and old[f]})
        else:
            owner_vals = {req._owner_field(): req._owner().id}
        new = self.env['ksw.document'].create(dict(owner_vals, **{
            'type_id': doc_type.id, 'applies_to': doc_type.applies_to,
            'number': self.number, 'issue_date': self.issue_date, 'expiry_date': self.expiry_date,
            'license_class': self.license_class,
            'source': 'upload' if self.attachment_ids else 'manual',
            'attachment_ids': [(6, 0, self.attachment_ids.ids)],
        }))
        new.with_context(ksw_document_number_optional=not self.number_required).action_confirm()
        if new.state != 'confirmed':
            raise UserError(_('%s was not recorded as current: a newer one is already there.', new.name))
        if old:
            old.sudo().message_post(
                body=_('Renewed by %(u)s: %(n)s, valid to %(e)s.', u=self.env.user.name, n=new.name,
                       e=new.expiry_date or _('(no expiry)')),
                subtype_xmlid='mail.mt_note')
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'sticky': False,
                       'message': (_('%(n)s renewed, valid to %(e)s.', n=new.name,
                                     e=new.expiry_date or _('(no expiry)')) if old else
                                   _('%(n)s recorded, valid to %(e)s.', n=new.name,
                                     e=new.expiry_date or _('(no expiry)'))),
                       'next': {'type': 'ir.actions.act_window_close'}},
        }
