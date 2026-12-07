import logging

from odoo import SUPERUSER_ID, _, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Receipt and handover split (user, 2026-12-07). An end script: it
    raises workshop requests, which modules further down the chain extend.

    - Inspection forms read their drivers from themselves, no longer from the
      handover form: the outgoing driver and the misuse note are copied.
    - A vacation relief still waiting for its relief driver becomes a
      receipt: the vehicle comes in to the workshop first, and the relief
      handover is issued once it is received.
    - A driver change never sent to the workshop (a draft) is cancelled; the
      supervisor raises it again with Change a Driver, which opens only the
      requests the vehicle needs.
    - Home ▸ Waiting for you gets the receipts (the sources file is noupdate).
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    Form = env['ksw.vehicle.custody.request']

    cr.execute("""
        UPDATE ksw_vehicle_inspection i
           SET previous_employee_id = CASE WHEN h.kind <> 'receive' THEN h.previous_employee_id END,
               misuse_note = COALESCE(i.misuse_note, h.misuse_note)
          FROM ksw_vehicle_custody_request h
         WHERE h.id = i.handover_id AND i.previous_employee_id IS NULL""")
    _logger.info('Inspection forms given their outgoing driver: %s', cr.rowcount)

    reliefs = Form.search([('kind', '=', 'relief'), ('state', '=', 'draft')])
    leaves = reliefs.leave_id
    for relief in reliefs:
        relief.with_context(ksw_keep_receipt_open=True)._ksw_cancel(
            _('Replaced by a vehicle receipt: the vehicle comes in to the workshop first, then the relief handover '
              'is issued (new process, 2026-12-07).'))
    receipts = Form._ksw_open_reliefs(leaves) if leaves else env['ksw.workshop.request']
    _logger.info('Vacation reliefs turned into receipts: %s → %s', ', '.join(reliefs.mapped('name')) or '-',
                 ', '.join('%s (%s)' % (r.name, r.vehicle_id.name) for r in receipts) or '-')

    drafts = Form.search([('kind', '=', 'driver_change'), ('state', '=', 'draft')])
    for form in drafts:
        form._ksw_cancel(_('Not sent to the workshop before the new process (2026-12-07). Raise it again with '
                           'Vehicle Custody ▸ Requests ▸ Change a Driver.'))
        form.message_post(body=_('This draft driver change was cancelled by the move to the new process: raise it '
                                 'again with Change a Driver.'),
                          partner_ids=form.create_uid.partner_id.ids, subtype_xmlid='mail.mt_comment')
    _logger.info('Draft driver changes cancelled: %s', ', '.join(drafts.mapped('name')) or '-')

    open_forms = Form.search([('state', 'in', ('draft', 'workshop'))])
    open_forms._sync_activities()
    env['ksw.vehicle.inspection'].search([('state', 'in', ('workshop', 'accounting'))])._sync_activities()

    if 'ksw.home.inbox.source' in env and not env.ref('KSW_backend_theme.inbox_vehicle_receipts',
                                                       raise_if_not_found=False):
        source = env['ksw.home.inbox.source'].create({
            'name': 'Vehicle receipts awaiting me', 'sequence': 71,
            'model_name': 'ksw.workshop.request', 'icon': 'fa-sign-in',
            'domain': "[('x_is_pending_my_action', '=', True)]"})
        env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': 'inbox_vehicle_receipts',
                                     'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})
