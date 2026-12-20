from odoo import fields, models


class KswTammOtpWizard(models.TransientModel):
    _name = 'ksw.tamm.otp.wizard'
    _description = 'TAMM Code'

    request_id = fields.Many2one('ksw.tamm.request', required=True, readonly=True)
    employee_id = fields.Many2one(related='request_id.employee_to_id')
    otp = fields.Char(string='Code', required=True, help='The code TAMM sent to the driver\'s mobile.')

    def action_confirm(self):
        self.request_id._tamm_confirm_code(self.otp)
        return {'type': 'ir.actions.act_window_close'}
