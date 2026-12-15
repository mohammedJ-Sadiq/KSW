"""GOSI subscription replaces the empty nationality (Dec 2026).

HR left a Saudi's nationality empty when he had no GOSI subscription, so the
GOSI rule would not deduct. Now: every employee without a nationality keeps
no deduction through GOSI Subscribed = False (payroll unchanged), and where the
Iqama / National ID shows a Saudi (a National ID starts with 1, an Iqama with
2) the nationality is set to Saudi Arabia. The rest stay on HR's
"Missing Nationality" filter."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    saudi = env.ref('base.sa', raise_if_not_found=False)
    Employee = env['hr.employee'].with_context(active_test=False, tracking_disable=True)
    blank = Employee.search([('country_id', '=', False)])
    blank.write({'x_gosi_subscribed': False})
    by_id = blank.filtered(lambda e: (e.ssnid or '').strip().startswith('1'))
    if saudi:
        for emp in by_id:
            emp.write({'country_id': saudi.id})
    _logger.info('GOSI: %s employees without a nationality set to not subscribed; %s of them set to Saudi '
                 'from their National ID: %s', len(blank), len(by_id), by_id.mapped('name'))
