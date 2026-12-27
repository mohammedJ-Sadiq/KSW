"""What each tracked vehicle did, one row per day.

The daily table every telematics platform keeps (Geotab's VehicleKpi_Daily):
distance, driving / idling / stopped time, trips, top speed. Eagle has no such
table and answers GPS history only 7 days per request, so without this a
month's utilisation cannot be answered at all. Built nightly from the GPS
history, one call per vehicle per day (about a second each).
"""
import logging
import random
import time
from datetime import datetime, timedelta, timezone

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .eagle_api import EagleApiError
from .eagle_live import MOVING_KMH, _iso_to_dt

_logger = logging.getLogger(__name__)

DAY_TZ = 'Asia/Riyadh'       # the day a driver means is the local one
SILENT_GAP_S = 30 * 60       # no fix for this long: the time is not counted (tracker silent)
OVERSPEED_KMH = 120
MAX_ODOMETER_JUMP_KM = 2000  # a larger daily odometer delta is a tracker reset, not driving
CATCH_UP_DAYS = 14           # missed days rebuilt by the nightly job (Eagle keeps about 180 days)
BATCH_SECONDS = 60           # one call of the nightly job; a normal night (about 200 records) takes 3 to 4
OUTAGE_FAILURES = 5          # this many failures and nothing built: Eagle is down, try again tomorrow
DAYS_LOCK = 0x45414744       # "EAGD": one daily-record build at a time
METRICS_VERSION = 3          # rows built with fewer measures are rebuilt while Eagle still has the day

# Driving behaviour, measured the same way for every tracker from its GPS points.
SPEED_LIMIT_KMH = 90         # user decision 2026-12-20: speeding for our trucks
SEVERE_SPEED_KMH = 120
LONG_DRIVE_S = 4.5 * 3600    # driving time this long (EU 561/2006 limit before a break) ...
REST_S = 30 * 60             # ... without a stop this long is a fatigue stretch
HARSH_SANE_PER_100 = 100     # more harsh events per 100 km than this is a tracker set wrong, not a driver


def day_bounds_utc(day):
    """Local calendar day -> (start, end) as naive UTC datetimes."""
    tz = pytz.timezone(DAY_TZ)
    start = tz.localize(datetime.combine(day, datetime.min.time()))
    end = tz.localize(datetime.combine(day + timedelta(days=1), datetime.min.time()))
    return (start.astimezone(timezone.utc).replace(tzinfo=None),
            end.astimezone(timezone.utc).replace(tzinfo=None))


def local_today():
    return datetime.now(pytz.timezone(DAY_TZ)).date()


def day_stats(points, trips):
    """Figures of one day from its GPS points (sorted) and the trips cut from them.

    Each interval between two fixes takes the state of the first one: moving
    (speed), idle (ignition on, standing) or stopped. A gap longer than
    SILENT_GAP_S is the tracker being silent and is counted nowhere.
    Distance comes from the tracker's odometer when it sent one, which is
    what Eagle itself reports; the sum of GPS hops is the fallback.
    """
    moving_s = idle_s = stopped_s = 0.0
    times = [_iso_to_dt(p['t']) for p in points]
    for p, t, t_next in zip(points, times, times[1:]):
        dt = (t_next - t).total_seconds()
        if dt <= 0 or dt > SILENT_GAP_S:
            continue
        if p['spd'] >= MOVING_KMH:
            moving_s += dt
        elif p['ign']:
            idle_s += dt
        else:
            stopped_s += dt
    odos = [p['odo'] for p in points if p.get('odo')]
    km = sum(p['km'] for p in points[1:])
    if len(odos) >= 2 and 0 <= odos[-1] - odos[0] <= MAX_ODOMETER_JUMP_KM:
        km = odos[-1] - odos[0]
    over_km = severe_km = 0.0
    for i, (p, t, t_next) in enumerate(zip(points, times, times[1:])):
        dt = (t_next - t).total_seconds()
        if dt <= 0 or dt > SILENT_GAP_S:
            continue
        hop = points[i + 1].get('km') or 0.0
        if p['spd'] > SPEED_LIMIT_KMH:
            over_km += hop
        if p['spd'] > SEVERE_SPEED_KMH:
            severe_km += hop
    harsh = {1: 0, 2: 0, 3: 0}
    for p in points:
        if p.get('harsh') in harsh:
            harsh[p['harsh']] += 1
    harsh_total = sum(harsh.values())
    gps_km = sum(p['km'] for p in points[1:])
    harsh_unreliable = harsh_total > 0 and gps_km > 20 and harsh_total / gps_km * 100 > HARSH_SANE_PER_100
    long_drives, longest = drive_stretches(trips)
    moving = [t for p, t in zip(points, times) if p['spd'] >= MOVING_KMH]
    drivers = []
    for p in points:
        name = (p.get('drv') or '').strip()
        if name and name.upper() != 'NO DRIVER' and name not in drivers:
            drivers.append(name)
    return {
        'distance_km': round(km, 2),
        'odometer_start': odos[0] if odos else 0.0,
        'odometer_end': odos[-1] if odos else 0.0,
        'driving_hours': round(moving_s / 3600.0, 3),
        'idle_hours': round(idle_s / 3600.0, 3),
        'stopped_hours': round(stopped_s / 3600.0, 3),
        'trip_count': len(trips),
        'max_speed': max((p['spd'] for p in points), default=0.0),
        'overspeed_count': sum(1 for t in trips if t['max_speed'] > OVERSPEED_KMH),
        'first_move': moving[0] if moving else False,
        'last_move': moving[-1] if moving else False,
        'point_count': len(points),
        'drivers': ', '.join(drivers) or False,
        'over_limit_km': round(over_km, 2),
        'over_severe_km': round(severe_km, 2),
        'harsh_accel_count': harsh[1],
        'harsh_brake_count': harsh[2],
        'harsh_corner_count': harsh[3],
        'harsh_unreliable': harsh_unreliable,
        'crash_count': sum(1 for p in points if p.get('crash')),
        'long_drive_count': long_drives,
        'longest_drive_hours': round(longest / 3600.0, 2),
    }


