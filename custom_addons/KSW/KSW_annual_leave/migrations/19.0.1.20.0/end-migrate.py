"""Balance when requested, and the accrual before a vacation starts (Dec 2026).

Leave 5436 read "balance when requested 48.19" for a 24.62 balance: the
panel added the request back on top of a balance KSWCO's Odoo had not yet
reduced (an approved vacation counts as taken there only once it starts),
and the accrual already took off unpaid days still weeks away.

1. ``x_balance_snapshot`` where the figure is known exactly: a request split
   into annual + unpaid was split at its whole balance (the annual portion);
   a full clearance consumed its whole balance (``x_clearance_balance``).
   Every other request keeps reading the balance available to it.
2. The accrual of employees whose unpaid days have not all passed, again
   (KSW_unpaid_leave counts them only as they pass): end-migrate, because
   that override loads after this module (CLAUDE.md gotcha #45).
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # SQL: a value-only backfill, none of hr.leave.write()'s chain logic.
    cr.execute("""
        UPDATE hr_leave l SET x_balance_snapshot = CASE
               WHEN l.x_excess_days_accepted AND l.x_annual_portion_days > 0
                    THEN l.x_annual_portion_days
               ELSE l.x_clearance_balance END
          FROM hr_leave_type t
         WHERE t.id = l.holiday_status_id AND t.is_annual_leave
           AND COALESCE(l.x_balance_snapshot, 0) = 0
           AND ((l.x_excess_days_accepted AND l.x_annual_portion_days > 0)
                OR (l.x_is_full_clearance AND l.x_clearance_balance > 0))
    """)
    _logger.info('Balance when requested kept on %s split or cleared requests.',
                 cr.rowcount)
    env.invalidate_all()
    Leave = env['hr.leave'].with_context(active_test=False)

    today = env.cr.now().date()
    unpaid = [('state', '=', 'validate'), ('request_date_to', '>=', today)]
    if 'is_unpaid_leave' in env['hr.leave.type']._fields:
        employees = Leave.search(unpaid + ['|',
            ('holiday_status_id.is_unpaid_leave', '=', True),
            '&', ('holiday_status_id.is_annual_leave', '=', True),
            ('x_unpaid_portion_days', '>', 0)]).employee_id
        env['ksw.annual.leave']._refresh_accrual_for_employees(employees.ids)
        _logger.info('Accrual refreshed for %s employees with unpaid days ahead.',
                     len(employees))
