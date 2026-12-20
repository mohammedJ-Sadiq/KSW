import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """HR's documents step now waits for the workshop to start its request:
    drop the HR to-dos of open forms whose vehicle is not at the workshop yet."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    forms = env['ksw.vehicle.custody.request'].search([('state', 'in', ('hr', 'workshop'))])
    forms._sync_activities()
    on_hold = forms.filtered(lambda f: f._hr_waits_for_workshop() and not f.hr_done)
    _logger.info('HR-12: %s open forms re-synced, %s wait for the workshop to start (%s)',
                 len(forms), len(on_hold), ', '.join(on_hold.mapped('name')))
