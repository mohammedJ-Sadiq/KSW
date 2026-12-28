"""A single punch whose missing time is all excused is "Late/early excused",
not a missing punch waiting for a decision (Dec 2026).

SQL, not a recompute: the stored deduction depends on the status, and a
recompute would restamp the daily rate of paid months with today's wage. The
deduction of these days is already 0 (no minutes left)."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE hr_attendance
           SET x_day_status = 'excused', x_is_exception = false, x_is_missing_held = false
         WHERE x_day_status = 'missing'
           AND x_is_covered
           AND COALESCE(x_net_late_minutes, 0) <= 0
           AND COALESCE(x_net_early_leave_minutes, 0) <= 0
           AND (COALESCE(x_late_minutes, 0) <> 0 OR COALESCE(x_early_leave_minutes, 0) <> 0)
    """)
    _logger.info('Missing punches fully excused, now shown as excused: %s', cr.rowcount)
