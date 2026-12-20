"""Settlement cash boxes (Dec 2026).

Paying a settlement in cash offered every till, branch ones included. Only
the main till (1201010001) and Ahmed Al-Eid's custody (1201010002) pay
settlements: their journals are opened if missing (named as BAS's import
names them) and marked Pays Leave Settlements (hooks.build_settlement_cash_boxes).
"""
from odoo import SUPERUSER_ID, api

from odoo.addons.KSW_payroll_ledger.hooks import build_settlement_cash_boxes


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for company in env['res.company'].search([]):
        build_settlement_cash_boxes(env, company)
