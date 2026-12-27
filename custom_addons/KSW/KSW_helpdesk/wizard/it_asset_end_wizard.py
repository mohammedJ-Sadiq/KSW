from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field

from ..models.it_asset import END_METHODS


class ItAssetEndWizard(models.TransientModel):
    """Lost / stolen, or retired: always with how and why (ServiceNow's
    disposal substates), so the register explains every asset it no longer has."""
    _name = 'it.asset.end.wizard'
    _description = 'End of an IT Asset'

    asset_id = fields.Many2one('it.asset', required=True, readonly=True)
    mode = fields.Selection([('lost', 'Lost or Stolen'), ('retire', 'Retire')], required=True, readonly=True)
    lost_method = fields.Selection([m for m in END_METHODS if m[0] in ('lost', 'stolen')], string='What Happened',
                                   default='lost')
    method = fields.Selection([m for m in END_METHODS if m[0] not in ('lost', 'stolen')], string='How',
                              default='scrapped')
    date = fields.Date(string='On', required=True, default=fields.Date.context_today)
    reason = fields.Text(string='Why', required=True)
    holder_id = fields.Many2one(related='asset_id.employee_id', string='Held By')

    def action_confirm(self):
        self.ensure_one()
        if not (self.reason or '').strip():
            raise at_field(UserError(_('Say why: the register keeps it.')), self, 'reason')
        if self.mode == 'lost':
            if not self.lost_method:
                raise at_field(UserError(_('Say whether it was lost or stolen.')), self, 'lost_method')
            self.asset_id._do_lost(self.lost_method, self.reason, self.date)
        else:
            if not self.method:
                raise at_field(UserError(_('Choose how the asset was disposed of.')), self, 'method')
            self.asset_id._do_retire(self.method, self.reason, self.date)
        return {'type': 'ir.actions.act_window_close'}
