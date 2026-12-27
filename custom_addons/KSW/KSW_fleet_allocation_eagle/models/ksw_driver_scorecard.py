"""Driver Scorecard: how each driver drove over the last 28 days.

Built the way fleet products score drivers (Samsara, Motive, Geotab):
100 minus weighted behaviour rates, normalised by distance so a driver who
drives more is not punished for it, over a rolling 28 days, and only once
enough was driven to judge (300 km). Each part says what it cost, so the score
explains itself.

Parts and what loses all their points:
  speeding         35   20% of the km above 90 km/h
  severe speeding  20    3% of the km above 120 km/h
  harsh driving    30   40 harsh events per 100 km (only where the tracker reports them)
  fatigue          15    2 drives per 1,000 km of over 4.5 h driving without a 30-minute rest
Where the tracker does not report harsh driving, the other parts are scaled
to 100 instead of giving those drivers free points. Idling is shown, never
scored: on a water tanker, engine on and standing is usually pumping.
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import fields, models, tools
from odoo.tools.misc import format_date, formatLang

from odoo.addons.KSW_eagle_iot.models.eagle_day import METRICS_VERSION, SPEED_LIMIT_KMH, SEVERE_SPEED_KMH
from odoo.addons.KSW_eagle_iot.models.eagle_live import MOVING_KMH

WINDOW_DAYS = 28
MIN_KM = 300
WEIGHTS = {'speed': 35, 'severe': 20, 'harsh': 30, 'fatigue': 15}
FULL_LOSS = {'speed': 20.0, 'severe': 3.0, 'harsh': 40.0, 'fatigue': 2.0}
BANDS = [('excellent', 'Excellent'), ('good', 'Good'), ('fair', 'Fair'), ('coach', 'Needs Coaching'),
         ('too_little', 'Not Enough Driving')]


class KswDriverScorecard(models.Model):
    _name = 'ksw.driver.scorecard'
    _description = 'Driver Scorecard (last 28 days)'
    _auto = False
    _order = 'score asc, distance_km desc'
    _rec_name = 'employee_id'

    employee_id = fields.Many2one('hr.employee', 'Driver', readonly=True)
    department_id = fields.Many2one('hr.department', 'Department', readonly=True,
                                    help='The department that had his vehicle on his latest day.')
    vehicle_count = fields.Integer('Vehicles Driven', readonly=True,
                                   help='Vehicles in his custody that drove in the 28 days.')
    days_driven = fields.Integer('Days Driven', readonly=True, help='Days with at least one drive.')
    distance_km = fields.Float('Distance (km)', digits=(16, 0), readonly=True,
                               help='Kilometres his vehicles drove in the 28 days, from the tracker.')
    driving_hours = fields.Float('Driving (h)', readonly=True,
                                 help='Time moving (3 km/h or faster), from the tracker.')
    idle_hours = fields.Float('Idling (h)', readonly=True)
    idle_pct = fields.Float('Idling (% of Engine-On Time)', digits=(16, 0), readonly=True,
                            help='Engine on while standing, as a share of engine-on time. Shown, not scored: on a '
                                 'water tanker it is usually pumping at the client.')
    over_limit_km = fields.Float('Km over 90 km/h', digits=(16, 0), readonly=True)
    over_severe_km = fields.Float('Km over 120 km/h', digits=(16, 0), readonly=True)
    speeding_pct = fields.Float('Km over 90 km/h (% of Distance)', digits=(16, 1), readonly=True,
                                help='Kilometres driven faster than 90 km/h, as a share of all his kilometres.')
    severe_pct = fields.Float('Km over 120 km/h (% of Distance)', digits=(16, 2), readonly=True,
                              help='Kilometres driven faster than 120 km/h, as a share of all his kilometres.')
    harsh_measured = fields.Boolean('Harsh Driving Measured', readonly=True,
                                    help='His vehicle\'s tracker reports harsh braking, acceleration and cornering. '
                                         'Where it does not, harsh driving is not scored.')
    harsh_km = fields.Float('Km Judged for Harsh Driving', digits=(16, 0), readonly=True,
                            help='Kilometres on the days his tracker reported harsh driving.')
    harsh_events = fields.Integer('Harsh Events', readonly=True)
    harsh_per_100 = fields.Float('Harsh Events per 100 km', digits=(16, 1), readonly=True,
                                 help='Harsh braking, acceleration and cornering events per 100 km, on the days his tracker reports them.')
    harsh_accel = fields.Integer('Harsh Acceleration (events)', readonly=True)
    harsh_brake = fields.Integer('Harsh Braking (events)', readonly=True)
    harsh_corner = fields.Integer('Harsh Cornering (events)', readonly=True)
    long_drives = fields.Integer('Drives over 4.5 h without Rest', readonly=True,
                                 help='Stretches of more than 4.5 hours of driving with no stop of 30 minutes.')
    long_drives_per_1000 = fields.Float('Drives over 4.5 h per 1,000 km', digits=(16, 2), readonly=True)
    speed_points = fields.Float('Speeding: Points Lost', digits=(16, 1), readonly=True)
    severe_points = fields.Float('Severe Speeding: Points Lost', digits=(16, 1), readonly=True)
    harsh_points = fields.Float('Harsh Driving: Points Lost', digits=(16, 1), readonly=True)
    fatigue_points = fields.Float('Fatigue: Points Lost', digits=(16, 1), readonly=True)
    score = fields.Float('Score', digits=(16, 0), readonly=True, aggregator='avg',
                         help='Out of 100: 100 minus the points lost on speeding, severe speeding, harsh driving '
                              'and fatigue.')
    band = fields.Selection(BANDS, 'Rating', readonly=True,
                            help='Excellent 90 and over, Good 80 to 89, Fair 70 to 79, Needs Coaching under 70. '
                                 'Under 300 km in the 28 days: not judged.')
    score_html = fields.Html('How the Score Is Made', compute='_compute_explained', sanitize=False)
    details_html = fields.Html('Also Measured, Not Scored', compute='_compute_explained', sanitize=False)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        w, f = WEIGHTS, FULL_LOSS
        # Points lost per part, before scaling: weight x min(rate / full-loss rate, 1).
        lost = {
            'speed': "%s * LEAST(t.speeding_pct / %s, 1)" % (w['speed'], f['speed']),
            'severe': "%s * LEAST(t.severe_pct / %s, 1)" % (w['severe'], f['severe']),
            'harsh': "CASE WHEN t.harsh_measured THEN %s * LEAST(t.harsh_per_100 / %s, 1) ELSE 0 END"
                     % (w['harsh'], f['harsh']),
            'fatigue': "%s * LEAST(t.long_drives_per_1000 / %s, 1)" % (w['fatigue'], f['fatigue']),
        }
        # Without harsh data the other parts carry the whole 100.
        scale = "CASE WHEN t.harsh_measured THEN 1.0 ELSE 100.0 / %s END" % (100 - w['harsh'])
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %(table)s AS (
            WITH days AS (
                -- Empty measures read as 0: PostgreSQL's LEAST() skips NULLs, so one empty
                -- column would cost a part's full points.
                SELECT d.employee_id, d.vehicle_id, d.department_id, d.date,
                       COALESCE(d.distance_km, 0) AS distance_km, COALESCE(d.driving_hours, 0) AS driving_hours,
                       COALESCE(d.idle_hours, 0) AS idle_hours,
                       COALESCE(d.over_limit_km, 0) AS over_limit_km, COALESCE(d.over_severe_km, 0) AS over_severe_km,
                       COALESCE(d.long_drive_count, 0) AS long_drive_count, COALESCE(d.trip_count, 0) AS trip_count,
                       COALESCE(d.harsh_measured, FALSE) AS harsh_measured,
                       COALESCE(d.harsh_accel_count, 0) AS harsh_accel_count,
                       COALESCE(d.harsh_brake_count, 0) AS harsh_brake_count,
                       COALESCE(d.harsh_corner_count, 0) AS harsh_corner_count
                  FROM ksw_eagle_asset_day d
                 WHERE d.employee_id IS NOT NULL
                   -- Only days built with the behaviour measures; older rows would read as clean km.
                   AND d.metrics_version >= %(version)s
                   AND d.date >= (now() AT TIME ZONE 'Asia/Riyadh')::date - %(window)s
                   AND d.date < (now() AT TIME ZONE 'Asia/Riyadh')::date
            ), t AS (
                SELECT employee_id,
                       (ARRAY_AGG(department_id ORDER BY date DESC) FILTER (WHERE department_id IS NOT NULL))[1]
                           AS department_id,
                       COUNT(DISTINCT vehicle_id) AS vehicle_count,
                       COUNT(*) FILTER (WHERE trip_count > 0) AS days_driven,
                       SUM(distance_km) AS distance_km,
                       SUM(driving_hours) AS driving_hours,
                       SUM(idle_hours) AS idle_hours,
                       SUM(over_limit_km) AS over_limit_km,
                       SUM(over_severe_km) AS over_severe_km,
                       CASE WHEN SUM(driving_hours + idle_hours) > 0
                            THEN 100.0 * SUM(idle_hours) / SUM(driving_hours + idle_hours) ELSE 0 END AS idle_pct,
                       CASE WHEN SUM(distance_km) > 0 THEN 100.0 * SUM(over_limit_km) / SUM(distance_km) ELSE 0 END
                           AS speeding_pct,
                       CASE WHEN SUM(distance_km) > 0 THEN 100.0 * SUM(over_severe_km) / SUM(distance_km) ELSE 0 END
                           AS severe_pct,
                       BOOL_OR(harsh_measured) AS harsh_measured,
                       COALESCE(SUM(distance_km) FILTER (WHERE harsh_measured), 0) AS harsh_km,
                       COALESCE(SUM(harsh_accel_count + harsh_brake_count + harsh_corner_count)
                                FILTER (WHERE harsh_measured), 0) AS harsh_events,
                       CASE WHEN SUM(distance_km) FILTER (WHERE harsh_measured) > 0
                            THEN 100.0 * SUM(harsh_accel_count + harsh_brake_count + harsh_corner_count)
                                         FILTER (WHERE harsh_measured)
                                 / SUM(distance_km) FILTER (WHERE harsh_measured)
                            ELSE 0 END AS harsh_per_100,
                       COALESCE(SUM(harsh_accel_count) FILTER (WHERE harsh_measured), 0) AS harsh_accel,
                       COALESCE(SUM(harsh_brake_count) FILTER (WHERE harsh_measured), 0) AS harsh_brake,
                       COALESCE(SUM(harsh_corner_count) FILTER (WHERE harsh_measured), 0) AS harsh_corner,
                       SUM(long_drive_count) AS long_drives,
                       CASE WHEN SUM(distance_km) > 0 THEN 1000.0 * SUM(long_drive_count) / SUM(distance_km)
                            ELSE 0 END AS long_drives_per_1000
                  FROM days GROUP BY employee_id
            ), s AS (
                SELECT t.*,
                       (%(speed)s) * %(scale)s AS speed_points,
                       (%(severe)s) * %(scale)s AS severe_points,
                       (%(harsh)s) AS harsh_points,
                       (%(fatigue)s) * %(scale)s AS fatigue_points
                  FROM t
            )
            SELECT s.employee_id AS id, s.employee_id, s.department_id,
                   s.vehicle_count, s.days_driven, s.distance_km, s.driving_hours, s.idle_hours, s.idle_pct,
                   s.over_limit_km, s.over_severe_km, s.speeding_pct, s.severe_pct,
                   s.harsh_measured, s.harsh_km, s.harsh_events, s.harsh_per_100,
                   s.harsh_accel, s.harsh_brake, s.harsh_corner, s.long_drives, s.long_drives_per_1000,
                   s.speed_points, s.severe_points, s.harsh_points, s.fatigue_points,
                   GREATEST(0, 100 - s.speed_points - s.severe_points - s.harsh_points - s.fatigue_points) AS score,
                   CASE WHEN s.distance_km < %(min_km)s THEN 'too_little'
                        WHEN 100 - s.speed_points - s.severe_points - s.harsh_points - s.fatigue_points >= 90 THEN 'excellent'
                        WHEN 100 - s.speed_points - s.severe_points - s.harsh_points - s.fatigue_points >= 80 THEN 'good'
                        WHEN 100 - s.speed_points - s.severe_points - s.harsh_points - s.fatigue_points >= 70 THEN 'fair'
                        ELSE 'coach' END AS band
              FROM s
            )""" % dict(table=self._table, window=WINDOW_DAYS, min_km=MIN_KM, scale=scale,
                           version=METRICS_VERSION, **lost))

    def _compute_explained(self):
        """Each part as one row: what it measures, his figure with its unit and the count behind it, where all
        its points are lost, and what it cost. The rows add up to the score, so every number can be checked."""
        env = self.env
        today = fields.Date.context_today(self)
        period = env._('%(start)s to %(end)s', start=format_date(env, today - timedelta(days=WINDOW_DAYS)),
                       end=format_date(env, today - timedelta(days=1)))

        def num(value, digits=0):
            return formatLang(env, value or 0.0, digits=digits)

        def points(value):
            value = round(value, 1)
            return num(value, 0 if value.is_integer() else 1)

        def hours(value):
            minutes = int(round((value or 0.0) * 60))
            return env._('%(h)s h %(m)s min', h=minutes // 60, m=minutes % 60)

        row = Markup('<tr><td><strong>%s</strong></td><td>%s</td><td>%s</td><td>%s</td>'
                     '<td class="text-end text-nowrap">%s</td></tr>')
        fact = Markup('<tr><td><strong>%s</strong></td><td>%s</td><td>%s</td></tr>')
        for card in self:
            scale = 1.0 if card.harsh_measured else 100.0 / (100 - WEIGHTS['harsh'])
            km = num(card.distance_km)

            def lost(value, part):
                return env._('%(lost)s of %(max)s', lost=num(value, 1), max=points(WEIGHTS[part] * scale))

            # Each limit is turned into this driver's own terms (km, events, times), so his figure and the
            # limit compare directly: 3 times against 4.1 times, not 1.45 against 2 per 1,000 km.
            rows = row % (
                env._('Speeding'),
                env._('Kilometres he drove faster than %(limit)s km/h. Each GPS point\'s speed counts for the '
                      'distance to the next point.', limit=SPEED_LIMIT_KMH),
                env._('%(over)s km of his %(km)s km (%(pct)s%%)',
                      over=num(card.over_limit_km), km=km, pct=num(card.speeding_pct, 1)),
                env._('%(allowed)s km: %(pct)s%% of his distance',
                      allowed=num(card.distance_km * FULL_LOSS['speed'] / 100), pct=num(FULL_LOSS['speed'])),
                lost(card.speed_points, 'speed'))
            rows += row % (
                env._('Severe speeding'),
                env._('Kilometres he drove faster than %(limit)s km/h.', limit=SEVERE_SPEED_KMH),
                env._('%(over)s km of his %(km)s km (%(pct)s%%)',
                      over=num(card.over_severe_km), km=km, pct=num(card.severe_pct, 2)),
                env._('%(allowed)s km: %(pct)s%% of his distance',
                      allowed=num(card.distance_km * FULL_LOSS['severe'] / 100), pct=num(FULL_LOSS['severe'])),
                lost(card.severe_points, 'severe'))
            harsh_what = env._('Harsh braking, acceleration and cornering, as sent by the tracker\'s motion sensor. '
                               'Counted only on the days his tracker reports them.')
            if card.harsh_measured:
                rows += row % (
                    env._('Harsh driving'), harsh_what,
                    env._('%(events)s events in %(km)s km (braking %(brake)s, acceleration %(accel)s, '
                          'cornering %(corner)s)',
                          events=num(card.harsh_events), km=num(card.harsh_km), brake=num(card.harsh_brake),
                          accel=num(card.harsh_accel), corner=num(card.harsh_corner)),
                    env._('%(allowed)s events: %(rate)s per 100 km driven',
                          allowed=num(card.harsh_km * FULL_LOSS['harsh'] / 100), rate=num(FULL_LOSS['harsh'])),
                    lost(card.harsh_points, 'harsh'))
            else:
                rows += row % (
                    env._('Harsh driving'), harsh_what,
                    env._('Not reported by his vehicle\'s tracker'), '', env._('Not scored'))
            long_allowed = card.distance_km * FULL_LOSS['fatigue'] / 1000
            long_days = Markup('').join(
                Markup('<br/>%s') % (
                    env._('%(date)s: %(count)s times, longest %(longest)s', date=format_date(env, day.date),
                          count=day.long_drive_count, longest=hours(day.longest_drive_hours))
                    if day.long_drive_count > 1 else
                    env._('%(date)s: %(longest)s', date=format_date(env, day.date),
                          longest=hours(day.longest_drive_hours)))
                for day in card._long_drive_days())
            rows += row % (
                env._('Fatigue'),
                env._('Times he drove more than 4.5 hours in total with no stop of 30 minutes or more; shorter '
                      'stops do not break the drive (the EU driving-time rule).'),
                Markup('%s%s') % (env._('Once in %(km)s km', km=km) if card.long_drives == 1 else
                                  env._('%(count)s times in %(km)s km', count=num(card.long_drives), km=km),
                                  long_days),
                env._('%(allowed)s times: %(rate)s per 1,000 km driven', allowed=num(long_allowed, 2),
                      rate=num(FULL_LOSS['fatigue'])),
                lost(card.fatigue_points, 'fatigue'))
            total_lost = card.speed_points + card.severe_points + card.harsh_points + card.fatigue_points
            notes = [
                env._('Points lost = his figure ÷ the "All points lost at" figure × the part\'s points, at most all '
                      'of them. The limits grow with his distance, so a driver who drives more is allowed more.'),
                env._('From the GPS tracker of the vehicles in his custody, %(period)s (the last %(days)s full '
                      'days). Ratings: Excellent 90 and over, Good 80 to 89, Fair 70 to 79, Needs Coaching under '
                      '70; under %(min)s km the driver is not judged.',
                      period=period, days=WINDOW_DAYS, min=num(MIN_KM)),
            ]
            if card.long_drives and long_allowed:
                fatigue_max = points(WEIGHTS['fatigue'] * scale)
                notes.insert(1, env._(
                    'Fatigue: %(count)s ÷ %(allowed)s × %(max)s = %(lost)s points.',
                    count=num(card.long_drives), allowed=num(long_allowed, 2), max=fatigue_max,
                    lost=num(card.fatigue_points, 1)) if card.long_drives < long_allowed else env._(
                    'Fatigue: %(count)s times reaches the %(allowed)s allowed, so all %(max)s points are lost.',
                    count=num(card.long_drives), allowed=num(long_allowed, 2), max=fatigue_max))
            if not card.harsh_measured:
                notes.insert(1, env._(
                    'His tracker does not report harsh driving, so the other three parts share the 100 points: '
                    'speeding %(speed)s, severe speeding %(severe)s, fatigue %(fatigue)s.',
                    speed=points(WEIGHTS['speed'] * scale), severe=points(WEIGHTS['severe'] * scale),
                    fatigue=points(WEIGHTS['fatigue'] * scale)))
            card.score_html = Markup(
                '<table class="o_ksw_plan"><thead><tr><th>%(h_part)s</th><th>%(h_what)s</th><th>%(h_his)s</th>'
                '<th>%(h_full)s</th><th class="text-end">%(h_lost)s</th></tr></thead><tbody>%(rows)s</tbody>'
                '<tfoot><tr><td colspan="4">%(total)s</td><td class="text-end">%(score)s</td></tr></tfoot></table>'
                '%(notes)s'
            ) % {
                'h_part': env._('Part'), 'h_what': env._('What is measured'), 'h_his': env._('This driver'),
                'h_full': env._('All points lost at'), 'h_lost': env._('Points lost'), 'rows': rows,
                'total': env._('Score: 100 minus %(lost)s points lost', lost=num(total_lost, 1)),
                'score': env._('%(score)s of 100', score=num(card.score)),
                'notes': Markup('').join(Markup('<p class="o_ksw_plan_muted small mt-2 mb-0">%s</p>') % n
                                         for n in notes),
            }
            details = fact % (
                env._('Idling'),
                env._('Engine on while standing (below %(kmh)s km/h). Not scored: on a water tanker, engine on '
                      'and standing is usually pumping at the client.', kmh=MOVING_KMH),
                env._('%(pct)s%% of engine-on time (%(idle)s idling, %(drive)s driving)',
                      pct=num(card.idle_pct), idle=hours(card.idle_hours), drive=hours(card.driving_hours)))
            details += fact % (
                env._('Days driven'), env._('Days with at least one drive.'),
                env._('%(days)s of %(window)s days', days=card.days_driven, window=WINDOW_DAYS))
            details += fact % (
                env._('Vehicles driven'), env._('Vehicles in his custody that drove in the period.'),
                card.vehicle_count)
            card.details_html = Markup(
                '<table class="o_ksw_plan"><thead><tr><th>%(h_part)s</th><th>%(h_what)s</th><th>%(h_his)s</th>'
                '</tr></thead><tbody>%(rows)s</tbody></table>'
            ) % {'h_part': env._('Figure'), 'h_what': env._('What is measured'), 'h_his': env._('This driver'),
                 'rows': details}

    def _long_drive_days(self):
        """The days behind the fatigue count, so each drive can be found on the vehicle's day page."""
        self.ensure_one()
        today = fields.Date.context_today(self)
        return self.env['ksw.eagle.asset.day'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('long_drive_count', '>', 0),
            ('metrics_version', '>=', METRICS_VERSION),
            ('date', '>=', today - timedelta(days=WINDOW_DAYS)), ('date', '<', today),
        ], order='date')

    def action_open_days(self):
        """The days behind the score: every figure can be checked."""
        self.ensure_one()
        today = fields.Date.context_today(self)
        return {
            'type': 'ir.actions.act_window',
            'name': self.employee_id.name,
            'res_model': 'ksw.eagle.asset.day',
            'view_mode': 'list,form',
            'domain': [('employee_id', '=', self.employee_id.id),
                       ('date', '>=', fields.Date.subtract(today, days=WINDOW_DAYS)), ('date', '<', today)],
            'context': {'search_default_filter_used': 1},
        }
