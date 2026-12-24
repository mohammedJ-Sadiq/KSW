from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """All Requests holds everything that waits for the workshop manager
    (user, 2026-12-24): no "repairs only" filter when it opens, and a card
    for each handover form already at the workshop with no receipt behind it."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Written by a <function> this version no longer has; dropping it does not
    # undo what it wrote.
    env.ref('KSW_workshop.action_ksw_workshop_request_all').write({
        'context': "{'search_default_filter_new': 1, 'search_default_filter_in_progress': 1}"})
    env['ksw.workshop.request']._ksw_open_for_handover(env['ksw.vehicle.custody.request'].search([
        ('state', '=', 'workshop'), ('workshop_request_id', '=', False)]))
