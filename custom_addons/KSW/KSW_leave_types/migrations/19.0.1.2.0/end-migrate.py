"""Count weekends on every leave type, like annual leave (Dec 2026).

end-migrate, not post: the Fingerprint Correction type and several duration
computes belong to modules loaded after this one (gotcha #45).

1. The new column was filled with its default (True) on every type; untick
   Fingerprint Correction, which covers specific days worked.
2. Re-stamp the stored duration of live requests that skipped Fridays.
   Annual / Unpaid / Extension / attendance-issue types are outside
   _calendar_day_leaves() and are never touched (an annual recompute would
   restamp today's balance, gotcha #33). EOS requests are skipped too: the
   settlement reads number_of_days (KSW_payroll exclude_days) and those
   payouts are already made.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    fingerprint = env.ref(
        'KSW_attendance_sheet.leave_type_fingerprint_correction',
        raise_if_not_found=False)
    if fingerprint:
        fingerprint.x_counts_calendar_days = False

    Leave = env['hr.leave'].with_context(active_test=False)
    leaves = Leave.search([('state', 'not in', ('refuse', 'cancel'))])
    targets = leaves._calendar_day_leaves()
    if 'x_is_eos_leave' in Leave._fields:
        targets = targets.filtered(lambda l: not l.x_is_eos_leave)
    stale = targets.filtered(
        lambda l: l.number_of_days != Leave._calendar_days_of(l)[0])
    if not stale:
        _logger.info('Calendar-day leave durations: nothing to repair.')
        return

    before = {l.id: l.number_of_days for l in stale}
    for fname in ('number_of_days', 'number_of_hours'):
        env.add_to_compute(Leave._fields[fname], stale)
    stale.flush_recordset()
    for leave in stale:
        _logger.info(
            'Leave %s (%s, %s → %s): %s → %s days', leave.id,
            leave.holiday_status_id.name, leave.request_date_from,
            leave.request_date_to, before[leave.id], leave.number_of_days)
    _logger.info('Calendar-day leave durations: %s requests re-stamped.',
                 len(stale))
