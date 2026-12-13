from odoo import fields, models


class KswClientMultiplierRefuseWizard(models.TransientModel):
    """The GM's reason, for a refusal, a return to the requester, or the
    review of a refusal."""
    _name = 'ksw.client.multiplier.refuse.wizard'
    _description = 'Refuse or Return a Multiplier Change'

    request_id = fields.Many2one('ksw.client.multiplier.request', required=True)
    mode = fields.Selection([('refuse', 'Refuse'), ('return', 'Return to Requester'),
                             ('review', 'Review Decision')],
                            default='refuse', required=True)
    reason = fields.Text(string='Reason', required=True)
    # What a review withdraws: a refusal, or an approval already in force.
    request_state = fields.Selection(related='request_id.state')
    old_multiplier = fields.Float(related='request_id.old_multiplier')
    new_multiplier = fields.Float(related='request_id.new_multiplier')
    effective_date = fields.Date(related='request_id.effective_date')

    def action_confirm(self):
        if self.mode == 'return':
            self.request_id._return(self.reason)
        elif self.mode == 'review':
            self.request_id._reopen(self.reason)
        else:
            self.request_id._refuse(self.reason)
        return {'type': 'ir.actions.act_window_close'}
