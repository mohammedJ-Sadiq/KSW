from . import models
from . import wizard

# KSW_backend_theme's Home sources file is noupdate, so a database that
# already has the theme gets this module's counter here, under the theme's
# xml id (the same record the file creates on a fresh install).
_INBOX_XMLID = 'inbox_hr_desk_tickets'
_INBOX_VALS = {
    'name': 'HR requests waiting for me',
    'sequence': 61,
    'model_name': 'ksw.hr.ticket',
    'domain': "[('x_is_pending_my_action', '=', True)]",
    'icon': 'fa-id-badge',
}
_INBOX_NAME_AR = 'طلبات الموارد البشرية بانتظاري'


def _post_init_hook(env):
    record = env.ref('KSW_backend_theme.%s' % _INBOX_XMLID, raise_if_not_found=False)
    if not record:
        record = env['ksw.home.inbox.source'].create(_INBOX_VALS)
        env['ir.model.data'].create({
            'module': 'KSW_backend_theme', 'name': _INBOX_XMLID,
            'model': record._name, 'res_id': record.id, 'noupdate': True})
    if env['res.lang']._lang_get('ar_001'):
        record.with_context(lang='ar_001').write({'name': _INBOX_NAME_AR})
