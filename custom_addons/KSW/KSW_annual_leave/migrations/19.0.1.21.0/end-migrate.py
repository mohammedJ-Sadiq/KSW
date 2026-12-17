"""Vacations apart from other time off (Dec 2026).

The HR Manager approved vacation requests at their HR step from the same
list as sick leave and excuses (KSWCO since June: 23 HR reviews, no penalty
or iqama figure ever entered), so:

1. ``hr.leave.x_request_kind`` for every request, again: end-migrate, because
   the unpaid and extension modules declare their chain types after this
   module is loaded (CLAUDE.md gotcha #45).
2. Home: one item for vacations and end of service, one for other time off.
   The sources are KSW_backend_theme's noupdate data, so an existing
   database gets them here (same xml ids as the theme's data file).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

SOURCES = {
    'inbox_leave_vacations': {
        'name': 'Vacations and end of service awaiting my action',
        'ar': 'طلبات الإجازة ونهاية الخدمة بانتظار إجرائي',
        'sequence': 9, 'icon': 'fa-plane',
        'domain': "[('x_is_pending_my_action', '=', True), ('x_request_kind', '=', 'vacation')]",
    },
    'inbox_leave_approvals': {
        'name': 'Other time off awaiting my approval',
        'ar': 'إجازات وأذونات أخرى بانتظار اعتمادي',
        'sequence': 10, 'icon': 'fa-calendar-check-o',
        'domain': "[('x_is_pending_my_action', '=', True), ('x_request_kind', '!=', 'vacation')]",
    },
}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Leave = env['hr.leave'].with_context(active_test=False)
    leaves = Leave.search([])
    env.add_to_compute(Leave._fields['x_request_kind'], leaves)
    leaves.flush_recordset(['x_request_kind'])
    cr.execute("SELECT x_request_kind, count(*) FROM hr_leave GROUP BY 1")
    _logger.info('Request kinds: %s', dict(cr.fetchall()))

    if 'ksw.home.inbox.source' not in env:
        return
    Source = env['ksw.home.inbox.source'].with_context(active_test=False)
    for xmlid, vals in SOURCES.items():
        source = env.ref('KSW_backend_theme.%s' % xmlid, raise_if_not_found=False)
        values = {k: vals[k] for k in ('name', 'sequence', 'icon', 'domain')}
        if source:
            source.write(values)
        else:
            source = Source.create(dict(values, model_name='hr.leave'))
            env['ir.model.data'].create({
                'module': 'KSW_backend_theme', 'name': xmlid, 'noupdate': True,
                'model': 'ksw.home.inbox.source', 'res_id': source.id})
        source.update_field_translations('name', {'ar_001': vals['ar']})
    _logger.info('Home: vacations and other time off are two items.')
