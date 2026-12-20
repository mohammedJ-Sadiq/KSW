import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Open forms of private vehicles drop the Operation Card and Driver Card
    lines (public transport papers); signed history stays as it was."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    forms = env['ksw.vehicle.custody.request'].search([('state', 'in', ('draft', 'hr', 'workshop'))])
    before = len(forms.document_ids)
    forms._sync_document_lines()
    _logger.info('HR-12: %s open forms, %s document lines removed', len(forms), before - len(forms.document_ids))
