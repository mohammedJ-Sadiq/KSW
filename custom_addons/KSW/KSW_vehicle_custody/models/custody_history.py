from odoo import api, fields, models

# The documents a custody line can name (its `source` text).
DOCUMENT_MODELS = ('ksw.workshop.request', 'ksw.vehicle.custody.request')


class KswFleetVehicleCustody(models.Model):
    """The workshop request or handover form behind a custody line, opened
    from its number (user, 2026-12-29)."""
    _inherit = 'ksw.fleet.vehicle.custody'

    x_document_ref = fields.Reference(
        selection=[('ksw.workshop.request', 'Workshop Request'),
                   ('ksw.vehicle.custody.request', 'Vehicle Handover Form')],
        string='Linked Document', compute='_compute_x_document_ref')

    @api.depends_context('uid')
    @api.depends('source', 'vehicle_id')
    def _compute_x_document_ref(self):
        """Found by its number, on the same vehicle, so lines written before
        this field link too. Empty for a starting custodian or a driver list
        (no document), and for a user who may not open the document: he keeps
        the number as text instead of meeting an access error."""
        names = [name for name in set(self.mapped('source')) if name]
        found = {}
        for model in DOCUMENT_MODELS if names else ():
            documents = self.env[model].sudo().search([
                ('name', 'in', names), ('vehicle_id', 'in', self.vehicle_id.ids)])
            readable = set(self.env[model].browse(documents.ids)._filtered_access('read').ids)
            for document in documents:
                if document.id in readable:
                    found[document.name, document.vehicle_id.id] = '%s,%s' % (model, document.id)
        for line in self:
            line.x_document_ref = found.get((line.source, line.vehicle_id.id), False)
