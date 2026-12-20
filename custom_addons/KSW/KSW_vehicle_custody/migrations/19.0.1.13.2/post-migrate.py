import logging

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Vacation relief (19.0.1.13.2): drivers on vacation today get a relief
    form for each vehicle they hold. A leave already over whose return was
    never confirmed is listed, not opened: HR confirms the return first."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Leave = env['hr.leave']
    if 'x_return_state' not in Leave._fields:
        return
    today = fields.Date.context_today(Leave)
    away = Leave.search([('x_return_state', '=', 'on_vacation'), ('state', 'not in', ('refuse', 'cancel'))])
    current = away.filtered(lambda l: l.request_date_to and l.request_date_to >= today)
    stale = away - current
    forms = env['ksw.vehicle.custody.request']._ksw_open_reliefs(current)
    _logger.info('Vacation reliefs opened: %s (%s)', len(forms), ', '.join(forms.mapped('vehicle_id.name')) or '-')
    held = env['ksw.fleet.vehicle'].search([('x_custodian_id', 'in', stale.employee_id.ids)])
    _logger.info('Leaves over, return not confirmed, vehicle still held (HR to confirm the return): %s',
                 ', '.join('%s (%s)' % (v.name, v.x_custodian_id.name) for v in held) or '-')
