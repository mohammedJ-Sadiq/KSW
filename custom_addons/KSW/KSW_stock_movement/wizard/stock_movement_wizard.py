"""Selection screen for the stock movement report.

The same shape as the BAS Item Movement screen: the prompt asks which stocks,
which items and which period, and how to group; Show reads Odoo's stock moves
for exactly that selection, stores the rows for this run and opens them as an
interactive grouped list (pivot and graph alongside).

Done movements come from ``stock.move.line`` (where the goods actually went,
down to the sub-location); not-yet-validated ones from ``stock.move``, which
has no lines of its own until it is reserved. Quantities are always in the
item's own unit, so rows of one item add up.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL
from odoo.addons.KSW_form_guide import at_field
from odoo.addons.KSW_report_kit.models.report_mixin import PERIODS

#: Past this the selection is too wide for one screen, and for the HTTP
#: worker's time limit.
MAX_LINES = 80000
_PENDING_STATES = ('waiting', 'confirmed', 'partially_available', 'assigned')

_GROUPINGS = [
    ('none', 'Nothing'),
    ('day', 'Day'),
    ('week', 'Week'),
    ('month', 'Month'),
    ('location', 'Location'),
    ('warehouse', 'Warehouse'),
    ('product', 'Item'),
    ('category', 'Item Category'),
    ('kind', 'In / Out'),
    ('operation', 'Operation'),
    ('partner', 'Partner'),
    ('picking_type', 'Operation Type'),
    ('document', 'Document'),
    ('state', 'Status'),
    ('invoice_status', 'Invoice Status'),
]
_GROUP_SPECS = {
    'day': 'date:day',
    'week': 'date:week',
    'month': 'date:month',
    'location': 'location_id',
    'warehouse': 'warehouse_id',
    'product': 'product_id',
    'category': 'categ_id',
    'kind': 'kind',
    'operation': 'operation',
    'partner': 'partner_id',
    'picking_type': 'picking_type_id',
    'document': 'reference',
    'state': 'state',
    'invoice_status': 'invoice_status',
}


def scope_locations(env, warehouses, locations):
    """Every internal location a stock report is about, children included:
    the chosen warehouses and locations, or every stock of the companies the
    user is working in. One answer for every report of this module, so the
    closing balance of the movements and the stock on hand are counted over
    the same places."""
    roots = locations | warehouses.view_location_id
    domain = [('usage', '=', 'internal')]
    if roots:
        domain.append(('id', 'child_of', roots.ids))
    else:
        domain.append(('company_id', 'in', env.companies.ids))
    return env['stock.location'].search(domain)


class KswStockMovementWizard(models.TransientModel):
    _name = 'ksw.stock.movement.wizard'
    _inherit = ['ksw.report.wizard.mixin']
    _description = 'Stock Movement'
    _transient_max_hours = 12.0

    # The usual periods in one choice; "Other Dates" leaves the two dates to
    # the user.
    period = fields.Selection(PERIODS, string='Period', required=True, default='this_month')
    date_from = fields.Date(
        string='From', required=True,
        default=lambda self: self._report_today().replace(day=1))
    date_to = fields.Date(string='To', required=True, default=lambda self: self._report_today())

    warehouse_ids = fields.Many2many(
        'stock.warehouse', string='Warehouses',
        help='Every stock location inside these warehouses.')
    location_ids = fields.Many2many(
        'stock.location', string='Stock Locations',
        domain="[('usage', '=', 'internal')]",
        help='Particular stock locations (and the locations inside them). '
             'Leave both this and Warehouses empty for every stock location.')
    product_ids = fields.Many2many(
        'product.product', string='Items', domain="[('type', '=', 'consu')]")
    categ_ids = fields.Many2many('product.category', string='Item Categories')
    partner_ids = fields.Many2many('res.partner', string='Partners')
    picking_type_ids = fields.Many2many('stock.picking.type', string='Operation Types')

    include_pending = fields.Boolean(
        string='Include Not Yet Validated',
        help='Also list transfers that are planned or ready but not validated. '
             'They are marked as such and are left out of the opening balance.')
    show_opening = fields.Boolean(
        string='Opening Balance Row', default=False,
        help='One row per item and location with what had moved in and out '
             'before the period, so grouping by item shows the closing balance.')

    layout = fields.Selection([
        ('collapsed', 'Grouped, collapsed (totals per group)'),
        ('expanded', 'Grouped, expanded (every line under its group)'),
        ('flat', 'All lines, no grouping'),
    ], string='Show', required=True, default='collapsed')
    group_by = fields.Selection(_GROUPINGS, string='Group By', required=True, default='product')
    group_by_2 = fields.Selection(_GROUPINGS, string='Then By', required=True, default='location')

    line_ids = fields.One2many('ksw.stock.movement.line', 'wizard_id')

    @api.onchange('period')
    def _onchange_period(self):
        dates = self._report_period_dates(self.period)
        if dates:
            self.date_from, self.date_to = dates

    # ------------------------------------------------------------------
    def action_show(self):
        self.ensure_one()
        self._check_inputs()
        self.line_ids.unlink()
        vals_list = self._line_vals()
        self.env['ksw.stock.movement.line'].create(vals_list)
        group_by = [] if self.layout == 'flat' else [
            _GROUP_SPECS[key] for key in (self.group_by, self.group_by_2) if key != 'none']
        list_view = self.env.ref('KSW_stock_movement.view_stock_movement_line_list%s' % (
            '_expanded' if self.layout == 'expanded' else ''))
        action = {
            'type': 'ir.actions.act_window',
            'name': self._title(),
            'res_model': 'ksw.stock.movement.line',
            'views': [(list_view.id, 'list'), (False, 'pivot'), (False, 'graph')],
            'search_view_id': [self.env.ref(
                'KSW_stock_movement.view_stock_movement_line_search').id, 'search'],
            'domain': [('wizard_id', '=', self.id)],
            'context': dict(self._list_context(vals_list), group_by=group_by),
            'target': 'current',
        }
        return self._report_open(action)

    def _list_context(self, vals_list):
        """Which columns this run has anything to say in. A side nothing moved
        on has no column: a month of deliveries only is not shown beside an
        empty In, nor a stock of spare parts issued to the workshop beside an
        empty Value and Invoice. Bridges add their own columns the same way."""
        return {
            'ksw_sm_in': any(vals.get('qty_in') for vals in vals_list),
            'ksw_sm_out': any(vals.get('qty_out') for vals in vals_list),
            'ksw_sm_balance': any(vals.get('balance_rows') for vals in vals_list),
            'ksw_sm_value': any(vals.get('currency_id') for vals in vals_list),
            'ksw_sm_invoice': any(
                vals.get('invoice_status') or vals.get('invoice_name') for vals in vals_list),
        }

    def _check_inputs(self):
        if self.date_from > self.date_to:
            raise UserError(_('The start date is after the end date.'))
        if self.layout == 'flat':
            self.group_by = self.group_by_2 = 'none'
        elif self.group_by == 'none':
            raise at_field(
                UserError(_('Choose what to group by, or show all lines without grouping.')), self, 'group_by')

    def _title(self):
        # The period is in the band above the list, with the rest of the
        # selection.
        return _('Stock Movement')

    # ------------------------------------------------------------------
    # What the report says about itself, above the list
    # ------------------------------------------------------------------
    def ksw_selection(self):
        """The selection in words: what was asked for, so the reader does not
        have to remember it."""
        self.ensure_one()
        chips = [
            self._report_period_chip(self.date_from, self.date_to),
            {'label': _('Stocks'), 'value': self._report_names(
                _('All'), self.warehouse_ids, self.location_ids)},
            {'label': _('Items'), 'value': self._report_names(
                _('All'), self.product_ids, self.categ_ids)},
        ]
        if self.partner_ids:
            chips.append({'label': _('Partners'), 'value': self._report_names('', self.partner_ids)})
        if self.picking_type_ids:
            chips.append({'label': _('Operations'),
                          'value': self._report_names('', self.picking_type_ids)})
        if self.include_pending:
            chips.append({'label': _('Also'), 'value': _('Not yet validated')})
        if self.show_opening:
            chips.append({'label': _('Also'), 'value': _('Opening balance')})
        return chips

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------
    def _scope_locations(self):
        """Every internal location the report is about, children included."""
        return scope_locations(self.env, self.warehouse_ids, self.location_ids)

    def _bounds(self):
        """The period as UTC datetimes: midnight to midnight in the user's zone."""
        tz = self._report_tz()

        def utc(day):
            return tz.localize(datetime.combine(day, time.min)).astimezone(
                pytz.utc).replace(tzinfo=None)
        return utc(self.date_from), utc(self.date_to + timedelta(days=1)), tz

    def _filter_domain(self, on_line=False, items_only=False):
        """Item / partner / operation filters, for move lines (``on_line``)
        or moves. A delivery keeps its customer on the transfer, a move made
        outside a transfer on the move itself, so the partner looks at both.

        ``items_only``: a balance is of a stock, not of a customer or of a
        kind of operation, so it is counted over every movement of the item.
        """
        move = 'move_id.' if on_line else ''
        domain = []
        if self.product_ids:
            domain.append(('product_id', 'in', self.product_ids.ids))
        if self.categ_ids:
            domain.append(('product_id.categ_id', 'child_of', self.categ_ids.ids))
        if items_only:
            return domain
        if self.partner_ids:
            domain += ['|', ('picking_id.partner_id', 'child_of', self.partner_ids.ids),
                       (move + 'partner_id', 'child_of', self.partner_ids.ids)]
        if self.picking_type_ids:
            domain.append(('picking_type_id', 'in', self.picking_type_ids.ids))
        return domain

    # ------------------------------------------------------------------
    # Rows
    # ------------------------------------------------------------------
    def _line_vals(self):
        scope = self._scope_locations()
        if not scope:
            raise UserError(_('No stock location matches this selection.'))
        start, end, tz = self._bounds()
        MoveLine = self.env['stock.move.line'].sudo()
        Move = self.env['stock.move'].sudo()

        touches = ['|', ('location_id', 'in', scope.ids), ('location_dest_id', 'in', scope.ids)]
        done_domain = [('state', '=', 'done'), ('date', '>=', start), ('date', '<', end),
                       *touches, *self._filter_domain(on_line=True)]
        pending_domain = [('state', 'in', _PENDING_STATES), ('date', '<', end),
                          *touches, *self._filter_domain()] if self.include_pending else None

        count = MoveLine.search_count(done_domain) + (
            Move.search_count(pending_domain) if pending_domain else 0)
        if count > MAX_LINES:
            raise UserError(_(
                '%(count)s movements match this selection, more than %(max)s can be '
                'shown at once. Choose a shorter period, fewer stocks or particular '
                'items.', count=count, max=MAX_LINES))

        scope_ids = set(scope.ids)
        vals_list = []
        if self.show_opening:
            vals_list += self._opening_vals(scope, start)

        # (move line, row) of every done row: what the balance is stated on.
        events = []
        for ml in MoveLine.search(done_domain, order='date, id'):
            move = ml.move_id
            rows = self._side_vals(
                scope_ids, ml.location_id, ml.location_dest_id, ml.product_id,
                ml.quantity_product_uom, ml.date, tz, 'done', move, ml.picking_id,
                ml.picking_partner_id or move.partner_id)
            events += [(ml.id, row) for row in rows]
            vals_list += rows

        if pending_domain:
            for move in Move.search(pending_domain, order='date, id'):
                vals_list += self._side_vals(
                    scope_ids, move.location_id, move.location_dest_id, move.product_id,
                    move.product_qty, move.date, tz, 'pending', move, move.picking_id,
                    move.picking_id.partner_id or move.partner_id)
        self._set_balances(vals_list, events, scope, start, end)
        return vals_list

    # ------------------------------------------------------------------
    # Balance
    # ------------------------------------------------------------------
    def _set_balances(self, vals_list, events, scope, start, end):
        """State on each done row what was left of its item in its stock right
        after it, and on every row what was left at the end of the period (in
        its stock, in its warehouse, of its item over the stocks listed), for
        the group headers.

        Only for items whose stock Odoo tracks: water sold by the load has no
        quantity on hand to state. The balance is the stock's, whatever the
        report was narrowed to: with one customer chosen, the rows are his
        and the balance after each is still what was really left.
        """
        Product = self.env['product.product'].sudo()
        storable = set(Product.browse(list({
            vals['product_id'] for vals in vals_list if vals.get('state') == 'done'
        })).filtered('is_storable').ids)
        if not storable:
            return
        after, last = self._running_balances(scope, storable, start, end)

        opening = {}
        for vals in vals_list:
            if vals.get('kind') == 'opening' and vals['product_id'] in storable:
                vals.update(balance=vals['qty_net'], balance_rows=1)
                opening[vals['location_id'], vals['product_id']] = vals['qty_net']
        moved = set()
        for line_id, row in events:
            balance = after.get((line_id, row['location_id']))
            if balance is not None:
                row.update(balance=balance, balance_rows=1)
                moved.add((row['location_id'], row['product_id']))
        # A stock that did not move in the period ends it as it began.
        closing = {pair: last.get(pair, opening.get(pair, 0.0)) for pair in moved | set(opening)}

        warehouse_of = {vals['location_id']: vals.get('warehouse_id') for vals in vals_list}
        per_warehouse, per_item = defaultdict(float), defaultdict(float)
        for (location_id, product_id), balance in closing.items():
            per_warehouse[warehouse_of[location_id], product_id] += balance
            per_item[product_id] += balance
        for vals in vals_list:
            product_id = vals['product_id']
            if product_id not in per_item:
                continue
            # On every row of the item, not yet validated ones included: a
            # group reads the figure off any of its rows.
            vals['balance_item'] = per_item[product_id]
            vals['balance_warehouse'] = per_warehouse.get((vals.get('warehouse_id'), product_id), 0.0)
            vals['balance_location'] = closing.get((vals['location_id'], product_id), 0.0)

    def _running_balances(self, scope, product_ids, start, end):
        """``({(move line id, location id): on hand after it}, {(location id,
        product id): on hand at the end of the period})`` for the done
        movements of the period. Counted by the database over the whole
        history of each item in each stock, in the order they happened."""
        self.env['stock.move.line'].flush_model([
            'state', 'date', 'product_id', 'location_id', 'location_dest_id',
            'quantity_product_uom'])
        self.env.cr.execute(SQL(
            """
            WITH event AS (
                SELECT id, date, product_id, location_dest_id AS location_id,
                       COALESCE(quantity_product_uom, 0) AS qty
                  FROM stock_move_line
                 WHERE state = 'done' AND date < %(end)s
                   AND product_id = ANY(%(products)s) AND location_dest_id = ANY(%(scope)s)
                UNION ALL
                SELECT id, date, product_id, location_id,
                       -COALESCE(quantity_product_uom, 0)
                  FROM stock_move_line
                 WHERE state = 'done' AND date < %(end)s
                   AND product_id = ANY(%(products)s) AND location_id = ANY(%(scope)s)
            ), running AS (
                SELECT id, date, product_id, location_id,
                       SUM(qty) OVER (PARTITION BY location_id, product_id
                                          ORDER BY date, id) AS balance
                  FROM event
            )
            SELECT id, location_id, product_id, balance
              FROM running
             WHERE date >= %(start)s
             ORDER BY date, id
            """,
            start=start, end=end, products=list(product_ids), scope=scope.ids))
        after, last = {}, {}
        for line_id, location_id, product_id, balance in self.env.cr.fetchall():
            after[line_id, location_id] = last[location_id, product_id] = float(balance)
        return after, last

    def _side_vals(self, scope_ids, src, dest, product, qty, when, tz, state,
                   move, picking, partner):
        """An Out row if it left a chosen stock, an In row if it reached one."""
        common = {
            'wizard_id': self.id,
            'date': pytz.utc.localize(when).astimezone(tz).date() if when else False,
            'state': state,
            'operation': self._operation(move, src, dest),
            'reference': move.reference or picking.name or False,
            'move_id': move.id or False,
            'picking_id': picking.id or False,
            'picking_type_id': move.picking_type_id.id or False,
            'origin': move.origin or False,
            'partner_id': partner.id or False,
            'product_id': product.id,
            'item_code': product.default_code or False,
            'categ_id': product.categ_id.id,
            'uom_id': product.uom_id.id,
            'invoice_status': self._invoice_status(move),
            **self._price_vals(move, product, qty),
            **self._invoice_vals(move),
        }
        rows = []
        if src.id in scope_ids:
            rows.append(dict(common, kind='out', location_id=src.id,
                             other_location_id=dest.id,
                             other_is_stock=dest.usage in ('internal', 'transit'),
                             warehouse_id=src.warehouse_id.id or False,
                             qty_in=0.0, qty_out=qty, qty_net=-qty))
        if dest.id in scope_ids:
            rows.append(dict(common, kind='in', location_id=dest.id,
                             other_location_id=src.id,
                             other_is_stock=src.usage in ('internal', 'transit'),
                             warehouse_id=dest.warehouse_id.id or False,
                             qty_in=qty, qty_out=0.0, qty_net=qty))
        return rows

    def _operation(self, move, src, dest):
        """What the movement was, in the warehouse's words. The operation
        type says it for a transfer; a move made outside one (a count, a
        scrap) is read from where it went."""
        if 'scrap_id' in move._fields and move.scrap_id:
            return 'scrap'
        if move.is_inventory:
            return 'adjustment'
        code = move.picking_type_id.code
        if code in ('incoming', 'outgoing', 'internal'):
            return {'incoming': 'receipt', 'outgoing': 'delivery', 'internal': 'internal'}[code]
        usages = {src.usage, dest.usage}
        if 'inventory' in usages:
            return 'adjustment'
        if 'production' in usages:
            return 'production'
        if src.usage == 'supplier' or dest.usage == 'supplier':
            return 'receipt'
        if src.usage == 'customer' or dest.usage == 'customer':
            return 'delivery'
        return 'internal' if usages <= {'internal', 'transit'} else 'other'

    def _price_vals(self, move, product, qty):
        """Unit price and amounts of the order line behind `move`, for `qty`
        in the item's own unit. sale_stock / purchase_stock are not
        dependencies, so each link is used only where it exists."""
        line = False
        for fname in ('sale_line_id', 'purchase_line_id'):
            if fname in move._fields and move[fname]:
                line = move[fname].sudo()
                break
        if not line or not qty:
            return {}
        price = line.price_unit * (1.0 - (line.discount or 0.0) / 100.0)
        if line.product_uom_id:
            price = line.product_uom_id._compute_price(price, product.uom_id)
        currency = line.currency_id or self.env.company.currency_id
        taxes = line.tax_ids.compute_all(
            price, currency, qty, product=product, partner=line.order_id.partner_id)
        return {
            'currency_id': currency.id,
            'price_unit': price,
            'amount_untaxed': taxes['total_excluded'],
            'amount_tax': taxes['total_included'] - taxes['total_excluded'],
            'amount_total': taxes['total_included'],
        }

    def _order_line(self, move):
        """(order line, invoice type) behind a delivery or a receipt. Neither
        sale_stock nor purchase_stock is a dependency: the report runs without
        them and simply has nothing to say about invoicing there."""
        if 'sale_line_id' in move._fields and move.sale_line_id:
            return move.sale_line_id.sudo(), 'out_invoice'
        if 'purchase_line_id' in move._fields and move.purchase_line_id:
            return move.purchase_line_id.sudo(), 'in_invoice'
        return False, False

    def _invoice_vals(self, move):
        """The invoice that billed this delivery, or the vendor bill of this
        receipt, if any: a posted one before a draft, the latest of each."""
        line, move_type = self._order_line(move)
        if not line:
            return {}
        invoices = line.invoice_lines.move_id.filtered(
            lambda m: m.move_type == move_type and m.state != 'cancel')
        invoice = (invoices.filtered(lambda m: m.state == 'posted') or invoices).sorted('id')[-1:]
        if not invoice:
            return {}
        return {'invoice_move_id': invoice.id, 'invoice_name': invoice.display_name,
                'invoice_date': invoice.invoice_date, 'invoice_ref': invoice.ref or False}

    def _invoice_status(self, move):
        line, move_type = self._order_line(move)
        if not line:
            return False
        if move_type == 'out_invoice':
            return line.invoice_status
        # A purchase line has no invoice status of its own: billed when its
        # billed quantity covers what was received.
        if not line.qty_received:
            return 'no'
        return 'invoiced' if line.qty_invoiced >= line.qty_received else 'to invoice'

    def _opening_vals(self, scope, start):
        """Per item and location: done in minus done out before the period.
        Of the stock, whichever partner or operation the rows are narrowed to."""
        MoveLine = self.env['stock.move.line'].sudo()
        base = [('state', '=', 'done'), ('date', '<', start),
                *self._filter_domain(on_line=True, items_only=True)]
        balance = defaultdict(float)
        for location, product, qty in MoveLine._read_group(
                base + [('location_dest_id', 'in', scope.ids)],
                ['location_dest_id', 'product_id'], ['quantity_product_uom:sum']):
            balance[location, product] += qty
        for location, product, qty in MoveLine._read_group(
                base + [('location_id', 'in', scope.ids)],
                ['location_id', 'product_id'], ['quantity_product_uom:sum']):
            balance[location, product] -= qty

        rows = []
        for (location, product), qty in balance.items():
            if abs(round(qty, 6)) < 1e-6:
                continue
            rows.append({
                'wizard_id': self.id,
                'sequence': 0,
                'date': self.date_from,
                'kind': 'opening',
                'state': 'done',
                'reference': _('Opening Balance'),
                'location_id': location.id,
                'warehouse_id': location.warehouse_id.id or False,
                'product_id': product.id,
                'item_code': product.default_code or False,
                'categ_id': product.categ_id.id,
                'uom_id': product.uom_id.id,
                'qty_in': max(qty, 0.0),
                'qty_out': max(-qty, 0.0),
                'qty_net': qty,
            })
        return rows
