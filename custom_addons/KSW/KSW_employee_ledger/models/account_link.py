from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError

CONFIRMERS = ('account.group_account_manager', 'KSW_annual_leave.group_annual_leave_acc', 'base.group_system')


class KswPersonalAccountLink(models.Model):
    """Which «مديونية» / «أمانات» accounts are an employee's, for Accounting
    to confirm. A view over the employees: the account fields on hr.employee
    are HR-only (a stored employee field readable by non-HR users breaks
    their own forms, pitfall #32), and the accountants confirming are not
    always HR users. Saving writes the employee through a checked sudo."""
    _name = 'ksw.personal.account.link'
    _description = 'Personal Account Link'
    _auto = False
    _order = 'confirmed, name'

    employee_id = fields.Many2one('hr.employee', readonly=True)
    name = fields.Char(string='Employee', readonly=True)
    employee_no = fields.Char(string='Emp. No', readonly=True)
    debt_account_id = fields.Many2one('account.account', string='«مديونية» Account',
                                      domain=[('code', '=like', '1207010%')])
    amanat_account_id = fields.Many2one('account.account', string='«أمانات» Account',
                                        domain=[('code', '=like', '2110010%')])
    confirmed = fields.Boolean(readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT e.id, e.id AS employee_id, e.name, e.x_employee_no AS employee_no,
                       e.x_debt_account_id AS debt_account_id, e.x_amanat_account_id AS amanat_account_id,
                       COALESCE(e.x_personal_accounts_confirmed, false) AS confirmed
                  FROM hr_employee e
                 WHERE e.x_debt_account_id IS NOT NULL OR e.x_amanat_account_id IS NOT NULL)""")

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        # A view over hr_employee: pending employee writes must reach the table first.
        self.env['hr.employee'].flush_model(['name', 'x_employee_no', 'x_debt_account_id', 'x_amanat_account_id',
                                             'x_personal_accounts_confirmed'])
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)

    def _check_confirmer(self):
        if not (self.env.su or any(self.env.user.has_group(g) for g in CONFIRMERS)):
            raise UserError(_('Only Accounting confirms which accounts are an employee\'s.'))

    def write(self, vals):
        self._check_confirmer()
        changes = {}
        if 'debt_account_id' in vals:
            changes['x_debt_account_id'] = vals['debt_account_id']
        if 'amanat_account_id' in vals:
            changes['x_amanat_account_id'] = vals['amanat_account_id']
        if changes:
            self.employee_id.sudo().write(changes)   # a change by hand confirms the link
        self.invalidate_recordset()
        return True

    def action_confirm(self):
        self._check_confirmer()
        self.employee_id.sudo().write({'x_personal_accounts_confirmed': True})
        self.invalidate_recordset()
        return True
