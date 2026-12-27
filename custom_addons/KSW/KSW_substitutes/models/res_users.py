from odoo import models


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _ksw_signs_for_ids(self):
        """A document that already names the absent approver (a helpdesk ticket
        waiting for him) can be signed by whoever stands in for him now."""
        ids = set(super()._ksw_signs_for_ids())
        lines = self.env['ksw.substitution.line'].sudo().search([
            ('substitute_id', '=', self.id), ('substitution_id.state', '=', 'active'),
            ('duty_id.kind', 'in', ('gm', 'manager'))])
        ids.update(lines.substitution_id.user_id.ids)
        return sorted(ids)
