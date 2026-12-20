from odoo import fields, models


class KswLeaveReturnPrompt(models.TransientModel):
    """The return dialog also offers Extend Vacation: the employee who has
    not come back may have asked for more time."""
    _inherit = 'ksw.leave.return.prompt'

    can_extend = fields.Boolean(related='leave_id.x_can_extend')

    def action_extend_vacation(self):
        self.ensure_one()
        return self.leave_id.action_extend_vacation()
