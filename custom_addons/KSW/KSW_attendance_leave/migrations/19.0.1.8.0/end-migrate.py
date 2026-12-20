"""Home ▸ Waiting for you: missing punches an Attendance Administrator
decides (Dec 2026). KSW_backend_theme's home_inbox_sources.xml is noupdate,
so an existing database never loads the new record; create it here under the
same xml id."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'ksw.home.inbox.source' not in env or env.ref('KSW_backend_theme.inbox_missing_punches',
                                                     raise_if_not_found=False):
        return
    source = env['ksw.home.inbox.source'].create({
        'name': 'Missing punches to decide', 'sequence': 31,
        'model_name': 'hr.attendance', 'domain': "[('x_is_pending_my_action', '=', True)]",
        'icon': 'fa-hand-paper-o'})
    source.update_field_translations('name', {'ar_001': 'بصمات ناقصة بانتظار القرار'})
    env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': 'inbox_missing_punches',
                                 'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})
