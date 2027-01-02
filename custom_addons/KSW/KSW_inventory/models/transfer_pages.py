"""The transfer lists as worklists (Jan 2027): Stock Issues, Receipts,
Deliveries, Internal, and every other list of transfers Inventory opens.

It was Odoo's own list: a number cut to "W15/ISS/…", From and To cut to a few
letters (one end is always "Vendors" or "Consumption"), a Contact column
empty on every stock issue, a Scheduled Date empty on every done transfer,
and nothing of what the transfer moved. It is now on the report kit: the
number with its day, OUR warehouse with the other end under it, who or what
it is for, the items, the documents it came from, and the status with its
reason. A row opens beside the list with its lines and its document flow;
validating stays on the transfer's own page, where the quantities are.

``stock.picking`` carries more than one page (water delivery notes are
pickings too): the figures of another page are left to that page.
"""
import datetime

import pytz

from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import format_date

OPEN_STATES = ('draft', 'waiting', 'confirmed', 'assigned')
LATE_STATES = ('waiting', 'confirmed', 'assigned')
LINES = 8               # items listed in an opened row


class StockPicking(models.Model):
    _name = 'stock.picking'
    _inherit = ['stock.picking', 'ksw.report.line.mixin']

    x_tr_when = fields.Char(string='Transfer Day', compute='_compute_transfer_row')
    x_tr_warehouse = fields.Char(string='Our Warehouse', compute='_compute_transfer_row')
    x_tr_other_end = fields.Char(string='Other End', compute='_compute_transfer_row')
    x_tr_party = fields.Char(string='Contact or Purpose', compute='_compute_transfer_row')
    x_tr_party_note = fields.Char(string='Operation in Words', compute='_compute_transfer_row')
    x_tr_items = fields.Char(string='Items in Words', compute='_compute_transfer_row')
    x_tr_items_note = fields.Char(string='Quantity in Words', compute='_compute_transfer_row')
    x_tr_document = fields.Char(string='Documents in Words', compute='_compute_transfer_row')
    x_tr_document_note = fields.Char(string='Second Document', compute='_compute_transfer_row')
    x_tr_state_note = fields.Char(string='Status Remarks', compute='_compute_transfer_row')

    # ------------------------------------------------------------------
    # Words
    # ------------------------------------------------------------------
    @api.model
    def _tr_line(self, parts):
        """Parts of one line, each in its own direction."""
        return ' · '.join('\u2068%s\u2069' % part for part in parts if part)

    @api.model
    def _tr_day_start(self, day=None):
        """When a day of the reader's began, as the database stores moments:
        "late" and "this month" are his days, not Greenwich's."""
        tz = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'UTC')
        start = datetime.datetime.combine(day or fields.Date.context_today(self), datetime.time.min)
        return tz.localize(start).astimezone(pytz.UTC).replace(tzinfo=None)

    @api.model
    def _tr_amount(self, number, unit):
        """A figure and its unit, each in its own direction."""
        return '\u2068%s\u2069 \u2068%s\u2069' % (number, unit) if unit else number

    @api.model
    def _tr_one_kind_page(self):
        """The page lists one operation only (Stock Issues, Receipts): naming
        it on every row would say nothing."""
        context = self.env.context
        return (context.get('ksw_page') == 'stock_issues'
                or context.get('restricted_picking_type_code') == 'incoming')

    def _tr_day(self, moment):
        if not moment:
            return ''
        local = fields.Datetime.context_timestamp(self, moment)
        return format_date(self.env, local.date(), date_format='d MMM y')

    def _tr_quantity(self, move):
        done = move.picking_id.state == 'done'
        quantity = move.quantity if done or move.quantity else move.product_uom_qty
        return self._tr_amount(self._number(quantity), move.product_uom.name)

    def _tr_late_days(self):
        """Days past its schedule, for a transfer that is not done."""
        self.ensure_one()
        if self.state not in LATE_STATES or not self.scheduled_date:
            return 0
        due = fields.Datetime.context_timestamp(self, self.scheduled_date).date()
        return max((fields.Date.context_today(self) - due).days, 0)

    def _tr_bill(self):
        """The accounting document of the transfer, if any."""
        self.ensure_one()
        bill = self.x_vendor_bill_id
        if not bill and 'x_bas_invoice_id' in self._fields:
            bill = self.x_bas_invoice_id
        return bill

    @api.depends_context('lang', 'tz', 'ksw_page', 'restricted_picking_type_code')
    @api.depends('state', 'scheduled_date', 'date_done', 'location_id', 'location_dest_id',
                 'partner_id', 'origin', 'picking_type_id', 'backorder_id', 'move_ids.product_id',
                 'move_ids.quantity', 'move_ids.product_uom_qty', 'x_issue_account_id')
    def _compute_transfer_row(self):
        one_kind = self._tr_one_kind_page()
        for picking in self:
            row = picking.sudo()
            code = row.picking_type_code
            source, destination = row.location_id, row.location_dest_id
            # Our side first: the end that is a warehouse of ours.
            if code == 'incoming' or (source.usage != 'internal' and destination.usage == 'internal'):
                ours, other = destination, source
            else:
                ours, other = source, destination
            both_ours = source.usage == 'internal' and destination.usage == 'internal'
            issue = row.x_ksw_issue
            moves = row.move_ids.filtered(lambda m: m.state != 'cancel')
            first = moves[:1]
            # A stock issue writes what it is for ("T172") where a receipt
            # writes its purchase order: the same field, two meanings.
            purpose = (row.origin or '').strip() if issue else ''
            document = '' if issue else (row.origin or '').strip()
            bas = (row.x_bas_document or '').strip() if 'x_bas_document' in row._fields else ''
            late = row._tr_late_days()
            bill = row._tr_bill()
            if row.state == 'done':
                note = _('billed on %s', bill.name) if bill and code == 'incoming' else False
            elif row.state == 'cancel':
                note = False
            elif late:
                note = _('late by %s days', late) if late > 1 else _('late by a day')
            elif row.backorder_id:
                note = _('the rest of %s', row.backorder_id.name)
            elif row.scheduled_date:
                note = _('scheduled %s', picking._tr_day(row.scheduled_date))
            else:
                note = False
            picking.x_tr_when = picking._tr_day(row.date_done or row.scheduled_date) or False
            account = row.x_issue_account_id.display_name if issue else ''
            party = row.partner_id.name or purpose
            picking.x_tr_warehouse = ours.display_name or False
            # The other end is worth a line only when it is ours too; "Vendors"
            # and "Consumption" say nothing the operation does not.
            picking.x_tr_other_end = (
                _('to %s', destination.display_name) if both_ours
                else False if one_kind else row.picking_type_id.name or False)
            # What a stock issue is for, and the account that pays for it.
            picking.x_tr_party = party or account or False
            picking.x_tr_party_note = account if party and account else False
            picking.x_tr_items = (
                _('%(item)s +%(more)s', item=first.product_id.display_name, more=len(moves) - 1)
                if len(moves) > 1 else first.product_id.display_name) or False
            picking.x_tr_items_note = (
                _('%s items', len(moves)) if len(moves) > 1
                else picking._tr_quantity(first) if first else False)
            picking.x_tr_document = document or bas or False
            picking.x_tr_document_note = bas if document and bas else False
            picking.x_tr_state_note = note or False

    def action_open_transfer(self):
        """The transfer's own page (the number in the list is this link)."""
        self.ensure_one()
        return self._open_action(self)

    # ------------------------------------------------------------------
    # The band
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        other = super().ksw_summary(domain)
        if other.get('figures'):
            # Another page of this model (delivery notes) answered for itself.
            return other
        domain = Domain(domain or [])
        count = lambda extra: self.search_count(domain & Domain(extra))  # noqa: E731
        one = lambda number: [{'text': self._number(number, digits=0)}] if number else []  # noqa: E731
        today = fields.Date.context_today(self)
        total = count([])
        waiting = count([('state', 'in', OPEN_STATES)])
        ready = count([('state', '=', 'assigned')])
        late = count([('state', 'in', LATE_STATES),
                      ('scheduled_date', '<', self._tr_day_start(today))])
        done = count([('state', '=', 'done'),
                      ('date_done', '>=', self._tr_day_start(today.replace(day=1)))])
        figures = [
            self._figure('transfers', _('Transfers'), one(total)),
            self._tr_value_figure(domain),
            self._figure('open', _('Not Done Yet'), one(waiting),
                         note=_('to validate') if waiting else '', search='ksw_open', tone='warn'),
            self._figure('ready', _('Ready'), one(ready),
                         note=_('the items are there') if ready else '',
                         search='available', optional=True),
            self._figure('late', _('Late'), one(late),
                         note=_('past their scheduled day') if late else '',
                         search='ksw_late', tone='bad', optional=True),
            self._figure('done', _('Done This Month'), one(done), search='ksw_done_month',
                         optional=True),
        ]
        return {'figures': figures, 'shortcuts': []}

    @api.model
    def _tr_value_figure(self, domain):
        """What the listed transfers are worth, at cost. Only where they all
        go one way: receipts and issues added together are not an amount."""
        empty = self._figure('value', _('Value'), [], optional=True)
        Move = self.env['stock.move']
        if 'value' not in Move._fields:
            return empty
        kinds = {kind.code for [kind, _count] in self._read_group(
            domain & Domain('state', '=', 'done'), ['picking_type_id'], ['__count']) if kind}
        if len(kinds) != 1 or kinds & {'internal'}:
            return empty
        [[value, lines]] = Move._read_group(
            Domain('picking_id', 'any', domain) & Domain('state', '=', 'done'),
            aggregates=['value:sum', '__count'])
        if not value:
            return empty
        label = _('Received, at Cost') if kinds == {'incoming'} else _('Issued, at Cost')
        return self._figure(
            'value', label,
            [{'text': self._number(value), 'unit': self.env.company.currency_id.name}],
            note=_('%s item lines, done', self._number(lines, digits=0)), optional=True)

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def _tr_flow(self):
        self.ensure_one()
        row = self.sudo()
        flow = []
        if 'purchase_id' in row._fields and row.purchase_id:
            order = row.purchase_id
            flow.append(self._flow_doc(order, _('Purchase Order'), order.date_order,
                                       self._selection_label(order, 'state')))
        if 'sale_id' in row._fields and row.sale_id:
            order = row.sale_id
            flow.append(self._flow_doc(order, _('Sales Order'), order.date_order,
                                       self._selection_label(order, 'state')))
        if row.backorder_id:
            first = row.backorder_id
            flow.append(self._flow_doc(first, _('First Part'), first.date_done or first.scheduled_date,
                                       self._selection_label(first, 'state')))
        flow.append(self._flow_doc(
            row, row.picking_type_id.name or _('Transfer'), row.date_done or row.scheduled_date,
            self._selection_label(row, 'state'), current=True))
        for rest in row.backorder_ids:
            flow.append(self._flow_doc(rest, _('The Rest'), rest.date_done or rest.scheduled_date,
                                       self._selection_label(rest, 'state')))
        incoming = row.picking_type_code == 'incoming'
        for bill in row.x_vendor_bill_ids or row._tr_bill():
            flow.append(self._flow_doc(
                bill, _('Vendor Bill') if incoming else _('Journal Entry'), bill.date,
                self._selection_label(bill, 'state')))
        return flow if len(flow) > 1 else []

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        if 'x_is_water_delivery' in row._fields and row.x_is_water_delivery:
            return super().ksw_peek()
        tone = {'draft': 'muted', 'waiting': 'warn', 'confirmed': 'warn', 'assigned': 'info',
                'done': 'ok', 'cancel': 'muted'}.get(row.state, '')
        fact = self._fact
        late = row._tr_late_days()
        issue = row.x_ksw_issue
        facts = [
            fact(_('From'), row.location_id.display_name),
            fact(_('To'), row.location_dest_id.display_name),
            fact(_('Contact'), row.partner_id.name, 'partner_id', row.partner_id),
            fact(_('Issued For'), (row.origin or '') if issue else ''),
            fact(_('Charged To'), row.x_issue_account_id.display_name if issue else ''),
            fact(_('Source Document'), (row.origin or '') if not issue else ''),
            fact(_('BAS Document'), row.x_bas_document if 'x_bas_document' in row._fields else ''),
            fact(_('Responsible'), row.user_id.name),
        ]
        moves = row.move_ids.filtered(lambda m: m.state != 'cancel')
        valued = 'value' in moves._fields and row.state == 'done'
        worth = sum(moves.mapped('value')) if valued else 0.0
        currency = row.company_id.currency_id.name or ''
        if worth:
            facts.append(fact(_('Value, at Cost'), self._tr_amount(self._number(worth), currency)))
        dates = [
            fact(_('Scheduled'), self._tr_day(row.scheduled_date) if row.state != 'done' else ''),
            fact(_('Late By'), _('%s days', late) if late > 1 else (_('A day') if late else '')),
            fact(_('Done On'), self._tr_day(row.date_done)),
            fact(_('What Is Left'), _(
                'Validate it on its page, once the quantities are right.')
                if row.state in OPEN_STATES else ''),
        ]
        lines = [{
            'key': 'move-%s' % move.id,
            'name': move.product_id.display_name,
            'action': False,
            'value': self._tr_quantity(move),
            'note': self._tr_amount(self._number(move.value), currency)
            if valued and move.value and len(moves) > 1 else '',
            'tone': '',
        } for move in moves]
        return {
            'id': self.id,
            'kind': row.picking_type_id.name or _('Transfer'),
            'chip': {'text': self._selection_label(row, 'state'), 'tone': tone},
            'title': row.name or '',
            'date': self._tr_line([self.x_tr_warehouse,
                                   self._tr_day(row.date_done or row.scheduled_date)]),
            'open': self._open_action(self),
            'actions': [],
            'flow': self._tr_flow(),
            'sections': [dict(section, facts=[f for f in section['facts'] if f['value']])
                         for section in ({'title': _('Transfer'), 'facts': facts},
                                         {'title': _('When'), 'facts': dates})],
            'lists': [{
                'key': 'items', 'title': _('Items'), 'lines': lines[:LINES],
                'more': max(len(lines) - LINES, 0),
                'empty': _('No item on this transfer yet.'),
            }],
            'siblings': [],
        }
