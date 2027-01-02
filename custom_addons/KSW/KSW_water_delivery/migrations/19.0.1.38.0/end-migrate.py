"""Cash sales settle once a month, as in BAS. See models/water_cash_settlement.py.

Sales already invoiced one by one keep their invoice and are not settled again.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['res.company']._ksw_default_cash_sales_accounts()
    if 'ksw.home.inbox.source' in env and not env.ref(
            'KSW_backend_theme.inbox_water_cash_settlement', raise_if_not_found=False):
        source = env['ksw.home.inbox.source'].create({
            'name': 'Cash sales months to settle', 'sequence': 35,
            'model_name': 'ksw.water.cash.settlement', 'icon': 'fa-money',
            'domain': "[('x_is_pending_my_action', '=', True)]"})
        if env['res.lang']._lang_get('ar_001'):
            source.with_context(lang='ar_001').name = 'أشهر مبيعات نقدية بانتظار التسوية'
        env['ir.model.data'].create({
            'module': 'KSW_backend_theme', 'name': 'inbox_water_cash_settlement',
            'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})
