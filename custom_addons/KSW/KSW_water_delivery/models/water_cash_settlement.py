"""Cash sales reach the ledger once a month, as BAS does it (Dec 2026).

BAS posts nothing for a cash delivery note (600/2). On the last day of the
month accounting enters one voucher (018) with three lines per branch till:

    Dr  the till            the month's cash notes, VAT included
        Cr  Cash Sales      4101150002, tagged with the branch cost centre
        Cr  VAT             2119010004

This is that voucher. A settlement collects a month's delivered cash notes,
shows the three amounts per branch, and posts one journal entry dated the last
day of the month. The VAT is taken out of the month's total, not added up note
by note, which is how BAS gets its figure.

The notes are *claimed* (`x_cash_settlement_id`) when the settlement is
prepared, so what is posted is exactly what was on the screen. A note that
arrives later (an offline phone, a held delivery) stays free: Refresh takes it,
or the next month's settlement does.

ZATCA is not part of this: nothing here sends a cash note to ZATCA. BAS issues
the live invoices.
"""
from markupsafe import Markup

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command, Domain
from odoo.addons.KSW_form_guide import at_field

BILLING = 'KSW_water_delivery.group_water_billing'
_BUTTON_FIELDS = {'date_from', 'company_id', 'state', 'move_id', 'line_ids', 'dispatch_ids',
                  'posted_by', 'posted_on'}


class ResCompany(models.Model):
    _inherit = 'res.company'

    x_cash_sales_account_id = fields.Many2one(
        'account.account', string='Cash Sales Account',
        domain="[('account_type', 'in', ('income', 'income_other'))]",
        help='Credited with the month\'s cash sales of every branch, before VAT.')
    x_cash_sales_vat_account_id = fields.Many2one(
        'account.account', string='VAT on Cash Sales Account',
        help='Credited with the VAT of the month\'s cash sales. Empty: the tax\'s own account.')

    @api.model
    def _ksw_default_cash_sales_accounts(self):
        """The two accounts BAS uses, where the chart has them. Fills empty only."""
        Account = self.env['account.account']
        for company in self.search([]):
            for field, code in (('x_cash_sales_account_id', '4101150002'),
                                ('x_cash_sales_vat_account_id', '2119010004')):
                if not company[field]:
                    company[field] = Account.with_company(company).search([
                        *Account._check_company_domain(company), ('code', '=', code)], limit=1)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    x_cash_sales_account_id = fields.Many2one(
        related='company_id.x_cash_sales_account_id', readonly=False)
    x_cash_sales_vat_account_id = fields.Many2one(
        related='company_id.x_cash_sales_vat_account_id', readonly=False)


