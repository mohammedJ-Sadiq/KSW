"""Helpdesk on Home (Dec 2026): the source was "open tickets assigned to me",
so a new ticket waited on nobody (KSWCO: 36 of 60 closed tickets were never
assigned). It now reads the ticket's own x_is_pending_my_action. The record
is noupdate in KSW_backend_theme, so the change is written here."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    source = env.ref('KSW_backend_theme.inbox_helpdesk_tickets', raise_if_not_found=False)
    if not source:
        return
    source.write({'name': 'Helpdesk tickets waiting for me',
                  'domain': "[('x_is_pending_my_action', '=', True)]"})
    source.update_field_translations('name', {'ar_001': 'تذاكر دعم فني بانتظاري'})
