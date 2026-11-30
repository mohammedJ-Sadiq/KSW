import re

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

    # His «مديونية» account in BAS (1207…): what he owes the company outside
    # payroll (accidents, shortages). The default for the unpaid part of a
    # partly paid settlement.
    x_debt_account_id = fields.Many2one(
        'account.account', string='Debt Account (مديونية)', copy=False,
        groups='hr.group_hr_user',
        help="His own «مديونية» account (1207…). Empty: found by his employee no. at the end "
             "of the account's name, as BAS names them («مديونية مرسي الحاجي اسماعيل1508»).")

    def _ksw_debt_account(self):
        """His «مديونية» account: the one set on him, else BAS's own naming."""
        self.ensure_one()
        employee = self.sudo()
        if employee.x_debt_account_id:
            return employee.x_debt_account_id
        Account = self.env['account.account'].sudo()
        number = (getattr(employee, 'x_employee_no', '') or '').strip()
        if not number:
            return Account
        found = Account.search([('code', '=like', '1207%'), ('name', 'ilike', 'مديونية'),
                                ('name', 'ilike', number)])
        found = found.filtered(lambda a: (re.search(r'(\d+)\s*$', a.name or '') or [None, None])[1] == number)
        return found if len(found) == 1 else Account
