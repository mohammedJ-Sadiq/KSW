from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.ksw_document import OFFICER_GROUP


class KswDocumentRenewWizard(models.TransientModel):
    """Record a renewal from the expired (or expiring) document itself: the
    owner and the type are known, HR types what changed. The renewal is
    confirmed at once (HR is the one who confirms) and replaces the old."""
    _name = 'ksw.document.renew.wizard'
    _description = 'Renew a Document'

    document_id = fields.Many2one('ksw.document', string='Current Document', required=True, readonly=True,
                                  ondelete='cascade')
    type_id = fields.Many2one(related='document_id.type_id')
    has_class = fields.Boolean(related='document_id.has_class')
    old_number = fields.Char(related='document_id.number', string='Current Number')
    old_expiry = fields.Date(related='document_id.expiry_date', string='Current Expiry')
    number_required = fields.Boolean(compute='_compute_number_required')
    number = fields.Char(string='Number')
    issue_date = fields.Date(string='Issue Date')
    expiry_date = fields.Date(string='New Expiry Date')
    license_class = fields.Char(string='Class')
    attachment_ids = fields.Many2many('ir.attachment', 'ksw_document_renew_attachment_rel', 'wizard_id',
                                      'attachment_id', string='Scan (optional)')

    @api.depends('document_id')
    def _compute_number_required(self):
        # A government export gives no number for some documents (Absher's
        # periodic inspection): a renewal of one needs none either.
        for wizard in self:
            wizard.number_required = bool(wizard.document_id.number)

    @api.model
    def _open_for(self, document):
        return {
            'type': 'ir.actions.act_window', 'name': _('Renew %s', document.name),
            'res_model': self._name, 'view_mode': 'form', 'target': 'new',
            'context': {'default_document_id': document.id, 'default_number': document.number,
                        'default_license_class': document.license_class},
        }

    def action_renew(self):
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group(OFFICER_GROUP)):
            raise UserError(_('Only HR renews a document.'))
        old = self.document_id
        if old.state != 'confirmed':
            raise UserError(_('%s is no longer the current document.', old.name))
        today = fields.Date.context_today(self)
        # The date comes from the card or the portal: a renewal without one renews nothing.
        if old.type_id.has_expiry and not self.expiry_date:
            raise UserError(_('Fill in the new expiry date.'))
        if self.expiry_date and self.expiry_date <= today:
            raise UserError(_('%s has already passed: a renewal is valid after today.', self.expiry_date))
        if self.expiry_date and old.expiry_date and self.expiry_date <= old.expiry_date:
            raise UserError(_('The new expiry must be later than the current one (%s).', old.expiry_date))
        if self.number_required and not self.number:
            raise UserError(_('Fill in the document number.'))
        new = self.env['ksw.document'].create({
            'type_id': old.type_id.id, 'applies_to': old.applies_to,
            'vehicle_id': old.vehicle_id.id, 'employee_id': old.employee_id.id,
            'company_id': old.company_id.id, 'registration_id': old.registration_id.id,
            'number': self.number, 'issue_date': self.issue_date, 'expiry_date': self.expiry_date,
            'license_class': self.license_class,
            'source': 'upload' if self.attachment_ids else 'manual',
            'attachment_ids': [(6, 0, self.attachment_ids.ids)],
        })
        new.with_context(ksw_document_number_optional=not self.number_required).action_confirm()
        if new.state != 'confirmed':
            raise UserError(_('%s was not recorded as current: a newer one is already there.', new.name))
        old.sudo().message_post(
            body=_('Renewed by %(u)s: %(n)s, valid to %(e)s.', u=self.env.user.name, n=new.name,
                   e=new.expiry_date or _('(no expiry)')),
            subtype_xmlid='mail.mt_note')
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'sticky': False,
                       'message': _('%(n)s renewed, valid to %(e)s.', n=new.name,
                                    e=new.expiry_date or _('(no expiry)')),
                       'next': {'type': 'ir.actions.act_window_close'}},
        }
