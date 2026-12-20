"""The HR Desk's "IT Problem or Request" card opens the IT catalogue. End
stage: KSW_hr_helpdesk loads after this module (pitfall #45)."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'ksw.hr.desk.category' not in env:
        return
    card = env.ref('KSW_hr_helpdesk.cat_it', raise_if_not_found=False)
    if card:
        card.write({'redirect_action': 'KSW_helpdesk.action_it_catalogue', 'redirect_new_form': False})
