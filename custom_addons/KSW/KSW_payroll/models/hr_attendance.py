from calendar import monthrange

from odoo import _, api, fields, models

# 8 hours/day.  The monthly divisor is the actual number of days in the
# attendance record's month (see _days_in_month), not a fixed 30.
DAILY_MINUTES = 480.0   # 8 hours
DAYS_PER_MONTH = 30.0   # fallback only


def _days_in_month(d):
    """Number of days in the month of ``d`` (date/datetime); 30 if falsy."""
    if not d:
        return 30.0
    return float(monthrange(d.year, d.month)[1])


class HrAttendance(models.Model):
    _inherit = 'hr.attendance'

    def _ksw_locked_reason(self):
        """A month whose payslip is paid is closed: a real error there goes
        through a Payslip Revision, which pays only the difference (Dec 2026:
        12 rows changed after their payslip was paid, with nothing linking
        the two)."""
        reason = super()._ksw_locked_reason()
        if reason or not self.check_in or not self.employee_id:
            return reason
        day = fields.Datetime.context_timestamp(self, self.check_in).date()
        slip = self.env['hr.payslip'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('state', '=', 'done'),
            ('date_from', '<=', day), ('date_to', '>=', day)], limit=1)
        if slip:
            return _('%(day)s is on payslip %(slip)s, which is paid: correct it with a Payslip Revision.',
                     day=fields.Date.to_string(day), slip=slip.number or slip.display_name)
        return ''

    x_currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        related='employee_id.company_id.currency_id',
    )

    x_deductible_base = fields.Monetary(
        string='Deductible Base',
        compute='_compute_deduction',
        store=True,
        currency_field='x_currency_id',
        groups='hr.group_hr_user',
        help='Monthly wage + allowances (excl. housing) used as deduction base.',
    )

    x_daily_rate = fields.Monetary(
        string='Daily Rate',
        compute='_compute_deduction',
        store=True,
        currency_field='x_currency_id',
        groups='hr.group_hr_user',
        help='Deductible base / 30.',
    )

    x_hourly_rate = fields.Monetary(
        string='Hourly Rate',
        compute='_compute_deduction',
        store=True,
        currency_field='x_currency_id',
        groups='hr.group_hr_user',
        help='Daily rate / 8 hours.',
    )

    x_scheduled_minutes = fields.Float(
        string='Scheduled Minutes',
        compute='_compute_deduction',
        store=True,
        help='Required work minutes per day (hardcoded 480 = 8 hours).',
    )

    x_deduction_amount = fields.Monetary(
        string='Deduction',
        compute='_compute_deduction',
        store=True,
        currency_field='x_currency_id',
        groups='hr.group_hr_user',
        help='Salary deduction amount for this attendance record.',
    )

    # ------------------------------------------------------------------
    # Compute deduction
    # ------------------------------------------------------------------

    @api.depends(
        'employee_id.current_version_id.wage',
        'employee_id.current_version_id.travel_allowance',
        'employee_id.current_version_id.mobile_allowance',
        'employee_id.current_version_id.collection_commission_allowance',
        'employee_id.current_version_id.other_allowance',
        'x_net_late_minutes',
        'x_net_early_leave_minutes',
        'x_net_is_absent',
        'check_in',
        'check_out',
        'x_missing_decision',
        'x_day_status',
    )
    def _compute_deduction(self):
        for att in self:
            att.x_deductible_base = 0.0
            att.x_daily_rate = 0.0
            att.x_hourly_rate = 0.0
            att.x_scheduled_minutes = 0.0
            att.x_deduction_amount = 0.0

            if not att.employee_id or not att.check_in:
                continue

            # Get current version (contract) for wage + allowances
            version = att.employee_id.sudo().current_version_id
            if not version:
                continue

            # Deductible base: wage + allowances excluding housing (HRA)
            base = (
                (version.wage or 0.0)
                + (version.travel_allowance or 0.0)
                + (version.mobile_allowance or 0.0)
                + (version.collection_commission_allowance or 0.0)
                + (version.other_allowance or 0.0)
            )
            att.x_deductible_base = round(base)
            daily_rate = base / _days_in_month(att.check_in)
            att.x_daily_rate = round(daily_rate)
            att.x_hourly_rate = round(daily_rate / (DAILY_MINUTES / 60.0))

            # All employees: 8 hours/day = 480 minutes
            att.x_scheduled_minutes = DAILY_MINUTES

            # Calculate deduction
            if att.x_net_is_absent:
                # Full day absence -> deduct one daily rate
                att.x_deduction_amount = round(daily_rate)
            elif ((att.x_day_status == 'missing' and att.x_missing_decision != 'deduct')
                    or att.x_missing_decision == 'lapsed'):
                # A single punch is held until an Attendance Administrator
                # corrects it or deducts it as recorded (Dec 2026); once its
                # month is paid without a deduction it stays without one.
                # A check-in-only employee's single punch is no missing punch.
                pass
            else:
                # Partial day: late + early leave minutes
                deductible_minutes = (
                    (att.x_net_late_minutes or 0.0)
                    + (att.x_net_early_leave_minutes or 0.0)
                )
                if deductible_minutes > 0:
                    # Cap at daily_rate: penalty cannot exceed a full absence
                    att.x_deduction_amount = round(min(
                        (deductible_minutes / DAILY_MINUTES) * daily_rate,
                        daily_rate,
                    ))
