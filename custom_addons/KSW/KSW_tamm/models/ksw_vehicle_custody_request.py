from odoo import _, fields, models


class KswVehicleCustodyRequest(models.Model):
    _inherit = 'ksw.vehicle.custody.request'

    def _compute_tamm_auto(self):
        enabled = self.env['ksw.tamm.request']._tamm_enabled()
        for form in self:
            form.x_tamm_auto = enabled


class KswTammRequest(models.Model):
    _inherit = 'ksw.tamm.request'

    def _tamm_done(self, message):
        """A TAMM update finished: the handover form it came from records
        TAMM as updated (HR's to-do then waits for logisti.sa only)."""
        res = super()._tamm_done(message)
        Form = self.env['ksw.vehicle.custody.request'].sudo()
        for req in self:
            forms = Form.search([('name', '=', req.source), ('gov_update_required', '=', True),
                                 ('tamm_done', '=', False)]) if req.source else Form
            if forms:
                forms.write({'tamm_done': True, 'tamm_by_id': self.env.user.id, 'tamm_date': fields.Datetime.now()})
                forms.message_post(body=_('TAMM updated through %s.', req.name), subtype_xmlid='mail.mt_note')
                forms._sync_activities()
        return res
