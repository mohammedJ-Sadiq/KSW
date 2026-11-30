from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    # Where BAS charges his pay: the site, department or vehicle group
    # (vou10.COST_CENTER3 on every salary and commission expense line).
    # Seeded from BAS once; Odoo is the master afterwards. HR-gated, like
    # every stored employee field (gotcha #32).
    x_work_cost_centre_id = fields.Many2one(
        'account.analytic.account', string='Work Cost Centre', copy=False,
        groups='hr.group_hr_user',
        help='Site, department or vehicle group his salary and commissions are '
             'charged to in the ledger (BAS COST_CENTER3). Change it when he moves site.')
    # Same field as KSW_water_delivery's, declared here too so the payroll
    # postings do not depend on water delivery.
    x_analytic_account_id = fields.Many2one(
        'account.analytic.account', string='Cost Centre', copy=False,
        groups='hr.group_hr_user',
        help='This employee\'s own cost centre (Employee Cost Centre plan). Water '
             'he delivers as a driver is tagged with it.')
