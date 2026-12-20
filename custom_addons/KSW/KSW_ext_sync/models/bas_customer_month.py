"""Who sold to and collected from each BAS customer, month by month.

BAS keeps only the CURRENT assignment (COD10.SELLER / SELLER2). Customers
are reassigned between months — Miftah's Sepco accounts and Murtadha's
Snamprogetti accounts moved to the Company collector after March 2026 — so
re-reading a past month with today's assignment credits the wrong person
with every customer that had no stamped document that month.

This table is that history. The customer sync records the current month on
every run (a month freezes once it is over); a row can also be entered or
corrected by hand, and a hand-set row is never overwritten by the sync.
"""
from odoo import api, fields, models


class BASCustomerMonth(models.Model):
    _name = 'ksw.bas.customer.month'
    _description = 'BAS Customer Rep by Month'
    _order = 'month desc, bas_code'
    _rec_name = 'bas_code'

    month = fields.Date(required=True, index=True,
                        help='First day of the month.')
    bas_code = fields.Char('Customer Account', required=True, index=True)
    customer_id = fields.Many2one(
        'ksw.bas.customer', compute='_compute_customer', store=True,
        string='Customer')
    seller_code = fields.Char('Salesman Code')
    collector_code = fields.Char('Collector Code')
    term_days = fields.Integer(
        'Payment Term (Days)',
        help='The customer\'s payment term that month (BAS changes it too: '
             '120301435 was 30 days in March 2026, 120 today). 0 = not '
             'recorded: today\'s BAS term is used.')
    source = fields.Selection([
        ('sync', 'BAS sync'),
        ('manual', 'Entered by hand'),
    ], default='manual', required=True,
        help='Rows from the BAS sync follow BAS while the month is open; '
             'a row entered or corrected by hand is never overwritten.')
    note = fields.Char()

    _month_code_unique = models.Constraint(
        'UNIQUE(month, bas_code)',
        'A customer has one assignment per month.')

    @api.depends('bas_code')
    def _compute_customer(self):
        Customer = self.env['ksw.bas.customer']
        by_code = {c.bas_code: c for c in Customer.search(
            [('bas_code', 'in', self.mapped('bas_code'))])}
        for rec in self:
            rec.customer_id = by_code.get(rec.bas_code, Customer)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('month'):
                vals['month'] = fields.Date.to_date(
                    vals['month']).replace(day=1)
        return super().create(vals_list)

    def write(self, vals):
        if 'month' in vals and vals['month']:
            vals['month'] = fields.Date.to_date(vals['month']).replace(day=1)
        if not self.env.context.get('ksw_bas_month_sync') and (
                {'seller_code', 'collector_code', 'term_days'} & set(vals)):
            vals = dict(vals, source='manual')
        return super().write(vals)

    @api.model
    def _record_current_month(self):
        """Stamp this month's assignment of every customer from BAS."""
        month = fields.Date.context_today(self).replace(day=1)
        existing = {r.bas_code: r for r in self.search(
            [('month', '=', month)])}
        to_create = []
        for c in self.env['ksw.bas.customer'].search([]):
            row = existing.get(c.bas_code)
            vals = {'seller_code': c.seller_code or '',
                    'collector_code': c.collector_code or '',
                    'term_days': c.invoice_term_days or 0}
            if row is None:
                to_create.append(dict(vals, month=month, bas_code=c.bas_code,
                                      source='sync'))
            elif row.source == 'sync' and (
                    row.seller_code != vals['seller_code']
                    or row.collector_code != vals['collector_code']
                    or row.term_days != vals['term_days']):
                row.with_context(ksw_bas_month_sync=True).write(vals)
        if to_create:
            self.create(to_create)

    @api.model
    def _for_month(self, period):
        """``{bas_code: (seller_code, collector_code, term_days)}``."""
        month = fields.Date.to_date(period).replace(day=1)
        return {r.bas_code: (r.seller_code or '', r.collector_code or '',
                             r.term_days or 0)
                for r in self.sudo().search([('month', '=', month)])}
