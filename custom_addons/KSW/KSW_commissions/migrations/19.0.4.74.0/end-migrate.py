"""Home ▸ Waiting for you: commission months to pay (Dec 2026).

KSW_backend_theme's sources file is noupdate, so an existing database gets
the counter here, under that module's xml id, so a later upgrade of the
theme does not add it a second time. Idempotent.

end-migrate: ksw.home.inbox.source belongs to KSW_backend_theme, which may
load after this module (Odoo 19 Pitfalls #45).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

NAME = 'inbox_commission_runs_to_pay'
VALS = {
    'name': 'Commission months to pay',
    'sequence': 42,
    'model_name': 'ksw.pay.run',
    'domain': "[('x_is_pending_my_action', '=', True)]",
    'icon': 'fa-university',
}
NAME_AR = 'أشهر عمولات بانتظار الصرف'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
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
