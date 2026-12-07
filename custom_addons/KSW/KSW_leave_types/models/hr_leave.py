from odoo import api, models


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    @api.model
    def default_get(self, fields):
        # Core pre-selects the lowest-sequence type the employee may use, which
        # made every new request start as a Vacation Extension. Start empty so
        # the employee picks the type; a caller that names one (the Extend
        # Vacation button, a dashboard card) still gets it through context.
        defaults = super().default_get(fields)
        ctx = self.env.context
        if 'holiday_status_id' in fields and not ctx.get('default_holiday_status_id'):
            defaults['holiday_status_id'] = False
            if 'default_request_unit_hours' not in ctx:
                defaults['request_unit_hours'] = False
        return defaults

    # ------------------------------------------------------------------
    # Duration: calendar days for every type flagged x_counts_calendar_days
    # (Marriage, Hajj, Bereavement, Sick...), the same count annual leave
    # uses. Before Dec 2026 only Sick did this and every other type skipped
    # the Fridays (prod leave 5402: 32-day span counted as 28).
    # The flag is deliberately NOT in @api.depends: toggling it would
    # re-stamp every historical leave of the type.
    # ------------------------------------------------------------------

    @api.model
    def _has_own_duration_rule(self, leave_type):
        """Types whose duration another KSW module owns."""
        return any(
            leave_type[flag] for flag in (
                'is_annual_leave', 'is_unpaid_leave', 'is_leave_extension',
                'is_attendance_issue',
            ) if flag in leave_type._fields
        )

    def _calendar_day_leaves(self):
        """Leaves in ``self`` counted in calendar days by this module."""
        return self.filtered(
            lambda l: l.holiday_status_id.x_counts_calendar_days
            and l.request_date_from and l.request_date_to
            and not l.request_unit_half and not l.request_unit_hours
            and l.holiday_status_id.request_unit != 'hour'
            and not self._has_own_duration_rule(l.holiday_status_id)
        )

    @api.model
    def _calendar_days_of(self, leave):
        cal_days = (leave.request_date_to - leave.request_date_from).days + 1
        # Keep hours proportional so code reading number_of_hours is not 0.
        return (cal_days, cal_days * (
            leave.resource_calendar_id.hours_per_day or 8.0))

    # Only _get_durations is overridden: core's _compute_duration funnels
    # through it, and the annual module's compute keeps clearing its toggles
    # for a request whose type changed away from annual.
    def _get_durations(self, check_leave_type=True, resource_calendar=None):
        calendar = self._calendar_day_leaves()
        rest = self - calendar
        result = {}
        if rest:
            result.update(super(HrLeave, rest)._get_durations(
                check_leave_type=check_leave_type,
                resource_calendar=resource_calendar,
            ))
        for leave in calendar:
            result[leave.id] = self._calendar_days_of(leave)
        return result
