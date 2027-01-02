"""One side of one stock movement, as the Stock Movement screen lists it.

A snapshot taken by the selection screen (``ksw.stock.movement.wizard``) for
one run: Show reads the moves for exactly that selection, and the rows go away
with the run. Nothing else in Odoo reads them.

A movement between two of the chosen stocks is two rows -- Out at the one it
left, In at the one it reached -- so grouping by location gives each stock its
own balance and the Net column over all of them nets the transfer to zero.
"""
from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import formatLang

#: What happened, in the words of the warehouse. Opening rows have none.
OPERATIONS = [
    ('receipt', 'Receipt'),
    ('delivery', 'Delivery'),
    ('internal', 'Internal Transfer'),
    ('adjustment', 'Stock Count'),
    ('scrap', 'Scrap'),
    ('production', 'Production'),
    ('other', 'Other Movement'),
]


class KswStockMovementLine(models.TransientModel):
    _name = 'ksw.stock.movement.line'
    _inherit = ['ksw.report.line.mixin']
    _description = 'Stock Movement Line'
    _order = 'date, sequence, id'
    # A report can stay open on someone's screen for a working day.
    _transient_max_hours = 12.0

    wizard_id = fields.Many2one(
        'ksw.stock.movement.wizard', required=True, ondelete='cascade', index=True)
    # Opening rows sort before the movements of their first day.
    sequence = fields.Integer(default=10)

    date = fields.Date(string='Date', readonly=True)
    kind = fields.Selection([
        ('opening', 'Opening Balance'),
        ('in', 'In'),
        ('out', 'Out'),
    ], string='Movement', readonly=True)
    state = fields.Selection([
        ('done', 'Done'),
        ('pending', 'Not Yet Validated'),
    ], string='Status', readonly=True)

    operation = fields.Selection(
        OPERATIONS, string='Operation', readonly=True,
        help='What the movement was: a receipt from a supplier, a delivery to '
             'a customer, a transfer between our own stocks, a stock count...')

    reference = fields.Char(string='Document', readonly=True)
    # The move behind the row: where the document flow (order, transfer,
    # invoice) is read from when the row is opened.
    move_id = fields.Many2one('stock.move', string='Stock Move', readonly=True)
    picking_id = fields.Many2one('stock.picking', string='Transfer', readonly=True)
    picking_type_id = fields.Many2one('stock.picking.type', string='Operation Type', readonly=True)
    origin = fields.Char(string='Source Document', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Partner', readonly=True)

    location_id = fields.Many2one(
        'stock.location', string='Location', readonly=True,
        help='The chosen stock this row moved into or out of.')
    other_location_id = fields.Many2one(
        'stock.location', string='From / To', readonly=True,
        help='Where it came from (In) or went to (Out).')
    # Whether the other end is one of our own stocks (a transfer) or the
    # outside world (customers, suppliers, the count): the row names both
    # ends only for a transfer.
    other_is_stock = fields.Boolean(readonly=True)
    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', readonly=True)

    product_id = fields.Many2one('product.product', string='Item', readonly=True)
    item_code = fields.Char(string='Item Code', readonly=True)
    categ_id = fields.Many2one('product.category', string='Item Category', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    qty_in = fields.Float(string='In', readonly=True, aggregator='sum',
                          digits='Product Unit')
    qty_out = fields.Float(string='Out', readonly=True, aggregator='sum',
                           digits='Product Unit')
    qty_net = fields.Float(
        string='Net', readonly=True, aggregator='sum', digits='Product Unit',
        help='In minus Out. Summed per item with the opening row, it is the '
             'balance at the end of the period.')

    # What was left of the item in this stock right after the movement: the
    # stock card's last column. Stated on done rows of items whose stock Odoo
    # tracks (``balance_rows`` says which), and counted over every movement of
    # the item in the stock, whatever the report was narrowed to.
    balance = fields.Float(
        string='Balance', readonly=True, aggregator='max', digits='Product Unit',
        help='What was left of the item in this stock right after the movement. '
             'On a group of one item, what was left at the end of the period.')
    balance_rows = fields.Integer(string='Rows with a Balance', readonly=True, aggregator='sum')
    # What was left at the end of the period, the same figure on every row it
    # is about, so a group header reads it off its rows (their maximum): in
    # this stock, in this warehouse, and of the item over the stocks listed.
    balance_location = fields.Float(
        string='Closing Balance (Location)', readonly=True, aggregator='max',
        digits='Product Unit')
    balance_warehouse = fields.Float(
        string='Closing Balance (Warehouse)', readonly=True, aggregator='max',
        digits='Product Unit')
    balance_item = fields.Float(
        string='Closing Balance (Item)', readonly=True, aggregator='max',
        digits='Product Unit')

    # The price of the order behind the movement: the sales order line for a
    # delivery, the purchase order line for a receipt. Empty for transfers and
    # adjustments, which carry no price.
    currency_id = fields.Many2one('res.currency', string='Currency', readonly=True)
    price_unit = fields.Float(
        string='Unit Price (excl. VAT)', readonly=True, aggregator=False,
        digits='Product Price',
        help='Per unit of the item, after discount, before VAT, from the sales '
             'or purchase order line the movement belongs to.')
    amount_untaxed = fields.Monetary(string='Total (excl. VAT)', readonly=True,
                                     aggregator='sum', currency_field='currency_id')
    amount_tax = fields.Monetary(string='VAT', readonly=True, aggregator='sum',
                                 currency_field='currency_id')
    amount_total = fields.Monetary(string='Total incl. VAT', readonly=True,
                                   aggregator='sum', currency_field='currency_id')

    # The invoice that billed it, kept as an id and a name: a stock user may
    # have no right to read account.move, and a relation to it would fail on
    # his screen. The Invoice button is shown to accounting only.
    invoice_move_id = fields.Integer(string='Invoice ID', readonly=True)
    invoice_name = fields.Char(string='Invoice', readonly=True)
    # A receipt's vendor bill as well as a delivery's customer invoice: the
    # date and the reference (the supplier's / BAS number) are what a clerk
    # matches the paper against.
    invoice_date = fields.Date(string='Invoice Date', readonly=True)
    invoice_ref = fields.Char(string='Invoice Reference', readonly=True)

    invoice_status = fields.Selection([
        ('invoiced', 'Invoiced'),
        ('to invoice', 'To Invoice'),
        ('upselling', 'Upselling Opportunity'),
        ('no', 'Nothing to Invoice'),
    ], string='Invoice Status', readonly=True,
        help='For a delivery made from a sales order, or a receipt from a '
             'purchase order: whether that order line has been invoiced (billed) yet.')

    # ------------------------------------------------------------------
    # Open the document behind the row
    # ------------------------------------------------------------------
    def _picking_form_ref(self):
        """The form to show the delivery in. Bridges override it (a water
        delivery note has its own)."""
        return False

    def action_open_picking(self):
        self.ensure_one()
        return self._open_action(self.picking_id, self._picking_form_ref())

    def action_open_invoice(self):
        self.ensure_one()
        invoice = self.env['account.move'].browse(self.invoice_move_id).exists()
        return self._open_action(invoice, 'account.view_move_form')

    # ------------------------------------------------------------------
    # The row opened beside the list: the documents before and after it,
    # and every fact the columns leave out
    # ------------------------------------------------------------------
    def _operation_label(self):
        return self._selection_label(self, 'operation') or self._selection_label(self, 'kind')

    def _row_move(self):
        """The stock move of the row. Rows taken before the move was kept on
        them fall back to the transfer's move of that item."""
        self.ensure_one()
        move = self.move_id.sudo()
        if not move and self.picking_id:
            move = self.picking_id.sudo().move_ids.filtered(
                lambda m: m.product_id == self.product_id)[:1]
        return move

    def _flow_docs(self):
        """The documents this movement came from and led to, in order: the
        order, the transfer itself, then what billed it. Bridges add theirs
        (a water note's dispatch)."""
        self.ensure_one()
        docs = []
        move = self._row_move()
        picking = self.picking_id.sudo()
        line, move_type = self.env['ksw.stock.movement.wizard']._order_line(move) if move else (False, False)
        sale = move_type == 'out_invoice'
        if line:
            order = line.order_id
            docs.append(self._flow_doc(
                order, _('Sales Order') if sale else _('Purchase Order'),
                date=order.date_order, status=self._selection_label(order, 'state')))
        if picking:
            docs.append(self._flow_doc(
                picking, self._operation_label() or _('Transfer'),
                date=picking.date_done or picking.scheduled_date,
                status=self._selection_label(picking, 'state'),
                current=True, form_ref=self._picking_form_ref()))
        else:
            docs.append({
                'key': 'row,%s' % self.id, 'kind': self._operation_label(),
                'name': self.reference or '', 'date': self._day(self.date),
                'status': self._selection_label(self, 'state'), 'current': True, 'action': False,
            })
        if line:
            invoices = line.invoice_lines.move_id.filtered(
                lambda m: m.move_type == move_type and m.state != 'cancel').sorted('id')
            for invoice in invoices:
                docs.append(self._invoice_doc(invoice, sale))
        return docs

    def _invoice_doc(self, invoice, sale=True):
        doc = self._flow_doc(
            invoice, _('Invoice') if sale else _('Vendor Bill'), date=invoice.invoice_date,
            status=self._selection_label(invoice, 'state'), form_ref='account.view_move_form')
        # Its number alone: the display name adds the reference in brackets,
        # which here is the document one step up the same flow.
        if invoice.name and invoice.name != '/':
            doc['name'] = invoice.name
        # Whether it was paid is accounting's to see.
        if doc['action'] and invoice.state == 'posted':
            doc['status'] = self._selection_label(invoice, 'payment_state') or doc['status']
        return doc

    def _quantity_text(self, qty):
        return '%s %s' % (formatLang(self.env, qty, dp='Product Unit'), self.uom_id.sudo().name or '')

    def _peek_sections(self):
        """The facts of the row, in titled blocks. Empty values are left out
        by the panel, and bridges add their own blocks."""
        self.ensure_one()
        out = self.kind == 'out'
        source, destination = (
            (self.location_id, self.other_location_id) if out
            else (self.other_location_id, self.location_id))
        movement = [
            self._fact(_('Item'), self.product_id.display_name, 'product_id', self.product_id),
            self._fact(_('In') if self.kind != 'out' else _('Out'),
                       self._quantity_text(self.qty_out if out else self.qty_in)),
        ]
        if self.balance_rows and self.kind != 'opening':
            movement.append(self._fact(_('Balance After'), self._quantity_text(self.balance)))
        if self.kind != 'opening':
            movement += [
                self._fact(_('From'), source.sudo().display_name),
                self._fact(_('To'), destination.sudo().display_name),
            ]
        else:
            movement.append(self._fact(_('Location'), self.location_id.sudo().display_name,
                                       'location_id', self.location_id))
        movement += [
            self._fact(_('Partner'), self.partner_id.sudo().display_name, 'partner_id', self.partner_id),
            self._fact(_('Source Document'), self.origin),
        ]
        sections = [{'title': _('Movement'), 'facts': movement}]
        if self.currency_id:
            money = lambda amount: formatLang(self.env, amount, currency_obj=self.currency_id)  # noqa: E731
            sections.append({'title': _('Value'), 'facts': [
                self._fact(_('Unit Price (excl. VAT)'), formatLang(
                    self.env, self.price_unit, dp='Product Price', currency_obj=self.currency_id)),
                self._fact(_('Total (excl. VAT)'), money(self.amount_untaxed)),
                self._fact(_('VAT'), money(self.amount_tax)),
                self._fact(_('Total incl. VAT'), money(self.amount_total)),
            ]})
        return sections

    def ksw_peek(self):
        """Everything the side panel shows for one row."""
        self.ensure_one()
        siblings = self.search([
            ('wizard_id', '=', self.wizard_id.id), ('picking_id', '=', self.picking_id.id),
            ('id', '!=', self.id)], limit=30) if self.picking_id else self.browse()
        return {
            'id': self.id,
            'title': self.reference or self.product_id.display_name,
            'kind': self._operation_label(),
            'chip': {'text': _('Not validated'), 'tone': 'warn'} if self.state == 'pending' else False,
            'date': self._day(self.date),
            'open': self.action_open_picking() if self.picking_id else False,
            'flow': self._flow_docs(),
            'sections': self._peek_filled(),
            'siblings': [{
                'id': row.id,
                'item': row.product_id.display_name,
                'quantity': row._quantity_text(row.qty_out if row.kind == 'out' else row.qty_in),
                'kind': row._selection_label(row, 'kind'),
            } for row in siblings],
        }

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        """The figures of the rows the list currently shows (the run, narrowed
        by whatever the user searched for). Quantities stay per unit: cubic
        metres and pieces do not add up."""
        domain = Domain(domain or [])
        integer = lambda value: self._number(value, digits=0)  # noqa: E731
        units = [
            (uom.name, qty_in, qty_out)
            for uom, qty_in, qty_out in self._read_group(
                domain & Domain('kind', '!=', 'opening'), ['uom_id'], ['qty_in:sum', 'qty_out:sum'])
            if uom
        ]
        [(count, documents)] = self._read_group(
            domain, [], ['__count', 'picking_id:count_distinct'])
        figures = [
            self._figure('count', _('Movements'), [{'text': integer(count)}],
                         note=_('in %s documents', integer(documents))),
            self._quantity_figure('in', _('In'), [(unit, qty) for unit, qty, _out in units],
                                  search='f_in'),
            self._quantity_figure('out', _('Out'), [(unit, qty) for unit, _in, qty in units],
                                  search='f_out'),
        ]
        amounts = self._read_group(
            domain & Domain('currency_id', '!=', False), ['currency_id'], ['amount_untaxed:sum'])
        if amounts:
            figures.append(self._figure('value', _('Value (excl. VAT)'), [
                {'text': formatLang(self.env, amount, currency_obj=currency)}
                for currency, amount in amounts]))
            [(open_count, open_amount)] = self._read_group(
                domain & Domain('invoice_status', '=', 'to invoice'), [],
                ['__count', 'amount_untaxed:sum'])
            figures.append(self._figure(
                'to_invoice', _('Not Invoiced Yet'),
                [{'text': formatLang(self.env, open_amount or 0.0,
                                     currency_obj=self.env.company.currency_id)}] if open_count else [],
                note=_('%s movements', integer(open_count)) if open_count else '',
                search='f_to_invoice', tone='warn'))
        negative = self.search_count(
            domain & Domain('balance_rows', '>', 0) & Domain('balance', '<', 0))
        figures.append(self._figure(
            'negative', _('Below Zero'), [{'text': integer(negative)}] if negative else [],
            note=_('movements left the stock negative') if negative else '',
            search='f_negative', tone='bad', optional=True))
        labels = dict(self._fields['operation']._description_selection(self.env))
        operations = sorted(
            ((operation, n) for operation, n in self._read_group(domain, ['operation'], ['__count'])
             if operation), key=lambda pair: -pair[1])
        return {
            'figures': figures,
            # From one kind of movement to the next, the most frequent first.
            'shortcuts': [
                {'key': operation, 'label': labels.get(operation, ''), 'count': integer(n),
                 'filter': 'f_op_%s' % operation}
                for operation, n in operations],
        }
