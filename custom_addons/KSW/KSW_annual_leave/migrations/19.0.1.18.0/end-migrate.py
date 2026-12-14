"""Two production repairs for the Time Off revision (Dec 2026), run after
every module is loaded.

Approval at GM final: requests the GM already approved but
whose signed form HR has not filed yet were never validated under the old
flow. Validate them now, as Step 6 would have, so Attendance covers the
days and the manager can confirm the return. end-migrate: KSW_payroll's
and KSW_unpaid_leave's _action_validate overrides load after this module
(gotcha #45)."""
import logging

from odoo import SUPERUSER_ID, api
from odoo.addons.KSW_annual_leave.models.hr_leave import LEAVE_STEP

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    _validate_gm_approved(env)
    _narrow_time_off_administrators(env)


def _narrow_time_off_administrators(env):
    """Time Off Administrator (Odoo's own top role) stays with the Settings
    and HR administrators only (Dec 2026: 12 holders on KSWCO, 7 of them
    shared branch logins). The approvals run on the KSW chain groups; this
    role only configures types, allocations and holidays.

    The root cause was the template for new users: base.default_user_group
    implied it (and Attendance Administrator), so every account created with
    the default rights got both."""
    template = env.ref('base.default_user_group', raise_if_not_found=False)
    admin_roles = [env.ref(x, raise_if_not_found=False) for x in (
        'hr_holidays.group_hr_holidays_manager', 'hr_attendance.group_hr_attendance_manager')]
    admin_roles = [g for g in admin_roles if g]
    if template:
        template.write({'implied_ids': [(3, g.id) for g in admin_roles if g in template.implied_ids]})
    role = env.ref('hr_holidays.group_hr_holidays_manager', raise_if_not_found=False)
    if not role:
        return
    keep = env.ref('base.group_system').all_user_ids | env.ref('hr.group_hr_manager').all_user_ids
    drop = role.user_ids.filtered(lambda u: u.active and u not in keep)
    if drop:
        role.write({'user_ids': [(3, u.id) for u in drop]})
    _logger.info('Time Off Administrator: removed from %s user(s) %s; kept %s',
                 len(drop), drop.mapped('login'), (role.user_ids & keep).mapped('login'))


def _validate_gm_approved(env):
    cr = env.cr
    leaves = env['hr.leave'].search([
        ('x_annual_approval_state', '=', 'pending_employee_signature'),
        ('state', 'in', ('confirm', 'validate1')),
    ])
    # Validating writes state, which restarts "days at this step"; the
    # request has been waiting for its form since the GM signed.
    since = {leave.id: leave.x_step_since for leave in leaves}
    for leave in leaves:
        leave.with_context(ksw_leave_step=LEAVE_STEP)._action_validate(check_state=False)
        leave._mark_attendance_sheet_leave_absent()
    env.flush_all()
    for leave_id, when in since.items():
        cr.execute('UPDATE hr_leave SET x_step_since = %s WHERE id = %s', (when, leave_id))
    _logger.info('Approval at GM final: validated %s request(s) waiting for the signed form: %s',
                 len(leaves), leaves.ids)
