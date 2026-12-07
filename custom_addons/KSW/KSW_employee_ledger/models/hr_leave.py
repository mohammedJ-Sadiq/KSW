import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class HrLeave(models.Model):
    """The employee's personal accounts on his leave request, read from BAS
    the moment Accounting has it (and again on Refresh Commissions), so the
    clearance is decided on today's balances (user, 2026-12-06)."""
    _inherit = 'hr.leave'

    x_debt_balance = fields.Float(string='«مديونية» Balance', compute='_compute_personal_balances',
                                  compute_sudo=True)
    x_amanat_balance = fields.Float(string='«أمانات» Balance', compute='_compute_personal_balances',
                                    compute_sudo=True)
    x_personal_synced = fields.Datetime(string='Personal Accounts Read On', compute='_compute_personal_balances',
                                        compute_sudo=True)
    x_has_personal_accounts = fields.Boolean(compute='_compute_personal_balances', compute_sudo=True)
    x_personal_accounts_confirmed = fields.Boolean(compute='_compute_personal_balances', compute_sudo=True)

    @api.depends('employee_id')
    def _compute_personal_balances(self):
        for leave in self:
            employee = leave.employee_id.sudo()
            leave.x_debt_balance = employee.x_debt_balance if employee else 0.0
            leave.x_amanat_balance = employee.x_amanat_balance if employee else 0.0
            leave.x_personal_synced = employee.x_personal_synced if employee else False
            leave.x_has_personal_accounts = bool(employee and any(employee._ksw_personal_accounts()))
            leave.x_personal_accounts_confirmed = bool(employee and employee.x_personal_accounts_confirmed)

    def _ksw_refresh_personal_accounts(self):
        for leave in self.sudo().filtered('employee_id'):
            try:
                leave.employee_id.action_refresh_personal_accounts()
            except UserError as error:
                _logger.warning('Personal accounts not refreshed for %s: %s', leave.employee_id.name, error)
                leave.message_post(body=_('The personal accounts could not be read from BAS: %s', error),
                                   subtype_xmlid='mail.mt_note')
        self.invalidate_recordset(['x_debt_balance', 'x_amanat_balance', 'x_personal_synced'])

    def _latch_commission_entries(self):
        # Accounting's step (first arrival, or Refresh Commissions): read the
        # personal accounts from BAS at the same moment.
        res = super()._latch_commission_entries()
        self._ksw_refresh_personal_accounts()
        return res

    def action_refresh_personal_accounts(self):
        self.ensure_one()
        self._ksw_refresh_personal_accounts()
        return True
