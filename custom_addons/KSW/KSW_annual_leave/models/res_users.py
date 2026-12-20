from odoo import models


class ResUsers(models.Model):
    _inherit = 'res.users'

    # Time-off roles that cover every employee. The GM and leave-accountant tiers imply
    # hr_holidays.group_hr_holidays_user, whose core allocation rules read and write
    # everyone's allocations; those rules now apply only to these roles (Dec 2026).
    KSW_COMPANY_WIDE_TIME_OFF = (
        # Not hr_holidays.group_hr_holidays_manager: Odoo's demo data puts it in the default
        # template, and on KSWCO eight branch logins hold it (Dec 2026). KSW_annual_leave
        # already neutralised its hr.leave rule; its allocation rule now follows this list.
        'KSW_annual_leave.group_leave_officer', 'KSW_annual_leave.group_annual_leave_hr',
        'base.group_system',
    )

    def _ksw_company_wide_time_off(self):
        self.ensure_one()
        user = self.sudo()
        if user._is_superuser():
            return True
        if self.env.ref('hr_holidays.group_hr_holidays_user') in user.group_ids:
            return True   # granted on purpose, not implied by a scoped tier
        return any(user.has_group(x) for x in self.KSW_COMPANY_WIDE_TIME_OFF)
