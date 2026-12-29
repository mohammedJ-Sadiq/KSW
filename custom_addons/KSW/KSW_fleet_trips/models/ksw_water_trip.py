import logging
import re
from datetime import datetime, time, timedelta, timezone

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

from odoo.addons.KSW_eagle_iot.models.eagle_api import EagleApiError
from odoo.addons.KSW_eagle_iot.models.eagle_day import DAY_TZ

from . import fuel_analysis, trip_builder

_logger = logging.getLogger(__name__)

WINDOW_DAYS = 3          # read again every time: points and notes can arrive late
LEAD = timedelta(hours=12)   # the first hours of the window only complete the picture, nothing is stored from them
HISTORY_DAYS = 120       # earlier trips a trip is compared with
# Averages of these count only the trips that know the figure (the others hold 0).
DIESEL_AVERAGES = {'fuel_used': 'measured', 'fuel_litres': 'measured', 'fuel_per_100km': 'measured', 'litres_per_100km': 'measured',
                   'fuel_out': 'split', 'fuel_at_client': 'split', 'fuel_back': 'split',
                   'fuel_expected': 'basis', 'fuel_excess': 'basis'}
LONG_ERRAND_MIN = 15     # a run without a note counts only when it stopped at least this long somewhere


def to_utc(naive_local):
    return pytz.timezone(DAY_TZ).localize(naive_local).astimezone(timezone.utc).replace(tzinfo=None)


def to_local(naive_utc):
    return pytz.utc.localize(naive_utc).astimezone(pytz.timezone(DAY_TZ)).replace(tzinfo=None)


