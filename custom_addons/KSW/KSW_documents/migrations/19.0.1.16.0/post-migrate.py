"""The «عبوات» vehicles are another entity's, registered under the company
for their papers only (user, 2026-12-06): mark them held for another entity,
which takes them out of every vehicle list but Documents.

They are found the way they came in: rows of an Absher vehicles import whose
section names «عبوات». A vehicle someone has given a custodian is left for
the administrator to decide."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    lines = env['ksw.document.import.line'].search([
        ('import_id.source', '=', 'absher_vehicles'), ('absher_department', 'ilike', 'عبوات'),
        ('vehicle_id', '!=', False)])
    vehicles = lines.vehicle_id.with_context(ksw_with_documents_only=True, active_test=False)
    placed = 'x_department_id' in vehicles._fields
    held = vehicles.filtered(lambda v: v.x_custodian_id or (placed and v.x_department_id))
    if held:
        _logger.warning('«عبوات» vehicles in custody or in a department, left as they are: %s', ', '.join(held.mapped('name')))
    todo = (vehicles - held).filtered(lambda v: not v.x_documents_only)
    todo.write({'x_documents_only': True})
    _logger.info('Held for another entity: %s vehicles (%s)', len(todo), ', '.join(todo.mapped('name')))
