"""What one stock holds of one item, as the Stock on Hand screen lists it.

A snapshot taken by the selection screen (``ksw.stock.onhand.wizard``) for one
run; the rows go away with the run and nothing else in Odoo reads them.

One row per item and stock location. A row is not a document, so it has no
page of its own: opened beside the list it shows where else the item is, its
last movements (each a link to its document) and the ways on: the item's
movements in the Stock Movement report, the count of this stock, the item.
"""
from datetime import datetime, timedelta

from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import formatLang

from .stock_movement_line import OPERATIONS

#: How many of the last movements the opened row lists.
RECENT = 8


class KswStockOnhandLine(models.TransientModel):
    _name = 'ksw.stock.onhand.line'
    _inherit = ['ksw.report.line.mixin']
    _description = 'Stock on Hand Line'
    _order = 'item_code, id'
    # A report can stay open on someone's screen for a working day.
    _transient_max_hours = 12.0

    wizard_id = fields.Many2one(
        'ksw.stock.onhand.wizard', required=True, ondelete='cascade', index=True)

    product_id = fields.Many2one('product.product', string='Item', readonly=True)
    item_code = fields.Char(string='Item Code', readonly=True)
    categ_id = fields.Many2one('product.category', string='Item Category', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)

    warehouse_id = fields.Many2one('stock.warehouse', string='Warehouse', readonly=True)
    location_id = fields.Many2one('stock.location', string='Location', readonly=True)
    # Where inside the warehouse; empty for the warehouse's own stock.
    sublocation = fields.Char(string='Shelf', readonly=True)

    qty = fields.Float(
        string='On Hand', readonly=True, aggregator='sum', digits='Product Unit',
        help='What the stock holds of the item.')
    reserved = fields.Float(
        string='Reserved', readonly=True, aggregator='sum', digits='Product Unit',
        help='Kept for transfers that are ready but not validated yet.')
    free = fields.Float(
        string='Free to Use', readonly=True, aggregator='sum', digits='Product Unit',
        help='On hand less what is reserved.')
    incoming = fields.Float(
        string='Coming In', readonly=True, aggregator='sum', digits='Product Unit',
        help='Transfers into this stock that are planned or ready, not validated yet.')
    outgoing = fields.Float(
        string='Going Out', readonly=True, aggregator='sum', digits='Product Unit',
        help='Transfers out of this stock that are planned or ready, not validated yet.')

    currency_id = fields.Many2one('res.currency', string='Currency', readonly=True)
    unit_cost = fields.Float(
        string='Unit Cost', readonly=True, aggregator=False, digits='Product Price',
        help='What one unit of the item costs, as Odoo values the stock.')
    value = fields.Monetary(
        string='Value', readonly=True, aggregator='sum', currency_field='currency_id',
        help='On hand at the unit cost.')

    state = fields.Selection([
        ('stock', 'In Stock'),
        ('zero', 'Ran Out'),
        ('negative', 'Below Zero'),
    ], string='Stock Status', readonly=True)
    # 1 on a row below zero / not moving, so a group heading can say how
    # many it holds.
    negative_rows = fields.Integer(string='Rows Below Zero', readonly=True, aggregator='sum')
    idle_rows = fields.Integer(string='Rows Not Moving', readonly=True, aggregator='sum')
    idle = fields.Boolean(string='Not Moving', readonly=True)

    last_date = fields.Date(string='Last Movement', readonly=True)
    last_kind = fields.Selection([('in', 'In'), ('out', 'Out')], string='Last Movement Was', readonly=True)
    last_operation = fields.Selection(OPERATIONS, string='Last Operation', readonly=True)
    last_reference = fields.Char(string='Last Document', readonly=True)
    last_picking_id = fields.Many2one('stock.picking', string='Last Transfer', readonly=True)
    idle_days = fields.Integer(
        string='Days Since', readonly=True, aggregator=False,
        help='Days from the last movement to the day of the report.')

    def _compute_display_name(self):
        for row in self:
            row.display_name = row.product_id.display_name or ''

    # ------------------------------------------------------------------
    # The ways on from a row
    # ------------------------------------------------------------------
    def _report_day_of(self):
        """The day the report is about."""
        wizard = self.wizard_id
        return wizard._report_today() if wizard._is_now() else wizard.date

    def action_open_last(self):
        """The document of the last movement."""
        self.ensure_one()
        return self._open_action(self.last_picking_id)

    def action_open_item(self):
        self.ensure_one()
        return self._open_action(self.product_id)

    def action_movements(self):
        """The movements of this item in this stock, in the Stock Movement
        report: a year back from the day of the report (further when the last
        movement is older), with the balance it started from."""
        self.ensure_one()
        date_to = self._report_day_of()
        date_from = date_to - timedelta(days=365)
        if self.last_date and self.last_date < date_from:
            date_from = self.last_date
        movement = self.env['ksw.stock.movement.wizard'].create({
            'period': 'custom',
            'date_from': date_from,
            'date_to': date_to,
            'location_ids': [(6, 0, self.location_id.ids)],
            'product_ids': [(6, 0, self.product_id.ids)],
            'layout': 'flat',
            'group_by': 'none',
            'group_by_2': 'none',
            'show_opening': True,
        })
        return movement.action_show()

    def action_count(self):
        """Odoo's Physical Inventory, on this item in this stock: where a
        quantity that is wrong gets counted and corrected."""
        self.ensure_one()
        action = self.env['stock.quant'].action_view_inventory()
        action['name'] = _('Count: %s', self.product_id.display_name)
        action['domain'] = [
            ('location_id', '=', self.location_id.id), ('product_id', '=', self.product_id.id)]
        action['context'] = dict(
            action.get('context') or {},
            search_default_my_count=False,
            default_location_id=self.location_id.id,
            default_product_id=self.product_id.id)
        return action

    def action_forecast(self):
        """Odoo's forecast of the item: what is planned in and out, by date."""
        self.ensure_one()
        action = self.product_id.action_product_forecast_report()
        action['context'] = {
            'active_model': 'product.product',
            'active_id': self.product_id.id,
            'default_product_id': self.product_id.id,
            'warehouse_id': self.warehouse_id.id or False,
        }
        return action

    # ------------------------------------------------------------------
    # The row opened beside the list
    # ------------------------------------------------------------------
    def _quantity_text(self, qty, signed=False):
        text = formatLang(self.env, abs(qty) if signed else qty, dp='Product Unit')
        if signed:
            text = self._isolated('%s%s' % ('+' if qty >= 0 else '-', text))
        return '%s %s' % (text, self.uom_id.sudo().name or '')

    def _money(self, amount):
        return formatLang(self.env, amount, currency_obj=self.currency_id)

    def _stock_name(self):
        return self.location_id.sudo().display_name or ''

    def _chip(self):
        if self.state == 'negative':
            return {'text': _('Below zero'), 'tone': 'bad'}
        if self.state == 'zero':
            return {'text': _('Ran out'), 'tone': 'muted'}
        if self.idle:
            return {'text': _('Not moving'), 'tone': 'warn'}
        return False

    def _peek_actions(self):
        """Where the row leads: asked when the button is pressed (``method``),
        so opening a row costs nothing."""
        actions = [{'key': 'movements', 'label': _('Movements'), 'method': 'action_movements',
                    'primary': True}]
        if self.wizard_id._is_now():
            actions.append({'key': 'count', 'label': _('Count This Stock'), 'method': 'action_count'})
        if self.incoming or self.outgoing:
            actions.append({'key': 'forecast', 'label': _('Forecast'), 'method': 'action_forecast'})
        if self.product_id.has_access('read'):
            actions.append({'key': 'item', 'label': _('Open Item'), 'method': 'action_open_item'})
        return actions

    def _peek_sections(self):
        self.ensure_one()
        everywhere = sum(self.search([
            ('wizard_id', '=', self.wizard_id.id), ('product_id', '=', self.product_id.id),
        ]).mapped('qty'))
        stock = [
            self._fact(_('On Hand'), self._quantity_text(self.qty)),
            self._fact(_('Reserved'), self._quantity_text(self.reserved) if self.reserved else ''),
            self._fact(_('Free to Use'), self._quantity_text(self.free) if self.reserved else ''),
            self._fact(_('Coming In'), self._quantity_text(self.incoming) if self.incoming else ''),
            self._fact(_('Going Out'), self._quantity_text(self.outgoing) if self.outgoing else ''),
            self._fact(_('In All Stocks Listed'),
                       self._quantity_text(everywhere) if abs(everywhere - self.qty) > 1e-6 else ''),
        ]
        sections = [{'title': _('In This Stock'), 'facts': stock}]
        if self.unit_cost:
            sections.append({'title': _('Value'), 'facts': [
                self._fact(_('Unit Cost'), formatLang(
                    self.env, self.unit_cost, dp='Product Price', currency_obj=self.currency_id)),
                self._fact(_('Value'), self._money(self.value)),
            ]})
        sections.append({'title': _('About'), 'facts': [
            self._fact(_('Item'), self.product_id.display_name, 'product_id', self.product_id),
            self._fact(_('Item Category'), self.categ_id.sudo().display_name, 'categ_id', self.categ_id),
            self._fact(_('Warehouse'), self.warehouse_id.sudo().display_name, 'warehouse_id',
                       self.warehouse_id),
            self._fact(_('Location'), self._stock_name() if self.sublocation else '',
                       'location_id', self.location_id),
            self._fact(_('Last Movement'), self._last_text()),
        ]})
        return sections

    def _last_text(self):
        if not self.last_date:
            return ''
        operation = self._selection_label(self, 'last_operation') or self._selection_label(self, 'last_kind')
        if self.idle_days > 1:
            return _('%(day)s, %(operation)s, %(days)s days earlier', day=self._day(self.last_date),
                     operation=operation, days=self.idle_days)
        return '%s, %s' % (self._day(self.last_date), operation)

    def _recent_movements(self):
        """The last movements of the item in this stock up to the day of the
        report, newest first, each with what was left after it and a link to
        its document: ``(lines, how many earlier ones there are)``."""
        self.ensure_one()
        wizard = self.wizard_id
        Movement = self.env['ksw.stock.movement.wizard']
        end = wizard._end() or (datetime.now() + timedelta(days=1))
        after, _last = Movement._running_balances(
            self.location_id, self.product_id.ids, datetime(1900, 1, 1), end)
        keys = list(after)
        recent = keys[-RECENT:][::-1]
        lines = {line.id: line for line in self.env['stock.move.line'].sudo().browse(
            [line_id for line_id, _location in recent])}
        labels = dict(self._fields['last_operation']._description_selection(self.env))
        rows = []
        for line_id, location_id in recent:
            line = lines[line_id]
            move, picking = line.move_id, line.picking_id
            qty = line.quantity_product_uom
            if line.location_dest_id.id != location_id:
                qty = -qty
            balance = after[line_id, location_id]
            operation = labels.get(Movement._operation(move, line.location_id, line.location_dest_id), '')
            rows.append({
                'key': '%s,%s' % (line_id, location_id),
                'name': move.reference or picking.name or operation,
                'action': self._open_action(picking) if picking else False,
                'value': self._quantity_text(qty, signed=True),
                'note': _('%(day)s, %(operation)s, left %(balance)s', day=self._day(line.date),
                          operation=operation,
                          balance=self._isolated(formatLang(self.env, balance, dp='Product Unit'))),
                'tone': 'bad' if balance < 0 else '',
            })
        return rows, len(keys) - len(recent)

    def ksw_peek(self):
        """Everything the side panel shows for one row."""
        self.ensure_one()
        others = self.search([
            ('wizard_id', '=', self.wizard_id.id), ('product_id', '=', self.product_id.id),
            ('id', '!=', self.id)], limit=30)
        movements, earlier = self._recent_movements()
        wizard = self.wizard_id
        day = self._day(self._report_day_of())
        return {
            'id': self.id,
            'title': self.product_id.sudo().name or self.product_id.display_name,
            'kind': _('Stock on Hand'),
            'chip': self._chip(),
            'date': ' · '.join(part for part in (
                self.item_code, self._stock_name(),
                '' if wizard._is_now() else _('end of %s', day)) if part),
            'open': False,
            'actions': self._peek_actions(),
            'flow': [],
            'sections': self._peek_filled(),
            'lists': [{
                'key': 'movements',
                'title': _('Last Movements'),
                'lines': movements,
                'more': _('And %s earlier: see Movements', self._number(earlier, digits=0)) if earlier else '',
                'more_entry': {'method': 'action_movements'},
                'empty': _('Nothing moved in this stock up to that day.'),
            }],
            'siblings_title': _('The Same Item in Other Stocks'),
            'siblings': [{
                'id': row.id,
                'item': row._stock_name(),
                'quantity': row._quantity_text(row.qty),
                'kind': '',
            } for row in others],
        }

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        """The figures of the rows the list currently shows. Quantities stay
        per unit: pieces and litres do not add up."""
        domain = Domain(domain or [])
        integer = lambda value: self._number(value, digits=0)  # noqa: E731
        [(items, stocks)] = self._read_group(
            domain & Domain('qty', '!=', 0), [],
            ['product_id:count_distinct', 'location_id:count_distinct'])
        units = [
            (uom.name, qty) for uom, qty in self._read_group(
                domain & Domain('qty', '>', 0), ['uom_id'], ['qty:sum']) if uom]
        figures = [
            self._figure('items', _('Items in Stock'), [{'text': integer(items)}] if items else [],
                         note=_('in %s stocks', integer(stocks)) if stocks else ''),
            self._quantity_figure('qty', _('On Hand'), units, optional=False),
        ]
        values = [
            (currency, amount) for currency, amount in self._read_group(
                domain & Domain('unit_cost', '!=', 0), ['currency_id'], ['value:sum']) if currency]
        figures.append(self._figure(
            'value', _('Stock Value'),
            [{'text': formatLang(self.env, amount, currency_obj=currency)} for currency, amount in values],
            optional=True))

        company_currency = self.env.company.currency_id
        [(idle, idle_value)] = self._read_group(
            domain & Domain('idle', '=', True), [], ['__count', 'value:sum'])
        days = self.search(domain, limit=1).wizard_id.idle_days
        figures.append(self._figure(
            'idle', _('Not Moving'),
            [{'text': formatLang(self.env, idle_value or 0.0, currency_obj=company_currency)
              if idle_value else integer(idle)}] if idle else [],
            note=_('%(count)s items, %(days)s days or more', count=integer(idle), days=integer(days))
            if idle else '',
            title=_('Items that neither came in nor went out for %s days or more', integer(days)),
            search='f_idle', tone='warn', optional=True))
        zero = self.search_count(domain & Domain('state', '=', 'zero'))
        figures.append(self._figure(
            'zero', _('Ran Out'), [{'text': integer(zero)}] if zero else [],
            note=_('stocks with none left') if zero else '',
            search='f_zero', optional=True))
        negative = self.search_count(domain & Domain('state', '=', 'negative'))
        figures.append(self._figure(
            'negative', _('Below Zero'), [{'text': integer(negative)}] if negative else [],
            note=_('more went out than came in') if negative else '',
            search='f_negative', tone='bad', optional=True))
        return {'figures': figures, 'shortcuts': []}
