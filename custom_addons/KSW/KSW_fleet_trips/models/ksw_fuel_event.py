import logging
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain

from odoo.addons.KSW_eagle_iot.models.eagle_api import EagleApiError
from odoo.addons.KSW_eagle_iot.models.eagle_live import _iso_to_dt
from odoo.addons.KSW_form_guide import at_field

from . import fuel_analysis, trip_builder
from .ksw_water_trip import LEAD, to_local
from .trip_builder import STATION_NAMES

_logger = logging.getLogger(__name__)

ASSISTANT_GROUP = 'KSW_base_security.group_manager_assistant'
SAME_EVENT = timedelta(hours=3)      # a rebuilt event may move by a reading or two
FILLS = ('refill', 'station')        # diesel went in, or may have
RECEIPT_FIELDS = {'receipt_litres', 'receipt_odometer', 'receipt_full'}
ODOMETER_KM = 5                      # a receipt further from the tracker than this belongs to another fill
HISTORY_CALL = timedelta(days=6)     # Eagle answers 7 days of GPS per request
FILL_GAP = timedelta(days=30)        # fills further apart are not joined


class KswFuelEvent(models.Model):
    _name = 'ksw.fuel.event'
    _inherit = ['mail.thread']
    _description = 'Diesel Event'
    _order = 'start_time desc, id desc'

    kind = fields.Selection([
        ('drop', 'Diesel Drop'),
        ('trip', 'High Use on a Trip'),
        ('sensor', 'Sensor Not Moving'),
        ('refill', 'Refill'),
        ('station', 'Fuel Station Stop'),
    ], readonly=True, required=True, index=True,
        help='Diesel Drop: the level fell by 5 points of the tank or more while the truck stood, or while its tracker was '
             'silent, beyond what engine and distance explain, and did not come back. High Use on a Trip: far above what the '
             'same truck usually uses for the same client. Sensor Not Moving: 150 km without any change of level. '
             'Fuel Station Stop: it stood at the pumps and the gauge showed no refill; a small one, or one into a full tank, never shows.')
    state = fields.Selection([
        ('to_check', 'To Check'),
        ('explained', 'Explained'),
        ('problem', 'Real Problem'),
        ('info', 'For Information'),
    ], readonly=True, required=True, default='to_check', index=True)
    vehicle_id = fields.Many2one('ksw.fleet.vehicle', 'Vehicle', required=True, index=True, readonly=True, ondelete='cascade')
    department_id = fields.Many2one('hr.department', 'Department', index=True, readonly=True)
    driver_id = fields.Many2one('hr.employee', 'Driver', index=True, readonly=True)
    trip_id = fields.Many2one('ksw.water.trip', 'Water Trip', readonly=True, index=True, ondelete='set null')
    start_time = fields.Datetime('From', required=True, readonly=True, index=True)
    end_time = fields.Datetime('To', readonly=True)
    level_before = fields.Float('Before (%)', digits=(16, 0), readonly=True, aggregator=None)
    level_after = fields.Float('After (%)', digits=(16, 0), readonly=True, aggregator=None)
    change = fields.Float('Change (%)', digits=(16, 0), readonly=True, aggregator='sum')
    litres = fields.Float('Litres', digits=(16, 0), compute='_compute_litres', store=True, aggregator='sum')
    engine_off = fields.Boolean('Engine Off', readonly=True)
    tracker_silent = fields.Boolean('Tracker Silent', readonly=True)
    location_name = fields.Char('Location', readonly=True)
    latitude = fields.Float(digits=(10, 7), readonly=True, aggregator=None)
    longitude = fields.Float(digits=(10, 7), readonly=True, aggregator=None)
    stop_minutes = fields.Float('Stood There (min)', digits=(16, 0), readonly=True, aggregator=None)
    odometer_km = fields.Float('Odometer (km)', digits=(16, 0), readonly=True, aggregator=None, help='Read by the tracker.')
    km_since_fill = fields.Float('Km Since the Previous Fill', digits=(16, 1), readonly=True, aggregator=None, help='By GPS.')
    # What the station's receipt says: the only figure that is exact.
    receipt_litres = fields.Float('Litres on the Receipt', digits=(16, 2), tracking=True)
    receipt_odometer = fields.Integer('Odometer on the Receipt', tracking=True, aggregator=None,
                                      help='Optional. Compared with the tracker, to be sure the receipt belongs to this fill.')
    receipt_full = fields.Boolean('Filled to the Top', tracking=True,
                                  help='Tick it when the tank was filled until the pump stopped. Between two full tanks, the '
                                       'receipts and the distance give the true consumption.')
    receipt_text = fields.Text('What the Receipt Says', compute='_compute_receipt_text')
    note = fields.Text('Answer', help='What happened, in a few words. Asked for before closing the event.')
    reviewed_by_id = fields.Many2one('res.users', 'Answered by', readonly=True)
    reviewed_on = fields.Datetime('Answered on', readonly=True)
    notified_on = fields.Datetime(readonly=True, copy=False)
    x_can_answer = fields.Boolean(compute='_compute_x_can_answer')
    x_can_enter_receipt = fields.Boolean(compute='_compute_x_can_answer')
    x_is_pending_my_action = fields.Boolean('Waiting for Me', compute='_compute_x_is_pending_my_action',
                                            search='_search_x_is_pending_my_action')

    @api.depends('change', 'vehicle_id.x_fuel_tank_l')
    def _compute_litres(self):
        for event in self:
            event.litres = event.vehicle_id.x_fuel_tank_l * event.change / 100

    @api.depends('kind', 'vehicle_id', 'start_time')
    def _compute_display_name(self):
        kinds = dict(self._fields['kind']._description_selection(self.env))
        for event in self:
            event.display_name = ' · '.join(filter(None, [
                event.vehicle_id.name, kinds.get(event.kind),
                event.start_time and to_local(event.start_time).strftime('%Y-%m-%d %H:%M')]))

    # ------------------------------------------------------------------
    # Who answers: the department's manager, his assistants, and whoever is named
    # for its vehicles; the GM where a department has nobody.
    # ------------------------------------------------------------------
    @api.model
    def _pending_domain(self):
        user = self.env.user
        domain = Domain('department_id', 'in', user._ksw_fuel_department_ids())
        if user.has_group('KSW_fleet_allocation.group_fleet_allocation_gm'):
            waiting = self.sudo().search([('state', '=', 'to_check')])
            orphans = waiting.department_id.filtered(lambda d: not self._answerers(d))
            domain |= Domain('department_id', 'in', orphans.ids) | Domain('department_id', '=', False)
        return Domain('state', '=', 'to_check') & domain

    @api.model
    def _answerers(self, department):
        """The active users a department's events wait for, the GM's apart."""
        if not department:
            return self.env['res.users']
        Users = self.env['res.users'].sudo()
        # The nearest manager is told; those above him can open it.
        nearest = department.sudo()
        while nearest and not nearest.manager_id.user_id.filtered('active'):
            nearest = nearest.parent_id
        users = nearest.manager_id.user_id | department._ksw_fleet_users()
        assistants = Users.search([('all_group_ids', 'in', self.env.ref(ASSISTANT_GROUP).ids)])
        users |= assistants.filtered(lambda u: set(u._ksw_assisted_manager_ids()) & set(users.ids))
        return users.filtered(lambda u: u.active and not u.share)

    @api.depends_context('uid')
    @api.depends('state', 'department_id')
    def _compute_x_is_pending_my_action(self):
        pending = self.sudo().filtered_domain(self._pending_domain())
        for event in self:
            event.x_is_pending_my_action = event.sudo() in pending

    def _search_x_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain

    @api.depends_context('uid')
    @api.depends('state', 'department_id', 'kind')
    def _compute_x_can_answer(self):
        sees_all = self.env['ksw.fleet.vehicle']._ksw_fleet_sees_all()
        own = set(self.env.user._ksw_fuel_department_ids())
        for event in self:
            his = sees_all or event.department_id.id in own
            event.x_can_answer = his and event.state == 'to_check'
            event.x_can_enter_receipt = his and event.kind in FILLS

    def write(self, vals):
        """People type the answer, while the event is open, and the receipt of a fill, which may turn up later.
        The rest is the job's or the buttons'."""
        if not self.env.su:
            if set(vals) - {'note'} - RECEIPT_FIELDS:
                raise UserError(_('Diesel events are recorded from the tracker. Only the answer and the receipt can be written.'))
            if set(vals) & RECEIPT_FIELDS and any(not e.x_can_enter_receipt for e in self):
                raise UserError(_('A receipt is entered on a refill or a fuel station stop of your own departments.'))
            if 'note' in vals and any(not e.x_can_answer for e in self):
                raise UserError(_('This event is already answered, or belongs to another department.'))
        return super().write(vals)

    @api.constrains('receipt_litres', 'receipt_odometer')
    def _check_receipt(self):
        for event in self:
            tank = event.vehicle_id.x_fuel_tank_l
            if event.receipt_litres < 0:
                raise at_field(ValidationError(_('The litres cannot be below zero.')), event, 'receipt_litres')
            if tank and event.receipt_litres > tank * 1.1:
                raise at_field(ValidationError(_('%(litres)s litres do not fit in a tank of %(tank)s litres.',
                                                 litres='%g' % event.receipt_litres, tank=tank)), event, 'receipt_litres')
            if event.receipt_odometer < 0:
                raise at_field(ValidationError(_('The odometer cannot be below zero.')), event, 'receipt_odometer')

    def _answer(self, state, label=None):
        for event in self:
            if not event.x_can_answer:
                raise UserError(_('This event is already answered, or belongs to another department.'))
            if not label and event.kind == 'station':
                raise UserError(_('For a fuel station stop, save the receipt or say that no diesel was filled.'))
            if not label and not (event.note or '').strip():
                raise at_field(UserError(_('Write the answer first: what happened to the diesel.')), event, 'note')
        self.sudo().write({'state': state, 'reviewed_by_id': self.env.uid, 'reviewed_on': fields.Datetime.now()})
        label = label or dict(self._fields['state']._description_selection(self.env))[state]
        for event in self:
            # In the chatter, and the moment KSW_notifications closes it for the others.
            event.sudo().message_post(
                body=Markup('<b>%(answer)s</b><br/>%(note)s') % {'answer': label, 'note': event.note or ''},
                author_id=self.env.user.partner_id.id, subtype_xmlid='mail.mt_note')

    def action_explained(self):
        self._answer('explained')

    def action_problem(self):
        self._answer('problem')

    def action_receipt(self):
        for event in self:
            if event.kind != 'station':
                raise UserError(_('Only a fuel station stop waits for a receipt.'))
            if not event.receipt_litres:
                raise at_field(UserError(_('Enter the litres from the receipt.')), event, 'receipt_litres')
            event._answer('explained', _('Diesel filled: %s litres', '%.2f' % event.receipt_litres))

    def action_no_fill(self):
        for event in self:
            if event.kind != 'station':
                raise UserError(_('Only a fuel station stop waits for a receipt.'))
            if event.receipt_litres:
                raise at_field(UserError(_('Litres are entered: clear them, or save the receipt.')), event, 'receipt_litres')
            event._answer('explained', _('No diesel filled'))

    # ------------------------------------------------------------------
    # From full tank to full tank
    # ------------------------------------------------------------------
    def _since_full(self):
        """From the last full tank to this one: {'since', 'km', 'litres', 'lost', 'missing'} or {}.

        What went in since is what left the tank, whatever the gauge says.
        ``missing``: fills in between whose litres nobody entered; ``km`` is 0
        when a part of the distance is not known.
        """
        self.ensure_one()
        if not (self.receipt_full and self.receipt_litres):
            return {}
        parts, lost, missing = self, 0.0, self.browse()
        for event in self.sudo().search([('vehicle_id', '=', self.vehicle_id.id), ('start_time', '<', self.start_time),
                                         ('kind', 'in', FILLS + ('drop',))], limit=100):
            if event.kind == 'drop':
                lost -= event.litres
            elif event.receipt_full and event.receipt_litres:
                return {'since': event, 'litres': sum(parts.mapped('receipt_litres')), 'lost': lost, 'missing': missing,
                        'km': sum(parts.mapped('km_since_fill')) if all(parts.mapped('km_since_fill')) else 0.0}
            else:
                parts |= event
                if not event.receipt_litres and (event.kind == 'refill' or event.state == 'to_check'):
                    missing |= event
        return {}

    @api.depends('receipt_litres', 'receipt_odometer', 'receipt_full', 'litres', 'odometer_km', 'km_since_fill')
    def _compute_receipt_text(self):
        def when(event):
            return to_local(event.start_time).strftime('%d/%m/%Y %H:%M')
        for event in self:
            lines = []
            if event.kind == 'refill' and event.receipt_litres and event.litres:
                lines.append(_('The gauge shows about %(gauge)s litres, the receipt %(receipt)s.',
                               gauge='%.0f' % event.litres, receipt='%.2f' % event.receipt_litres))
            if event.receipt_odometer and event.odometer_km and abs(event.receipt_odometer - event.odometer_km) > ODOMETER_KM:
                lines.append(_('The receipt says %(receipt)s km and the tracker read %(tracker)s km: check that the receipt '
                               'belongs to this fill.', receipt=event.receipt_odometer, tracker='%.0f' % event.odometer_km))
            full = event._since_full()
            if full and full['missing']:
                lines.append(_('Consumption since the full tank of %(since)s is not worked out: no receipt for %(missing)s.',
                               since=when(full['since']), missing=', '.join(when(e) for e in full['missing'].sorted('start_time'))))
            elif full and full['km']:
                lines.append(_('Since the full tank of %(since)s: %(litres)s litres for %(km)s km, %(rate)s litres per 100 km.',
                               since=when(full['since']), litres='%.2f' % full['litres'], km='%.0f' % full['km'],
                               rate='%.0f' % (full['litres'] / full['km'] * 100)))
                if full['lost'] > 0:
                    lines.append(_('That includes a diesel drop of about %s litres.', '%.0f' % full['lost']))
            event.receipt_text = '\n'.join(lines) or False

    # ------------------------------------------------------------------
    # Telling them
    # ------------------------------------------------------------------
    def _notify_answerers(self):
        """The manager and his assistants, each in his own language, through Odoo's
        notifications: each person's setting for "Diesel events to check" decides
        between Odoo, the daily summary and email."""
        gms = self.env['res.users'].sudo().search([
            ('all_group_ids', 'in', self.env.ref('KSW_fleet_allocation.group_fleet_allocation_gm').ids), ('share', '=', False)])
        for event in self.sudo():
            users = self._answerers(event.department_id) or gms.filtered(
                lambda u: event.with_user(u).x_is_pending_my_action)
            for user in users:
                event.with_context(lang=user.lang or 'en_US', tz=user.tz or 'Asia/Riyadh')._notify_one(user)
            event.notified_on = fields.Datetime.now()

    def _notify_one(self, user):
        self.ensure_one()
        _t = self.env._
        kind = dict(self._fields['kind']._description_selection(self.env))[self.kind]
        when = fields.Datetime.context_timestamp(self, self.start_time).strftime('%d/%m/%Y %H:%M')
        subject = _t('%(kind)s: %(vehicle)s', kind=kind, vehicle=self.vehicle_id.name)
        location = self.location_name
        if location and self.latitude:
            location = Markup('<a href="https://www.google.com/maps/search/?api=1&amp;query=%.6f,%.6f">%s</a>') % (
                self.latitude, self.longitude, location)
        rows = [(_t('When'), when), (_t('Driver'), self.driver_id.name), (_t('Location'), location)]
        if self.kind == 'station':
            rows += [(_t('Stood There'), _t('%s minutes', '%d' % round(self.stop_minutes))),
                     (_t('Odometer'), self.odometer_km and '%d' % round(self.odometer_km)),
                     (_t('Level'), _t('%s%%, no refill seen', '%g' % self.level_after))]
        elif self.kind == 'sensor':
            rows.append((_t('Level'), _t('%(level)s%% without any change', level='%g' % self.level_before)))
        else:
            level = _t('%(before)s%% to %(after)s%%', before='%g' % self.level_before, after='%g' % self.level_after)
            if self.litres:
                level = _t('%(level)s (about %(litres)s litres)', level=level, litres='%d' % abs(round(self.litres)))
            rows.append((_t('Diesel'), level))
        if self.kind == 'trip':
            rows.append((_t('Trip'), self.trip_id.fuel_text))
        body = Markup('<p>%s</p><ul>%s</ul><p>%s</p>') % (
            _t('A diesel event waits for your answer.'),
            Markup('').join(Markup('<li><b>%s:</b> %s</li>') % row for row in rows if row[1]),
            _t('Was diesel filled? Enter the litres from the receipt, or say that none was.') if self.kind == 'station'
            else _t('It may have a simple explanation: ask the driver, then write the answer on the event.'))
        if (user.lang or '').startswith('ar'):
            body = Markup('<div dir="rtl">%s</div>') % body
        self.message_notify(partner_ids=user.partner_id.ids, subject=subject, body=body,
                            author_id=self.env.ref('base.partner_root').id)

    def action_open_readings(self):
        self.ensure_one()
        action = {
            'type': 'ir.actions.act_window', 'name': _('Diesel Around the Event'),
            'res_model': 'ksw.eagle.engine.reading', 'view_mode': 'list,graph',
            'domain': [('asset_id', '=', self.vehicle_id.sudo().x_eagle_asset_id.id),
                       ('reading_time', '>=', self.start_time - timedelta(hours=2)),
                       ('reading_time', '<=', (self.end_time or self.start_time) + timedelta(hours=2))],
        }
        # One truck already: a search with no Tracker field (see the view). It is
        # missing only between a restart and the upgrade that loads it.
        search = self.env.ref('KSW_fleet_trips.ksw_engine_reading_view_search_event', raise_if_not_found=False)
        if search:
            action['search_view_id'] = [search.id, 'search']
        return action

    def action_open_map(self):
        self.ensure_one()
        if not self.latitude:
            raise UserError(_('GPS shows no stop for this event.'))
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': 'https://www.google.com/maps/search/?api=1&query=%.6f,%.6f' % (self.latitude, self.longitude)}

    # ------------------------------------------------------------------
    # Building, with the trips
    # ------------------------------------------------------------------
    @api.model
    def _gauge(self, vehicle, start, end):
        """The diesel readings between two UTC times, as fuel_analysis takes them."""
        return [{'time': r.reading_time, 'level': r.fuel_level, 'odo': r.odometer_km, 'ignition': r.ignition,
                 'location': r.location_name} for r in self.env['ksw.eagle.engine.reading'].sudo().search([
                     ('asset_id', '=', vehicle.x_eagle_asset_id.id), ('fuel_measured', '=', True), ('odometer_km', '>', 0),
                     ('reading_time', '>=', start), ('reading_time', '<=', end)], order='reading_time')]

    @api.model
    def _station_stops(self, vehicle, points, gauge, found):
        """Stops at known pumps where the gauge shows no refill, in the shape of the level events.

        A pump is known once a refill was seen there on any truck's gauge. An
        address that names a station is not enough: T147 stands for hours beside one.
        """
        if not gauge:
            return []
        pumps = [(e.latitude, e.longitude) for e in self.sudo().search([('kind', '=', 'refill'), ('latitude', '!=', 0)])
                 if STATION_NAMES.search(e.location_name or '')]
        refills = [e.get('place') or e for e in found if e['kind'] == 'refill']
        stops = []
        for place in trip_builder.pump_stops(points, pumps):
            if any(r['start'] <= place['end'] and r['end'] >= place['start'] for r in refills):
                continue
            before = [r for r in gauge if r['time'] <= place['start']][-1:]
            during = [r for r in gauge if place['start'] <= r['time'] <= place['end']][-1:]
            after = [r for r in gauge if r['time'] >= place['end']][:2]
            if len(after) < 2:
                continue        # just left: its refill may still show
            stops.append({'kind': 'station', 'start': place['start'], 'end': place['end'], 'change': 0, 'engine_off': False,
                          'before': (before or after)[0]['level'], 'after': after[0]['level'], 'odo': (during or after)[0]['odo'],
                          'place': place, 'location': place['address']})
        return stops

    @api.model
    def _without_dry(self, vehicle, stations):
        """The station stops where diesel may have gone in: not the ones answered with "no diesel filled"."""
        dry = self.sudo().search([('vehicle_id', '=', vehicle.id), ('kind', '=', 'station'), ('state', '=', 'explained'),
                                  ('receipt_litres', '=', 0)])
        return [s for s in stations if not any(d.start_time <= s['end'] and d.end_time >= s['start'] for d in dry)]

    @api.model
    def _set_km(self, vehicle, points):
        """GPS distance of each fill from the one before it. Older than ``points``: asked from Eagle, once."""
        def driven(rows, since, until):
            return sum(km for t, km in rows if since < t <= until)
        track = [(_iso_to_dt(p['t']), p.get('km') or 0.0) for p in points]
        fills = self.sudo().search([('vehicle_id', '=', vehicle.id), ('kind', 'in', FILLS)], order='start_time')
        for previous, event in zip(fills, fills[1:]):
            since, until = previous.end_time, event.start_time
            if not timedelta(0) < until - since < FILL_GAP:
                continue
            if track and since >= track[0][0]:
                km = driven(track, since, until)
            elif event.km_since_fill:
                continue
            else:
                km = 0.0
                try:
                    while since < until:
                        upto = min(since + HISTORY_CALL, until)
                        rows, _info = self.env['ksw.eagle.api'].sudo()._history_points(vehicle.x_eagle_asset_id.eagle_id, since, upto)
                        km += driven([(_iso_to_dt(p['t']), p.get('km') or 0.0) for p in rows], since, upto)
                        since = upto
                except EagleApiError as e:
                    _logger.info('Distance between two fills of %s not read, tried again next time: %s', vehicle.name, e)
                    continue
            if abs(km - event.km_since_fill) >= 0.05:
                event.km_since_fill = km

    @api.model
    def _level_events(self, vehicle, start, end):
        """Refills, drops and a dead sensor in the readings between two UTC times, as fuel_analysis finds them."""
        readings = self._gauge(vehicle, start, end)
        where = {r['time']: r for r in readings}
        found = fuel_analysis.find_level_events(readings)
        dead = fuel_analysis.find_dead_sensor(readings)
        if dead:
            found.append(dead)
        for event in found:
            event['location'] = where[event['end']]['location'] or where[event['start']]['location'] or False
            event['odo'] = where[event['end']]['odo']
        return found

    @api.model
    def _station_name(self, place):
        """The address an earlier refill at the same pumps was given, when that one named the station."""
        near = self.search([('kind', '=', 'refill'), ('latitude', '>', place['lat'] - 0.0015), ('latitude', '<', place['lat'] + 0.0015),
                            ('longitude', '>', place['lng'] - 0.0015), ('longitude', '<', place['lng'] + 0.0015)], limit=50)
        return next((e.location_name for e in near if STATION_NAMES.search(e.location_name or '')), False)

    @api.model
    def _pair(self, old, vals_list):
        """{index in vals_list: the stored event it is}, the nearest in time first.

        Two refills 24 minutes apart (T147, 28 Dec) must not swap records at
        every rebuild: each may carry its own receipt.
        """
        def family(kind):
            return 'fill' if kind in FILLS else kind     # a station stop whose refill shows later is the same event
        pairs = [(abs(o.start_time - v['start_time']), i, o) for i, v in enumerate(vals_list) for o in old
                 if family(o.kind) == family(v['kind']) and (
                     abs(o.start_time - v['start_time']) <= SAME_EVENT
                     # A dead sensor is one event for as long as it lasts.
                     or (o.kind == 'sensor' and o.start_time <= v['end_time'] and o.end_time >= v['start_time']))]
        found, taken = {}, self.browse()
        for _gap, i, event in sorted(pairs, key=lambda p: p[:2]):
            if i not in found and event not in taken:
                found[i] = event
                taken |= event
        return found

    @api.model
    def _build(self, vehicle, trips, start, end, found=None):
        """Events of ``vehicle`` between two UTC times. An answered event is never touched again."""
        self = self.sudo()
        if found is None:
            found = self._level_events(vehicle, start, end)
        Trip = self.env['ksw.water.trip']
        keep_from = start + LEAD
        vals_list = []
        for e in found:
            if e['end'] < keep_from:
                continue
            place = e.get('place') or {}
            if e['kind'] in FILLS and place and not place['named']:
                place = dict(place, address=self._station_name(place) or place['address'])
            trip = trips.filtered(lambda t: t.start_time <= e['start'] and (not t.end_time or t.end_time >= e['start']))[-1:]
            driver = trip.driver_id or Trip._driver(False, vehicle, to_local(e['start']).date())
            vals_list.append({
                'kind': e['kind'], 'start_time': e['start'], 'end_time': e['end'], 'level_before': e['before'],
                'level_after': e['after'], 'change': e['change'], 'engine_off': e['engine_off'],
                'tracker_silent': bool(e.get('silent')), 'location_name': place.get('address') or e['location'],
                'latitude': place.get('lat') or 0, 'longitude': place.get('lng') or 0,
                'stop_minutes': (place['end'] - place['start']).total_seconds() / 60 if place else 0,
                'trip_id': trip.id or False, 'driver_id': driver.id or False, 'odometer_km': e.get('odo') or 0,
                'state': 'info' if e['kind'] == 'refill' else 'to_check'})
        for trip in trips.filtered('fuel_high'):
            vals_list.append({
                'kind': 'trip', 'start_time': trip.start_time, 'end_time': trip.end_time, 'level_before': trip.fuel_start,
                'level_after': trip.fuel_end, 'change': trip.fuel_end - trip.fuel_start, 'engine_off': False,
                'tracker_silent': False, 'location_name': False, 'latitude': 0, 'longitude': 0, 'stop_minutes': 0, 'odometer_km': 0,
                'trip_id': trip.id, 'driver_id': trip.driver_id.id or False,
                'state': 'to_check'})
        old = self.search([('vehicle_id', '=', vehicle.id), ('end_time', '>=', keep_from), ('start_time', '<=', end)])
        kept = self.browse()
        same_as = self._pair(old, vals_list)
        for i, vals in enumerate(vals_list):
            same = same_as.get(i, self.browse())
            if same.receipt_litres and vals['kind'] == 'station':
                vals['state'] = 'explained'
            if same.state in ('explained', 'problem'):
                kept |= same
            elif same:
                same.write(dict(vals, start_time=min(same.start_time, vals['start_time']) if same.kind == 'sensor'
                                else vals['start_time']))
                kept |= same
            else:
                kept |= self.create(dict(vals, vehicle_id=vehicle.id, department_id=vehicle.x_department_id.id or False))
        # The level came back, or later readings changed the picture; what a person answered stays.
        (old - kept).filtered(lambda o: o.state in ('to_check', 'info') and not o.receipt_litres).unlink()
        # Told once, and only when a second reading of the data still finds it.
        (kept & old).filtered(lambda o: o.state == 'to_check' and not o.notified_on)._notify_answerers()
        return kept
