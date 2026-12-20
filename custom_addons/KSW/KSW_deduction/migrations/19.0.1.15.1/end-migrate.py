"""Re-run of 19.0.1.15.0: a 0.00 pending row now counts as nothing owed
(KSWCO LO00066 / LO00068 stayed Active on one). Idempotent.

Complete the deductions a commission settlement left Active.

``ksw.pay.run.line._apply_loan_offset`` (KSW_commissions) marked installments
paid but never completed the deduction, unlike payslips and manual payments.
KSWCO had 61 Active deductions with every installment paid (PE00289, Dec
2026). end-migrate: the commission route's module loads after this one.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    active = env['ksw.deduction'].search([('state', '=', 'active')])
    active._complete_if_fully_paid()
    done = active.filtered(lambda d: d.state == 'completed')
    _logger.info('Completed %s fully-paid deductions: %s',
                 len(done), ', '.join(done.mapped('name')))
