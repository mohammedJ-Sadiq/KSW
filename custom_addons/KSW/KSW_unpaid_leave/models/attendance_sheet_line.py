from odoo import _, fields, models
from odoo.exceptions import UserError


class KswAttendanceSheetLineLeave(models.Model):
    _inherit = 'ksw.attendance.sheet.line'

    x_settled_leave_id = fields.Many2one(
        'hr.leave', string='Settled by Vacation',
        ondelete='set null', readonly=True, copy=False, index=True,
        help='The annual vacation that marked this day absent when it was '
             'approved at GM final. Released automatically if the vacation '
             'is refused, returned, cancelled or reset.',
    )
    x_lock_only = fields.Boolean(
        string='Locked Without Owning', readonly=True, copy=False,
        help='Locked by a vacation on its own dates although the day was '
             'already absent: releasing the lock must not flip it to present.',
    )
    x_leave_id = fields.Many2one(
        'hr.leave', string='Linked Leave',
        ondelete='set null', readonly=True, copy=False,
        help='When set, this day is locked by an approved leave '
             'and cannot be toggled by the supervisor.',
    )

    def _filter_derivable_off_days(self):
        """A day locked by an approved leave is owned by that leave.

        The weekly-rest-day derivation must leave it alone — write()
        below refuses the change anyway, so without this the whole
        recompute (and the 'Mark All Absent' action that triggers it)
        would abort with a UserError.
        """
        return super()._filter_derivable_off_days().filtered(
            lambda l: not l.x_leave_id)

    def write(self, vals):
        if 'is_attended' in vals:
            # Only a write that would actually CHANGE a locked day is an
            # attempt to take it back from the leave. Re-asserting the value
            # the leave already put there is a no-op and must go through:
            # 'Mark All Absent' writes False over every workday of the month,
            # locked days included, and refusing that aborted the whole
            # action — leaving the supervisor no way to mark the rest of the
            # month absent when a vacation covers part of it.
            wanted = bool(vals['is_attended'])
            # A system write taking a locked day to ABSENT agrees with the
            # lock (applying the leave to a rest day it left paid), so it
            # goes through; only giving a leave's day back is refused.
            if not wanted and self.env.context.get('ksw_system_write'):
                return super().write(vals)
            locked_by_leave = self.filtered(
                lambda l: l.x_leave_id and l.is_attended != wanted)
            if locked_by_leave:
                # sudo: a supervisor may not read his staff's leaves, and
                # the explanation must reach him, not an AccessError.
                leaves = locked_by_leave.sudo().x_leave_id
                raise UserError(_(
                    'Cannot modify attendance for days locked by an '
                    'approved leave (%(leaves)s): %(days)s. These days '
                    'are settled by the leave.',
                    leaves=', '.join(
                        '%s %s → %s' % (l.holiday_status_id.name,
                                        l.request_date_from, l.request_date_to)
                        for l in leaves),
                    days=', '.join(d.strftime('%d %b') for d in sorted(
                        locked_by_leave.mapped('date'))),
                ))
        return super().write(vals)
