from odoo import fields, models


class KswWorkshopCloseWizard(models.TransientModel):
    """Close: No Work Needed (Dec 2026). The manager's outcome for a request
    that needs no repair: a duplicate, work already done, no fault found."""
    _name = 'ksw.workshop.close.wizard'
    _description = 'Close Workshop Request: No Work Needed'

    request_id = fields.Many2one('ksw.workshop.request', required=True, ondelete='cascade')
    reason = fields.Selection([
        ('duplicate', 'Duplicate request'),
        ('already_done', 'Work already done'),
        ('no_fault', 'No fault found'),
        ('other', 'Other'),
    ], string='Why', required=True, default='duplicate')
    note = fields.Text(string='Note to the Requester')

    def action_confirm(self):
        self.ensure_one()
        # action_close_no_work keeps every check (manager, state, reason).
        self.request_id.action_close_no_work(self.reason, self.note)
        return {'type': 'ir.actions.act_window_close'}
