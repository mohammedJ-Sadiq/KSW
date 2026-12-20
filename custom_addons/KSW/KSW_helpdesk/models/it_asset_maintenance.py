from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ItAssetMaintenance(models.Model):
    """One repair. Opening one sends the asset to repair (keeping its holder);
    finishing the last open one brings it back, from any route: the asset's
    button, this record, or the IT ticket it came from."""
    _name = 'it.asset.maintenance'
    _description = 'IT Asset Maintenance'
    _order = 'date_start desc, id desc'

    @api.depends('asset_id', 'issue')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.asset_id.display_name,
                rec.issue,
            ])) or str(rec.id)

    asset_id = fields.Many2one('it.asset', required=True, ondelete='cascade', index=True)
    category_id = fields.Many2one(related='asset_id.category_id', store=True, readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Held By', readonly=True, copy=False,
                                  help='Who held the asset when it went to repair.')
    issue = fields.Char(required=True)
    vendor_id = fields.Many2one('res.partner', string='Repaired By')
    ticket_id = fields.Many2one('helpdesk.ticket', string='IT Ticket', index=True, copy=False)
    date_start = fields.Date(default=fields.Date.context_today, required=True)
    expected_date = fields.Date(string='Expected Back')
    date_end = fields.Date()
    days = fields.Integer(string='Days in Repair', compute='_compute_days', store=True, aggregator='avg')
    currency_id = fields.Many2one(related='asset_id.currency_id')
    cost = fields.Monetary(currency_field='currency_id')
    state = fields.Selection([
        ('in_progress', 'In Progress'),
        ('done', 'Done'),
    ], default='in_progress', required=True)
    notes = fields.Text()
    company_id = fields.Many2one(related='asset_id.company_id', store=True, readonly=True)

    @api.depends('date_start', 'date_end')
    def _compute_days(self):
        for rec in self:
            rec.days = (rec.date_end - rec.date_start).days if rec.date_start and rec.date_end else 0

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records.filtered(lambda r: r.state == 'in_progress'):
            if rec.asset_id.state == 'maintenance':
                raise UserError(_('%s is already in repair.', rec.asset_id.display_name))
            rec.employee_id = rec.asset_id.employee_id
            rec.asset_id._start_repair()
        return records

    def write(self, vals):
        res = super().write(vals)
        if vals.get('state') == 'done':
            for rec in self:
                if not rec.date_end:
                    rec.date_end = fields.Date.context_today(self)
            assets = self.asset_id.filtered(
                lambda a: not a.maintenance_ids.filtered(lambda m: m.state == 'in_progress'))
            assets._end_repair()
        return res

    def action_done(self):
        self.write({'state': 'done'})
        return {'type': 'ir.actions.act_window_close'}
