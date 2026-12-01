from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    # complete_name is stored: rename the existing "W20/Stock" rows to their
    # warehouse's name (children follow, the field is recursive).
    env = api.Environment(cr, SUPERUSER_ID, {})
    Location = env['stock.location'].with_context(active_test=False)
    env.add_to_compute(Location._fields['complete_name'], Location.search([]))
    env.flush_all()
