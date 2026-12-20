from odoo import api, fields, models

STATUS = [
    ('draft', 'Draft'),
    ('running', 'Running'),
    ('fully', 'Fully depreciated'),
    ('disposed', 'Disposed'),
]


class AccountAsset(models.Model):
    _inherit = 'account.asset'

    # What every pro ERP leads with; OCA only has cost, base and "residual"
    # (= still to depreciate, 0 on an asset kept at 1 SAR).
    x_book_value = fields.Monetary(
        string='Net Book Value', compute='_compute_x_book_value', store=True,
        help='Cost less accumulated depreciation (history and posted).')
    x_status = fields.Selection(
        STATUS, string='Asset Status', compute='_compute_x_status', store=True,
        help='Running: still depreciating. Fully depreciated: kept in the '
             'register at its symbolic value (1 SAR) until disposed of.')
    x_monthly_charge = fields.Monetary(string='Monthly Charge', compute='_compute_x_schedule')
    x_remaining_months = fields.Integer(string='Remaining Months', compute='_compute_x_schedule')
    x_end_date = fields.Date(string='Depreciation Ends', compute='_compute_x_schedule')
    x_posted_this_year = fields.Monetary(string='Depreciation This Year', compute='_compute_x_schedule')

    @api.depends('purchase_value', 'value_depreciated')
    def _compute_x_book_value(self):
        for asset in self:
            asset.x_book_value = asset.purchase_value - asset.value_depreciated

    @api.depends('state')
    def _compute_x_status(self):
        mapping = {'draft': 'draft', 'open': 'running', 'close': 'fully', 'removed': 'disposed'}
        for asset in self:
            asset.x_status = mapping.get(asset.state, 'draft')

    @api.depends('depreciation_line_ids.amount', 'depreciation_line_ids.move_id', 'depreciation_line_ids.line_date')
    def _compute_x_schedule(self):
        year = fields.Date.context_today(self).year
        for asset in self:
            lines = asset.depreciation_line_ids.filtered(lambda l: l.type == 'depreciate')
            todo = lines.filtered(lambda l: not l.init_entry and not l.move_id).sorted('line_date')
            asset.x_monthly_charge = todo[:1].amount if todo else 0.0
            asset.x_remaining_months = len(todo)
            asset.x_end_date = lines.sorted('line_date')[-1:].line_date or False
            asset.x_posted_this_year = sum(lines.filtered(
                lambda l: l.move_id and l.line_date.year == year).mapped('amount'))
