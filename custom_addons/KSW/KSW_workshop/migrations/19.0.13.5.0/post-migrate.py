# -*- coding: utf-8 -*-
"""19.0.13.5.0: technician reporting reads the labor lines.

By Technician grouped on technician_label, which knew only the unused
technician_id and the old sheet's name, so every repair since the labor
lines (Aug 2026) showed as "None" (KSWCO: 748 requests in 2026, 0 shown).

- technician_ids (new, stored) is computed from the labor lines by the
  upgrade itself; it is recomputed here too, so this script is safe to re-run.
- The old sheet's names become technicians (_ksw_link_legacy_technicians):
  a current technician where the name is his, External Service Location for
  an outside shop, otherwise an archived technician named as written.
- technician_label is recomputed for every request with technicians: it now
  lists them by their names in Odoo.

ORM writes with tracking off: neither field is tracked, and no chatter
message or mail is produced.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'tracking_disable': True, 'mail_notrack': True})
    Request = env['ksw.workshop.request'].with_context(active_test=False)

    with_lines = Request.search([('labor_line_ids.technician_id', '!=', False)])
    env.add_to_compute(Request._fields['technician_ids'], with_lines)
    env.flush_all()

    linked = Request._ksw_link_legacy_technicians()
    env.flush_all()

    with_technicians = Request.search([('technician_ids', '!=', False)])
    env.add_to_compute(Request._fields['technician_label'], with_technicians)
    env.flush_all()
    _logger.info('Technician reporting: %d repairs from labor lines, %d old-sheet requests linked, '
                 '%d labels refreshed.', len(with_lines), linked, len(with_technicians))
