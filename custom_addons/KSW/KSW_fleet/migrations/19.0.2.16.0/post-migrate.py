"""The usual driver is the custodian (Dec 2026). Custody used to move
driver_id only when the two already matched, so every vehicle whose custody
was seeded from the BAS / department lists kept no driver: on KSWCO 159
vehicles, 66 of them Mishal's tankers, showed no driver in Water Delivery >
Fleet Management while Vehicle Custody named one. Align them once; from now on
_ksw_set_custodian writes both."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Vehicle = env['ksw.fleet.vehicle'].with_context(active_test=False, ksw_with_documents_only=True)
    stale = Vehicle.search([('x_custodian_id', '!=', False)]).filtered(
        lambda v: v.driver_id != v.x_custodian_id)
    for vehicle in stale:
        _logger.info('%s: usual driver %s -> custodian %s', vehicle.name,
                     vehicle.driver_id.name or '-', vehicle.x_custodian_id.name)
        vehicle.with_context(ksw_custody_change=True).write({'driver_id': vehicle.x_custodian_id.id})
    _logger.info('Usual driver aligned with the custodian on %d vehicles', len(stale))
