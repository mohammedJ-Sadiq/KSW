"""An asset's tickets (IT uplift, Dec 2026): the history on the asset, and a
repeat-fault flag (three tickets in 90 days), the point at which ITIL problem
management asks whether to repair again or replace."""
from datetime import timedelta

from odoo import api, fields, models

REPEAT_THRESHOLD = 3


class ItAsset(models.Model):
    _inherit = 'it.asset'

    x_ticket_ids = fields.One2many('helpdesk.ticket', 'asset_id', string='Ticket History')
    x_ticket_count = fields.Integer(string='Tickets', compute='_compute_ticket_counts')
    x_recent_ticket_count = fields.Integer(string='Tickets (90 Days)', compute='_compute_ticket_counts',
                                           search='_search_repeat_faults')
    x_repeat_faults = fields.Boolean(string='Repeated Faults', compute='_compute_ticket_counts',
                                     search='_search_repeat_faults',
                                     help='Three or more tickets in 90 days: repair again or replace?')

    def _compute_ticket_counts(self):
        Ticket = self.env['helpdesk.ticket'].sudo()
        since = fields.Datetime.now() - timedelta(days=90)
        total = dict(Ticket._read_group([('asset_id', 'in', self.ids)], ['asset_id'], ['__count']))
        recent = dict(Ticket._read_group([('asset_id', 'in', self.ids), ('create_date', '>=', since)],
                                         ['asset_id'], ['__count']))
        for asset in self:
            asset.x_ticket_count = total.get(asset, 0)
            asset.x_recent_ticket_count = recent.get(asset, 0)
            asset.x_repeat_faults = recent.get(asset, 0) >= REPEAT_THRESHOLD

    def _search_repeat_faults(self, operator, value):
        since = fields.Datetime.now() - timedelta(days=90)
        rows = self.env['helpdesk.ticket'].sudo()._read_group([('create_date', '>=', since), ('asset_id', '!=', False)],
                                                              ['asset_id'], ['__count'])
        ids = [a.id for a, n in rows if n >= REPEAT_THRESHOLD]
        positive = operator in ('=', 'in') and bool(value if operator == '=' else any(value))
        return [('id', 'in' if positive else 'not in', ids)]

    def action_view_tickets(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'helpdesk.ticket', 'name': self.display_name,
                'view_mode': 'list,form', 'domain': [('asset_id', '=', self.id)],
                'context': {'default_asset_id': self.id}}