def drive_stretches(trips):
    """(stretches over LONG_DRIVE_S, longest stretch in s), counting driving time
    as the rule does, not the clock: trips joined by stops shorter than REST_S are
    one stretch (a 10-minute stop is not a rest), and only their driving adds up."""
    stretches, last_end = [], None
    for trip in trips:
        start, end = _iso_to_dt(trip['start']), _iso_to_dt(trip['end'])
        driving = (end - start).total_seconds()
        if stretches and last_end and (start - last_end).total_seconds() < REST_S:
            stretches[-1] += driving
        else:
            stretches.append(driving)
        last_end = end
    return sum(1 for x in stretches if x > LONG_DRIVE_S), max(stretches, default=0.0)


def day_segments(points, day_start, day_end):
    """The day as one strip of states for the activity timeline.

    ``moving`` / ``idle`` / ``stopped`` by the same rule as ``day_stats``
    (each interval takes its first fix's state), ``silent`` where the tracker
    sent nothing for over SILENT_GAP_S, and before the first / after the last
    fix. Consecutive intervals of one state are merged. Times are ISO UTC;
    ``i0`` / ``i1`` index the points, so a segment can be drawn on the map.
    """
    iso = lambda d: d.strftime('%Y-%m-%dT%H:%M:%SZ')  # noqa: E731
    out = []

    def push(state, start, end, i0, i1, km=0.0):
        if end <= start:
            return
        if out and out[-1]['state'] == state:
            out[-1].update(end=end, i1=i1)
            out[-1]['km'] += km
        else:
            out.append({'state': state, 'start': start, 'end': end, 'i0': i0, 'i1': i1, 'km': km})

    times = [_iso_to_dt(p['t']) for p in points]
    if not points:
        push('silent', day_start, day_end, None, None)
    else:
        push('silent', day_start, times[0], None, None)
        for i, (p, t, t_next) in enumerate(zip(points, times, times[1:])):
            if (t_next - t).total_seconds() > SILENT_GAP_S:
                push('silent', t, t_next, None, None)
                continue
            state = 'moving' if p['spd'] >= MOVING_KMH else 'idle' if p['ign'] else 'stopped'
            push(state, t, t_next, i, i + 1, points[i + 1].get('km') or 0.0)
        push('silent', times[-1], day_end, None, None)
    for seg in out:
        seg['duration_s'] = int((seg['end'] - seg['start']).total_seconds())
        seg['km'] = round(seg['km'], 1)
        seg['start'], seg['end'] = iso(seg['start']), iso(seg['end'])
    return out


