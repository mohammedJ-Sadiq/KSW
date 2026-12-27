from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    x_substitute_level = fields.Selection(
        [('block', 'Required: the manager cannot approve without one'),
         ('warn', 'Shown, not required'),
         ('off', 'Not asked')],
        string='Substitute for an Only Approver', default='block', required=True,
        help='What a time off request does when the employee is the only one who can do an approval step.')
    x_substitute_min_days = fields.Integer(
        string='Ask for Leaves of at Least (Days)', default=3, required=True,
        help='Shorter leaves do not ask: the steps wait for the approver.')


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    x_substitute_level = fields.Selection(related='company_id.x_substitute_level', readonly=False, required=True)
    x_substitute_min_days = fields.Integer(related='company_id.x_substitute_min_days', readonly=False)
