"""Rest days between the end of a leave and the confirmed return said "Rest day
(paid)" although no payslip pays them (Dec 2026). Labels only: no figure moves."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    leaves = env['hr.leave'].search([
        ('state', '=', 'validate'), ('x_return_state', '=', 'hr_confirmed'), ('x_return_date', '!=', False)])
    Attendance = env['hr.attendance']
    for employee, end, back in leaves._ksw_days_before_return():
        if end < back:
            Attendance._ksw_refresh_rest_days(employee, end, back)
    env.flush_all()
    _logger.info('Rest days before a return, not paid: %d',
                 Attendance.search_count([('x_day_status', '=', 'rest_unpaid')]))