class KswWaterCashSettlement(models.Model):
    _name = 'ksw.water.cash.settlement'
    _description = 'Cash Sales Settlement'
    _inherit = ['mail.thread', 'ksw.water.pending.mixin']
    _order = 'date_to desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date_from = fields.Date(
        string='Month', required=True, default=lambda self: self._default_month(),
        help='Any day of the month to settle.')
    date_to = fields.Date(string='Posting Date', compute='_compute_date_to', store=True,
                          help='The last day of the month.')
    state = fields.Selection([('draft', 'To Post'), ('posted', 'Posted')], string='Status',
                             default='draft', required=True, readonly=True, copy=False, tracking=True)
    line_ids = fields.One2many('ksw.water.cash.settlement.line', 'settlement_id',
                               string='Branches', readonly=True)
    dispatch_ids = fields.One2many('ksw.water.dispatch', 'x_cash_settlement_id',
                                   string='Cash Notes', readonly=True)
    note_count = fields.Integer(string='Cash Notes', compute='_compute_totals', store=True)
    amount_total = fields.Monetary(string='Total', compute='_compute_totals', store=True)
    amount_untaxed = fields.Monetary(string='Before VAT', compute='_compute_totals', store=True)
    amount_tax = fields.Monetary(string='VAT', compute='_compute_totals', store=True)
    waiting_count = fields.Integer(
        compute='_compute_waiting_count', compute_sudo=True,
        help='Delivered cash notes up to this month that no settlement holds yet.')
    move_id = fields.Many2one('account.move', string='Journal Entry', readonly=True, copy=False,
                              index='btree_not_null')
    posted_by = fields.Many2one('res.users', readonly=True, copy=False)
    posted_on = fields.Datetime(readonly=True, copy=False)

    _month_uniq = models.Constraint('UNIQUE(company_id, date_to)',
                                    'This month already has its cash sales settlement.')

    # ------------------------------------------------------------------
    @api.model
    def _default_month(self):
        return fields.Date.context_today(self).replace(day=1) - relativedelta(months=1)

    @api.depends('date_from')
    def _compute_date_to(self):
        for rec in self:
            rec.date_to = rec.date_from and rec.date_from + relativedelta(day=31)

    @api.depends('date_to')
    def _compute_name(self):
        for rec in self:
            rec.name = rec.date_to and 'CASH/%s' % rec.date_to.strftime('%Y/%m')

    @api.depends('line_ids.note_count', 'line_ids.amount_total', 'line_ids.amount_untaxed',
                 'line_ids.amount_tax')
    def _compute_totals(self):
        for rec in self:
            for field in ('note_count', 'amount_total', 'amount_untaxed', 'amount_tax'):
                rec[field] = sum(rec.line_ids.mapped(field))

    @api.depends('state', 'date_to', 'dispatch_ids')
    def _compute_waiting_count(self):
        Dispatch = self.env['ksw.water.dispatch']
        for rec in self:
            rec.waiting_count = Dispatch.search_count(rec._waiting_domain()) \
                if rec.state == 'draft' and rec.date_to else 0

    @api.model
    def _pending_domain(self):
        if not self.env.user.has_group(BILLING):
            return Domain.FALSE
        return Domain('state', '=', 'draft') & Domain(
            'date_to', '<', fields.Date.context_today(self))

    def _waiting_domain(self):
        """Delivered cash notes up to the month's end that nothing has booked.
        No lower bound: a note that came in after its own month was settled is
        booked with the next one, never lost."""
        self.ensure_one()
        return [('x_is_cash', '=', True), ('state', '=', 'delivered'),
                ('picking_id.state', '=', 'done'),
                ('picking_id.x_delivery_date', '<=', self.date_to),
                ('company_id', '=', self.company_id.id),
                ('x_cash_settlement_id', '=', False),
                # Sold before December 2026: already invoiced one by one.
                ('x_cash_payment_id', '=', False), ('x_cash_invoice_id', '=', False)]

    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su:
                for field in _BUTTON_FIELDS - {'date_from', 'company_id'}:
                    vals.pop(field, None)
            if vals.get('date_from'):
                vals['date_from'] = fields.Date.to_date(vals['date_from']).replace(day=1)
        records = super().create(vals_list)
        records._collect_notes()
        return records

    def write(self, vals):
        if not self.env.su and _BUTTON_FIELDS & set(vals):
            raise UserError(_('A settlement is changed with its buttons only. For another '
                              'month, create that month\'s settlement.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_draft(self):
        if any(rec.state == 'posted' for rec in self):
            raise UserError(_('A posted settlement cannot be deleted. Reopen it first.'))

    def _check_role(self, xmlid, message):
        if not self.env.su and not self.env.user.has_group(xmlid):
            raise UserError(message)

    def _collect_notes(self):
        """Claim the waiting notes and total them per branch."""
        Dispatch = self.env['ksw.water.dispatch'].sudo()
        for rec in self.sudo():
            Dispatch.search(rec._waiting_domain()).write({'x_cash_settlement_id': rec.id})
            totals = {}
            for branch, product, amount, count in Dispatch._read_group(
                    [('x_cash_settlement_id', '=', rec.id)],
                    ['picking_type_id', 'product_id'], ['x_cash_received:sum', '__count']):
                taxes = product.taxes_id.filtered(
                    lambda t: t.company_id in (rec.company_id | rec.company_id.parent_ids))
                key = (branch.warehouse_id, taxes)
                total = totals.setdefault(key, [0.0, 0])
                total[0] += amount
                total[1] += count
            commands = [Command.clear()]
            for (warehouse, taxes), (amount, count) in sorted(
                    totals.items(), key=lambda item: (item[0][0].name, item[0][1].ids)):
                amount = rec.currency_id.round(amount)
                rate = sum(taxes.filtered(lambda t: t.amount_type == 'percent').mapped('amount'))
                untaxed = rec.currency_id.round(amount / (1 + rate / 100.0))
                commands.append(Command.create({
                    'warehouse_id': warehouse.id, 'tax_ids': [Command.set(taxes.ids)],
                    'note_count': count, 'amount_total': amount, 'amount_untaxed': untaxed,
                    'amount_tax': rec.currency_id.round(amount - untaxed)}))
            rec.line_ids = commands

    def action_refresh(self):
        self._check_role(BILLING, _('Only Water Delivery Billing prepares the settlement.'))
        if any(rec.state != 'draft' for rec in self):
            raise UserError(_('This settlement is already posted.'))
        self._collect_notes()

    def action_post(self):
        self._check_role(BILLING, _('Only Water Delivery Billing posts the settlement.'))
        for rec in self.sudo():
            if rec.state != 'draft':
                raise UserError(_('This settlement is already posted.'))
            if rec.date_to >= fields.Date.context_today(self):
                raise UserError(_('The month is not over yet: post it from %s.',
                                  fields.Date.to_string(rec.date_to + relativedelta(days=1))))
            if not rec.line_ids:
                raise UserError(_('There are no cash notes to settle for this month.'))
            move = self.env['account.move'].sudo().create(rec._prepare_move())
            move.action_post()
            rec.write({'state': 'posted', 'move_id': move.id, 'posted_by': self.env.uid,
                       'posted_on': fields.Datetime.now()})
            move.message_post(body=_('Month-end settlement of %(count)s cash delivery notes: %(name)s.',
                                     count=rec.note_count, name=rec.name))

    def action_reopen(self):
        self._check_role('account.group_account_manager',
                         _('Only the Accounting Administrator reopens a posted settlement.'))
        for rec in self.sudo().filtered(lambda r: r.state == 'posted'):
            move = rec.move_id
            rec.write({'state': 'draft', 'move_id': False, 'posted_by': False, 'posted_on': False})
            move.button_draft()
            move.button_cancel()
            rec.message_post(body=Markup('<b>%s</b> %s') % (_('Reopened. Entry cancelled:'), move.name))

    def _prepare_move(self):
        self.ensure_one()
        company = self.company_id
        sales = company.x_cash_sales_account_id
        if not sales:
            raise UserError(_('Set the Cash Sales Account first: Settings ▸ Accounting ▸ '
                              'Cash Sales Settlement.'))
        journal = self.env['account.journal'].search([
            ('type', '=', 'general'), ('code', '=', 'MISC'), ('company_id', '=', company.id)], limit=1) \
            or self.env['account.journal'].search([
                ('type', '=', 'general'), ('company_id', '=', company.id)], limit=1)
        lines = []
        for line in self.line_ids:
            lines += line._prepare_move_lines(sales, company.x_cash_sales_vat_account_id)
        return {
            'move_type': 'entry', 'journal_id': journal.id, 'company_id': company.id,
            'date': self.date_to, 'line_ids': [Command.create(vals) for vals in lines],
            'ref': _('Cash sales %(month)s', month=self.date_to.strftime('%m/%Y')),
        }

    # ------------------------------------------------------------------
    @api.model
    def _cron_prepare_last_month(self):
        """Prepare last month's settlement where there is something to settle,
        so it shows up on the billing clerk's Home. Safe to run every day."""
        month = self._default_month()
        for company in self.env['res.company'].search([]):
            if self.search_count([('company_id', '=', company.id),
                                  ('date_from', '=', month)], limit=1):
                continue
            draft = self.new({'company_id': company.id, 'date_from': month})
            if self.env['ksw.water.dispatch'].search_count(draft._waiting_domain(), limit=1):
                self.create({'company_id': company.id, 'date_from': month})

    def action_view_notes(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Cash Notes'),
            'res_model': 'ksw.water.dispatch', 'view_mode': 'list,form',
            'domain': [('x_cash_settlement_id', '=', self.id)],
            'context': {'create': False},
        }

    def action_view_move(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move',
                'view_mode': 'form', 'res_id': self.move_id.id}


class KswWaterCashSettlementLine(models.Model):
    _name = 'ksw.water.cash.settlement.line'
    _description = 'Cash Sales Settlement: Branch'
    _order = 'id'
    _rec_name = 'warehouse_id'

    settlement_id = fields.Many2one('ksw.water.cash.settlement', required=True,
                                    ondelete='cascade', index=True)
    currency_id = fields.Many2one(related='settlement_id.currency_id')
    warehouse_id = fields.Many2one('stock.warehouse', string='Branch', required=True)
    till_account_id = fields.Many2one(
        related='warehouse_id.x_cash_journal_id.default_account_id', string='Till')
    tax_ids = fields.Many2many('account.tax', string='Tax')
    note_count = fields.Integer(string='Cash Notes')
    amount_total = fields.Monetary(string='Till (with VAT)')
    amount_untaxed = fields.Monetary(string='Cash Sales')
    amount_tax = fields.Monetary(string='VAT')

    def _prepare_move_lines(self, sales_account, vat_account):
        """The branch's three lines, as on the BAS voucher: till, sales, VAT."""
        self.ensure_one()
        branch = self.warehouse_id
        till = branch.x_cash_journal_id.default_account_id
        if not till:
            raise at_field(UserError(_('%s has no cash till. Set it on the branch.',
                                       branch.display_name)), branch, 'x_cash_journal_id')
        label = _('Cash sales %(month)s, %(branch)s',
                  month=self.settlement_id.date_to.strftime('%m/%Y'), branch=branch.name)
        cost_centre = branch.x_analytic_account_id
        lines = [
            {'name': label, 'account_id': till.id, 'debit': self.amount_total, 'credit': 0.0},
            {'name': label, 'account_id': sales_account.id, 'debit': 0.0,
             'credit': self.amount_untaxed, 'tax_ids': [Command.set(self.tax_ids.ids)],
             'tax_tag_ids': [Command.set(self.tax_ids.get_tax_tags(False, 'base').ids)],
             'analytic_distribution': {str(cost_centre.id): 100.0} if cost_centre else False},
        ]
        if self.amount_tax:
            tax = self.tax_ids.filtered('amount')
            repartition = tax.invoice_repartition_line_ids.filtered(
                lambda r: r.repartition_type == 'tax')
            if len(repartition) != 1:
                raise UserError(_('The cash sales of %s carry more than one tax. Only one VAT '
                                  'rate per product can be settled.', branch.display_name))
            lines.append({
                'name': label, 'account_id': (vat_account or repartition.account_id).id,
                'debit': 0.0, 'credit': self.amount_tax,
                'tax_repartition_line_id': repartition.id,
                'tax_tag_ids': [Command.set(repartition.tag_ids.ids)],
                'tax_base_amount': self.amount_untaxed,
            })
        return lines


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    x_water_cash = fields.Boolean(
        string='Water Cash Sale', readonly=True, copy=False,
        help='Paid at the desk and booked by the month-end cash settlement: never invoiced.')


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    @api.depends('order_id.x_water_cash')
    def _compute_qty_to_invoice(self):
        """Nothing to invoice on a cash note: the settlement books it, and an
        invoice from Sales or from month-end billing would book it twice."""
        cash = self.filtered('order_id.x_water_cash')
        super(SaleOrderLine, self - cash)._compute_qty_to_invoice()
        cash.qty_to_invoice = 0.0

    @api.depends('order_id.x_water_cash')
    def _compute_invoice_status(self):
        # sale_stock calls a fully delivered line with nothing left "Invoiced".
        cash = self.filtered('order_id.x_water_cash')
        super(SaleOrderLine, self - cash)._compute_invoice_status()
        cash.invoice_status = 'no'


class AccountMove(models.Model):
    _inherit = 'account.move'

    x_cash_settlement_ids = fields.One2many('ksw.water.cash.settlement', 'move_id',
                                            string='Cash Sales Settlement', readonly=True)

    def _check_not_cash_settlement(self):
        """Undoing the entry alone would leave its settlement reading Posted,
        and its notes booked nowhere. Reopen frees both; it marks the
        settlement To Post first, so its own reset passes here."""
        settled = self.sudo().x_cash_settlement_ids.filtered(lambda s: s.state == 'posted')
        if settled:
            raise UserError(_('This entry is the cash sales settlement %s. Use Reopen on the '
                              'settlement instead.', ', '.join(settled.mapped('name'))))

    def button_draft(self):
        self._check_not_cash_settlement()
        return super().button_draft()

    def _reverse_moves(self, default_values_list=None, cancel=False):
        self._check_not_cash_settlement()
        return super()._reverse_moves(default_values_list=default_values_list, cancel=cancel)

    def action_view_cash_settlement(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ksw.water.cash.settlement',
                'view_mode': 'form', 'res_id': self.x_cash_settlement_ids[:1].id}
