"""Renewals list (Dec 2026).

end-migrate, not post: a vehicle's department (KSW_fleet_allocation) and its
tedders load after this module, and the first sync reads both (gotcha #45).
"""
import logging
from datetime import datetime, time, timedelta

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    todo = env.ref('KSW_documents.mail_activity_document')
    activities = env['mail.activity'].search([('res_model', '=', 'ksw.document'),
                                              ('activity_type_id', '=', todo.id)])
    _logger.info('Documents: removing %s per-document to-dos', len(activities))
    activities.unlink()
    env['ksw.document.requirement']._ksw_sync()
    _logger.info('Documents: %s Renewals rows', env['ksw.document.requirement'].search_count([]))

    # Home (KSW_backend_theme's file is noupdate): one line for renewals in
    # place of the two "missing documents" lines; the documents line keeps
    # only the scans to confirm.
    if 'ksw.home.inbox.source' not in env:
        return _schedule_digest(env)
    Source = env['ksw.home.inbox.source'].with_context(active_test=False)
    for xmlid in ('KSW_backend_theme.inbox_vehicle_documents_missing',
                  'KSW_backend_theme.inbox_employee_documents_missing'):
        rec = env.ref(xmlid, raise_if_not_found=False)
        if rec:
            rec.unlink()
    docs = env.ref('KSW_backend_theme.inbox_documents', raise_if_not_found=False)
    if docs:
        docs.name = 'Scanned documents to confirm'
    if not env.ref('KSW_backend_theme.inbox_document_renewals', raise_if_not_found=False):
        rec = Source.create({'name': 'Documents to renew', 'sequence': 80,
                             'model_name': 'ksw.document.requirement',
                             'domain': "[('x_is_pending_my_action', '=', True)]", 'icon': 'fa-id-card-o'})
        env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': 'inbox_document_renewals',
                                     'model': rec._name, 'res_id': rec.id, 'noupdate': True})
    _schedule_digest(env)


def _schedule_digest(env):
    # The digest goes out on Sunday at 06:00 Riyadh (03:00 UTC).
    cron = env.ref('KSW_documents.cron_weekly_digest')
    today = datetime.utcnow().date()
    sunday = today + timedelta(days=(6 - today.weekday()) % 7 or 7)
    cron.nextcall = datetime.combine(sunday, time(3, 0))
