"""Delivery Notes as a worklist (Jan 2027).

The page was Odoo's plain list: ten one-field columns, three of them tick
boxes that are almost never ticked, and nothing that said where a note stands.
A delivery note goes one way: issued at the client (or held, when the driver
stood somewhere the rule does not recognise), signed, invoiced. The page now
says that stage on every row and counts each stage above the list.

* One status, ``x_wn_state``, worked out by ONE rule (``_water_note_stage``)
  that the rows and the figures both use, so a figure and the rows behind it
  cannot disagree. It is not stored: every part of it already is, and a new
  column on ``stock.picking`` would be computed for every transfer of the
  company, water or not.
* Six two-line columns on the report kit; the note opened beside the list with
  its documents (dispatch, app delivery, invoice), its proof and its amounts.

Nothing here decides anything: a held note is accepted in App Deliveries, a
note is invoiced by Invoice Selected Notes.
"""
import pytz

from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import format_date, formatLang

NOTE_FORM = 'KSW_water_delivery.view_water_delivery_note_form'
BILLING_GROUP = 'KSW_water_delivery.group_water_billing'
# In the order a note goes through them.
NOTE_STATES = [
    ('held', 'Held for Review'),
    ('open', 'Not Issued'),
    ('unsigned', 'Not Signed'),
    ('to_invoice', 'To Invoice'),
    ('invoiced', 'Invoiced'),
    ('issued', 'Issued'),
    ('cancelled', 'Cancelled'),
]
# What the figures are made of, read in one query.
_STAGE_KEYS = ['state', 'x_location_exception', 'x_signature_required', 'x_invoice_status']


