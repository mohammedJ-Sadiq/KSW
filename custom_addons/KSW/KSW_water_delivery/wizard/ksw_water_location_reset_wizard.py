from odoo import fields, models


class KswWaterLocationResetWizard(models.TransientModel):
    """Why a client's location is reset. Kept on the request that set it, so
    a client approved on a date and now unlocated can be traced back."""
    _name = 'ksw.water.location.reset.wizard'
    _description = 'Reset Client Location'

    partner_ids = fields.Many2many('res.partner', string='Clients', readonly=True)
    reason = fields.Char(required=True, help='Why the location is wrong, e.g. "pinned at the main gate, the tanks are at gate 3".')

    def action_confirm(self):
        self.ensure_one()
        self.partner_ids._water_reset_location(self.reason)
        return {'type': 'ir.actions.act_window_close'}
