"""Home ▸ Waiting for you: vehicles waiting for a decision (Dec 2026): held
in the pool more than 14 days (the GM, KSW_fleet_allocation), or nobody
answers for them (the department's supervisors). KSW_backend_theme's
home_inbox_sources.xml is noupdate; create the record under the same xml id."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'ksw.home.inbox.source' not in env or env.ref('KSW_backend_theme.inbox_vehicles_to_settle',
                                                     raise_if_not_found=False):
        return
    source = env['ksw.home.inbox.source'].create({
        'name': 'Vehicles waiting for a decision', 'sequence': 36, 'model_name': 'ksw.fleet.vehicle',
        'domain': "[('x_is_pending_my_action', '=', True)]", 'icon': 'fa-truck'})
    source.update_field_translations('name', {'ar_001': 'مركبات بانتظار قرار'})
    env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': 'inbox_vehicles_to_settle',
                                 'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})