class KswEagleAssetDay(models.Model):
    _name = 'ksw.eagle.asset.day'
    _description = 'Daily Vehicle Record (Eagle-IoT)'
    _order = 'date desc, asset_id'

    asset_id = fields.Many2one('ksw.eagle.asset', 'Tracker', required=True, index=True, ondelete='cascade',
                               readonly=True)
    date = fields.Date(required=True, index=True, readonly=True)
    distance_km = fields.Float('Distance (km)', digits=(16, 1), readonly=True, aggregator='sum')
    odometer_start = fields.Float('Tracker Odometer at Start', digits=(16, 1), readonly=True, aggregator=None)
    odometer_end = fields.Float('Tracker Odometer at End', digits=(16, 1), readonly=True, aggregator=None)
    driving_hours = fields.Float('Driving', readonly=True, aggregator='sum')
    idle_hours = fields.Float('Idling', readonly=True, aggregator='sum',
                              help='Ignition on while standing still.')
    stopped_hours = fields.Float('Stopped', readonly=True, aggregator='sum')
    trip_count = fields.Integer('Drives', readonly=True, aggregator='sum')
    max_speed = fields.Float('Top Speed (km/h)', digits=(16, 0), readonly=True, aggregator='max')
    overspeed_count = fields.Integer('Drives over 120 km/h', readonly=True, aggregator='sum')
    first_move = fields.Datetime('First Movement', readonly=True)
    last_move = fields.Datetime('Last Movement', readonly=True)
    point_count = fields.Integer('GPS Points', readonly=True, aggregator='sum')
    drivers = fields.Char('Drivers Seen', readonly=True)
    used = fields.Boolean('Used', compute='_compute_used', store=True,
                          help='The vehicle drove that day (at least one drive).')
    built_on = fields.Datetime('Read from Eagle', readonly=True)
    metrics_version = fields.Integer(readonly=True, default=0)
    # Driving behaviour
    over_limit_km = fields.Float('Km over 90 km/h', digits=(16, 1), readonly=True, aggregator='sum')
    over_severe_km = fields.Float('Km over 120 km/h', digits=(16, 1), readonly=True, aggregator='sum')
    harsh_accel_count = fields.Integer('Harsh Acceleration', readonly=True, aggregator='sum')
    harsh_brake_count = fields.Integer('Harsh Braking', readonly=True, aggregator='sum')
    harsh_corner_count = fields.Integer('Harsh Cornering', readonly=True, aggregator='sum')
    harsh_measured = fields.Boolean('Harsh Driving Measured', readonly=True,
                                    help='The tracker reports harsh acceleration, braking and cornering, '
                                         'and its count that day is believable.')
    harsh_unreliable = fields.Boolean('Harsh Count Not Believable', readonly=True,
                                      help='Over 100 harsh events per 100 km: the tracker is set wrong.')
    crash_count = fields.Integer('Crash Alerts', readonly=True, aggregator='sum',
                                 help="The tracker's crash detection. Mostly road shocks on uncalibrated "
                                      'trackers: shown for checking, never scored.')
    long_drive_count = fields.Integer('Drives over 4.5 h without Rest', readonly=True, aggregator='sum',
                                      help='Over 4.5 hours of driving with no stop of 30 minutes or more.')
    longest_drive_hours = fields.Float('Longest Drive without Rest', readonly=True, aggregator='max')

    _asset_date_uniq = models.Constraint('unique(asset_id, date)', 'One daily record per tracker and day.')

    @api.depends('trip_count')
    def _compute_used(self):
        for rec in self:
            rec.used = rec.trip_count > 0

    @api.depends('asset_id', 'date')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = '%s · %s' % (rec.asset_id.name or '', fields.Date.to_string(rec.date) or '')


