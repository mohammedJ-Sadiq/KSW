"""A default driver who was only the custodian stayed on the vehicle after he
moved to another one (T134 kept naming Asim, who drives T138 since 7 Dec 2026):
the custody routes never touched driver_id. _ksw_set_custodian now moves it with
the custody; this clears the ones left behind: no custodian here, and the
default driver holds another vehicle."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Vehicle = env['ksw.fleet.vehicle'].with_context(active_test=False, ksw_with_documents_only=True)
    holders = set(Vehicle.search([('active', '=', True), ('x_custodian_id', '!=', False)]).x_custodian_id.ids)
    stale = Vehicle.search([('active', '=', True), ('x_custodian_id', '=', False), ('driver_id', '!=', False)]) \
        .filtered(lambda v: v.driver_id.id in holders)
    for vehicle in stale:
        _logger.info('%s: default driver %s cleared (holds another vehicle)', vehicle.name, vehicle.driver_id.name)
    stale.write({'driver_id': False})
