from odoo import SUPERUSER_ID, api

from odoo.addons.KSW_fleet_trips import _ensure_home_line


def migrate(cr, version):
    _ensure_home_line(api.Environment(cr, SUPERUSER_ID, {}))
