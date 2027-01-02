"""Selection screen for the Stock on Hand report.

The prompt asks which stocks, as of when and which items; Show counts what
each stock holds of each item and opens it on the report kit's screen: one row
per item and stock, the figures above it, the row opened beside the list with
its last movements.

Quantities are Odoo's own: what is on hand now is ``stock.quant``, and for an
earlier date the movements done since are taken off again (the same way
Odoo's own "Inventory at Date" counts). The unit cost is Odoo's too, where
stock accounting is installed; this module depends on ``stock`` only.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tools import SQL
from odoo.addons.KSW_form_guide import at_field

from .stock_movement_wizard import _PENDING_STATES, MAX_LINES, scope_locations

_AS_OF = [
    ('now', 'Now'),
    ('last_month', 'End of Last Month'),
    ('last_year', 'End of Last Year'),
    ('custom', 'Other Date'),
]
_GROUPINGS = [
    ('none', 'Nothing'),
    ('warehouse', 'Warehouse'),
    ('location', 'Location'),
    ('product', 'Item'),
    ('category', 'Item Category'),
    ('state', 'Stock Status'),
]
_GROUP_SPECS = {
    'warehouse': 'warehouse_id',
    'location': 'location_id',
    'product': 'product_id',
    'category': 'categ_id',
    'state': 'state',
}
#: Less than this is nothing: what float sums leave behind.
_NOTHING = 1e-6


class KswStockOnhandWizard(models.TransientModel):
    _name = 'ksw.stock.onhand.wizard'
    _inherit = ['ksw.report.wizard.mixin']
    _description = 'Stock on Hand'
    _transient_max_hours = 12.0

    as_of = fields.Selection(_AS_OF, string='As Of', required=True, default='now')
    date = fields.Date(
        string='Date', required=True, default=lambda self: self._report_today(),
        help='What each stock held at the end of this day.')

    warehouse_ids = fields.Many2many(
        'stock.warehouse', string='Warehouses',
        help='Every stock location inside these warehouses.')
    location_ids = fields.Many2many(
        'stock.location', string='Stock Locations',
        domain="[('usage', '=', 'internal')]",
        help='Particular stock locations (and the locations inside them). '
             'Leave both this and Warehouses empty for every stock location.')
    product_ids = fields.Many2many(
        'product.product', string='Items', domain="[('is_storable', '=', True)]")
    categ_ids = fields.Many2many('product.category', string='Item Categories')

    include_zero = fields.Boolean(
        string='Include Stocks That Ran Out',
        help='Also list an item in a stock that held it before and has none '
             'left. Items that never were in these stocks are not listed.')
    idle_days = fields.Integer(
        string='Not Moving After (Days)', default=90,
        help='An item that neither came into its stock nor left it for this '
             'many days is marked as not moving.')

    layout = fields.Selection([
        ('expanded', 'Grouped, expanded (every line under its group)'),
        ('collapsed', 'Grouped, collapsed (totals per group)'),
        ('flat', 'All lines, no grouping'),
    ], string='Show', required=True, default='expanded')
    group_by = fields.Selection(_GROUPINGS, string='Group By', required=True, default='warehouse')
    group_by_2 = fields.Selection(_GROUPINGS, string='Then By', required=True, default='none')

    line_ids = fields.One2many('ksw.stock.onhand.line', 'wizard_id')

    @api.onchange('as_of')
    def _onchange_as_of(self):
        today = self._report_today()
        if self.as_of == 'now':
            self.date = today
        elif self.as_of == 'last_month':
            self.date = today.replace(day=1) - timedelta(days=1)
        elif self.as_of == 'last_year':
            self.date = today.replace(month=1, day=1) - timedelta(days=1)

    # ------------------------------------------------------------------
    def action_show(self):
        self.ensure_one()
        self._check_inputs()
        self.line_ids.unlink()
        vals_list = self._line_vals()
        self.env['ksw.stock.onhand.line'].create(vals_list)
        group_by = [] if self.layout == 'flat' else [
            _GROUP_SPECS[key] for key in (self.group_by, self.group_by_2) if key != 'none']
        list_view = self.env.ref('KSW_stock_movement.view_stock_onhand_line_list%s' % (
            '_expanded' if self.layout == 'expanded' else ''))
        action = {
            'type': 'ir.actions.act_window',
            'name': _('Stock on Hand'),
            'res_model': 'ksw.stock.onhand.line',
            'views': [(list_view.id, 'list'), (False, 'pivot'), (False, 'graph')],
            'search_view_id': [self.env.ref(
                'KSW_stock_movement.view_stock_onhand_line_search').id, 'search'],
            'domain': [('wizard_id', '=', self.id)],
            'context': dict(self._list_context(vals_list), group_by=group_by),
            'target': 'current',
        }
        return self._report_open(action)

    def _list_context(self, vals_list):
        """Which columns this run has anything to say in: nothing reserved,
        nothing on its way in or out, no shelf inside a warehouse, and those
        columns are not drawn empty."""
        return {
            'ksw_oh_reserved': any(vals.get('reserved') for vals in vals_list),
            'ksw_oh_incoming': any(vals.get('incoming') for vals in vals_list),
            'ksw_oh_outgoing': any(vals.get('outgoing') for vals in vals_list),
            'ksw_oh_sublocation': any(vals.get('sublocation') for vals in vals_list),
            'ksw_oh_value': any(vals.get('unit_cost') for vals in vals_list),
        }

    def _check_inputs(self):
        today = self._report_today()
        if self.as_of == 'now':
            self.date = today
        elif self.date > today:
            raise at_field(UserError(_('That day has not come yet. Choose today or an earlier date.')),
                           self, 'date')
        if self.idle_days < 0:
            self.idle_days = 0
        if self.layout == 'flat':
            self.group_by = self.group_by_2 = 'none'
        elif self.group_by == 'none':
            raise at_field(
                UserError(_('Choose what to group by, or show all lines without grouping.')), self, 'group_by')
        if self.group_by_2 == self.group_by:
            self.group_by_2 = 'none'

    # ------------------------------------------------------------------
    # What the report says about itself, above the list
    # ------------------------------------------------------------------
    def _is_now(self):
        """The stock as it stands, and not the end of a day gone by."""
        return self.as_of == 'now' or self.date >= self._report_today()

    def ksw_selection(self):
        self.ensure_one()
        day = self._report_day(self.date)
        chips = [
            {'label': _('As of'), 'value': _('Now (%s)', day) if self._is_now() else _('End of %s', day)},
            {'label': _('Stocks'), 'value': self._report_names(
                _('All'), self.warehouse_ids, self.location_ids)},
            {'label': _('Items'), 'value': self._report_names(
                _('All'), self.product_ids, self.categ_ids)},
        ]
        if self.include_zero:
            chips.append({'label': _('Also'), 'value': _('Stocks that ran out')})
        return chips

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------
    def _end(self):
        """The end of the chosen day as a UTC datetime; None for "now"."""
        if self._is_now():
            return None
        tz = self._report_tz()
        end = tz.localize(datetime.combine(self.date + timedelta(days=1), time.min))
        return end.astimezone(pytz.utc).replace(tzinfo=None)

    def _scope_products(self):
        """The items the report may list: those whose stock Odoo keeps,
        archived ones included (what is left of them is still in the store)."""
        domain = [('is_storable', '=', True)]
        if self.product_ids:
            domain.append(('id', 'in', self.product_ids.ids))
        if self.categ_ids:
            domain.append(('categ_id', 'child_of', self.categ_ids.ids))
        return self.env['product.product'].sudo().with_context(active_test=False).search(domain)

    # ------------------------------------------------------------------
    # Rows
    # ------------------------------------------------------------------
    @api.model
    def _rows_of(self, products, include_zero=True, idle_days=90):
        """What the report would say of `products` now, without a run: the
        values of its rows, in every stock of the user's companies.

        An item's own page and the list of items read their figures here, so
        a page and the report cannot say two different things of one stock.
        """
        products = products.filtered('is_storable')
        if not products:
            return []
        wizard = self.new({
            'as_of': 'now', 'date': self._report_today(), 'idle_days': idle_days,
            'include_zero': include_zero, 'product_ids': [Command.set(products.ids)]})
        if not scope_locations(self.env, wizard.warehouse_ids, wizard.location_ids):
            return []
        return wizard._line_vals()

    def _line_vals(self):
        scope = scope_locations(self.env, self.warehouse_ids, self.location_ids)
        if not scope:
            raise UserError(_('No stock location matches this selection.'))
        products = self._scope_products()
        if not products:
            raise UserError(_('No item whose stock is kept matches this selection.'))
        end = self._end()

        on_hand, reserved = self._quantities(scope, products, end)
        incoming, outgoing = (defaultdict(float), defaultdict(float)) if end else self._pending(scope, products)
        last = self._last_movements(scope, products, end)

        pairs = {pair for pair, qty in on_hand.items() if abs(qty) >= _NOTHING}
        pairs |= {pair for pair, qty in incoming.items() if qty}
        pairs |= {pair for pair, qty in outgoing.items() if qty}
        if self.include_zero:
            pairs |= set(last)
        if len(pairs) > MAX_LINES:
            raise UserError(_(
                '%(count)s stocks match this selection, more than %(max)s can be shown at '
                'once. Choose fewer warehouses or particular items.', count=len(pairs), max=MAX_LINES))

        Location = self.env['stock.location'].sudo()
        Product = self.env['product.product'].sudo().with_context(active_test=False)
        locations = {location.id: location for location in Location.browse({pair[0] for pair in pairs})}
        costs = self._unit_costs(Product.browse({pair[1] for pair in pairs}), locations, end)
        movements = self._movement_facts(last, pairs)

        vals_list = []
        for location_id, product_id in pairs:
            location = locations[location_id]
            product = Product.browse(product_id)
            company = location.company_id or self.env.company
            currency = company.currency_id
            qty = on_hand.get((location_id, product_id), 0.0)
            if abs(qty) < _NOTHING:
                qty = 0.0
            held = reserved.get((location_id, product_id), 0.0)
            cost = costs.get((company.id, product_id), 0.0)
            fact = movements.get((location_id, product_id), {})
            idle = bool(qty > 0 and self.idle_days and fact.get('idle_days', 0) >= self.idle_days)
            vals_list.append({
                'wizard_id': self.id,
                'product_id': product_id,
                'item_code': product.default_code or False,
                'categ_id': product.categ_id.id,
                'uom_id': product.uom_id.id,
                'location_id': location_id,
                'warehouse_id': location.warehouse_id.id or False,
                'sublocation': self._sublocation(location),
                'qty': qty,
                'reserved': held,
                'free': qty - held,
                'incoming': incoming.get((location_id, product_id), 0.0),
                'outgoing': outgoing.get((location_id, product_id), 0.0),
                'currency_id': currency.id,
                'unit_cost': cost,
                'value': currency.round(qty * cost),
                'state': 'negative' if qty < 0 else 'stock' if qty > 0 else 'zero',
                'negative_rows': 1 if qty < 0 else 0,
                'idle': idle,
                'idle_rows': 1 if idle else 0,
                **fact,
            })
        return vals_list

    def _sublocation(self, location):
        """Where inside its warehouse: empty for the warehouse's own stock,
        the shelf (or the path to it) for a location under it."""
        main = location.warehouse_id.lot_stock_id
        if not main or location == main:
            return False
        name, prefix = location.display_name, '%s/' % main.display_name
        return name[len(prefix):] if name.startswith(prefix) else name

    def _quantities(self, scope, products, end):
        """``({(location, item): on hand}, {(location, item): reserved})``.

        Now, it is the stock Odoo holds. At the end of an earlier day, that
        stock with every movement done since taken off again; what was
        reserved then is not kept anywhere, so it is left out."""
        Quant = self.env['stock.quant'].sudo()
        on_hand, reserved = defaultdict(float), defaultdict(float)
        for location, product, qty, held in Quant._read_group(
                [('location_id', 'in', scope.ids), ('product_id', 'in', products.ids)],
                ['location_id', 'product_id'], ['quantity:sum', 'reserved_quantity:sum']):
            on_hand[location.id, product.id] += qty or 0.0
            if not end:
                reserved[location.id, product.id] += held or 0.0
        if end:
            MoveLine = self.env['stock.move.line'].sudo()
            later = [('state', '=', 'done'), ('date', '>=', end), ('product_id', 'in', products.ids)]
            for location, product, qty in MoveLine._read_group(
                    later + [('location_dest_id', 'in', scope.ids)],
                    ['location_dest_id', 'product_id'], ['quantity_product_uom:sum']):
                on_hand[location.id, product.id] -= qty or 0.0
            for location, product, qty in MoveLine._read_group(
                    later + [('location_id', 'in', scope.ids)],
                    ['location_id', 'product_id'], ['quantity_product_uom:sum']):
                on_hand[location.id, product.id] += qty or 0.0
        return on_hand, reserved

    def _pending(self, scope, products):
        """What is on its way into each stock and out of it: transfers
        planned or ready, not validated yet."""
        Move = self.env['stock.move'].sudo()
        base = [('state', 'in', _PENDING_STATES), ('product_id', 'in', products.ids)]
        incoming, outgoing = defaultdict(float), defaultdict(float)
        for location, product, qty in Move._read_group(
                base + [('location_dest_id', 'in', scope.ids)],
                ['location_dest_id', 'product_id'], ['product_qty:sum']):
            incoming[location.id, product.id] += qty or 0.0
        for location, product, qty in Move._read_group(
                base + [('location_id', 'in', scope.ids)],
                ['location_id', 'product_id'], ['product_qty:sum']):
            outgoing[location.id, product.id] += qty or 0.0
        return incoming, outgoing

    def _last_movements(self, scope, products, end):
        """``{(location, item): (move line id, date, 'in' | 'out')}``: the
        last done movement of each item in each stock, up to the chosen day."""
        self.env['stock.move.line'].flush_model([
            'state', 'date', 'product_id', 'location_id', 'location_dest_id'])
        before = SQL('AND date < %s', end) if end else SQL('')
        self.env.cr.execute(SQL(
            """
            SELECT DISTINCT ON (location_id, product_id)
                   location_id, product_id, id, date, kind
              FROM (
                SELECT location_dest_id AS location_id, product_id, id, date, 'in' AS kind
                  FROM stock_move_line
                 WHERE state = 'done' %(before)s
                   AND product_id = ANY(%(products)s) AND location_dest_id = ANY(%(scope)s)
                UNION ALL
                SELECT location_id, product_id, id, date, 'out'
                  FROM stock_move_line
                 WHERE state = 'done' %(before)s
                   AND product_id = ANY(%(products)s) AND location_id = ANY(%(scope)s)
              ) AS event
             ORDER BY location_id, product_id, date DESC, id DESC
            """,
            before=before, products=products.ids, scope=scope.ids))
        return {
            (location_id, product_id): (line_id, date, kind)
            for location_id, product_id, line_id, date, kind in self.env.cr.fetchall()}

    def _movement_facts(self, last, pairs):
        """What a row says about its last movement: the day, what it was, its
        document, and how many days ago that is from the chosen day."""
        tz = self._report_tz()
        Movement = self.env['ksw.stock.movement.wizard']
        wanted = {pair: last[pair] for pair in pairs if pair in last}
        lines = self.env['stock.move.line'].sudo().browse([line_id for line_id, _d, _k in wanted.values()])
        by_id = {line.id: line for line in lines}
        facts = {}
        for pair, (line_id, when, kind) in wanted.items():
            line = by_id[line_id]
            move, picking = line.move_id, line.picking_id
            day = pytz.utc.localize(when).astimezone(tz).date()
            facts[pair] = {
                'last_date': day,
                'last_kind': kind,
                'last_operation': Movement._operation(move, line.location_id, line.location_dest_id),
                'last_reference': move.reference or picking.name or False,
                'last_picking_id': picking.id or False,
                'idle_days': max((self.date - day).days, 0),
            }
        return facts

    def _unit_costs(self, products, locations, end):
        """``{(company, item): cost of one unit}``, as Odoo values the stock
        (the average cost at the chosen day where stock accounting is
        installed, the item's cost otherwise)."""
        costs = {}
        companies = {(location.company_id or self.env.company) for location in locations.values()}
        for company in companies:
            valued = products.with_company(company)
            if 'avg_cost' in valued._fields:
                if end:
                    valued = valued.with_context(
                        to_date=fields.Datetime.to_string(end - timedelta(seconds=1)))
                for product in valued:
                    costs[company.id, product.id] = product.avg_cost
            else:
                for product in valued:
                    costs[company.id, product.id] = product.standard_price
        return costs
