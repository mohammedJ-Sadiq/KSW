"""The dispatcher's desk on two screens (Dec 2026).

One list and one form served two jobs of the same person. A desk makes 230 to
550 entries a day, more than one a minute at its peak, and every one of them
started from an empty document; the list that should say what is still out
opened on closed groups of driver names.

* **The counter** is the form of a dispatch that is not made yet
  (``view_water_dispatch_counter_form``). It is read from top to bottom, in
  the order the sale is said at the window: how it is paid and who takes
  it, the product, the quantity, the driver, then one bar that says the
  sale in a line, what to collect, and the button. The kind of sale and the
  product come from the dispatcher's last sale; the quantity and the driver
  are answered every time. It never saves a draft: the button sends the
  whole sale to ``ksw_counter_sell``, which makes the dispatch and
  dispatches it in ONE transaction, so a sale that a rule refuses leaves
  nothing behind.
* **The board** is the list, on the report kit: figures of what is out, six
  two-line columns, and the row opened beside the list with its documents.

Nothing here decides anything. Every rule stays where it was:
``action_dispatch`` and the cash, credit and pickup checks under it.
"""
import re
from collections import Counter
from datetime import datetime, time

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import format_date, formatLang

# What the counter may send. Everything else on a dispatch is the server's to
# say (the tanker, the cash, the number), never the page's.
_COUNTER_FIELDS = (
    'picking_type_id', 'x_is_cash', 'x_collected_by', 'partner_id', 'product_id',
    'entered_qty', 'entered_uom', 'driver_user_id', 'note',
    'x_buyer_name', 'x_buyer_phone', 'x_pickup_plate', 'x_pickup_driver',
)
# What the next sale starts from: the kind of sale and what was sold. Never the
# client of a credit sale, the driver nor the quantity: those are answered at
# every sale, and an empty quantity is what keeps a key pressed twice from
# selling twice (measured on a year of sales: the driver differs 97 times in
# 100 and the quantity 43, the kind of sale and the product about 40).
_CARRIED = ('picking_type_id', 'x_is_cash', 'x_collected_by', 'product_id')
# The first counter (context ksw_water_counter=1) also carried the quantity.
# Kept for a database whose page is still that one; goes with its page.
_CARRIED_FIRST = _CARRIED + ('entered_qty', 'entered_uom')
COUNTER_PAGE = 2     # what the action's context says once the page is this one
_SOLD = ('dispatched', 'delivered')
USUAL_SAMPLE = 300   # the last sales of the product looked at for its usual quantities
USUAL_SHOWN = 4
FORM = 'KSW_water_delivery.view_water_dispatch_form'


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.depends_context('formatted_display_name', 'ksw_water_driver_facts')
    def _compute_display_name(self):
        """In the counter's driver picker only, a driver is listed with his
        tanker and what he already carries ("IS338 · 2 in hand"), so the
        dispatcher sees who is free without opening the board."""
        super()._compute_display_name()
        context = self.env.context
        if not (context.get('formatted_display_name') and context.get('ksw_water_driver_facts')):
            return
        facts = self.env['ksw.water.dispatch']._water_driver_facts(self)
        for user in self:
            if facts.get(user.id):
                user.display_name = '%s \t --%s--' % (user.display_name, facts[user.id])