class StockPicking(models.Model):
    _name = 'stock.picking'
    _inherit = ['stock.picking', 'ksw.report.line.mixin']

    x_wn_state = fields.Selection(NOTE_STATES, string='Note Status',
                                  compute='_compute_water_note_row')
    x_wn_state_note = fields.Char(string='Status Remarks', compute='_compute_water_note_row')
    x_wn_when = fields.Char(string='Delivered At', compute='_compute_water_note_row')
    x_wn_client_note = fields.Char(string='Branch and Buyer', compute='_compute_water_note_row')
    x_wn_driver_note = fields.Char(string='Tanker of the Note', compute='_compute_water_note_row')
    x_wn_unit = fields.Char(string='Delivered Unit', compute='_compute_water_note_row')
    x_wn_amount_note = fields.Char(string='Before VAT in Words', compute='_compute_water_note_row')

    # ------------------------------------------------------------------
    # The one rule
    # ------------------------------------------------------------------
    @api.model
    def _water_note_stage(self, state, held, required, signed, invoice_status):
        """Where a note stands. The rows, the figures and the filters of the
        search view say the same thing because they all come from here (the
        filters repeat it as domains: keep the three in step)."""
        if state == 'cancel':
            return 'cancelled'
        if state != 'done':
            return 'held' if held else 'open'
        if required and not signed:
            return 'unsigned'
        if invoice_status == 'to invoice':
            return 'to_invoice'
        if invoice_status == 'invoiced':
            return 'invoiced'
        return 'issued'

    @api.model
    def _water_note_tz(self):
        name = self.env.context.get('tz') or self.env.user.tz or 'Asia/Riyadh'
        try:
            return pytz.timezone(name)
        except pytz.UnknownTimeZoneError:
            return pytz.timezone('Asia/Riyadh')

    @api.model
    def _water_note_moment(self, moment):
        """31 Dec 2026 · 14:35, in the reader's zone."""
        if not moment:
            return ''
        local = pytz.UTC.localize(moment).astimezone(self._water_note_tz())
        return self._wn_line([format_date(self.env, local.date(), date_format='d MMM y'),
                              local.strftime('%H:%M')])

    @api.model
    def _wn_line(self, parts):
        """Parts of one line, each in its own direction (an Arabic name
        between two figures otherwise puts the figures on the wrong sides)."""
        return ' · '.join('\u2068%s\u2069' % part for part in parts if part)

    @api.model
    def _water_reads_invoices(self):
        user = self.env.user
        return self.env.su or user.has_group('account.group_account_invoice') \
            or user.has_group('account.group_account_readonly')

    # ------------------------------------------------------------------
    # The rows
    # ------------------------------------------------------------------
    @api.depends_context('uid', 'tz', 'lang')
    @api.depends('state', 'x_location_exception', 'x_location_exception_reason',
                 'x_signature_required', 'x_signed_on', 'x_invoice_status', 'x_invoice_id',
                 'x_off_route', 'x_issued_offline', 'x_signature_origin', 'x_captured_at',
                 'date_done', 'x_branch_code', 'x_dispatch_id', 'x_amount_untaxed', 'x_driver_id',
                 'x_vehicle_id')
    def _compute_water_note_row(self):
        reads_invoices = self._water_reads_invoices()
        for picking in self:
            # What the reader of this note already has on its own page.
            row = picking.sudo()
            if not row.x_is_water_delivery:
                picking.x_wn_state = False
                picking.x_wn_state_note = picking.x_wn_when = picking.x_wn_client_note = False
                picking.x_wn_unit = picking.x_wn_amount_note = picking.x_wn_driver_note = False
                continue
            stage = self._water_note_stage(
                row.state, row.x_location_exception, row.x_signature_required,
                bool(row.x_signed_on), row.x_invoice_status)
            picking.x_wn_state = stage
            remarks = []
            if stage == 'held':
                remarks.append(row.x_location_exception_reason or _('waits for a supervisor'))
            elif stage == 'unsigned':
                remarks.append(_('the client has not signed'))
            elif stage == 'invoiced' and reads_invoices and row.x_invoice_id:
                remarks.append(row.x_invoice_id.name)
            if row.x_off_route:
                remarks.append(_('off the usual route'))
            if row.x_issued_offline:
                remarks.append(_('issued offline'))
            if row.x_signature_origin == 'depot':
                remarks.append(_('signed at the depot'))
            picking.x_wn_state_note = self._wn_line(remarks) or False
            picking.x_wn_when = self._water_note_moment(row.x_captured_at or row.date_done
                                                        or row.scheduled_date) or False
            buyer = row.x_dispatch_id.x_buyer_name if row.x_dispatch_id.x_is_cash else ''
            picking.x_wn_client_note = self._wn_line([row.x_branch_name, buyer]) or False
            # With no driver named the tanker is the column's first line.
            picking.x_wn_driver_note = row.x_vehicle_id.display_name if row.x_driver_id else False
            picking.x_wn_unit = row.move_ids[:1].product_uom.name or False
            picking.x_wn_amount_note = _(
                '%s before VAT', formatLang(self.env, row.x_amount_untaxed, digits=2)
            ) if row.x_amount_tax else False

    def action_open_note(self):
        """The note's own page (the number in the list is this link)."""
        self.ensure_one()
        return self._open_action(self, NOTE_FORM if self.x_is_water_delivery else False)

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def _water_is_notes_page(self, domain):
        """The rows are water notes: every list of them is opened with the
        leaf that says so (and a page may say it in its context)."""
        if self.env.context.get('ksw_page') == 'water_notes':
            return True
        return any(
            isinstance(leaf, (list, tuple)) and len(leaf) == 3
            and leaf[0] == 'x_is_water_delivery' and leaf[1] in ('=', '==') and leaf[2]
            for leaf in (domain or []))

    @api.model
    def ksw_summary(self, domain):
        if not self._water_is_notes_page(domain):
            return super().ksw_summary(domain)
        return self._water_notes_summary(domain)

    @api.model
    def _water_notes_summary(self, domain):
        """The notes the list currently shows, by where they stand."""
        domain = Domain(domain or [])
        integer = lambda value: self._number(value, digits=0)  # noqa: E731
        one = lambda count: [{'text': integer(count)}] if count else []  # noqa: E731

        [(count, total, untaxed, clients)] = self._read_group(domain, aggregates=[
            '__count', 'x_amount_total:sum', 'x_amount_untaxed:sum', 'partner_id:count_distinct'])
        stages = dict.fromkeys((state[0] for state in NOTE_STATES), 0)
        for state, held, required, invoice_status, rows, signed in self._read_group(
                domain, _STAGE_KEYS, ['__count', 'x_signed_on:count']):
            # In one group some notes are signed and some are not: the rule
            # is asked once for each half.
            for is_signed, number in ((True, signed), (False, rows - signed)):
                if number:
                    stages[self._water_note_stage(
                        state, held, required, is_signed, invoice_status)] += number

        # Cubic metres and trips are not added up: one figure per unit.
        moves = self.env['stock.move'].sudo()._read_group(
            [('picking_id', 'in', self._search(domain)), ('state', '!=', 'cancel')],
            ['product_uom'], ['quantity:sum'])
        currency = self.env.company.currency_id
        billing = self.env.su or self.env.user.has_group(BILLING_GROUP)
        figures = [
            self._figure(
                'notes', _('Delivery Notes'), one(count),
                note=_('for %s clients', integer(clients)) if clients > 1 else ''),
            self._quantity_figure(
                'delivered', _('Delivered'),
                [(uom.name, quantity) for uom, quantity in moves], optional=False),
            self._figure(
                'amount', _('Amount'),
                [{'text': self._number(total), 'unit': currency.symbol or currency.name}]
                if total else [],
                note=_('%s before VAT', self._number(untaxed)) if total and untaxed != total else ''),
            self._figure(
                'held', _('Held for Review'), one(stages['held']),
                note=_('decided in App Deliveries') if stages['held'] else '',
                search='location_held', tone='bad', optional=True),
            self._figure(
                'unsigned', _('Not Signed'), one(stages['unsigned']),
                note=_('cannot be invoiced yet') if stages['unsigned'] else '',
                search='unsigned', tone='warn', optional=True),
            self._figure(
                'to_invoice', _('To Invoice'), one(stages['to_invoice']),
                title=_('Issued, signed where a signature is required, and not invoiced yet'),
                # The filter is the billing role's: for anyone else a number.
                search='to_invoice' if billing else False),
        ]
        return {'figures': figures, 'shortcuts': []}

    # ------------------------------------------------------------------
    # A note opened beside the list
    # ------------------------------------------------------------------
    def ksw_peek(self):
        self.ensure_one()
        if not self.sudo().x_is_water_delivery:
            return super().ksw_peek()
        return self._water_note_peek()

    def _water_note_peek(self):
        row = self.sudo()
        stage = self.x_wn_state
        tone = {'held': 'bad', 'unsigned': 'warn', 'invoiced': 'ok', 'to_invoice': 'info',
                'cancelled': 'muted'}.get(stage, '')
        fact = self._fact
        money = lambda amount: formatLang(self.env, amount, currency_obj=row.x_currency_id)  # noqa: E731

        flow = []
        dispatch = row.x_dispatch_id
        if dispatch:
            flow.append(self._flow_doc(
                dispatch, _('Dispatch'), dispatch.dispatched_on or dispatch.create_date,
                self._selection_label(dispatch, 'state'),
                form_ref='KSW_water_delivery.view_water_dispatch_form'))
        capture = row.x_capture_id
        if capture:
            flow.append(self._flow_doc(capture, _('App Delivery'), capture.captured_at,
                                       self._selection_label(capture, 'state')))
        flow.append(self._flow_doc(self, _('Delivery Note'), row.x_delivery_date,
                                   self._selection_label(self, 'x_wn_state'),
                                   current=True, form_ref=NOTE_FORM))
        invoice = row.x_invoice_id
        if invoice:
            flow.append(self._flow_doc(invoice, _('Invoice'), invoice.invoice_date,
                                       self._selection_label(invoice, 'state')))

        missing = []
        if stage == 'held':
            missing = [
                fact(_('Why'), row.x_location_exception_reason or _('Its position was not confirmed.')),
                fact(_('Who Decides'), _('A supervisor accepts or rejects it in Water Delivery ▸ '
                                         'Waiting for Me ▸ Deliveries to Review.')),
            ]
        elif stage == 'unsigned':
            missing = [
                fact(_('Why'), _('The client has not signed this note.')),
                fact(_('Until Then'), _('It is not invoiced: the signature is what the client '
                                        'pays against.')),
            ]

        move = row.move_ids[:1]
        quantity = '%s %s' % (formatLang(self.env, row.x_load_qty, dp='Product Unit'),
                              move.product_uom.name or '')
        if row.x_entered_uom == 'trip' and row.x_entered_qty:
            quantity = _('%(trips)s trips (%(quantity)s)',
                         trips=formatLang(self.env, row.x_entered_qty, dp='Product Unit'),
                         quantity=quantity.strip())
        buyer = dispatch.x_buyer_name if dispatch.x_is_cash else ''
        delivery = {'title': _('Delivery'), 'facts': [
            fact(_('Client'), row.partner_id.name, 'partner_id', row.partner_id),
            fact(_('Buyer'), self._wn_line([buyer, dispatch.x_buyer_phone]) if buyer else ''),
            fact(_('Branch'), row.x_branch_name, 'picking_type_id', row.picking_type_id),
            fact(_('Driver'), row.x_driver_id.name, 'x_driver_id', row.x_driver_id),
            fact(_('Tanker'), row.x_vehicle_id.display_name, 'x_vehicle_id', row.x_vehicle_id),
            fact(_('Delivered'), self._water_note_moment(row.x_captured_at or row.date_done)),
            fact(_('Sent By'), dispatch.dispatcher_id.name if dispatch else ''),
        ]}
        amounts = {'title': _('What Was Delivered'), 'facts': [
            fact(_('Product'), move.product_id.display_name),
            fact(_('Quantity'), quantity.strip()),
            fact(_('Before VAT'), money(row.x_amount_untaxed) if row.x_amount_total else ''),
            fact(_('VAT'), money(row.x_amount_tax) if row.x_amount_tax else ''),
            fact(_('Amount'), money(row.x_amount_total) if row.x_amount_total else ''),
        ]}
        if row.x_gps_latitude or row.x_gps_longitude:
            distance = row.x_gps_distance_m
            position = _('%s m from the client', formatLang(self.env, distance, digits=0)) \
                if distance else _('Recorded')
        else:
            position = _('Not recorded') if row.state == 'done' else ''
        signed = ''
        if row.x_signed_on:
            signed = self._wn_line([row.x_signed_by, self._water_note_moment(row.x_signed_on)])
        elif row.state == 'done':
            signed = _('Not signed') if row.x_signature_required \
                else _('Not asked for at this branch')
        proof = {'title': _('Proof'), 'facts': [
            fact(_('Signature'), signed),
            fact(_('Signed Where'), self._selection_label(row, 'x_signature_origin')),
            fact(_('Position'), position),
            fact(_('Route'), _('Off the usual route') if row.x_off_route else ''),
            fact(_('Connection'), _('Issued offline, sent later') if row.x_issued_offline else ''),
        ]}

        actions = []
        if row.x_map_url:
            actions.append({'key': 'map', 'label': _('Where It Was Issued'), 'action': {
                'type': 'ir.actions.act_url', 'url': row.x_map_url, 'target': 'new'}})
        sections = [{'title': _('What Is Missing'), 'facts': missing}, delivery, amounts, proof]
        return {
            'id': self.id,
            'kind': _('Delivery Note'),
            'chip': {'text': self._selection_label(self, 'x_wn_state'), 'tone': tone},
            'title': row.name or '',
            'date': self._wn_line([row.partner_id.name, row.x_branch_name]),
            'open': self._open_action(self, NOTE_FORM),
            'actions': actions,
            'flow': flow,
            'sections': [dict(section, facts=[f for f in section['facts'] if f['value']])
                         for section in sections],
            'lists': [],
            'siblings': [],
        }
