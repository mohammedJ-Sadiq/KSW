"""Home ▸ Waiting for you: the attendance sheets a supervisor sends to payroll.

KSW_backend_theme's home_inbox_sources.xml is noupdate, so an existing
database never loads the new record; create it here under the same xml id.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'ksw.home.inbox.source' not in env or env.ref('KSW_backend_theme.inbox_attendance_sheets',
                                                     raise_if_not_found=False):
        return
    source = env['ksw.home.inbox.source'].create({
        'name': 'Attendance sheets to send to payroll', 'sequence': 30,
        'model_name': 'ksw.attendance.sheet', 'domain': "[('x_is_pending_my_action', '=', True)]",
        'icon': 'fa-calendar-check-o'})
    env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': 'inbox_attendance_sheets',
                                 'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})
