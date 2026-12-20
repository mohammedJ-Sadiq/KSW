"""Overlap measured on real days + worked-day notice (Dec 2026).

1. An approved attendance-issue leave wrote ONE resource.calendar.leaves row
   over its whole picking window (Dec 1 -> 15 for late arrivals on Dec 3 and
   Dec 10), so Odoo saw the employee off on days he worked. Rebuild those rows
   from the excused windows only (hr.leave._create_resource_leave).
2. Home > Waiting for you: "My time off on a day I worked". KSW_backend_theme's
   sources file is noupdate, so an existing database gets the counter here,
   under that module's xml id. Idempotent.

end-migrate: ksw.home.inbox.source belongs to KSW_backend_theme, which may
load after this module (Odoo 19 Pitfalls #45).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

NAME = 'inbox_leave_worked_day'
VALS = {
    'name': 'My time off on a day I worked',
    'sequence': 11,
    'model_name': 'hr.leave',
    'domain': "[('x_is_worked_day_fix_mine', '=', True)]",
    'icon': 'fa-exclamation-triangle',
}
NAME_AR = 'إجازاتي التي تغطي يوماً عملت فيه'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    leaves = env['hr.leave'].search([('state', '=', 'validate')])
    issue_leaves = leaves._attendance_issue_leaves().filtered('employee_id')
    if issue_leaves:
        env['resource.calendar.leaves'].search(
            [('holiday_id', 'in', issue_leaves.ids)]).unlink()
        issue_leaves._create_resource_leave()
    _logger.info('Calendar time off rebuilt for %s attendance-issue leaves.',
                 len(issue_leaves))

    if 'ksw.home.inbox.source' not in env:
        _logger.info('KSW_backend_theme not installed: no Home counter.')
        return
    record = env.ref('KSW_backend_theme.%s' % NAME, raise_if_not_found=False)
    if not record:
        record = env['ksw.home.inbox.source'].create(VALS)
        env['ir.model.data'].create({
            'module': 'KSW_backend_theme', 'name': NAME,
            'model': record._name, 'res_id': record.id, 'noupdate': True})
        _logger.info('Home counter %s created (id %s).', NAME, record.id)
    if env['res.lang']._lang_get('ar_001'):
        record.with_context(lang='ar_001').write({'name': NAME_AR})
