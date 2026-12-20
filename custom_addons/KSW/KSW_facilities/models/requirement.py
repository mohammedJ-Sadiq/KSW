from odoo import api, fields, models


class KswDocumentRequirement(models.Model):
    """A facility's licences are Renewals rows like a vehicle's papers
    (KSW_documents 19.0.2.0.0, Dec 2026)."""
    _inherit = 'ksw.document.requirement'

    owner_type = fields.Selection(selection_add=[('facility', 'Facility')], ondelete={'facility': 'cascade'})
    facility_id = fields.Many2one('ksw.facility', string='Facility', readonly=True, index=True,
                                  ondelete='cascade')

    @api.model
    def _ksw_owner_specs(self):
        return super()._ksw_owner_specs() + [('facility', 'facility_id', 'ksw.facility')]


class KswFacility(models.Model):
    _inherit = 'ksw.facility'

    x_requirement_ids = fields.One2many('ksw.document.requirement', 'facility_id', string='Required Licences')

    @api.model_create_multi
    def create(self, vals_list):
        facilities = super().create(vals_list)
        self.env['ksw.document.requirement']._ksw_sync(facility_id=facilities)
        return facilities

    def write(self, vals):
        res = super().write(vals)
        if {'kind', 'active', 'department_id'} & set(vals):
            self.env['ksw.document.requirement']._ksw_sync(facility_id=self)
        return res
