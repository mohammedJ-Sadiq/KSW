"""Resets made before the trail existed (19.0.1.34.0, 22 Dec 2026) left the
request Approved while the client has no location (KSWCO: client 12842,
request 31, reset by admin). Mark them Reset, taking who and when from the
"Location reset by" note on the client; the reason was never asked."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Request = env['ksw.water.location.request']
    approved = Request.search([('state', '=', 'approved')])
    orphans = approved.filtered(
        lambda r: not (r.partner_id.partner_latitude or r.partner_id.partner_longitude))
    for request in orphans:
        note = env['mail.message'].search([
            ('model', '=', 'res.partner'), ('res_id', '=', request.partner_id.id),
            '|', ('body', 'ilike', 'Location reset by'), ('body', 'ilike', 'تعيين الموقع')],
            order='date desc, id desc', limit=1)
        user = note.author_id.user_ids[:1] if note else env['res.users']
        request.write({
            'state': 'reset',
            'reset_by': user.id or False,
            'reset_on': note.date if note else request.write_date,
            'reset_reason': 'Reset before a reason was asked (from the note on the client).'
                            if note else 'Location found cleared; no reset note on the client.',
        })
        _logger.info('Location request %s (%s) marked Reset', request.id, request.partner_id.name)
    _logger.info('Location requests marked Reset: %d', len(orphans))
