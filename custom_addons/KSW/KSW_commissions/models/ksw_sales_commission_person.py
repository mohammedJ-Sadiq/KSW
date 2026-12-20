"""The month per person, as the workbook's summary sheet (اجماليات) shows it.

The sheet's lines are the commission SECTIONS — a person can sit in three
(Salesman / Collector / Salesman & Collector), and each line only carries
what its section pays on: sales on the Salesman line, collection target and
collected on the collection lines. This row is the person's whole month:
every sale credited to him against his sales target, and his collections,
whichever section they fall in. Rebuilt by every Pull from BAS.
"""
from odoo import api, fields, models


class KswSalesCommissionPerson(models.Model):
    _name = 'ksw.sales.commission.person'
    _description = 'Sales & Collection: month per person'
    _order = 'sequence, employee_id'

    @api.depends('sheet_id', 'employee_id')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = ' · '.join(filter(None, [
                rec.sheet_id.display_name,
                rec.employee_id.name,
            ])) or str(rec.id)

    sheet_id = fields.Many2one(
        'ksw.sales.commission.sheet', required=True, ondelete='cascade',
        index=True)
    sequence = fields.Integer(default=10)
    employee_id = fields.Many2one('hr.employee', required=True)
    currency_id = fields.Many2one(related='sheet_id.currency_id')
    target_sales = fields.Monetary('Sales Target')
    achieved_sales = fields.Monetary('Sales',
                                     help='Every sale credited to him this '
                                          'month, whichever section, after '
                                          'sales adjustments.')
    ytd_sales = fields.Monetary(
        'Sales This Year',
        help='January to this month: months with their own sheet as that '
             'sheet says, others read from BAS.')
    sales_pct = fields.Float('Sales %', compute='_compute_pct')
    target_collection = fields.Monetary('Collection Target')
    achieved_collection = fields.Monetary('Collected')
    collection_pct = fields.Float('Collection %', compute='_compute_pct')
    total_commission = fields.Monetary(
        'Commission', compute='_compute_commission',
        help='Sum of his section lines.')

    @api.depends('target_sales', 'achieved_sales', 'target_collection',
                 'achieved_collection')
    def _compute_pct(self):
        for rec in self:
            rec.sales_pct = (rec.achieved_sales / rec.target_sales * 100.0
                             if rec.target_sales else 0.0)
            rec.collection_pct = (
                rec.achieved_collection / rec.target_collection * 100.0
                if rec.target_collection else 0.0)

    @api.depends('sheet_id.line_ids.total_commission', 'employee_id')
    def _compute_commission(self):
        for rec in self:
            rec.total_commission = sum(rec.sheet_id.line_ids.filtered(
                lambda l: l.employee_id == rec.employee_id
            ).mapped('total_commission'))
