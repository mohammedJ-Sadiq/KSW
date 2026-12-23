"""The facility as the register's fourth owner.

A facility document also carries the facility's company and registration:
the register's confirmation, alerts and per-registration grouping already
work on those, and a licence is issued to the registration the facility
operates under. Documents are grouped per facility on top of that, so one
well's permit never replaces another's."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

OWNERS = {'vehicle': 'vehicle_id', 'employee': 'employee_id', 'company': 'company_id',
          'facility': 'facility_id'}


class KswDocumentType(models.Model):
    _inherit = 'ksw.document.type'

    applies_to = fields.Selection(selection_add=[('facility', 'Facility')], ondelete={'facility': 'cascade'})
    required_for = fields.Selection(selection_add=[('facilities', 'Every facility of its kind')],
                                    ondelete={'facilities': 'set default'})
    x_facility_kind = fields.Selection('_facility_kinds', string='Facility Kind',
                                       help='The kind of facility that must hold it. Empty: any facility.')

    _KSW_REQUIREMENT_FIELDS = {'required_for', 'applies_to', 'alert_days', 'has_expiry', 'active', 'x_facility_kind'}

    @api.model
    def _ksw_required_for_by_owner(self):
        return dict(super()._ksw_required_for_by_owner(), facility=['none', 'facilities'])

    @api.model
    def _facility_kinds(self):
        return self.env['ksw.facility']._fields['kind'].selection


class KswDocument(models.Model):
    _inherit = 'ksw.document'

    applies_to = fields.Selection(selection_add=[('facility', 'Facility')], ondelete={'facility': 'cascade'})
    facility_id = fields.Many2one('ksw.facility', string='Facility', index=True, ondelete='cascade')

    @api.depends('facility_id')
    def _compute_name(self):
        super()._compute_name()
        for doc in self.filtered('facility_id'):
            doc.name = ' – '.join(p for p in (doc.type_id.name, doc.number, doc.facility_id.display_name) if p)

    @api.onchange('facility_id')
    def _onchange_facility_id(self):
        if self.facility_id:
            self.update(self._ksw_facility_owner_vals(self.facility_id))

    @api.model
    def _ksw_facility_owner_vals(self, facility):
        reg = facility.registration_id or self.env['ksw.company.registration'].sudo().search(
            [('company_id', '=', facility.company_id.id), ('kind', '=', 'main')], limit=1)
        return {'company_id': facility.company_id.id, 'registration_id': reg.id}

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('facility_id'):
                facility = self.env['ksw.facility'].browse(vals['facility_id'])
                vals.setdefault('applies_to', 'facility')
                for key, value in self._ksw_facility_owner_vals(facility).items():
                    vals.setdefault(key, value)
        return super().create(vals_list)

    def write(self, vals):
        if 'facility_id' in vals and not self.env.su and self.filtered(lambda d: d.state != 'draft'):
            raise UserError(_('A confirmed document is not edited: upload the renewed one, which '
                              'replaces it when confirmed.'))
        return super().write(vals)

    @api.constrains('applies_to', 'vehicle_id', 'employee_id', 'company_id', 'facility_id', 'type_id', 'state')
    def _check_owner(self):
        for doc in self:
            # A facility's licence carries its company too (see the module docstring).
            allowed = {OWNERS[doc.applies_to]} | ({'company_id'} if doc.applies_to == 'facility' else set())
            if any(doc[f] for f in set(OWNERS.values()) - allowed):
                raise ValidationError(_('A document belongs to one owner.'))
            if not doc[OWNERS[doc.applies_to]] and not (doc.state == 'draft' and doc.batch_id):
                raise ValidationError(_('Choose whose document %s is.', doc.type_id.name or ''))
            if doc.type_id and doc.type_id.applies_to != doc.applies_to:
                raise ValidationError(_('%s is not a document of this kind of owner.', doc.type_id.name))

    def _owner_documents(self):
        return super()._owner_documents().filtered(lambda d: d.facility_id == self.facility_id)

    def _owner_active(self):
        return super()._owner_active() and (not self.facility_id or self.facility_id.active)