class KswEagleDays(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    @api.model
    def _history_points(self, eagle_id, start, end):
        if self._key_mode():
            points, info = self._ext_history_points(eagle_id, start, end)
        else:
            points, info = self._login_history_points(eagle_id, start, end)
        points.sort(key=lambda p: p['t'])
        return points, info

    @api.model
    def _day_payload(self, eagle_id, day):
        """Stats, trips, stops, timeline and points of one local day (today: so far)."""
        start, day_end = day_bounds_utc(day)
        end = min(day_end, datetime.now(timezone.utc).replace(tzinfo=None))
        points, info = self._history_points(eagle_id, start, end)
        trips, stops = self._segment_trips(points)
        iso = lambda d: d.strftime('%Y-%m-%dT%H:%M:%SZ')  # noqa: E731
        return {'stats': day_stats(points, trips), 'trips': trips, 'stops': stops,
                'points': points, 'asset': info, 'segments': day_segments(points, start, end),
                'day_start': iso(start), 'day_end': iso(day_end), 'now': iso(end)}

    @api.model
    def _day_vals(self, asset, day, stats):
        """Values of the stored row. Extended by modules that stamp more (vehicle, department)."""
        vals = {k: v for k, v in stats.items()}
        harsh = stats['harsh_accel_count'] + stats['harsh_brake_count'] + stats['harsh_corner_count']
        vals.update(asset_id=asset.id, date=day, built_on=fields.Datetime.now(), metrics_version=METRICS_VERSION,
                    harsh_measured=not stats['harsh_unreliable'] and (harsh > 0 or self._reports_harsh(asset, day)))
        return vals

    @api.model
    def _reports_harsh(self, asset, day):
        """Has this tracker ever sent believable harsh events (on or before ``day``)?
        Then a day without any is careful driving, not an unconfigured tracker.
        Read from its daily records, never stamped on the tracker: the nightly
        build must not write the rows the 30-minute sync rewrites (they
        deadlocked, 2026-12-20)."""
        return bool(self.env['ksw.eagle.asset.day'].sudo().search_count([
            ('asset_id', '=', asset.id), ('date', '<=', day), ('harsh_unreliable', '=', False),
            '|', '|', ('harsh_accel_count', '>', 0), ('harsh_brake_count', '>', 0), ('harsh_corner_count', '>', 0),
        ], limit=1))

    @api.model
    def _build_day(self, asset, day):
        payload = self._day_payload(asset.eagle_id, day)
        Day = self.env['ksw.eagle.asset.day'].sudo()
        vals = self._day_vals(asset, day, payload['stats'])
        row = Day.search([('asset_id', '=', asset.id), ('date', '=', day)], limit=1)
        if row:
            row.write(vals)
        else:
            row = Day.create(vals)
        return row

    @api.model
    def get_day(self, eagle_id, date_str):
        """One day of one tracker for the screens: figures, trips, stops, route."""
        self._check_user()
        return self.sudo()._day_screen(eagle_id, date_str)

    @api.model
    def _day_screen(self, eagle_id, date_str):
        day = fields.Date.to_date(date_str) if date_str else local_today()
        if day > local_today():
            raise UserError(_('Pick a day that has started.'))
        payload = self._day_payload(int(eagle_id), day)
        stats = dict(payload['stats'])
        for key in ('first_move', 'last_move'):
            stats[key] = stats[key] and stats[key].strftime('%Y-%m-%dT%H:%M:%SZ')
        payload['stats'] = stats
        payload['date'] = fields.Date.to_string(day)
        payload['today'] = day == local_today()
        return payload

    # ------------------------------------------------------------------
    # Nightly build
    # ------------------------------------------------------------------
    @api.model
    def _cron_build_days(self):
        """Yesterday for every enabled tracker, plus any of the last
        CATCH_UP_DAYS still missing (a failed night is caught up)."""
        if not self._is_configured():
            _logger.info('Eagle-IoT daily records skipped: not configured.')
            return
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock(%s)', [DAYS_LOCK])
        if not self.env.cr.fetchone()[0]:
            _logger.info('Eagle-IoT daily records skipped: another build is running.')
            return
        self.sudo()._build_missing_days()

    @api.model
    def _build_missing_days(self, back=CATCH_UP_DAYS):
        """Build what is missing; in the scheduled job, as much as its time allows.

        Odoo calls a job again only while it reports work left: without that
        report the first 2 to 9 records counted as the whole night (21 to
        27 Dec 2026). Its time budget is 10 seconds for all the calls of a
        pass together, so a call that obeyed it alone would build one record
        from the second call on: each call works BATCH_SECONDS instead.
        """
        started, clock = fields.Datetime.now(), time.monotonic()
        today = local_today()
        # Oldest first: a day judges harsh driving by what the tracker sent before it (_reports_harsh).
        days = [today - timedelta(days=n) for n in range(back, 0, -1)]
        assets = self.env['ksw.eagle.asset'].search([('enabled', '=', True)])
        Day = self.env['ksw.eagle.asset.day']
        done = {(r.asset_id.id, r.date) for r in Day.search([('date', 'in', days),
                                                             ('metrics_version', '>=', METRICS_VERSION)])}
        todo = []
        for day in days:
            missing = [(a, day) for a in assets if (a.id, day) not in done]
            random.shuffle(missing)     # a few trackers that always fail must not look like an outage
            todo += missing
        built, errors = 0, []
        in_cron = bool(self.env.context.get('ir_cron_progress_id'))
        Cron = self.env['ir.cron']
        if in_cron:
            Cron._commit_progress(remaining=len(todo))
        for asset, day in todo:
            try:
                with self.env.cr.savepoint():
                    self._build_day(asset, day)
                built += 1
            except EagleApiError as e:
                errors.append('%s %s: %s' % (asset.name, day, e.args[0]))
                _logger.warning('Eagle-IoT daily record of %s on %s failed: %s', asset.name, day, e)
            if not built and len(errors) >= OUTAGE_FAILURES:
                if in_cron:
                    Cron._commit_progress(1, remaining=0)
                break
            if in_cron and Cron._commit_progress(1) <= 0 and time.monotonic() - clock >= BATCH_SECONDS:
                break
        left = len(todo) - built - len(errors)
        message = _('%(n)s daily record(s) built, %(left)s left', n=built, left=left) if left \
            else _('%(n)s daily record(s) built', n=built)
        if errors:
            message = '%s. %s' % (message, _('Failed: %s', '; '.join(errors[:5])))
        self.env['ksw.eagle.sync.log']._record('days', started, time.monotonic() - clock, message, bool(errors))
        return built
