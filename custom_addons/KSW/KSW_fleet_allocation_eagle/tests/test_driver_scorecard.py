from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from odoo.addons.KSW_eagle_iot.models.eagle_day import day_stats, local_today


@tagged('post_install', '-at_install')
class TestDriverScorecard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.env['hr.department'].create({'name': 'Score Dept', 'x_fleet_holder': True})
        cls.careful = cls.env['hr.employee'].create({'name': 'Careful Driver', 'department_id': cls.dept.id})
        cls.fast = cls.env['hr.employee'].create({'name': 'Fast Driver', 'department_id': cls.dept.id})
        cls.rare = cls.env['hr.employee'].create({'name': 'Rare Driver', 'department_id': cls.dept.id})
        cls.asset = cls.env['ksw.eagle.asset'].create({'eagle_id': 970001, 'name': 'SC-1'})
        cls.vehicle = cls.env['ksw.fleet.vehicle'].create({'name': 'SC-1', 'vehicle_type': 'isuzu',
                                                           'x_department_id': cls.dept.id})
        cls.vehicle.sudo().x_eagle_asset_id = cls.asset
        cls.yesterday = local_today() - timedelta(days=1)
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.gm = Users.create({'name': 'sc_gm', 'login': 'sc_gm_user', 'group_ids': [
            (6, 0, [cls.env.ref('KSW_fleet_allocation.group_fleet_allocation_gm').id])]})
        cls.supervisor = Users.create({'name': 'sc_sup', 'login': 'sc_sup_user', 'group_ids': [
            (6, 0, [cls.env.ref('KSW_fleet_allocation.group_fleet_allocation_user').id])]})

    def _day(self, employee, days_ago, **vals):
        values = dict(asset_id=self.asset.id, date=local_today() - timedelta(days=days_ago), employee_id=employee.id,
                      department_id=self.dept.id, trip_count=1, metrics_version=3)
        values.update(vals)
        return self.env['ksw.eagle.asset.day'].sudo().create(values)

    def _card(self, employee):
        self.env.flush_all()
        return self.env['ksw.driver.scorecard'].search([('employee_id', '=', employee.id)])

    def test_day_goes_to_the_custodian_of_that_day(self):
        Custody = self.env['ksw.fleet.vehicle.custody'].sudo()
        Custody.create({'vehicle_id': self.vehicle.id, 'employee_id': self.careful.id,
                        'date_from': self.yesterday - timedelta(days=10), 'date_to': self.yesterday - timedelta(days=3)})
        Custody.create({'vehicle_id': self.vehicle.id, 'employee_id': self.fast.id,
                        'date_from': self.yesterday - timedelta(days=2)})
        Api = self.env['ksw.eagle.api']
        self.assertEqual(Api._day_vals(self.asset, self.yesterday, day_stats([], []))['employee_id'], self.fast.id)
        old = Api._day_vals(self.asset, self.yesterday - timedelta(days=5), day_stats([], []))
        self.assertEqual(old['employee_id'], self.careful.id)

    def test_score_without_harsh_data_scales_the_other_parts(self):
        # 1,000 km, 10% over 90 (half of the 35), one long drive per 1,000 km (half of the 15), no harsh data:
        # (17.5 + 7.5) x 100/70 = 35.71 points lost.
        self._day(self.fast, 1, distance_km=1000, over_limit_km=100, long_drive_count=1, harsh_measured=False)
        card = self._card(self.fast)
        self.assertFalse(card.harsh_measured)
        self.assertAlmostEqual(card.speeding_pct, 10.0, places=2)
        self.assertAlmostEqual(card.score, 100 - (17.5 + 7.5) * 100 / 70, places=2)
        self.assertEqual(card.band, 'coach')

    def test_score_with_harsh_data(self):
        # 1,000 km, 200 harsh events = 20 per 100 km: half of the 30 points.
        self._day(self.careful, 2, distance_km=600, harsh_measured=True, harsh_brake_count=120)
        self._day(self.careful, 1, distance_km=400, harsh_measured=True, harsh_accel_count=80)
        card = self._card(self.careful)
        self.assertAlmostEqual(card.harsh_per_100, 20.0, places=2)
        self.assertAlmostEqual(card.score, 85.0, places=2)
        self.assertEqual(card.band, 'good')
        self.assertEqual(card.days_driven, 2)
        self.assertEqual(card.department_id, self.dept)

    def test_form_explains_each_part_with_its_unit(self):
        # Every rate shows the count behind it, where all points go, and what it cost out of its maximum.
        self._day(self.careful, 1, distance_km=1000, over_limit_km=100, long_drive_count=1, longest_drive_hours=5.25,
                  idle_hours=1, driving_hours=3, harsh_measured=True, harsh_brake_count=150, harsh_corner_count=50)
        card = self._card(self.careful)
        self.assertEqual((card.over_limit_km, card.harsh_events, card.harsh_km), (100, 200, 1000))
        self.assertAlmostEqual(card.long_drives_per_1000, 1.0, places=2)
        html = str(card.score_html)
        # His figure and the limit in the same unit, the limit worked out for his distance.
        for text in ('100 km of his 1,000 km (10.0%)', '200 km: 20% of his distance',
                     '200 events in 1,000 km (braking 150, acceleration 0, cornering 50)',
                     '400 events: 40 per 100 km driven',
                     'Once in 1,000 km', ': 5 h 15 min', '2.00 times: 2 per 1,000 km driven',
                     'Fatigue: 1 ÷ 2.00 × 15 = 7.5 points.',
                     '17.5 of 35', '15.0 of 30', '7.5 of 15', 'Score: 100 minus 40.0 points lost', '60 of 100'):
            self.assertIn(text, html)
        self.assertIn('25% of engine-on time (1 h 0 min idling, 3 h 0 min driving)', str(card.details_html))

    def test_form_says_when_harsh_driving_is_not_scored(self):
        self._day(self.fast, 1, distance_km=1000, over_limit_km=100, harsh_measured=False)
        html = str(self._card(self.fast).score_html)
        self.assertIn('Not reported by his vehicle', html)
        self.assertIn('25.0 of 50', html)    # 17.5 x 100/70: the other parts share the 100 points
        self.assertIn('speeding 50, severe speeding 28.6, fatigue 21.4', html)

    def test_little_driving_is_not_judged_and_today_is_not_counted(self):
        self._day(self.rare, 1, distance_km=120)
        self._day(self.rare, 0, distance_km=900, over_severe_km=900)   # today: not complete, not counted
        card = self._card(self.rare)
        self.assertEqual(card.distance_km, 120)
        self.assertEqual(card.band, 'too_little')

    def test_only_the_gm_and_administrators_see_scores(self):
        self._day(self.fast, 1, distance_km=500)
        self.env.flush_all()
        self.assertTrue(self.env['ksw.driver.scorecard'].with_user(self.gm).search([]))
        with self.assertRaises(AccessError):
            self.env['ksw.driver.scorecard'].with_user(self.supervisor).search([])
