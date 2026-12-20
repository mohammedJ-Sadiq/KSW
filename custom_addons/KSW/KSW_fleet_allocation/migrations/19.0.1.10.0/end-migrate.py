"""Every vehicle marked stopped before this version is in fact at the workshop
and has lost its custody (user, 2026-12-06): the Nov 2026 department lists
marked «متوقفة» trucks stopped, which kept them in their department and, set
by script, never ended their custody. Put each in the Holding pool and close
its custody, as a GM decision on a release would have.

Past data only. From now on a stopped vehicle stays its department's until a
release decided by the GM moves it, as before.

end-migrate, not post: the custody overrides (vehicle custody, employee
transfer, TAMM) load after this module (gotcha #45). No new workshop request
and no hand-in form: the vehicle is already there. A request the workshop has
open on it (new / in progress) becomes its checkup, so it is given out only
once that request is completed."""
import logging

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)

NOTE = 'Stopped since %s: already at the workshop (past data, user decision 2026-12-06).'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Vehicle = env['ksw.fleet.vehicle']
    stopped = Vehicle.search([('x_is_stopped', '=', True), ('x_allocation_state', '=', 'assigned')])
    Request = env['ksw.workshop.request']
    now = fields.Datetime.now()
    for vehicle in stopped:
        since = vehicle.x_stopped_since
        note = NOTE % (since or '?')
        if vehicle.x_custodian_id:
            vehicle._ksw_set_custodian(env['hr.employee'], source='Stopped', note=note)
        open_request = Request.search([('vehicle_id', '=', vehicle.id), ('state', 'in', ('new', 'in_progress'))],
                                      order='id desc', limit=1)
        env['ksw.fleet.move'].create({
            'vehicle_id': vehicle.id, 'kind': 'holding', 'state': 'done',
            'from_department_id': vehicle.x_department_id.id, 'from_state': 'assigned',
            'decided_by_id': SUPERUSER_ID, 'note': note,
            'received_date': now, 'received_by_id': SUPERUSER_ID,
            'workshop_request_id': open_request.id,
        })
        vehicle.with_context(ksw_fleet_allocation=True).write({
            'x_department_id': False, 'x_allocation_state': 'holding',
            'x_is_stopped': False, 'x_stopped_since': False, 'x_stopped_reason': False,
        })
        _logger.info('%s: stopped → Holding%s', vehicle.name,
                     ' (checkup %s)' % open_request.name if open_request else '')
    _logger.info('Stopped vehicles moved to Holding: %s', len(stopped))
