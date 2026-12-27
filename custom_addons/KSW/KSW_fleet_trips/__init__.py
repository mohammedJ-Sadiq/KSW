from . import models

# KSW_backend_theme's Home sources file is noupdate, so a database that already
# has the theme gets this module's line here, under the theme's xml id (the same
# record the file creates on a fresh install).
_INBOX_XMLID = 'inbox_fuel_events'
_INBOX_VALS = {
    'name': 'Diesel events to check',
    'sequence': 27,
    'model_name': 'ksw.fuel.event',
    'domain': "[('x_is_pending_my_action', '=', True)]",
    'icon': 'fa-tint',
}


def _ensure_home_line(env):
    if 'ksw.home.inbox.source' not in env or env.ref('KSW_backend_theme.%s' % _INBOX_XMLID, raise_if_not_found=False):
        return
    source = env['ksw.home.inbox.source'].create(_INBOX_VALS)
    source.update_field_translations('name', {'ar_001': 'أحداث ديزل بانتظار التحقق'})
    env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': _INBOX_XMLID, 'model': source._name,
                                 'res_id': source.id, 'noupdate': True})
