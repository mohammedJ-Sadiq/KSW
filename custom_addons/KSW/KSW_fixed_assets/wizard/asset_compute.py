from odoo import api, fields, models


class AccountAssetCompute(models.TransientModel):
    _inherit = 'account.asset.compute'

    # A preview before posting: SAP's depreciation run shows the same in its
    # test run; posting blind is how a month gets posted twice or not at all.
    x_last_posted = fields.Date(string='Last Month Posted', compute='_compute_x_preview')
    x_lines_to_post = fields.Integer(string='Lines to Post', compute='_compute_x_preview')
    x_amount_to_post = fields.Monetary(string='Amount to Post', compute='_compute_x_preview')
    x_assets_to_post = fields.Integer(string='Assets', compute='_compute_x_preview')
    currency_id = fields.Many2one('res.currency', default=lambda s: s.env.company.currency_id)

    @api.depends('date_end')
    def _compute_x_preview(self):
        Line = self.env['account.asset.line']
        for wiz in self:
            base = [('asset_id.company_id', '=', self.env.company.id), ('type', '=', 'depreciate'),
                    ('init_entry', '=', False)]
            last = Line.search(base + [('move_check', '=', True)], order='line_date desc', limit=1)
            wiz.x_last_posted = last.line_date or False
            todo = Line.search(base + [('move_check', '=', False), ('asset_id.state', '=', 'open'),
                                       ('line_date', '<=', wiz.date_end or fields.Date.today())]) if wiz.date_end else Line
            wiz.x_lines_to_post = len(todo)
            wiz.x_amount_to_post = sum(todo.mapped('amount'))
            wiz.x_assets_to_post = len(todo.asset_id)
