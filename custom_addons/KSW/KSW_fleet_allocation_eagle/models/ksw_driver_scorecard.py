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
from odoo import fields, models, tools

from odoo.addons.KSW_eagle_iot.models.eagle_day import METRICS_VERSION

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
    vehicle_count = fields.Integer('Vehicles', readonly=True)
    days_driven = fields.Integer('Days Driven', readonly=True)
    distance_km = fields.Float('Distance (km)', digits=(16, 0), readonly=True)
    driving_hours = fields.Float('Driving', readonly=True)
    idle_pct = fields.Float('Idling %', digits=(16, 0), readonly=True,
                            help='Engine on while standing, as a share of engine-on time. Shown, not scored: on a '
                                 'water tanker it is usually pumping at the client.')
    speeding_pct = fields.Float('Km over 90 %', digits=(16, 1), readonly=True)
    severe_pct = fields.Float('Km over 120 %', digits=(16, 2), readonly=True)
    harsh_measured = fields.Boolean('Harsh Driving Measured', readonly=True)
    harsh_per_100 = fields.Float('Harsh per 100 km', digits=(16, 1), readonly=True)
    harsh_accel = fields.Integer('Harsh Acceleration', readonly=True)
    harsh_brake = fields.Integer('Harsh Braking', readonly=True)
    harsh_corner = fields.Integer('Harsh Cornering', readonly=True)
    long_drives = fields.Integer('Drives over 4.5 h without Rest', readonly=True)
    speed_points = fields.Float('Speeding: Points Lost', digits=(16, 1), readonly=True)
    severe_points = fields.Float('Severe Speeding: Points Lost', digits=(16, 1), readonly=True)
    harsh_points = fields.Float('Harsh Driving: Points Lost', digits=(16, 1), readonly=True)
    fatigue_points = fields.Float('Fatigue: Points Lost', digits=(16, 1), readonly=True)
    score = fields.Float('Score', digits=(16, 0), readonly=True, aggregator='avg')
    band = fields.Selection(BANDS, 'Rating', readonly=True)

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
                       CASE WHEN SUM(driving_hours + idle_hours) > 0
                            THEN 100.0 * SUM(idle_hours) / SUM(driving_hours + idle_hours) ELSE 0 END AS idle_pct,
                       CASE WHEN SUM(distance_km) > 0 THEN 100.0 * SUM(over_limit_km) / SUM(distance_km) ELSE 0 END
                           AS speeding_pct,
                       CASE WHEN SUM(distance_km) > 0 THEN 100.0 * SUM(over_severe_km) / SUM(distance_km) ELSE 0 END
                           AS severe_pct,
                       BOOL_OR(harsh_measured) AS harsh_measured,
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
                   s.vehicle_count, s.days_driven, s.distance_km, s.driving_hours, s.idle_pct,
                   s.speeding_pct, s.severe_pct, s.harsh_measured, s.harsh_per_100,
                   s.harsh_accel, s.harsh_brake, s.harsh_corner, s.long_drives,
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