class KswWaterDispatch(models.Model):
    _name = 'ksw.water.dispatch'
    _inherit = ['ksw.water.dispatch', 'ksw.report.line.mixin']

    # Read at every sale (today's sales of this desk) and by the board's
    # first filter (open, or today).
    dispatched_on = fields.Datetime(index=True)
    delivered_on = fields.Datetime(index=True)

    # --- the counter --------------------------------------------------------
    x_unit_name = fields.Char(string='Unit', compute='_compute_unit_name')
    x_product_unit = fields.Char(string='Product Unit', compute='_compute_unit_name')
    x_trip_allowed = fields.Boolean(string='Trips Can Be Entered', compute='_compute_trip_allowed')
    x_branch_given = fields.Boolean(string='Only One Branch', compute='_compute_branch_given')
    x_usual_qtys = fields.Json(string='Usual Quantities', compute='_compute_usual_qtys')
    x_quick_qtys = fields.Json(string='Quantities in One Press', compute='_compute_quick_qtys')
    x_driver_choices = fields.Json(string='Drivers to Choose From',
                                   compute='_compute_driver_choices')
    x_sale_note = fields.Char(string='Price Said', compute='_compute_sale_note')
    x_desk_count = fields.Integer(string='Your Sales Today', compute='_compute_desk')
    x_desk_cash = fields.Monetary(string='Your Cash Today', compute='_compute_desk',
                                  currency_field='x_currency_id')
    x_desk_last_id = fields.Many2one('ksw.water.dispatch', string='Your Last Sale',
                                     compute='_compute_desk')
    x_desk_last_note = fields.Char(string='Last Sale in Words', compute='_compute_desk')

    # --- the board ----------------------------------------------------------
    x_product_name = fields.Char(related='product_id.name', string='Product Name')
    x_product_code = fields.Char(related='product_id.default_code', string='Product Code')
    x_board_when = fields.Char(string='When', compute='_compute_board')
    x_board_client = fields.Char(string='Client Name', compute='_compute_board')
    x_board_client_note = fields.Char(string='Buyer and Phone', compute='_compute_board')
    # Not the stored quantity: the list would total it, and a total of cubic
    # metres and trailer-days is no figure.
    x_board_qty = fields.Float(string='Quantity Sold', compute='_compute_board',
                               digits='Product Unit')
    x_board_driver = fields.Char(string='Who Delivers', compute='_compute_board')
    x_board_driver_note = fields.Char(string='Tanker and Time', compute='_compute_board')
    x_board_late = fields.Boolean(string='Out Since Before Today', compute='_compute_board')
    x_can_open_note = fields.Boolean(string='Can Open the Delivery Note',
                                     compute='_compute_can_open_note')

    # ------------------------------------------------------------------
    # Time and text
    # ------------------------------------------------------------------
    @api.model
    def _desk_tz(self):
        name = self.env.context.get('tz') or self.env.user.tz or 'Asia/Riyadh'
        try:
            return pytz.timezone(name)
        except pytz.UnknownTimeZoneError:
            return pytz.timezone('Asia/Riyadh')

    @api.model
    def _desk_day_start(self):
        """When the reader's day began, as the database stores moments."""
        tz = self._desk_tz()
        start = tz.localize(datetime.combine(datetime.now(tz).date(), time.min))
        return start.astimezone(pytz.UTC).replace(tzinfo=None)

    @api.model
    def _desk_when(self, moment):
        """The hour alone for today, the day before the hour otherwise."""
        if not moment:
            return ''
        local = pytz.UTC.localize(moment).astimezone(self._desk_tz())
        hour = local.strftime('%H:%M')
        if moment >= self._desk_day_start():
            return hour
        return '%s %s' % (format_date(self.env, local.date(), date_format='d MMM'), hour)

    @api.model
    def _desk_since(self, moment):
        """How long ago, in the largest unit that says it: 25 min, 2 h 10 min, 3 days."""
        minutes = max(int((fields.Datetime.now() - moment).total_seconds() // 60), 1)
        if minutes < 60:
            return _('%s min', minutes)
        if minutes < 48 * 60:
            return _('%(hours)s h %(minutes)s min', hours=minutes // 60, minutes=minutes % 60)
        return _('%s days', minutes // (24 * 60))

    @api.model
    def _line(self, parts):
        """Parts of one line, each in its own direction: an Arabic name
        between two figures otherwise draws the figures on the wrong sides."""
        return ' · '.join('\u2068%s\u2069' % part for part in parts if part)

    @api.model
    def _money(self, amount, currency=None):
        return formatLang(self.env, amount, currency_obj=currency or self.env.company.currency_id)

    def _desk_quantity(self):
        """6.00 m³, or 2.00 trips (12.00 m³) when it was given in trips."""
        self.ensure_one()
        unit = self.product_id.sudo().uom_id.name or ''
        text = ('%s %s' % (formatLang(self.env, self.entered_qty, dp='Product Unit'),
                           _('trips') if self.entered_uom == 'trip' else unit)).strip()
        if self.entered_uom == 'trip' and self.quantity_m3:
            text = '%s (%s %s)' % (text, formatLang(self.env, self.quantity_m3, dp='Product Unit'), unit)
        return text

    def _desk_sale_words(self):
        """A sale in one line, for the counter's strip."""
        self.ensure_one()
        row = self.sudo()
        parts = [row._desk_quantity(), row.product_id.name or '']
        if row.x_is_cash and row.x_cash_received:
            parts.append(self._money(row.x_cash_received, row.x_currency_id))
        parts.append(row.driver_user_id.name if row.x_collected_by == 'ours'
                     else self._selection_label(row, 'x_collected_by'))
        return self._line(parts)

    # ------------------------------------------------------------------
    # The counter: what the page shows
    # ------------------------------------------------------------------
    @api.depends('product_id', 'entered_uom')
    def _compute_unit_name(self):
        for dispatch in self:
            unit = dispatch.product_id.sudo().uom_id.name or ''
            dispatch.x_product_unit = unit
            dispatch.x_unit_name = _('trips') if dispatch.entered_uom == 'trip' else unit

    @api.depends_context('uid')
    def _compute_branch_given(self):
        """A dispatcher of one branch is not asked which branch."""
        given = len(self._my_branches()) <= 1
        for dispatch in self:
            dispatch.x_branch_given = given

    @api.depends('x_collected_by', 'vehicle_id', 'entered_uom')
    def _compute_trip_allowed(self):
        """A trip is as large as the tanker that makes it: trips can be
        entered once our driver's tanker, and its volume, are known. A sale
        already in trips keeps the switch, to go back."""
        for dispatch in self:
            dispatch.x_trip_allowed = dispatch.x_collected_by == 'ours' and bool(
                dispatch.entered_uom == 'trip' or dispatch.vehicle_id.sudo().x_capacity_m3)

    @api.depends('picking_type_id', 'product_id')
    def _compute_usual_qtys(self):
        """The quantities this product usually leaves the branch in, most
        common first: one click instead of typing."""
        for dispatch in self:
            branch, product = dispatch.picking_type_id._origin, dispatch.product_id._origin
            usual = []
            if branch and product:
                recent = self.search_fetch(
                    [('picking_type_id', '=', branch.id), ('product_id', '=', product.id),
                     ('entered_uom', '=', 'product'), ('state', 'in', _SOLD)],
                    ['entered_qty'], order='id desc', limit=USUAL_SAMPLE)
                counted = Counter(recent.mapped('entered_qty'))
                usual = [qty for qty, _count in sorted(
                    counted.items(), key=lambda item: (-item[1], item[0]))[:USUAL_SHOWN]]
            dispatch.x_usual_qtys = usual

    def _counter_cash_total(self, quantity):
        """What this sale would come to for another quantity: the sale's own
        figure (``x_cash_amount``), asked of a copy that is never saved, so
        a button and the bar can never say two prices."""
        self.ensure_one()
        return self.new({
            'picking_type_id': self.picking_type_id._origin.id,
            'partner_id': self.partner_id._origin.id,
            'product_id': self.product_id._origin.id,
            'x_is_cash': self.x_is_cash,
            'x_collected_by': self.x_collected_by,
            'entered_qty': quantity,
            'entered_uom': 'product',
        }).x_cash_amount

    @api.depends('x_usual_qtys', 'x_is_cash', 'partner_id', 'product_id')
    def _compute_quick_qtys(self):
        """The usual quantities as buttons, each with what it costs in cash:
        the buyer asks the price before he asks for the water, and the
        dispatcher answers without typing anything."""
        for dispatch in self:
            quick = []
            for quantity in dispatch.x_usual_qtys or []:
                total = dispatch._counter_cash_total(quantity) if dispatch.x_is_cash else 0.0
                quick.append({
                    'qty': quantity,
                    'amount': self._money(total, dispatch.x_currency_id) if total else '',
                })
            dispatch.x_quick_qtys = quick

    @api.depends('allowed_driver_user_ids', 'x_collected_by')
    def _compute_driver_choices(self):
        """The branch's drivers as the counter draws them: one button each,
        always in the same place."""
        for dispatch in self:
            ours = dispatch.x_collected_by == 'ours'
            dispatch.x_driver_choices = self._water_driver_rows(
                dispatch.allowed_driver_user_ids._origin) if ours else []

    @api.depends('x_is_cash', 'x_cash_amount', 'quantity_m3', 'product_id')
    def _compute_sale_note(self):
        """What the amount is made of, in words, under the amount."""
        for dispatch in self:
            note = False
            if dispatch.x_is_cash and dispatch.x_cash_amount and dispatch.quantity_m3:
                # A figure with its currency reads in its own direction inside
                # an Arabic sentence ("4.17 SAR", never "SAR 4.17").
                note = _(
                    '%(quantity)s %(unit)s at %(price)s, VAT included',
                    quantity=formatLang(self.env, dispatch.quantity_m3, dp='Product Unit'),
                    unit=dispatch.product_id.sudo().uom_id.name or '',
                    price='\u2068%s\u2069' % self._money(
                        dispatch.x_cash_amount / dispatch.quantity_m3, dispatch.x_currency_id))
            dispatch.x_sale_note = note

    @api.depends_context('uid')
    def _compute_desk(self):
        """What this dispatcher sold today, and his last sale."""
        mine = Domain('dispatcher_id', '=', self.env.uid) & Domain('state', 'in', _SOLD)
        [(count, cash)] = self._read_group(
            mine & Domain('dispatched_on', '>=', self._desk_day_start()),
            aggregates=['__count', 'x_cash_received:sum'])
        last = self.search(mine, order='id desc', limit=1)
        note = last._desk_sale_words() if last else False
        for dispatch in self:
            dispatch.x_desk_count = count
            dispatch.x_desk_cash = cash or 0.0
            dispatch.x_desk_last_id = last
            dispatch.x_desk_last_note = note

    @api.model
    def _water_driver_rows(self, users):
        """Each driver with his tanker and how many dispatches he still
        carries: ``[{'id', 'name', 'tanker', 'hand'}]``, in the order of the
        tanker numbers (IS99 before IS253). The order never follows who is
        busy: a driver stays where the dispatcher's eye last found him."""
        users = users.sudo()
        tankers = {}
        # By the driver's login, as the list of drivers itself is made
        # (`_compute_allowed_driver_user_ids`).
        for vehicle in self.env['ksw.fleet.vehicle'].sudo().search([
                ('driver_id.user_id', 'in', users.ids), ('state', '=', 'confirmed')], order='id'):
            tankers.setdefault(vehicle.driver_id.user_id.id, vehicle.display_name or '')
        carried = {driver.id: count for driver, count in self.sudo()._read_group(
            [('driver_user_id', 'in', users.ids), ('state', '=', 'dispatched')],
            ['driver_user_id'], ['__count'])}
        rows = [{
            'id': user.id,
            'name': ' '.join((user.name or '').split()),
            'tanker': tankers.get(user.id, ''),
            'hand': carried.get(user.id, 0),
        } for user in users]

        def place(row):
            parts = re.split(r'(\d+)', row['tanker'].lower())
            number = [int(part) if index % 2 else part for index, part in enumerate(parts)]
            return (not row['tanker'], number, row['name'].lower())
        return sorted(rows, key=place)

    @api.model
    def _water_driver_facts(self, users):
        """For a driver picker: each driver's tanker and how many
        dispatches he still carries. ``{user id: text}``."""
        return {row['id']: ' · '.join(part for part in (
            row['tanker'], _('%s in hand', row['hand']) if row['hand'] else _('free')) if part)
            for row in self._water_driver_rows(users)}

    @api.depends('picking_type_id', 'x_is_cash')
    def _compute_allowed_partner_ids(self):
        """A cash customer stands for whoever walked in: nobody to bill. It
        is a client of a cash sale only. Both ways of dispatching refuse a
        client outside this list, so this is the rule and not only the picker
        (a branch with no client list offered every branch's cash customer
        for a sale on account)."""
        super()._compute_allowed_partner_ids()
        credit = self.filtered(lambda dispatch: not dispatch.x_is_cash)
        if credit:
            nobody = self.env['res.partner'].browse(
                self.env['stock.picking.type']._water_cash_partner_ids())
            for dispatch in credit:
                # _origin: on an unsaved sale the clients are wrapped in new
                # ids, and a difference with real records removes nothing.
                dispatch.allowed_partner_ids = dispatch.allowed_partner_ids._origin - nobody

    # ------------------------------------------------------------------
    # The counter: where a sale starts, and its one button
    # ------------------------------------------------------------------
    @api.model
    def default_get(self, fields_list):
        """On the counter the next sale starts from this dispatcher's last
        one: its kind and its product. A product no longer sold to that
        client is dropped by the form's own onchange, as is anything a branch
        he left would offer."""
        defaults = super().default_get(fields_list)
        page = self.env.context.get('ksw_water_counter')
        if not page:
            return defaults
        first_page = page != COUNTER_PAGE
        last = self.search([('dispatcher_id', '=', self.env.uid), ('state', 'in', _SOLD)],
                           order='id desc', limit=1)
        if last and last.picking_type_id in self._my_branches():
            for name in (_CARRIED_FIRST if first_page else _CARRIED):
                if name in fields_list:
                    defaults[name] = last._fields[name].convert_to_write(last[name], last)
        if not first_page and 'entered_qty' in fields_list:
            # Asked at every sale, never assumed (the model's own default is 1).
            defaults['entered_qty'] = 0.0
        return defaults

    @api.onchange('x_is_cash')
    def _onchange_water_cash_collected_by(self):
        # On the counter the two choices sit side by side and the next sale
        # starts from the last one: switching Cash does not undo the other.
        if self.env.context.get('ksw_water_counter'):
            return
        return super()._onchange_water_cash_collected_by()

    @api.model
    def ksw_counter_sell(self, values):
        """The counter's one button: make the dispatch and send it to the
        driver (or sell it at once to the customer's tanker) together.

        One call, so one transaction: when a rule refuses the sale (no rate,
        over the credit limit, no till) the dispatch is not left behind as a
        draft that nobody asked for. Returns what the page says afterwards.
        """
        vals = {name: values[name] for name in _COUNTER_FIELDS if name in (values or {})}
        dispatch = self.create(vals)
        try:
            dispatch.action_dispatch()
        except UserError as error:
            # The message may point at a field (KSW_form_guide): the field is
            # on the counter, the record went with the refusal.
            place = (getattr(error, 'context', None) or {}).get('ksw_field')
            if place and place.get('model') == self._name:
                place.update(id=False, can_open=False)
            raise
        return {
            'id': dispatch.id,
            'name': dispatch.name,
            'state': dispatch.state,
            'words': dispatch._desk_sale_words(),
        }

    # ------------------------------------------------------------------
    # The board: its columns
    # ------------------------------------------------------------------
    @api.depends('state', 'dispatched_on', 'partner_id', 'x_is_cash', 'x_buyer_name',
                 'x_buyer_phone', 'x_collected_by', 'x_pickup_plate', 'x_pickup_driver',
                 'entered_qty', 'driver_user_id', 'vehicle_id', 'x_returned_reason')
    def _compute_board(self):
        day_start = self._desk_day_start()
        for dispatch in self:
            # Names the reader of this dispatch already has on its own page.
            row = dispatch.sudo()
            dispatch.x_board_when = self._desk_when(row.dispatched_on or row.create_date)
            dispatch.x_board_qty = row.entered_qty
            dispatch.x_board_client = _('Cash Sale') if row.x_is_cash else (row.partner_id.name or '')
            dispatch.x_board_client_note = self._line([row.x_buyer_name, row.x_buyer_phone]) or False
            waiting = row.state == 'dispatched' and row.dispatched_on
            if row.x_collected_by == 'customer':
                dispatch.x_board_driver = self._selection_label(row, 'x_collected_by')
                notes = [row.x_pickup_plate, row.x_pickup_driver]
            else:
                # Only a draft still waits for its driver; an old one that
                # was delivered with none recorded says who delivered: ours.
                dispatch.x_board_driver = row.driver_user_id.name or (
                    _('No driver yet') if row.state == 'draft'
                    else self._selection_label(row, 'x_collected_by'))
                notes = [row.vehicle_id.display_name]
                if row.state == 'draft' and row.x_returned_reason:
                    notes.append(_('came back: %s', row.x_returned_reason))
                elif waiting:
                    notes.append(_('for %s', self._desk_since(row.dispatched_on)))
            dispatch.x_board_driver_note = self._line(notes) or False
            dispatch.x_board_late = bool(waiting and row.dispatched_on < day_start)

    @api.depends_context('uid')
    @api.depends('picking_id')
    def _compute_can_open_note(self):
        for dispatch in self:
            note = dispatch.sudo().picking_id
            dispatch.x_can_open_note = bool(note) and note.sudo(False).has_access('read')

    def action_open_dispatch(self):
        self.ensure_one()
        return self._open_action(self, FORM)

    def action_open_note(self):
        """The delivery note, for whoever may read it."""
        self.ensure_one()
        return self._open_action(self.sudo().picking_id.sudo(False))

    # ------------------------------------------------------------------
    # The board: its figures
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        """The figures of the dispatches the list currently shows. Each is a
        question the desk asks all day, and a filter of the search view."""
        domain = Domain(domain or [])
        day_start = self._desk_day_start()
        integer = lambda value: self._number(value, digits=0)  # noqa: E731
        one = lambda count: [{'text': integer(count)}] if count else []  # noqa: E731

        [(out, oldest)] = self._read_group(
            domain & Domain('state', '=', 'dispatched'), aggregates=['__count', 'dispatched_on:min'])
        returned = self.search_count(
            domain & Domain('state', '=', 'draft') & Domain('x_returned_reason', '!=', False))
        drafts = self.search_count(
            domain & Domain('state', '=', 'draft') & Domain('x_returned_reason', '=', False))
        delivered = self.search_count(
            domain & Domain('state', '=', 'delivered') & Domain('delivered_on', '>=', day_start))
        [(sales, cash)] = self._read_group(
            domain & Domain('x_is_cash', '=', True) & Domain('state', 'in', _SOLD)
            & Domain('dispatched_on', '>=', day_start),
            aggregates=['__count', 'x_cash_received:sum'])
        currency = self.env.company.currency_id
        figures = [
            self._figure(
                'out', _('With Drivers'), one(out),
                note=_('the oldest for %s', self._desk_since(oldest)) if out and oldest else '',
                title=_('Sent to a driver and not delivered yet'),
                search='with_driver', tone='warn' if out and oldest and oldest < day_start else ''),
            self._figure(
                'returned', _('Came Back'), one(returned),
                note=_('the driver could not deliver') if returned else '',
                search='returned', tone='bad', optional=True),
            self._figure(
                'drafts', _('Not Sent Yet'), one(drafts),
                note=_('still a draft') if drafts else '', search='drafts', optional=True),
            self._figure('delivered', _('Delivered Today'), one(delivered), search='delivered_today'),
            self._figure(
                'cash', _('Cash Today'),
                [{'text': self._number(cash), 'unit': currency.symbol or currency.name}] if cash else [],
                note=_('in %s sales', integer(sales)) if sales else '', search='cash_today'),
        ]
        return {'figures': figures, 'shortcuts': []}

    # ------------------------------------------------------------------
    # The board: a dispatch opened beside the list
    # ------------------------------------------------------------------
    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        returned = row.state == 'draft' and bool(row.x_returned_reason)
        tone = 'bad' if returned else {'dispatched': 'info', 'delivered': 'ok'}.get(row.state, '')
        status = _('Came Back') if returned else self._selection_label(row, 'state')

        flow = [self._flow_doc(self, _('Dispatch'), row.dispatched_on or row.create_date,
                               status, current=True, form_ref=FORM)]
        note = row.picking_id
        if note:
            flow.append(self._flow_doc(note, _('Delivery Note'), row.delivered_on,
                                       self._selection_label(note, 'state')))
        invoice = row.x_cash_invoice_id or note.x_invoice_id
        if invoice:
            flow.append(self._flow_doc(invoice, _('Invoice'), invoice.invoice_date,
                                       self._selection_label(invoice, 'state')))
        settlement = row.x_cash_settlement_id
        if settlement and settlement.sudo(False).has_access('read'):
            flow.append(self._flow_doc(settlement, _('Cash Settlement'), False,
                                       self._selection_label(settlement, 'state')
                                       if 'state' in settlement._fields else ''))

        fact, pickup = self._fact, row.x_collected_by == 'customer'
        sale = {'title': _('Sale'), 'facts': [
            fact(_('Client'), row.partner_id.name, 'partner_id', row.partner_id),
            fact(_('Buyer'), ' · '.join(p for p in (row.x_buyer_name, row.x_buyer_phone) if p)),
            fact(_('Product'), row.product_id.display_name, 'product_id', row.product_id),
            fact(_('Quantity'), row._desk_quantity()),
            fact(_('Payment'), _('Cash, at the desk') if row.x_is_cash else _('On account')),
            fact(_('Cash Received'),
                 self._money(row.x_cash_received, row.x_currency_id) if row.x_cash_received else ''),
            fact(_('Invoice'), row.x_cash_invoice_ref if not invoice else ''),
            fact(_('Instructions'), row.note),
        ]}
        delivery = {'title': _('Delivery'), 'facts': [
            fact(_('Delivered By'), self._selection_label(row, 'x_collected_by')),
            fact(_('Driver'), row.driver_user_id.name, 'driver_user_id', row.driver_user_id),
            fact(_('Tanker'), row.vehicle_id.display_name),
            fact(_("Customer's Tanker"),
                 ' · '.join(p for p in (row.x_pickup_plate, row.x_pickup_driver) if p) if pickup else ''),
            fact(_('With the Driver For'),
                 self._desk_since(row.dispatched_on) if row.state == 'dispatched' and row.dispatched_on else ''),
            fact(_('Came Back'), ' · '.join(p for p in (
                row.x_returned_reason, self._desk_when(row.x_returned_on)) if p) if returned else ''),
            fact(_('Delivered'), self._desk_when(row.delivered_on)),
            fact(_('Entered By'), row.dispatcher_id.name or row.create_uid.name),
            fact(_('Branch'), row.picking_type_id.display_name, 'picking_type_id', row.picking_type_id),
        ]}
        sections = [dict(section, facts=[f for f in section['facts'] if f['value']])
                    for section in (sale, delivery)]

        others = self.browse()
        if row.driver_user_id and row.state in ('draft', 'dispatched'):
            others = self.search([
                ('driver_user_id', '=', row.driver_user_id.id), ('state', '=', 'dispatched'),
                ('id', '!=', self.id)], order='dispatched_on, id', limit=12)
        return {
            'id': self.id,
            'kind': _('Dispatch'),
            'chip': {'text': status, 'tone': tone} if status else False,
            'title': row.name or '',
            'date': self._line([
                self._desk_when(row.dispatched_on or row.create_date),
                _('Cash Sale') if row.x_is_cash else row.partner_id.name]),
            'open': self._open_action(self, FORM),
            'flow': flow,
            'sections': [section for section in sections if section['facts']],
            'siblings_title': _('Also With This Driver'),
            'siblings': [{
                'id': other.id,
                'item': other.name,
                'kind': other.sudo().x_board_client,
                'quantity': other.sudo()._desk_quantity(),
            } for other in others],
        }