class KswWaterTrip(models.Model):
    _name = 'ksw.water.trip'
    _description = 'Water Trip'
    _order = 'start_time desc, id desc'

    vehicle_id = fields.Many2one('ksw.fleet.vehicle', 'Vehicle', required=True, index=True, readonly=True,
                                 ondelete='cascade')
    # Snapshots: a truck or driver that moves keeps its past trips where they were made.
    department_id = fields.Many2one('hr.department', 'Department', index=True, readonly=True)
    driver_id = fields.Many2one('hr.employee', 'Driver', index=True, readonly=True)
    driver_name = fields.Char('Driver on the Note', readonly=True)
    site_id = fields.Many2one('ksw.water.site', 'Filling Site', readonly=True)
    client_id = fields.Many2one('res.partner', 'Client', index=True, readonly=True)
    client_name = fields.Char('Client on the Note', readonly=True)
    note_key = fields.Char(readonly=True, index=True)
    note_number = fields.Char('Delivery Note', readonly=True)
    note_time = fields.Datetime('Note Issued', readonly=True)
    state = fields.Selection([
        ('running', 'On the Way'),
        ('done', 'Completed'),
        ('no_note', 'No Note for This Truck'),
        ('no_run', 'Not Matched on GPS'),
    ], readonly=True, index=True,
        help='Completed: the delivery note and the GPS run agree. No Note for This Truck: it went out, stopped and came '
             'back, and no note names it; many BAS notes are typed without a truck, so ask before drawing conclusions. '
             'Not Matched on GPS: the tracker was silent, or the client is beside the filling site and not located yet.')
    start_time = fields.Datetime('Departed', readonly=True, index=True,
                                 help='When the truck left the filling site (the note\'s time when GPS shows no run).')
    date = fields.Date(readonly=True, index=True)
    fill_minutes = fields.Float('At the Filling Site (min)', digits=(16, 0), readonly=True, aggregator='avg',
                                help='From arriving at the filling site to leaving it, waiting included.')
    arrive_time = fields.Datetime('At the Client', readonly=True)
    client_minutes = fields.Float('Time at the Client (min)', digits=(16, 0), readonly=True, aggregator='avg')
    end_time = fields.Datetime('Back', readonly=True)
    hours = fields.Float('Duration', readonly=True, aggregator='avg', help='From leaving the filling site to being back.')
    km_out = fields.Float('Km to the Client', digits=(16, 1), readonly=True, aggregator='avg')
    km = fields.Float('Distance (km)', digits=(16, 1), readonly=True, aggregator='avg', help='There and back, by GPS.')
    latitude = fields.Float(digits=(10, 7), readonly=True, aggregator=None)
    longitude = fields.Float(digits=(10, 7), readonly=True, aggregator=None)
    client_metres = fields.Integer('Metres from the Client Location', readonly=True, aggregator=None)
    location_check = fields.Selection([
        ('ok', 'At the Client Location'), ('far', 'Away from the Client Location'), ('unknown', 'Client Not Located')],
        readonly=True)
    # Diesel
    fuel_measured = fields.Boolean('Diesel Measured', readonly=True)
    refuelled = fields.Boolean('Refilled on the Way', readonly=True)
    fuel_refilled = fields.Float('Refilled (%)', digits=(16, 0), readonly=True, aggregator='sum',
                                 help='Diesel filled between leaving the filling site and being back, in points of the tank.')
    fuel_lost = fields.Float('Lost While Standing (%)', digits=(16, 0), readonly=True, aggregator='sum',
                             help='A sudden fall while the truck stood, which the engine cannot have burned. Not part of '
                                  'the diesel used: it has its own diesel event.')
    fuel_start = fields.Float('Diesel at Start (%)', digits=(16, 0), readonly=True, aggregator=None)
    fuel_end = fields.Float('Diesel at End (%)', digits=(16, 0), readonly=True, aggregator=None,
                            help='Back at the filling site. While the truck is on the way: its latest reading.')
    fuel_used = fields.Float('Diesel Used (% of Tank)', digits=(16, 1), readonly=True, aggregator='avg',
                             help='What the engine burned: diesel at start, plus refills, minus losses, minus diesel at end.')
    idle_minutes = fields.Float('Engine On, Standing (min)', digits=(16, 0), readonly=True, aggregator='avg',
                                help='Pumping at the client and waiting with the engine on.')
    # Where it went. Each part is within a point or two: read them as averages.
    fuel_split = fields.Boolean('Diesel Split Known', readonly=True)
    fuel_out = fields.Float('Used Loaded (%)', digits=(16, 1), readonly=True, aggregator='avg',
                            help='From the filling site to the client.')
    fuel_at_client = fields.Float('Used at the Client (%)', digits=(16, 1), readonly=True, aggregator='avg')
    fuel_back = fields.Float('Used Empty (%)', digits=(16, 1), readonly=True, aggregator='avg',
                             help='From the client back to the filling site.')
    # Grouped, both are all the diesel over all the distance (_read_group_select), not the average of the trips' figures.
    fuel_per_100km = fields.Float('% per 100 km', digits=(16, 1), compute='_compute_litres', store=True, aggregator='avg')
    # Against what it usually takes
    fuel_basis = fields.Selection([('client', 'Trips to This Client'), ('truck', 'All Trips of This Truck')], 'Compared With',
                                  readonly=True)
    fuel_basis_count = fields.Integer('Trips Compared', readonly=True, aggregator=None)
    fuel_expected = fields.Float('Usual Use (%)', digits=(16, 1), readonly=True, aggregator='avg')
    fuel_limit = fields.Float('Normal up to (%)', digits=(16, 1), readonly=True, aggregator=None)
    fuel_excess = fields.Float('Above Usual (%)', digits=(16, 1), readonly=True, aggregator='avg',
                               help='Points of the tank above what this truck usually uses for the trip; below zero is less. '
                                    'Fair between drivers: a far client is compared with trips to the same client.')
    fuel_high = fields.Boolean('High Use', readonly=True)
    fuel_event_ids = fields.One2many('ksw.fuel.event', 'trip_id', 'Diesel Events', readonly=True)
    fuel_unclear = fields.Boolean('Diesel Used Not Known', readonly=True,
                                  help='The gauge stood near full, where it hardly moves, or the truck stopped at a fuel station '
                                       'and the gauge showed no refill. Left out of the averages and the comparisons.')
    fuel_text = fields.Char('How It Compares', compute='_compute_fuel_text')
    fuel_litres = fields.Float('Diesel Used (L)', digits=(16, 0), compute='_compute_litres', store=True, aggregator='avg')
    litres_per_100km = fields.Float('L per 100 km', digits=(16, 0), compute='_compute_litres', store=True,
                                    aggregator='avg')

    _note_uniq = models.Constraint('unique(note_key)', 'This delivery note already has its trip.')

    @api.depends('fuel_used', 'fuel_measured', 'fuel_unclear', 'km', 'vehicle_id.x_fuel_tank_l')
    def _compute_litres(self):
        for trip in self:
            tank = trip.vehicle_id.x_fuel_tank_l
            known = trip.fuel_measured and not trip.fuel_unclear
            litres = tank * trip.fuel_used / 100 if known else 0.0
            trip.fuel_litres = litres
            trip.fuel_per_100km = trip.fuel_used / trip.km * 100 if trip.km and known else 0.0
            trip.litres_per_100km = litres / trip.km * 100 if trip.km else 0.0

    def _read_group_select(self, aggregate_spec, query):
        """Averages of diesel: only over trips that measured it, and a rate is total diesel over total distance.

        A 30 km trip that reads 1 point too much must not weigh as much as a day's driving.
        """
        fname, _sep, func = aggregate_spec.partition(':')
        if func == 'avg' and fname in DIESEL_AVERAGES:
            column = {f: self._field_to_sql(self._table, f, query) for f in {
                fname, 'fuel_measured', 'fuel_unclear', 'fuel_split', 'fuel_basis', 'fuel_used', 'fuel_litres', 'km'}}
            measured = SQL('(%s AND %s IS NOT TRUE)', column['fuel_measured'], column['fuel_unclear'])
            if fname in ('fuel_per_100km', 'litres_per_100km'):
                amount = column['fuel_used' if fname == 'fuel_per_100km' else 'fuel_litres']
                return SQL('SUM(%(amount)s) FILTER (WHERE %(on)s AND %(km)s > 0) * 100 / SUM(%(km)s) FILTER (WHERE %(on)s AND %(km)s > 0)',
                           amount=amount, km=column['km'], on=measured)
            known = {'split': SQL('%s', column['fuel_split']), 'basis': SQL('%s IS NOT NULL', column['fuel_basis']),
                     'measured': measured}[DIESEL_AVERAGES[fname]]
            return SQL('AVG(%s) FILTER (WHERE %s)', column[fname], known)
        return super()._read_group_select(aggregate_spec, query)

    @api.depends('fuel_basis', 'fuel_basis_count', 'fuel_expected', 'fuel_limit', 'fuel_used', 'refuelled', 'fuel_lost', 'fuel_unclear')
    def _compute_fuel_text(self):
        for trip in self:
            if trip.fuel_unclear:
                trip.fuel_text = _('The diesel used is not known: the gauge stood near full, where it hardly moves, or the truck '
                                   'stopped at a fuel station and the gauge showed no refill. The trip is left out of the averages.')
                continue
            if trip.refuelled or trip.fuel_lost:
                trip.fuel_text = _('The level jumped during this trip, so its use is worked out around the jump. That is less '
                                   'exact, so the trip is not compared with others.')
                continue
            if not trip.fuel_basis:
                trip.fuel_text = _('Not enough earlier trips to compare with yet.')
                continue
            values = {'used': '%g' % round(trip.fuel_used, 1), 'usual': '%g' % round(trip.fuel_expected, 1),
                      'limit': '%g' % round(trip.fuel_limit, 1), 'count': trip.fuel_basis_count}
            if trip.fuel_basis == 'client':
                trip.fuel_text = _('Used %(used)s%%. This truck usually uses %(usual)s%% for this client (its last %(count)s '
                                   'trips there); up to %(limit)s%% is normal.', **values)
            else:
                trip.fuel_text = _('Used %(used)s%%. By its last %(count)s trips to any client, this truck would use '
                                   '%(usual)s%% for this distance; up to %(limit)s%% is normal.', **values)

    def action_open_fuel_readings(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Diesel During the Trip'),
            'res_model': 'ksw.eagle.engine.reading', 'view_mode': 'graph,list',
            'domain': [('asset_id', '=', self.vehicle_id.sudo().x_eagle_asset_id.id),
                       ('reading_time', '>=', self.start_time - timedelta(minutes=30)),
                       ('reading_time', '<=', (self.end_time or fields.Datetime.now()) + timedelta(minutes=30))],
            'context': {'graph_groupbys': ['reading_time:hour']},
        }

    @api.depends('vehicle_id', 'start_time', 'client_name')
    def _compute_display_name(self):
        for trip in self:
            when = to_local(trip.start_time).strftime('%Y-%m-%d %H:%M') if trip.start_time else ''
            trip.display_name = ' · '.join(filter(None, [
                trip.vehicle_id.name, when, trip.client_id.name or trip.client_name]))

    def action_open_map(self):
        self.ensure_one()
        if not self.latitude:
            raise UserError(_('GPS shows no stop for this delivery note.'))
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': 'https://www.google.com/maps/search/?api=1&query=%.6f,%.6f' % (self.latitude, self.longitude)}

    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------
    @api.model
    def _cron_build(self, only_diesel=False):
        """Trips of the last WINDOW_DAYS. Every 20 minutes for the trucks that
        measure diesel, every night for all of them.

        One pass over a few dozen trucks takes minutes, so it is not cut by the
        scheduler's 10 seconds: each truck is committed when done, and the
        next run reads the same days again.
        """
        self = self.sudo()
        if not self.env['ksw.eagle.api']._is_configured():
            return
        vehicles = self.env['ksw.fleet.vehicle'].search([
            ('x_eagle_asset_id.enabled', '=', True)] + (
            [('x_eagle_asset_id.engine_data', '=', True)] if only_diesel else []))
        now = fields.Datetime.now()
        self._build(vehicles, now - timedelta(days=WINDOW_DAYS), now, commit=True)

    @api.model
    def _build(self, vehicles, start, end, commit=False):
        """(Re)build the trips of ``vehicles`` between two UTC times. Returns the number of trips written."""
        sites = self.env['ksw.water.site'].sudo().search([])
        if not sites or not vehicles:
            return 0
        notes = self._bas_notes(vehicles, sites, start, end)
        written = 0
        for vehicle in vehicles:
            if not notes.get(vehicle.id):
                continue        # not a water truck, or works from a branch without a filling site here
            try:
                with self.env.cr.savepoint():
                    written += self._build_vehicle(vehicle, sites, notes[vehicle.id], start, end)
            except EagleApiError as e:
                _logger.warning('Water trips of %s not built: %s', vehicle.name, e)
            if commit:
                self.env['ir.cron']._commit_progress(1)
        return written

    @api.model
    def _bas_notes(self, vehicles, sites, start, end):
        """{vehicle id: [note]} from BAS: one line of a water item is one load.

        The time is when the note was typed (U_DATE_A), not its document date:
        a note of 20 Dec was dated 19 Dec 00:00. Amounts are never read.
        """
        by_centre = {}
        for vehicle in vehicles:
            by_centre.setdefault((vehicle.x_bas_cost_centre or vehicle.name or '').strip().upper(), vehicle)
        items = [c.strip() for c in (self.env['ir.config_parameter'].sudo().get_param(
            'KSW_fleet_trips.item_codes') or '11032,11034').split(',') if c.strip()]
        branches = [s.bas_branch.strip() for s in sites]
        conn = self.env['ksw.bas.connector'].sudo()._bas_connect()
        try:
            cur = conn.cursor(as_dict=True)
            cur.execute(
                "SELECT h.CODE2, h.NUMBER1, h.U_DATE_A, h.COST_CENTER, h.COST_CENTER2, s.FCODE, s.FNAME "
                "FROM vou10 h JOIN STR10 s ON s.FTYPE=h.FTYPE AND s.FTYPE2=h.FTYPE2 "
                " AND s.CODE2=h.CODE2 AND s.NUMBER1=h.NUMBER1 "
                "WHERE h.FTYPE='600' AND s.ICODE IN (%s) AND h.CODE2 IN (%s) "
                " AND h.U_DATE_A >= %%s AND h.U_DATE_A < %%s ORDER BY h.U_DATE_A, h.NUMBER1" % (
                    ','.join(['%s'] * len(items)), ','.join(['%s'] * len(branches))),
                tuple(items + branches + [to_local(start), to_local(end)]))
            rows = cur.fetchall()
        finally:
            conn.close()
        notes, lines = {}, {}
        for row in rows:
            vehicle = by_centre.get((row['COST_CENTER'] or '').replace('\xa0', ' ').strip().upper())
            if not vehicle:
                continue
            number = '%s/%d' % (row['CODE2'], int(row['NUMBER1']))
            lines[number] = lines.get(number, 0) + 1
            notes.setdefault(vehicle.id, []).append({
                'key': '%s/%d' % (number, lines[number]), 'number': number, 'time': to_utc(row['U_DATE_A']),
                'client': (row['FCODE'] or '').strip(), 'client_name': (row['FNAME'] or '').strip(),
                'driver': ' '.join((row['COST_CENTER2'] or '').replace('\xa0', ' ').split())})
        return notes

    @api.model
    def _clients(self, codes):
        """({code: partner}, {code: (lat, lng)}): the BAS code is the contact's reference."""
        partners = {}
        for partner in self.env['res.partner'].sudo().search([('ref', 'in', list(codes))], order='parent_id desc, id'):
            partners.setdefault(partner.ref, partner)
        located = {code: (p.partner_latitude, p.partner_longitude) for code, p in partners.items() if p.partner_latitude}
        return partners, located

    @api.model
    def _learned_places(self, partners, located):
        """Where trucks stopped for clients nobody has located yet."""
        learned = {}
        for code, partner in partners.items():
            if code not in located:
                trips = self.search([('client_id', '=', partner.id), ('state', '=', 'done'), ('latitude', '!=', 0)], limit=20)
                learned[code] = [(t.latitude, t.longitude) for t in trips]
        return learned

    @api.model
    def _driver(self, label, vehicle, day):
        """The employee whose number ends the BAS label; otherwise who held the truck that day."""
        number = re.search(r'(\d+)\s*$', label or '')
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        if number and 'x_employee_no' in Employee._fields:
            employee = Employee.search([('x_employee_no', '=', number.group(1))], order='active desc', limit=1)
            if employee:
                return employee
        return self.env['ksw.eagle.api'].sudo()._day_custodian(vehicle, day)

    @api.model
    def _build_vehicle(self, vehicle, sites, notes, start, end):
        points, _info = self.env['ksw.eagle.api'].sudo()._history_points(vehicle.x_eagle_asset_id.eagle_id, start, end)
        runs = trip_builder.find_runs(points, [(s.latitude, s.longitude, s.radius_m / 1000) for s in sites])
        Event = self.env['ksw.fuel.event']
        events = Event._level_events(vehicle, start, end)
        for event in events:
            event['place'] = trip_builder.event_place(points, event)
            if event['kind'] == 'refill' and event['place']:
                for run in runs:
                    for stop in run['stops']:
                        stop['refill'] = stop.get('refill') or (
                            stop['start'] <= event['place']['end'] and stop['end'] >= event['place']['start'])
        gauge = Event._gauge(vehicle, start, end)
        stations = Event._station_stops(vehicle, points, gauge, events)
        for stop in (s for run in runs for s in run['stops']):
            stop['refill'] = stop.get('refill') or any(s['start'] <= stop['end'] and s['end'] >= stop['start'] for s in stations)
        unseen = Event._without_dry(vehicle, stations)
        partners, located = self._clients({n['client'] for n in notes})
        pairs = trip_builder.match(notes, runs, located, self._learned_places(partners, located))
        readings = [(r.reading_time, r.fuel_level) for r in self.env['ksw.eagle.engine.reading'].sudo().search([
            ('asset_id', '=', vehicle.x_eagle_asset_id.id), ('fuel_measured', '=', True),
            ('reading_time', '>=', start), ('reading_time', '<=', end)], order='reading_time')]
        outs = sorted(r['out'] for r in runs)
        keep_from = start + LEAD
        rows = []
        for note, run in pairs:
            began = run['out'] if run else note['time']
            if began < keep_from:
                continue
            if not note and (run['far_km'] < trip_builder.YARD_KM or not run['back'] or trip_builder.longest_stop(run).get('refill') or (
                    trip_builder.longest_stop(run)['end'] - trip_builder.longest_stop(run)['start']
                    < timedelta(minutes=LONG_ERRAND_MIN))):
                continue        # yard errand, out for diesel, or still out: its note may come
            if not run and end - note['time'] < timedelta(hours=2):
                continue        # just issued: still filling
            next_out = next((o for o in outs if run and o > run['out']), None)
            rows.append(self._trip_vals(vehicle, sites, note, run, partners, located, readings, next_out, events,
                                        gauge, unseen))
        written = self._store(vehicle, rows, keep_from, end)
        trips = self.search([('vehicle_id', '=', vehicle.id), ('start_time', '>=', keep_from), ('start_time', '<=', end)],
                            order='start_time')
        trips._compare_fuel()
        Event._build(vehicle, trips, start, end, events + stations)
        Event._set_km(vehicle, points)
        return written

    def _compare_fuel(self):
        """Each trip against the earlier ones of the same truck. ``self`` is in time order."""
        measured = [('state', '=', 'done'), ('fuel_measured', '=', True), ('refuelled', '=', False), ('fuel_lost', '=', 0),
                    ('fuel_high', '=', False), ('fuel_unclear', '=', False)]
        for trip in self:
            vals = {'fuel_basis': False, 'fuel_basis_count': 0, 'fuel_expected': 0, 'fuel_limit': 0, 'fuel_excess': 0,
                    'fuel_high': False}
            if trip.state == 'done' and trip.fuel_measured and not (trip.refuelled or trip.fuel_lost or trip.fuel_unclear):
                # Trips already found high teach nothing about what is usual.
                before = self.search(measured + [
                    ('vehicle_id', '=', trip.vehicle_id.id), ('start_time', '<', trip.start_time),
                    ('start_time', '>=', trip.start_time - timedelta(days=HISTORY_DAYS))], limit=60)
                same_client = before.filtered(lambda t: t._client_key() and t._client_key() == trip._client_key())[:20]
                usual = fuel_analysis.expected_use(trip.km, same_client.mapped('fuel_used'),
                                                   [(t.fuel_used, t.km) for t in before[:30]])
                if usual:
                    vals.update(fuel_basis=usual['basis'], fuel_basis_count=usual['count'], fuel_expected=usual['expected'],
                                fuel_limit=usual['limit'], fuel_excess=trip.fuel_used - usual['expected'],
                                fuel_high=trip.fuel_used > usual['limit'])
            trip.write(vals)

    def _client_key(self):
        return self.client_id.id or self.client_name

    @api.model
    def _trip_vals(self, vehicle, sites, note, run, partners, located, readings, next_out, events=(), gauge=(), unseen=()):
        began = run['out'] if run else note['time']
        day = to_local(began).date()
        partner = partners.get(note['client']) if note else None
        vals = {
            'vehicle_id': vehicle.id, 'department_id': vehicle.x_department_id.id or False,
            'driver_id': self._driver(note and note['driver'], vehicle, day).id or False,
            'driver_name': note['driver'] if note else False,
            'client_id': partner.id if partner else False, 'client_name': note['client_name'] if note else False,
            'note_key': note['key'] if note else False, 'note_number': note['number'] if note else False,
            'note_time': note['time'] if note else False,
            'start_time': began, 'date': day,
            'state': 'no_run' if not run else 'no_note' if not note else 'done' if run['back'] else 'running',
            # Everything GPS and diesel say, reset: a rebuilt trip never keeps figures of an earlier match.
            'site_id': False, 'fill_minutes': 0, 'arrive_time': False, 'client_minutes': 0, 'end_time': False, 'hours': 0,
            'km_out': 0, 'km': 0, 'latitude': 0, 'longitude': 0, 'client_metres': 0, 'location_check': False,
            'fuel_measured': False, 'fuel_unclear': False, 'refuelled': False, 'fuel_refilled': 0, 'fuel_lost': 0, 'fuel_start': 0, 'fuel_end': 0, 'fuel_used': 0,
            'idle_minutes': 0, 'fuel_split': False, 'fuel_out': 0, 'fuel_at_client': 0, 'fuel_back': 0,
        }
        if not run:
            return vals
        stop, metres = trip_builder.client_stop(note, run, located)
        vals.update({
            'site_id': sites[run['site']].id,
            'fill_minutes': (run['out'] - run['fill_from']).total_seconds() / 60 if run['fill_from'] else 0,
            'arrive_time': stop['start'],
            'client_minutes': (stop['end'] - stop['start']).total_seconds() / 60,
            'end_time': run['back'],
            'hours': (run['back'] - run['out']).total_seconds() / 3600 if run['back'] else 0,
            'km': run['km'], 'km_out': sum(km for t, km in run['track'] if t <= stop['start']),
            'idle_minutes': run['idle'],
            'latitude': stop['lat'], 'longitude': stop['lng'],
            'client_metres': metres or 0,
            'location_check': False if not note else 'unknown' if metres is None
            else 'ok' if metres <= trip_builder.NEAR_CLIENT_KM * 1000 else 'far',
        })
        fuel = trip_builder.diesel(readings, run, next_out, events)
        if fuel:
            vals.update(fuel_measured=True, refuelled=bool(fuel['refilled']), fuel_refilled=fuel['refilled'], fuel_lost=fuel['lost'],
                        fuel_start=fuel['start'], fuel_end=fuel['end'], fuel_used=fuel['used'])
            until = run['back'] or datetime.max
            vals['fuel_unclear'] = any(run['out'] <= s['start'] <= until for s in unseen) or fuel_analysis.near_full_km(
                [r for r in gauge if run['out'] <= r['time'] <= until]) > fuel_analysis.NEAR_FULL_KM
            before = fuel_analysis.change_until(events, run['out'])
            parts = run['back'] and not vals['fuel_unclear'] and fuel_analysis.split_trip(
                trip_builder.burned_levels(readings, events), fuel['start'] - before, fuel['start'] - before - fuel['used'],
                stop['start'], stop['end'])
            if parts:
                vals.update(fuel_split=True, fuel_out=parts[0], fuel_at_client=parts[1], fuel_back=parts[2])
        return vals

    @api.model
    def _store(self, vehicle, rows, start, end):
        """Write the rebuilt trips over this truck's own rows of the same period."""
        old = self.search([('vehicle_id', '=', vehicle.id), ('start_time', '>=', start), ('start_time', '<=', end)])
        by_note = {t.note_key: t for t in self.search([('note_key', 'in', [r['note_key'] for r in rows if r['note_key']])])}
        by_start = {t.start_time: t for t in old if not t.note_key}
        kept = self.browse()
        for vals in rows:
            trip = by_note.get(vals['note_key']) if vals['note_key'] else by_start.get(vals['start_time'])
            if trip:
                trip.write(vals)
            else:
                trip = self.create(vals)
            kept |= trip
        # A run listed without a note whose note has come since, or a note deleted in BAS.
        (old - kept).unlink()
        return len(rows)
