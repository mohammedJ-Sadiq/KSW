"""Missing punches are held, not deducted (Dec 2026).

Single-punch days already on a paid payslip, or older than last month,
keep their deduction: record that as their decision. The others are held: recompute their deduction
(to 0) so the next payslip does not charge them until an Attendance
Administrator corrects the times or deducts them as recorded. end-migrate:
the decision field belongs to KSW_attendance_leave and the paid-month lock
to this module (gotcha #45)."""
import logging

from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Att = env['hr.attendance'].with_context(ksw_attendance_system=True)
    if 'x_missing_decision' not in Att._fields:
        return
    # Only the payroll horizon is held: last month (whose payslips may still
    # run) and this one. Older days are history no payroll will run on again
    # (KSWCO: 7,933 open single punches, 178 since November).
    today = fields.Date.context_today(Att)
    horizon = (today.replace(day=1) - relativedelta(months=1))
    rows = Att.search([('x_day_status', '=', 'missing'), ('x_missing_decision', '=', False)])
    history = rows.filtered(lambda a: a.check_in.date() < horizon or a._ksw_locked_reason())
    held = rows - history
    if history:
        # SQL, not write(): the decision field is a dependency of the stored
        # deduction, and history keeps the figure it was charged with.
        cr.execute("UPDATE hr_attendance SET x_missing_decision = 'deduct', x_is_missing_held = false "
                   "WHERE id IN %s", (tuple(history.ids),))
        history.invalidate_recordset(['x_missing_decision', 'x_is_missing_held'])
    held._recompute_deductions()
    _logger.info('Missing punches: %s kept as recorded (paid or before %s), %s now held',
                 len(history), horizon, len(held))
