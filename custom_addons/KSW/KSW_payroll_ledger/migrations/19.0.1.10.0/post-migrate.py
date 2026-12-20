"""Settlements payable, and partial payment (Nov 30 2026).

Opens Kawther's 2107010010 and Hayat's 2107010011 «تصفيات مستحقة للعاملين»
and names them on the entities (hooks.build_settlement_payables). New
settlements are credited there from now on.

Settlements already booked stay on the salaries payable they were credited
to, and are paid out of it: the account is stamped on each one, read off its
own entry, so changing the configuration never moves an old payment.
"""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.KSW_payroll_ledger.hooks import build_settlement_payables

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for company in env['res.company'].search([]):
        build_settlement_payables(env, company)
    payables = env['ksw.payroll.entity'].with_context(active_test=False).search([]).payable_account_id
    slips = env['hr.payslip'].search([('x_ledger_settlement', '=', True), ('x_ledger_move_id', '!=', False),
                                      ('x_ledger_payable_account_id', '=', False)])
    stamped = 0
    for slip in slips:
        line = slip.x_ledger_move_id.line_ids.filtered(
            lambda l: l.account_id in payables and l.credit and l.x_employee_id == slip.employee_id)[:1]
        if line:
            slip.x_ledger_payable_account_id = line.account_id
            stamped += 1
    _logger.info('KSW_payroll_ledger 19.0.1.10.0: %d of %d booked settlements stamped with their payable',
                 stamped, len(slips))
