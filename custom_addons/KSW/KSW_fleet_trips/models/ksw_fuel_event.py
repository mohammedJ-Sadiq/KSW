from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from . import fuel_analysis
from .ksw_water_trip import LEAD, to_local
from .trip_builder import STATION_NAMES

ASSISTANT_GROUP = 'KSW_base_security.group_manager_assistant'
SAME_EVENT = timedelta(hours=3)      # a rebuilt event may move by a reading or two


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
    ], readonly=True, required=True, index=True,
        help='Diesel Drop: the level fell by 5 points of the tank or more while the truck stood, or while its tracker was '
             'silent, beyond what engine and distance explain, and did not come back. High Use on a Trip: far above what the '
             'same truck usually uses for the same client. Sensor Not Moving: 150 km without any change of level.')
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
    note = fields.Text('Answer', help='What happened, in a few words. Asked for before closing the event.')
    reviewed_by_id = fields.Many2one('res.users', 'Answered by', readonly=True)
    reviewed_on = fields.Datetime('Answered on', readonly=True)
    notified_on = fields.Datetime(readonly=True, copy=False)
    x_can_answer = fields.Boolean(compute='_compute_x_can_answer')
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
    @api.depends('state', 'department_id')
    def _compute_x_can_answer(self):
        sees_all = self.env['ksw.fleet.vehicle']._ksw_fleet_sees_all()
        own = set(self.env.user._ksw_fuel_department_ids())
        for event in self:
            event.x_can_answer = event.state == 'to_check' and (sees_all or event.department_id.id in own)

    def write(self, vals):
        """People only type the answer, while the event is open; the rest is the job's or the buttons'."""
        if not self.env.su:
            if set(vals) - {'note'}:
                raise UserError(_('Diesel events are recorded from the tracker. Only the answer can be written.'))
            if any(not e.x_can_answer for e in self):
                raise UserError(_('This event is already answered, or belongs to another department.'))
        return super().write(vals)

    def _answer(self, state):
        for event in self:
            if not event.x_can_answer:
                raise UserError(_('This event is already answered, or belongs to another department.'))
            if not (event.note or '').strip():
                raise UserError(_('Write the answer first: what happened to the diesel.'))
        self.sudo().write({'state': state, 'reviewed_by_id': self.env.uid, 'reviewed_on': fields.Datetime.now()})
        label = dict(self._fields['state']._description_selection(self.env))[state]
        for event in self:
            # In the chatter, and the moment KSW_notifications closes it for the others.
            event.sudo().message_post(
                body=Markup('<b>%(answer)s</b><br/>%(note)s') % {'answer': label, 'note': event.note},
                author_id=self.env.user.partner_id.id, subtype_xmlid='mail.mt_note')

    def action_explained(self):
        self._answer('explained')

    def action_problem(self):
        self._answer('problem')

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
        if self.kind == 'sensor':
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
            _t('It may have a simple explanation: ask the driver, then write the answer on the event.'))
        if (user.lang or '').startswith('ar'):
            body = Markup('<div dir="rtl">%s</div>') % body
        self.message_notify(partner_ids=user.partner_id.ids, subject=subject, body=body,
                            author_id=self.env.ref('base.partner_root').id)

    def action_open_readings(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Diesel Around the Event'),
            'res_model': 'ksw.eagle.engine.reading', 'view_mode': 'list,graph',
            'domain': [('asset_id', '=', self.vehicle_id.sudo().x_eagle_asset_id.id),
                       ('reading_time', '>=', self.start_time - timedelta(hours=2)),
                       ('reading_time', '<=', (self.end_time or self.start_time) + timedelta(hours=2))],
        }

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
    def _level_events(self, vehicle, start, end):
        """Refills, drops and a dead sensor in the readings between two UTC times, as fuel_analysis finds them."""
        rows = self.env['ksw.eagle.engine.reading'].sudo().search([
            ('asset_id', '=', vehicle.x_eagle_asset_id.id), ('fuel_measured', '=', True), ('odometer_km', '>', 0),
            ('reading_time', '>=', start), ('reading_time', '<=', end)], order='reading_time')
        readings = [{'time': r.reading_time, 'level': r.fuel_level, 'odo': r.odometer_km, 'ignition': r.ignition} for r in rows]
        where = {r.reading_time: r.location_name for r in rows}
        found = fuel_analysis.find_level_events(readings)
        dead = fuel_analysis.find_dead_sensor(readings)
        if dead:
            found.append(dead)
        for event in found:
            event['location'] = where.get(event['end']) or where.get(event['start']) or False
        return found

    @api.model
    def _station_name(self, place):
        """The address an earlier refill at the same pumps was given, when that one named the station."""
        near = self.search([('kind', '=', 'refill'), ('latitude', '>', place['lat'] - 0.0015), ('latitude', '<', place['lat'] + 0.0015),
                            ('longitude', '>', place['lng'] - 0.0015), ('longitude', '<', place['lng'] + 0.0015)], limit=50)
        return next((e.location_name for e in near if STATION_NAMES.search(e.location_name or '')), False)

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
            if e['kind'] == 'refill' and place and not place['named']:
                place = dict(place, address=self._station_name(place) or place['address'])
            trip = trips.filtered(lambda t: t.start_time <= e['start'] and (not t.end_time or t.end_time >= e['start']))[-1:]
            driver = trip.driver_id or Trip._driver(False, vehicle, to_local(e['start']).date())
            vals_list.append({
                'kind': e['kind'], 'start_time': e['start'], 'end_time': e['end'], 'level_before': e['before'],
                'level_after': e['after'], 'change': e['change'], 'engine_off': e['engine_off'],
                'tracker_silent': bool(e.get('silent')), 'location_name': place.get('address') or e['location'],
                'latitude': place.get('lat') or 0, 'longitude': place.get('lng') or 0,
                'stop_minutes': (place['end'] - place['start']).total_seconds() / 60 if place else 0,
                'trip_id': trip.id or False, 'driver_id': driver.id or False,
                'state': 'info' if e['kind'] == 'refill' else 'to_check'})
        for trip in trips.filtered('fuel_high'):
            vals_list.append({
                'kind': 'trip', 'start_time': trip.start_time, 'end_time': trip.end_time, 'level_before': trip.fuel_start,
                'level_after': trip.fuel_end, 'change': trip.fuel_end - trip.fuel_start, 'engine_off': False,
                'tracker_silent': False, 'location_name': False, 'latitude': 0, 'longitude': 0, 'stop_minutes': 0, 'trip_id': trip.id, 'driver_id': trip.driver_id.id or False,
                'state': 'to_check'})
        old = self.search([('vehicle_id', '=', vehicle.id), ('end_time', '>=', keep_from), ('start_time', '<=', end)])
        kept = self.browse()
        for vals in vals_list:
            same = (old - kept).filtered(lambda o: o.kind == vals['kind'] and (
                abs(o.start_time - vals['start_time']) <= SAME_EVENT
                # A dead sensor is one event for as long as it lasts.
                or (o.kind == 'sensor' and o.start_time <= vals['end_time'] and o.end_time >= vals['start_time'])))[:1]
            if same.state in ('explained', 'problem'):
                kept |= same
            elif same:
                same.write(dict(vals, start_time=min(same.start_time, vals['start_time']) if same.kind == 'sensor'
                                else vals['start_time']))
                kept |= same
            else:
                kept |= self.create(dict(vals, vehicle_id=vehicle.id, department_id=vehicle.x_department_id.id or False))
        # The level came back, or later readings changed the picture; what a person answered stays.
        (old - kept).filtered(lambda o: o.state in ('to_check', 'info')).unlink()
        # Told once, and only when a second reading of the data still finds it.
        (kept & old).filtered(lambda o: o.state == 'to_check' and not o.notified_on)._notify_answerers()
        return kept
