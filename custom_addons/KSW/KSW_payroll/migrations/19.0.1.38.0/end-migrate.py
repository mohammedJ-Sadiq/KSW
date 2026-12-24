"""Home, Waiting for you: the days paid in advance, for the supervisor who
confirms them and for HR who settles them (Dec 2026). KSW_backend_theme's
home_inbox_sources.xml is loaded once, so an existing database gets the two
records here under the same xml ids. The notification kinds are noupdate too:
the new documents join the ones they belong with."""
from odoo import SUPERUSER_ID, api

SOURCES = [
    ('inbox_advance_confirm', {
        'name': 'Days paid in advance to confirm', 'sequence': 37, 'model_name': 'ksw.advance.review.line',
        'domain': "[('x_is_pending_my_action', '=', True)]", 'icon': 'fa-calendar-check-o'},
     'أيام مدفوعة مقدماً بانتظار التأكيد'),
    ('inbox_advance_settle', {
        'name': 'Days paid in advance to settle', 'sequence': 38, 'model_name': 'ksw.advance.review',
        'domain': "[('x_is_pending_my_action', '=', True)]", 'icon': 'fa-balance-scale'},
     'أيام مدفوعة مقدماً بانتظار التسوية'),
]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'ksw.home.inbox.source' in env:
        for name, vals, arabic in SOURCES:
            if env.ref('KSW_backend_theme.%s' % name, raise_if_not_found=False):
                continue
            source = env['ksw.home.inbox.source'].create(vals)
            if env['res.lang'].search_count([('code', '=', 'ar_001')]):
                source.update_field_translations('name', {'ar_001': arabic})
            env['ir.model.data'].create({
                'module': 'KSW_backend_theme', 'name': name, 'model': 'ksw.home.inbox.source',
                'res_id': source.id, 'noupdate': True})
    for xmlid, model in (('KSW_notifications.type_attendance', 'ksw.advance.review.line'),
                         ('KSW_notifications.type_payroll', 'ksw.advance.review')):
        kind = env.ref(xmlid, raise_if_not_found=False)
        if kind and model not in (kind.model_names or '').split(','):
            kind.model_names = ','.join(filter(None, [kind.model_names, model]))
