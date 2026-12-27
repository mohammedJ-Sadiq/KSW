from markupsafe import Markup

from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field


class KswDeductionCancelWizard(models.TransientModel):
    """Cancelling a running deduction ends a debt: it says why, on the record
    (exploit probe, Dec 2026: an active penalty could be cancelled silently)."""
    _name = 'ksw.deduction.cancel.wizard'
    _description = 'Cancel a Running Deduction'

    deduction_id = fields.Many2one('ksw.deduction', required=True, readonly=True)
    reason = fields.Text(string='Reason', required=True)

    def action_confirm(self):
        self.ensure_one()
        if not (self.reason or '').strip():
            raise at_field(UserError(_('Write why this deduction is cancelled.')), self, 'reason')
        deduction = self.deduction_id
        deduction.with_context(ksw_cancel_reason=self.reason).action_cancel()
        deduction.sudo().message_post(
            body=Markup('<strong>%s</strong><br/>%s') % (_('Cancelled. Reason:'), self.reason),
            subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window_close'}
