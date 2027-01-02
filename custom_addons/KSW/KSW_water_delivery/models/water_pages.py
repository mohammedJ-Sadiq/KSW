"""The supervisor's three other lists as worklists (Jan 2027).

* **App Deliveries** (``ksw.water.capture``): what the drivers' phones sent,
  and which of it waits for somebody.
* **Client Locations** (``ksw.water.location.request``): the pins sent from
  the sites, and which of them a driver is standing at a gate for.
* **Clients and Their Locations** (``res.partner``): every client a driver can
  be sent to, and whether it has a place.

Each was Odoo's plain list of one-field columns. They are now on the report
kit: the figures above are the questions of the page and its filters, each
row says its status with the reason under it, and a row opens beside the
list with its documents. A step the reviewer takes on the row (Accept,
Approve Location) is the record's own method, run from the opened row, with
the server's own check of who may; what needs a written reason (Reject) stays
on the record's page.
"""
import pytz

from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import format_date, formatLang

SUPERVISOR = 'KSW_water_delivery.group_water_dispatcher'
NOTE_FORM = 'KSW_water_delivery.view_water_delivery_note_form'
LATE_SECONDS = 600      # a capture that waited longer than this on the phone says so
RECENT = 5              # documents listed in an opened row


class KswWaterPageMixin(models.AbstractModel):
    """Time and text the three pages share."""
    _name = 'ksw.water.page.mixin'
    _inherit = 'ksw.report.line.mixin'
    _description = 'Water Delivery: Worklist Page'

    @api.model
    def _wp_tz(self):
        name = self.env.context.get('tz') or self.env.user.tz or 'Asia/Riyadh'
        try:
            return pytz.timezone(name)
        except pytz.UnknownTimeZoneError:
            return pytz.timezone('Asia/Riyadh')

    @api.model
    def _wp_day_start(self):
        """When the reader's day began, as the database stores moments."""
        tz = self._wp_tz()
        now = fields.Datetime.now().replace(tzinfo=pytz.UTC).astimezone(tz)
        start = tz.localize(now.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None))
        return start.astimezone(pytz.UTC).replace(tzinfo=None)

    @api.model
    def _wp_line(self, parts):
        """Parts of one line, each in its own direction."""
        return ' · '.join('\u2068%s\u2069' % part for part in parts if part)

    @api.model
    def _wp_moment(self, moment):
        """31 Dec 2026 · 14:35, in the reader's zone."""
        if not moment:
            return ''
        local = pytz.UTC.localize(moment).astimezone(self._wp_tz())
        return self._wp_line([format_date(self.env, local.date(), date_format='d MMM y'),
                              local.strftime('%H:%M')])

    @api.model
    def _wp_duration(self, seconds):
        """How long, in the largest unit that says it: 25 min, 2 h 10 min, 3 days."""
        minutes = max(int((seconds or 0) // 60), 1)
        if minutes < 60:
            return _('%s min', minutes)
        if minutes < 48 * 60:
            return _('%(hours)s h %(minutes)s min', hours=minutes // 60, minutes=minutes % 60)
        return _('%s days', minutes // (24 * 60))

    @api.model
    def _wp_distance(self, metres):
        """350 m, or 1.2 km."""
        if metres >= 1000:
            return _('%s km', formatLang(self.env, metres / 1000.0, digits=1))
        return _('%s m', formatLang(self.env, metres, digits=0))

    @api.model
    def _wp_few(self, names, keep=2):
        """The first two of a comma list and how many more: a row line is one
        line, and the panel beside the list names them all."""
        names = [name for name in (names or '').split(', ') if name]
        if len(names) > keep:
            return _('%(names)s +%(more)s', names=', '.join(names[:keep]),
                     more=len(names) - keep)
        return ', '.join(names) or False

    @api.model
    def _wp_count(self, count):
        return [{'text': self._number(count, digits=0)}] if count else []

    def _wp_sections(self, sections):
        return [dict(section, facts=[fact for fact in section['facts'] if fact['value']])
                for section in sections]


# ---------------------------------------------------------------------------
# App Deliveries
# ---------------------------------------------------------------------------
class KswWaterCapture(models.Model):
    _name = 'ksw.water.capture'
    _inherit = ['ksw.water.capture', 'ksw.water.page.mixin']

    x_ad_when = fields.Char(string='Captured', compute='_compute_app_delivery_row')
    x_ad_when_note = fields.Char(string='How It Was Sent', compute='_compute_app_delivery_row')
    x_ad_driver_note = fields.Char(string='Tanker of the Delivery',
                                   compute='_compute_app_delivery_row')
    x_ad_client_note = fields.Char(string='Distance in Words', compute='_compute_app_delivery_row')
    x_ad_unit = fields.Char(string='Entered Unit', compute='_compute_app_delivery_row')
    x_ad_note_name = fields.Char(string='Note Number', compute='_compute_app_delivery_row')
    x_ad_state_note = fields.Char(string='Status Remarks', compute='_compute_app_delivery_row')

    @api.depends('partner_id', 'captured_at')
    @api.depends_context('tz', 'lang')
    def _compute_display_name(self):
        """The client and when, in the reader's own time (it was the raw
        timestamp as the database stores it)."""
        for capture in self:
            capture.display_name = self._wp_line([
                capture.partner_id.display_name or _('Unknown client'),
                self._wp_moment(capture.captured_at)])

    @api.depends_context('uid', 'tz', 'lang')
    @api.depends('state', 'captured_at', 'queued_seconds', 'sent_live', 'vehicle_id', 'driver_id',
                 'distance_m', 'gps_latitude', 'gps_longitude', 'entered_uom', 'product_id',
                 'picking_id', 'hold_reason', 'failure_reason', 'price_changed', 'off_route',
                 'reviewed_by', 'review_note')
    def _compute_app_delivery_row(self):
        for capture in self:
            row = capture.sudo()
            capture.x_ad_when = self._wp_moment(row.captured_at) or False
            late = row.queued_seconds >= LATE_SECONDS and not row.sent_live
            capture.x_ad_when_note = _(
                'reached us %s later', self._wp_duration(row.queued_seconds)) if late else False
            capture.x_ad_driver_note = row.vehicle_id.display_name or False
            if row.gps_latitude or row.gps_longitude:
                capture.x_ad_client_note = _(
                    '%s from the client', self._wp_distance(row.distance_m)) if row.distance_m else False
            else:
                capture.x_ad_client_note = _('no position recorded')
            capture.x_ad_unit = _('trips') if row.entered_uom == 'trip' \
                else (row.product_id.uom_id.name or False)
            capture.x_ad_note_name = row.picking_id.name or False
            remarks = []
            if row.state == 'held':
                remarks.append(row.hold_reason or _('waits for a supervisor'))
            elif row.state == 'failed':
                remarks.append((row.failure_reason or '').strip().splitlines()[0]
                               if (row.failure_reason or '').strip() else _('ask the administrator'))
            elif row.state == 'rejected':
                remarks.append(row.review_note)
            elif row.state == 'issued' and row.reviewed_by:
                remarks.append(_('accepted by %s', row.reviewed_by.name))
            if row.price_changed:
                remarks.append(_('rate changed since'))
            if row.off_route:
                remarks.append(_('off the usual route'))
            capture.x_ad_state_note = self._wp_line(remarks) or False

    # --- the figures --------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        """What the phones sent, by what still asks for somebody."""
        domain = Domain(domain or [])
        states = dict(self._read_group(domain, ['state'], ['__count']))
        mine = self.search_count(domain & Domain('x_is_pending_my_action', '=', True))
        today = self.search_count(domain & Domain('captured_at', '>=', self._wp_day_start()))
        changed = self.search_count(domain & Domain('price_changed', '=', True))
        held, failed = states.get('held', 0), states.get('failed', 0)
        figures = [
            self._figure(
                'mine', _('Waiting for Me'), self._wp_count(mine),
                note=_('yours to accept or reject') if mine else '',
                search='filter_waiting_for_me', tone='warn'),
            # Said only when it is more than what waits for the reader: the
            # rest is another supervisor's to decide.
            self._figure(
                'held', _('Waiting for Review'), self._wp_count(held if held != mine else 0),
                note=_('%s with other supervisors', self._number(held - mine, digits=0))
                if held > mine else '',
                title=_('Delivered, and issued outside the client\'s range or with no position'),
                search='held', tone='warn', optional=True),
            self._figure(
                'failed', _('Could Not Be Issued'), self._wp_count(failed),
                note=_('fix the reason, then Try Again') if failed else '',
                search='failed', tone='bad', optional=True),
            self._figure('today', _('Captured Today'), self._wp_count(today), search='today'),
            self._figure(
                'changed', _('Rate Changed'), self._wp_count(changed),
                title=_('The rate changed between the capture and the note'),
                search='price_changed', optional=True),
        ]
        return {'figures': figures, 'shortcuts': []}

    # --- a delivery opened beside the list ----------------------------------
    def action_open_capture_note(self):
        """The delivery note, for whoever may read it (the list's link)."""
        self.ensure_one()
        return self._open_action(self.sudo().picking_id.sudo(False), NOTE_FORM)

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        tone = {'held': 'warn', 'failed': 'bad', 'issued': 'ok', 'pending': 'info',
                'rejected': 'muted'}.get(row.state, '')
        fact = self._fact

        flow = []
        dispatch = row.dispatch_id
        if dispatch:
            flow.append(self._flow_doc(
                dispatch, _('Dispatch'), dispatch.dispatched_on or dispatch.create_date,
                self._selection_label(dispatch, 'state'),
                form_ref='KSW_water_delivery.view_water_dispatch_form'))
        flow.append(self._flow_doc(self, _('App Delivery'), row.captured_at,
                                   self._selection_label(row, 'state'), current=True))
        note = row.picking_id
        if note:
            flow.append(self._flow_doc(note, _('Delivery Note'), note.x_delivery_date,
                                       self._selection_label(note, 'state'), form_ref=NOTE_FORM))
            if note.x_invoice_id:
                flow.append(self._flow_doc(note.x_invoice_id, _('Invoice'),
                                           note.x_invoice_id.invoice_date,
                                           self._selection_label(note.x_invoice_id, 'state')))

        waits = []
        if row.state == 'held':
            supervisor = self._water_review_supervisor()
            waits = [
                fact(_('Why'), row.hold_reason or _('Its position was not confirmed.')),
                fact(_('Who Decides'), supervisor.name or _('The Settings administrator')),
                fact(_('What It Means'), _(
                    'The water was delivered and the note exists. Accepting issues the note; '
                    'rejecting cancels it and needs a written reason, on its own page.')),
            ]
        elif row.state == 'failed':
            waits = [
                fact(_('Why'), row.failure_reason),
                fact(_('What to Do'), _('Fix the reason (almost always a missing rate), then '
                                        'Try Again.')),
            ]
        elif row.state == 'rejected':
            waits = [fact(_('Why It Was Rejected'), row.review_note)]

        unit = _('trips') if row.entered_uom == 'trip' else (row.product_id.uom_id.name or '')
        if row.gps_latitude or row.gps_longitude:
            position = _('%s from the client', self._wp_distance(row.distance_m)) \
                if row.distance_m else _('Recorded')
        else:
            position = _('Not recorded')
        delivery = {'title': _('Delivery'), 'facts': [
            fact(_('Client'), row.partner_id.name, 'partner_id', row.partner_id),
            fact(_('Driver'), row.driver_id.name, 'driver_id', row.driver_id),
            fact(_('Tanker'), row.vehicle_id.display_name),
            fact(_('Product'), row.product_id.display_name),
            fact(_('Quantity'), ('%s %s' % (
                formatLang(self.env, row.entered_qty, dp='Product Unit'), unit)).strip()),
            fact(_('Position'), position),
            fact(_('Route'), _('Off the usual route') if row.off_route else ''),
            fact(_('Remark'), row.note),
        ]}
        phone = {'title': _('What the Phone Said'), 'facts': [
            fact(_('Captured'), self._wp_moment(row.captured_at)),
            fact(_('Reached Us'), self._wp_line([
                self._wp_moment(row.received_at),
                _('at once') if row.sent_live
                else _('%s later', self._wp_duration(row.queued_seconds))])),
            fact(_('Rate'), _(
                '%(phone)s on the phone, %(note)s on the note',
                phone=formatLang(self.env, row.cached_price, dp='Product Price'),
                note=formatLang(self.env, row.issued_price, dp='Product Price'),
            ) if row.price_changed else ''),
            fact(_("Phone's Clock"), _('%s off ours', self._wp_duration(abs(row.clock_skew_s)))
                 if abs(row.clock_skew_s or 0) >= 120 else ''),
            fact(_('Signed By'), self._wp_line([
                row.signed_by, self._selection_label(row, 'signature_origin')])),
        ]}
        review = {'title': _('Review'), 'facts': [
            fact(_('Reviewed By'), row.reviewed_by.name),
            fact(_('On'), self._wp_moment(row.reviewed_on)),
            fact(_('Note'), row.review_note if row.state != 'rejected' else ''),
        ]}

        actions = []
        user = self.env.user
        if row.state == 'held' and (self.env.su or self._water_is_my_review(user)):
            actions.append({'key': 'accept', 'label': _('Accept and Issue'),
                            'method': 'action_accept', 'primary': True})
        if row.state == 'failed' and (self.env.su or user.has_group(SUPERVISOR)):
            actions.append({'key': 'retry', 'label': _('Try Again'),
                            'method': 'action_retry', 'primary': True})
        if row.map_url:
            actions.append({'key': 'map', 'label': _('Where It Was Captured'), 'action': {
                'type': 'ir.actions.act_url', 'url': row.map_url, 'target': 'new'}})
        return {
            'id': self.id,
            'kind': _('App Delivery'),
            'chip': {'text': self._selection_label(row, 'state'), 'tone': tone},
            'title': row.partner_id.name or '',
            'date': self._wp_line([row.driver_id.name, row.vehicle_id.display_name,
                                   self._wp_moment(row.captured_at)]),
            'open': self._open_action(self),
            'actions': actions,
            'flow': flow,
            'sections': self._wp_sections([
                {'title': _('Why It Waits'), 'facts': waits}, delivery, phone, review]),
            'lists': [],
            'siblings': [],
        }


# ---------------------------------------------------------------------------
# Client Locations (the pins sent from the sites)
# ---------------------------------------------------------------------------
class KswWaterLocationRequest(models.Model):
    _name = 'ksw.water.location.request'
    _inherit = ['ksw.water.location.request', 'ksw.water.page.mixin']

    x_lr_when = fields.Char(string='Received', compute='_compute_location_row')
    x_lr_client_note = fields.Char(string="Client's Branches", compute='_compute_location_row')
    x_lr_sender_note = fields.Char(string='Accuracy in Words', compute='_compute_location_row')
    x_lr_state_note = fields.Char(string='Status Remarks', compute='_compute_location_row')

    @api.depends_context('uid', 'tz', 'lang')
    @api.depends('state', 'received_at', 'partner_id', 'accuracy_m', 'source', 'reviewed_by',
                 'reviewed_on', 'reject_reason', 'reset_by', 'reset_reason')
    def _compute_location_row(self):
        for request in self:
            row = request.sudo()
            request.x_lr_when = self._wp_moment(row.received_at) or False
            request.x_lr_client_note = self._wp_few(row.partner_id.x_water_branch_names)
            request.x_lr_sender_note = self._wp_line([
                self._selection_label(row, 'source'),
                _('within %s', self._wp_distance(row.accuracy_m)) if row.accuracy_m else ''])
            if row.state == 'pending':
                note = _('the driver waits at the site') if row.source == 'driver' else False
            elif row.state == 'approved':
                note = _('by %s', row.reviewed_by.name) if row.reviewed_by else False
            elif row.state == 'rejected':
                note = row.reject_reason
            else:
                note = row.reset_reason or (_('by %s', row.reset_by.name) if row.reset_by else False)
            request.x_lr_state_note = note or False

    @api.model
    def ksw_summary(self, domain):
        domain = Domain(domain or [])
        pending = Domain('state', '=', 'pending')
        waiting = self.search_count(domain & pending)
        mine = self.search_count(domain & Domain('x_is_pending_my_action', '=', True))
        gate = self.search_count(domain & pending & Domain('source', '=', 'driver'))
        approved = self.search_count(
            domain & Domain('state', '=', 'approved')
            & Domain('reviewed_on', '>=', self._wp_day_start()))
        figures = [
            self._figure(
                'mine', _('Waiting for Me'), self._wp_count(mine),
                note=_('yours to check on the map') if mine else '',
                search='filter_waiting_for_me', tone='warn'),
            self._figure(
                'gate', _('Drivers at a Site'), self._wp_count(gate),
                note=_('no note can be issued until approved') if gate else '',
                search='drivers_waiting', tone='bad', optional=True),
            self._figure(
                'pending', _('Waiting for Approval'),
                self._wp_count(waiting if waiting != mine else 0),
                note=_('%s with other supervisors', self._number(waiting - mine, digits=0))
                if waiting > mine else '',
                search='pending', optional=True),
            self._figure('approved', _('Approved Today'), self._wp_count(approved)),
        ]
        return {'figures': figures, 'shortcuts': []}

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        tone = {'pending': 'warn', 'approved': 'ok', 'reset': 'bad',
                'rejected': 'muted'}.get(row.state, '')
        fact = self._fact
        moved = (abs(row.latitude - row.phone_latitude) > 1e-7
                 or abs(row.longitude - row.phone_longitude) > 1e-7) \
            if (row.phone_latitude or row.phone_longitude) else False
        before = []
        if row.state == 'pending':
            before = [
                fact(_('Until Then'), _('No delivery note can be issued for this client.')),
                fact(_('Check'), _('Open the map: the pin must be at the client\'s site. The '
                                   'position can be corrected on the request\'s page first.')),
                fact(_('Who Decides'), self._water_review_supervisor().name
                     or _('The Settings administrator')),
            ]
        sent = {'title': _('Sent from the Site'), 'facts': [
            fact(_('Client'), row.partner_id.name, 'partner_id', row.partner_id),
            fact(_('Branch'), row.partner_id.x_water_branch_names),
            fact(_('Sent By'), row.employee_id.name or row.user_id.name,
                 'employee_id', row.employee_id),
            fact(_('How'), self._selection_label(row, 'source')),
            fact(_('Accuracy'), _('within %s', self._wp_distance(row.accuracy_m))
                 if row.accuracy_m else ''),
            fact(_('Recorded'), self._wp_moment(row.captured_at)),
            fact(_('Received'), self._wp_moment(row.received_at)),
            fact(_('Position'), _('Corrected before approval') if moved else ''),
        ]}
        review = {'title': _('Review'), 'facts': [
            fact(_('Reviewed By'), row.reviewed_by.name),
            fact(_('On'), self._wp_moment(row.reviewed_on)),
            fact(_('Why Rejected'), row.reject_reason if row.state == 'rejected' else ''),
            fact(_('Reset By'), row.reset_by.name),
            fact(_('Reset On'), self._wp_moment(row.reset_on)),
            fact(_('Why Reset'), row.reset_reason),
        ]}
        actions = []
        if row.state == 'pending' and (self.env.su or self._water_is_my_review(self.env.user)):
            actions.append({'key': 'approve', 'label': _('Approve Location'),
                            'method': 'action_approve', 'primary': True})
        if row.map_url:
            actions.append({'key': 'map', 'label': _('Open the Map'), 'action': {
                'type': 'ir.actions.act_url', 'url': row.map_url, 'target': 'new'}})
        return {
            'id': self.id,
            'kind': _('Client Location'),
            'chip': {'text': self._selection_label(row, 'state'), 'tone': tone},
            'title': row.partner_id.name or '',
            'date': self._wp_line([row.employee_id.name or row.user_id.name,
                                   self._wp_moment(row.received_at)]),
            'open': self._open_action(self),
            'actions': actions,
            'flow': [],
            'sections': self._wp_sections([
                {'title': _('Before You Approve'), 'facts': before}, sent, review]),
            'lists': [],
            'siblings': [],
        }


# ---------------------------------------------------------------------------
# Clients and Their Locations
# ---------------------------------------------------------------------------
class ResPartner(models.Model):
    _name = 'res.partner'
    _inherit = ['res.partner', 'ksw.water.page.mixin']

    x_wc_state_tone = fields.Char(string='Location Tone', compute='_compute_water_client_row')

    @api.depends('partner_latitude', 'partner_longitude')
    def _compute_water_client_row(self):
        tones = {'located': 'ok', 'pending': 'warn', 'reset': 'bad', 'missing': 'muted'}
        for partner in self:
            partner.x_wc_state_tone = tones.get(partner.x_water_location_state, 'muted')

    @api.model
    def _water_is_clients_page(self, domain):
        """The rows are water clients: the page's list is opened with the
        leaf that says so."""
        if self.env.context.get('ksw_page') == 'water_clients':
            return True
        return any(
            isinstance(leaf, (list, tuple)) and len(leaf) == 3
            and leaf[0] == 'x_is_water_client' and leaf[2]
            for leaf in (domain or []))

    @api.model
    def ksw_summary(self, domain):
        if not self._water_is_clients_page(domain):
            return super().ksw_summary(domain)
        domain = Domain(domain or [])
        count = lambda states: self.search_count(  # noqa: E731
            domain & Domain('x_water_location_state', 'in', states))
        total = self.search_count(domain)
        located, missing = count(['located']), count(['missing'])
        pending, reset = count(['pending']), count(['reset'])
        figures = [
            self._figure('clients', _('Clients'), self._wp_count(total),
                         note=_('a driver can be sent to')),
            self._figure('located', _('Located'), self._wp_count(located), search='located'),
            # Not a fault in itself: a client is pinned at the first delivery.
            self._figure(
                'missing', _('Not Located'), self._wp_count(missing),
                note=_('pinned at the first delivery') if missing else '',
                search='missing'),
            self._figure(
                'pending', _('Waiting for Approval'), self._wp_count(pending),
                note=_('approved in Client Locations') if pending else '',
                search='pending', tone='warn', optional=True),
            self._figure(
                'reset', _('Reset, to Pin Again'), self._wp_count(reset),
                search='reset', tone='bad', optional=True),
        ]
        return {'figures': figures, 'shortcuts': []}

    def action_water_client_notes(self):
        """Every delivery note of this client."""
        self.ensure_one()
        ref = self.env.ref
        return {
            'type': 'ir.actions.act_window',
            'name': _('Delivery Notes: %s', self.display_name),
            'res_model': 'stock.picking',
            'views': [(ref('KSW_water_delivery.view_water_delivery_note_list').id, 'list'),
                      (ref(NOTE_FORM).id, 'form')],
            'search_view_id': [ref('KSW_water_delivery.view_water_delivery_note_search').id],
            'domain': [('x_is_water_delivery', '=', True), ('partner_id', '=', self.id)],
            'context': {'create': False},
        }

    def ksw_peek(self):
        self.ensure_one()
        if not self.x_is_water_client:
            return super().ksw_peek()
        row = self.sudo()
        state = self.x_water_location_state
        fact = self._fact
        location = {'title': _('Location'), 'facts': [
            fact(_('Where It Stands'), self._selection_label(self, 'x_water_location_state')),
            fact(_('Located On'), self._day(row.date_localization) if state == 'located' else ''),
            fact(_('Last Change'), self.x_water_location_last_change),
            fact(_('What to Do'), {
                'missing': _('Nothing: the driver pins it from the Water app at his first '
                             'delivery there, and a supervisor approves the pin.'),
                'reset': _('The next driver there pins it again; a supervisor approves the pin.'),
                'pending': _('A supervisor approves the pin in Water Delivery ▸ Clients ▸ '
                             'Client Locations.'),
            }.get(state, '')),
        ]}
        client = {'title': _('Client'), 'facts': [
            fact(_('Branch'), self.x_water_branch_names),
            fact(_('Phone'), row.phone),
            fact(_('City'), row.city),
        ]}

        Note = self.env['stock.picking']
        notes_domain = [('x_is_water_delivery', '=', True), ('partner_id', '=', self.id),
                        ('state', '=', 'done')]
        notes = Note.search(notes_domain, order='date_done desc, id desc', limit=RECENT)
        total = Note.search_count(notes_domain)
        lines = []
        for note in notes:
            data = note.sudo()
            lines.append({
                'key': 'note-%s' % note.id,
                'name': data.name,
                'action': self._open_action(note, NOTE_FORM),
                'value': '%s %s' % (formatLang(self.env, data.x_load_qty, dp='Product Unit'),
                                    data.move_ids[:1].product_uom.name or ''),
                'note': self._wp_line([self._wp_moment(data.date_done), data.x_driver_id.name]),
            })
        Request = self.env['ksw.water.location.request']
        requests = Request.search([('partner_id', '=', self.id)],
                                  order='received_at desc, id desc', limit=RECENT)
        pins = [{
            'key': 'pin-%s' % request.id,
            'name': self._selection_label(request, 'state'),
            'action': self._open_action(request),
            'value': self._wp_moment(request.sudo().received_at),
            'note': self._wp_line([request.sudo().employee_id.name, request.x_lr_state_note]),
            'tone': 'warn' if request.state == 'pending' else '',
        } for request in requests]

        actions = []
        if state == 'located' and (self.env.su or self.env.user.has_group(SUPERVISOR)):
            actions.append({'key': 'reset', 'label': _('Reset Location'),
                            'method': 'action_water_reset_location'})
        if self.x_water_map_url:
            actions.append({'key': 'map', 'label': _('Open the Map'), 'primary': True, 'action': {
                'type': 'ir.actions.act_url', 'url': self.x_water_map_url, 'target': 'new'}})
        if total:
            actions.append({'key': 'notes', 'label': _('Delivery Notes'),
                            'method': 'action_water_client_notes'})
        return {
            'id': self.id,
            'kind': _('Water Client'),
            'chip': {'text': self._selection_label(self, 'x_water_location_state'),
                     'tone': self.x_wc_state_tone},
            'title': row.name or '',
            'date': self.x_water_branch_names or '',
            'open': False,
            'actions': actions,
            'flow': [],
            'sections': self._wp_sections([location, client]),
            'lists': [
                {'key': 'notes', 'title': _('Last Deliveries'), 'lines': lines,
                 'more': _('And %s more', self._number(total - len(lines), digits=0))
                 if total > len(lines) else '',
                 'empty': _('Nothing delivered to this client yet.')},
                {'key': 'pins', 'title': _('Location History'), 'lines': pins,
                 'more': '', 'empty': _('No location was ever sent for this client.')},
            ],
            'siblings': [],
        }


# ---------------------------------------------------------------------------
# Configuration: Branches
# ---------------------------------------------------------------------------
class StockPickingType(models.Model):
    """The branch list was thirteen columns edited in the row, every one of
    them cut. It is now six two-line columns that are read, and a branch
    opens on one settings page where each switch says what it does."""
    _inherit = 'stock.picking.type'

    x_wb_starter = fields.Char(string='Who Starts, in Words', compute='_compute_water_branch_row')
    x_wb_dispatchers = fields.Char(string='Dispatchers in Words',
                                   compute='_compute_water_branch_row')
    x_wb_proof = fields.Char(string='Location Rule in Words', compute='_compute_water_branch_row')
    x_wb_proof_note = fields.Char(string='Proof in Words', compute='_compute_water_branch_row')
    x_wb_cash = fields.Char(string='Cash Sales in Words', compute='_compute_water_branch_row')
    # Names as text: the web client does not load the name of a relation
    # that is never a column of its own (pitfall 597).
    x_wb_till = fields.Char(string='Cash Till in Words', compute='_compute_water_branch_row')
    x_wb_cost_centre = fields.Char(string='Cost Centre in Words',
                                   compute='_compute_water_branch_row')

    @api.depends_context('lang')
    @api.depends('x_dispatcher_user_ids', 'x_issue_mode', 'x_signature_required',
                 'x_location_rule', 'x_location_radius_m', 'x_cash_partner_id',
                 'x_cash_journal_id', 'x_analytic_account_id')
    def _compute_water_branch_row(self):
        # The settings' own labels are sentences, for the settings page; a
        # row says the same in two or three words.
        rules = {'off': _('Position not recorded'), 'capture': _('Position recorded'),
                 'enforce': _('At the approved location')}
        for branch in self:
            row = branch.sudo()
            names = row.x_dispatcher_user_ids.mapped('name')
            branch.x_wb_starter = _('The dispatcher') if row.x_issue_mode == 'dispatch' \
                else _('The driver')
            branch.x_wb_proof = rules.get(row.x_location_rule, False)
            if row.x_issue_mode != 'dispatch':
                branch.x_wb_dispatchers = False
            elif not names:
                branch.x_wb_dispatchers = _('no dispatcher named')
            elif len(names) > 2:
                branch.x_wb_dispatchers = _('%(names)s +%(more)s',
                                            names=', '.join(names[:2]), more=len(names) - 2)
            else:
                branch.x_wb_dispatchers = ', '.join(names)
            proof = [_('signature required') if row.x_signature_required else _('no signature')]
            if row.x_location_rule == 'enforce':
                proof.append(_('within %s m', row.x_location_radius_m))
            branch.x_wb_proof_note = ' · '.join('\u2068%s\u2069' % part for part in proof)
            branch.x_wb_cash = _('Set up') if row.x_cash_partner_id else _('Not set up')
            branch.x_wb_till = row.x_cash_journal_id.name or False
            branch.x_wb_cost_centre = row.x_analytic_account_id.name or False
