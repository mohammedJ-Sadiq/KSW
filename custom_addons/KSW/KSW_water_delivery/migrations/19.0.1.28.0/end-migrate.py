"""Home ▸ Waiting for you for Water Delivery (Dec 2026). KSW_backend_theme's
home_inbox_sources.xml is noupdate, so an existing database never loads the
new records; create them here under the same xml ids."""
from odoo import SUPERUSER_ID, api

SOURCES = [
    ('inbox_water_captures', 'Water deliveries to review', 'تسليمات مياه بانتظار المراجعة', 33,
     'ksw.water.capture', 'fa-tint'),
    ('inbox_water_locations', 'Client locations to approve', 'مواقع عملاء بانتظار الاعتماد', 34,
     'ksw.water.location.request', 'fa-map-marker'),
    ('inbox_water_dispatches', 'Water dispatches to send', 'أوامر توزيع مياه بانتظار الإرسال', 35,
     'ksw.water.dispatch', 'fa-paper-plane'),
]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'ksw.home.inbox.source' not in env:
        return
    for xmlid, name, name_ar, seq, model, icon in SOURCES:
        if env.ref('KSW_backend_theme.' + xmlid, raise_if_not_found=False):
            continue
        source = env['ksw.home.inbox.source'].create({
            'name': name, 'sequence': seq, 'model_name': model,
            'domain': "[('x_is_pending_my_action', '=', True)]", 'icon': icon})
        source.update_field_translations('name', {'ar_001': name_ar})
        env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': xmlid,
                                     'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})
