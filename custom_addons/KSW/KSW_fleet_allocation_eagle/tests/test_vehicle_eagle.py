from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.KSW_eagle_iot.models.eagle_api import EagleApiError
from odoo.addons.KSW_eagle_iot.models.eagle_day import day_stats
from odoo.addons.KSW_fleet_allocation_eagle.models.ksw_fleet_vehicle import duration_text, match_key
from odoo.addons.KSW_fleet_allocation_eagle.models.ksw_odometer import odometer_off


@tagged('post_install', '-at_install')
class TestVehicleEagle(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.env['hr.department'].create({'name': 'FE Dept', 'x_fleet_holder': True})
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, groups):
            return Users.create({
                'name': login, 'login': login, 'email': f'{login}@fe.test',
                'group_ids': [(6, 0, [cls.env.ref(g).id for g in groups])],
                'x_fleet_department_ids': [(6, 0, [cls.dept.id])]})

        cls.user = _user('fe_user', ['KSW_fleet_allocation.group_fleet_allocation_user'])
        cls.gm = _user('fe_gm', ['KSW_fleet_allocation.group_fleet_allocation_gm'])
        Asset = cls.env['ksw.eagle.asset']
        cls.asset_plate = Asset.create({'eagle_id': 900001, 'name': 'Truck A', 'plate_num': 'QFE7351',
                                        'status': 'moving', 'latitude': 24.7, 'longitude': 46.7,
                                        'location_name': 'Riyadh', 'speed': 62})
        cls.asset_vin = Asset.create({'eagle_id': 900002, 'name': 'Truck B', 'vin': 'QFEVIN-7B7300991'})
        cls.asset_dup1 = Asset.create({'eagle_id': 900003, 'name': 'Dup 1', 'plate_num': '8642 QFZ'})
        cls.asset_dup2 = Asset.create({'eagle_id': 900004, 'name': 'Dup 2', 'plate_num': 'QFZ8642'})
        Vehicle = cls.env['ksw.fleet.vehicle']
        cls.v_plate = Vehicle.create({'name': 'FE-1', 'vehicle_type': 'isuzu', 'x_plate_en': '7351 qfe',
                                      'x_department_id': cls.dept.id})
        cls.v_vin = Vehicle.create({'name': 'FE-2', 'vehicle_type': 'isuzu', 'x_vin': 'qfevin7b7300991',
                                    'x_department_id': cls.dept.id})
        cls.v_ambiguous = Vehicle.create({'name': 'FE-3', 'vehicle_type': 'isuzu', 'x_plate_en': '8642QFZ',
                                          'x_department_id': cls.dept.id})
        cls.v_none = Vehicle.create({'name': 'FE-4', 'vehicle_type': 'isuzu', 'x_department_id': cls.dept.id})

    def test_match_key(self):
        self.assertEqual(match_key('1357 KAA'), match_key('kaa-1357'))
        self.assertEqual(match_key('KAA1357'), '1357KAA')
        self.assertEqual(match_key('AB1'), '', 'Too short to trust.')
        from odoo.addons.KSW_fleet_allocation_eagle.models.ksw_fleet_vehicle import fleet_keys
        self.assertEqual(fleet_keys('T048'), fleet_keys('T48'))
        self.assertEqual(fleet_keys('IS344 - 3938 JXA'), {'FLEET:IS344'})
        self.assertEqual(fleet_keys('5258 ZRA (IS242) REMOVED'), {'FLEET:IS242'})
        self.assertFalse(fleet_keys('ST48') or fleet_keys('T48A9'), 'Only whole fleet numbers.')

    def test_auto_link_by_plate_and_vin_only_when_unambiguous(self):
        self.env['ksw.fleet.vehicle']._eagle_auto_link()
        self.assertEqual(self.v_plate.x_eagle_asset_id, self.asset_plate)
        self.assertEqual(self.v_vin.x_eagle_asset_id, self.asset_vin)
        self.assertFalse(self.v_ambiguous.x_eagle_asset_id, 'Two trackers share the plate: never guess.')
        self.assertFalse(self.v_none.x_eagle_asset_id)
        before = self.env['ksw.fleet.vehicle'].search([('x_eagle_asset_id', '!=', False)])
        self.env['ksw.fleet.vehicle']._eagle_auto_link()
        self.assertEqual(self.env['ksw.fleet.vehicle'].search([('x_eagle_asset_id', '!=', False)]), before,
                         'Idempotent.')

    def test_manual_link_kept_by_auto_link(self):
        self._link_as(self.gm, self.v_none, self.asset_plate)
        self.env['ksw.fleet.vehicle']._eagle_auto_link()
        self.assertEqual(self.v_none.x_eagle_asset_id, self.asset_plate)
        self.assertFalse(self.v_plate.x_eagle_asset_id, 'A tracker already linked is not offered again.')

    def _link_as(self, user, vehicle, asset):
        action = vehicle.with_user(user).action_eagle_link()
        wiz = self.env['ksw.fleet.vehicle.eagle.link'].with_user(user).with_context(action['context']).create(
            {'asset_id': asset.id if asset else False})
        return wiz.action_confirm()

    def test_gm_links_through_wizard(self):
        self._link_as(self.gm, self.v_none, self.asset_vin)
        self.assertEqual(self.v_none.x_eagle_asset_id, self.asset_vin)
        with self.assertRaises(UserError):
            self._link_as(self.gm, self.v_plate, self.asset_vin)   # already on FE-4
        self._link_as(self.gm, self.v_none, False)
        self.assertFalse(self.v_none.x_eagle_asset_id)

    def test_only_gm_or_admin_links(self):
        with self.assertRaises(UserError):
            self.v_none.with_user(self.user).action_eagle_link()
        with self.assertRaises(UserError):
            self.v_none.with_user(self.user).write({'x_eagle_asset_id': self.asset_vin.id})
        self.assertFalse(self.v_none.with_user(self.user).x_eagle_can_link)
        self.assertTrue(self.v_none.with_user(self.gm).x_eagle_can_link)

    def test_allocation_user_reads_tracking_without_eagle_app(self):
        self.v_plate.x_eagle_asset_id = self.asset_plate
        self.assertFalse(self.user.has_group('KSW_eagle_iot.group_eagle_user'))
        data = self.v_plate.with_user(self.user).read(
            ['x_eagle_asset_id', 'x_eagle_status', 'x_eagle_location', 'x_eagle_speed', 'x_eagle_latitude'])[0]
        self.assertEqual(data['x_eagle_status'], 'moving')
        self.assertEqual(data['x_eagle_location'], 'Riyadh')
        self.assertEqual(data['x_eagle_latitude'], 24.7)
        rows = self.env['ksw.fleet.vehicle'].with_user(self.user).search_read(
            [('id', '=', self.v_plate.id)], ['x_eagle_status', 'x_eagle_asset_id'])
        self.assertEqual(rows[0]['x_eagle_asset_id'][0], self.asset_plate.id)

    def test_allocation_user_sees_the_diesel_level(self):
        self.v_plate.x_eagle_asset_id = self.asset_plate
        self.env['ksw.eagle.api']._record_engine(self.asset_plate, {'sensors': {
            'fllvlp': {'val': 85, 'ts': 1798347903000}, 'drs': {'val': 256, 'ts': 1798347903000}}})
        vehicle = self.v_plate.with_user(self.user)
        data = vehicle.read(['x_eagle_fuel_level', 'x_eagle_fuel_measured', 'x_eagle_doors_open'])[0]
        self.assertEqual(data['x_eagle_fuel_level'], 85)
        self.assertTrue(data['x_eagle_fuel_measured'] and data['x_eagle_doors_open'])
        action = vehicle.action_eagle_engine_readings()
        self.assertEqual(self.env[action['res_model']].with_user(self.user).search_count(action['domain']), 1)

    def test_status_follows_sync(self):
        self.v_plate.x_eagle_asset_id = self.asset_plate
        self.asset_plate.status = 'offline'
        self.assertEqual(self.env['ksw.fleet.vehicle'].search(
            [('x_eagle_status', '=', 'offline'), ('id', '=', self.v_plate.id)]), self.v_plate)

    def test_one_tracker_one_vehicle(self):
        self.v_plate.x_eagle_asset_id = self.asset_plate
        with self.assertRaises(Exception), self.cr.savepoint():
            self.v_vin.x_eagle_asset_id = self.asset_plate
            self.env.flush_all()

    def test_import_creates_linked_own_vehicles_once(self):
        Vehicle = self.env['ksw.fleet.vehicle']
        created = Vehicle._eagle_import_vehicles()
        self.assertIn(self.asset_plate, created.x_eagle_asset_id)
        new = created.filtered(lambda v: v.x_eagle_asset_id == self.asset_plate)
        self.assertEqual(new.name, 'Truck A')
        self.assertEqual(new.x_plate_en, 'QFE7351')
        self.assertTrue(new.x_is_own_fleet, 'Imported cars belong to the company, so Vehicle Allocation lists them.')
        self.assertEqual(new.x_eagle_status, 'moving')
        self.assertNotIn(self.asset_vin, created.x_eagle_asset_id, 'No position: skipped by default.')
        self.assertFalse(Vehicle._eagle_import_vehicles(), 'Running it again creates nothing.')

    def test_import_rights(self):
        with self.assertRaises(UserError):
            self.env['ksw.fleet.vehicle'].with_user(self.user).action_eagle_import_vehicles()
        res = self.env['ksw.fleet.vehicle'].with_user(self.gm).action_eagle_import_vehicles()
        self.assertEqual(res['params']['type'], 'success')

    def test_auto_link_by_fleet_number_skips_disabled(self):
        Asset = self.env['ksw.eagle.asset']
        a_t = Asset.create({'eagle_id': 900010, 'name': 'T9048', 'enabled': True})
        a_off = Asset.create({'eagle_id': 900011, 'name': 'IS9257 - (DISABLED 20-OCT-25)', 'enabled': False})
        Vehicle = self.env['ksw.fleet.vehicle']
        v_t = Vehicle.create({'name': 'T09048', 'vehicle_type': 'trailer', 'x_department_id': self.dept.id})
        v_off = Vehicle.create({'name': 'IS9257', 'vehicle_type': 'isuzu', 'x_department_id': self.dept.id})
        Vehicle._eagle_auto_link()
        self.assertEqual(v_t.x_eagle_asset_id, a_t)
        self.assertFalse(v_off.x_eagle_asset_id, 'A tracker disabled on Eagle is not linked.')
        self.assertFalse(a_off.id in Vehicle._eagle_import_vehicles(only_with_position=False).x_eagle_asset_id.ids)

    def test_link_to_disabled_tracker_is_released(self):
        Asset = self.env['ksw.eagle.asset']
        old = Asset.create({'eagle_id': 900020, 'name': 'IS9313 - Disabled 17/5/26', 'enabled': True})
        Vehicle = self.env['ksw.fleet.vehicle']
        v = Vehicle.create({'name': 'IS9313', 'vehicle_type': 'isuzu', 'x_department_id': self.dept.id})
        Vehicle._eagle_auto_link()
        self.assertEqual(v.x_eagle_asset_id, old)
        old.enabled = False
        new = Asset.create({'eagle_id': 900021, 'name': 'IS9313', 'enabled': True})
        Vehicle._eagle_auto_link()
        self.assertEqual(v.x_eagle_asset_id, new, 'Disabled tracker released, replacement linked.')

    def test_refresh_reuses_a_read_under_a_minute_old(self):
        """Refresh from Eagle reads the whole fleet; pressing it again right away does not."""
        Api = type(self.env['ksw.eagle.api'])
        Asset = self.env['ksw.eagle.asset']
        Asset.search([]).write({'last_sync': fields.Datetime.now()})
        self.startPatcher(patch.object(Api, '_sync_engine', side_effect=EagleApiError('no answer')))
        with patch.object(Api, '_sync_assets') as sync:
            self.v_plate.with_user(self.user).action_eagle_refresh()
        sync.assert_not_called()
        Asset.search([]).write({'last_sync': fields.Datetime.now() - timedelta(minutes=5)})
        with patch.object(Api, '_sync_assets') as sync:
            self.v_plate.with_user(self.user).action_eagle_refresh()
        sync.assert_called_once()

    # -- daily records, the vehicle's day, the odometer ----------------------------
    def test_daily_record_carries_vehicle_and_department(self):
        self.v_plate.sudo().x_eagle_asset_id = self.asset_plate
        stats = day_stats([], [])
        vals = self.env['ksw.eagle.api']._day_vals(self.asset_plate, fields.Date.today(), stats)
        self.assertEqual(vals['vehicle_id'], self.v_plate.id)
        self.assertEqual(vals['department_id'], self.dept.id)

    def test_allocation_user_reads_the_vehicle_day(self):
        self.v_plate.sudo().x_eagle_asset_id = self.asset_plate
        Api = type(self.env['ksw.eagle.api'])
        with patch.object(Api, '_day_screen', return_value={'stats': {}}) as screen:
            self.v_plate.with_user(self.user).get_tracking_day('2026-12-19')
        screen.assert_called_once_with(self.asset_plate.eagle_id, '2026-12-19')
        outsider = self.env['res.users'].with_context(no_reset_password=True).create(
            {'name': 'fe_outsider', 'login': 'fe_outsider_user', 'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(UserError):
            self.v_plate.with_user(outsider).get_tracking_day(False)

    def test_odometer_estimate_adds_tracker_km_to_the_last_reading(self):
        self.v_plate.sudo().x_eagle_asset_id = self.asset_plate
        self.asset_plate.odometer_km = 640000.0          # the tracker's own counter, not the dashboard
        self.v_plate._eagle_anchor_odometer(98000)
        self.assertEqual(self.v_plate.x_odometer_estimate, 98000)
        self.asset_plate.odometer_km = 640350.0          # 350 km driven since
        self.v_plate.invalidate_recordset(['x_odometer_estimate'])
        self.assertEqual(self.v_plate.x_odometer_estimate, 98350)
        self.asset_plate.odometer_km = 10.0               # tracker replaced: no estimate rather than a wrong one
        self.v_plate.invalidate_recordset(['x_odometer_estimate'])
        self.assertEqual(self.v_plate.x_odometer_estimate, 0)

    def test_odometer_tolerance(self):
        self.assertFalse(odometer_off(98400, 98350, 98000), 'within 500 km')
        self.assertTrue(odometer_off(89350, 98350, 98000), 'a typo of a digit')
        self.assertFalse(odometer_off(119000, 120000, 100000), 'within 5% of 20,000 km driven')
        self.assertFalse(odometer_off(98350, 0, 0), 'nothing expected, nothing flagged')

    def test_workshop_reading_is_checked_and_becomes_the_anchor(self):
        self.v_plate.sudo().x_eagle_asset_id = self.asset_plate
        self.asset_plate.odometer_km = 640000.0
        self.v_plate._eagle_anchor_odometer(98000)
        self.asset_plate.odometer_km = 640400.0
        employee = self.env['hr.employee'].create({'name': 'FE Requester'})
        Request = self.env['ksw.workshop.request'].sudo()
        good = Request.create({'description': 'Brakes', 'employee_id': employee.id, 'vehicle_id': self.v_plate.id,
                               'x_imported': True})
        good.write({'odometer_reading': 98390})
        self.assertEqual(good.x_expected_odometer, 98400)
        self.assertEqual(good.x_tracker_odometer, 640400.0)
        self.assertFalse(good.x_odometer_off_tracker)
        self.assertEqual(self.v_plate.x_odometer_anchor, 98390, 'the reading is the new anchor')
        good.write({'odometer_reading': 89390})            # corrected into a typo
        self.assertTrue(good.x_odometer_off_tracker, 'judged against its own expectation, not the anchor it set')

    def test_status_for_reads_at_a_glance(self):
        self.assertEqual(duration_text(self.env, 25 * 60), '25 min')
        self.assertEqual(duration_text(self.env, 2 * 3600 + 10 * 60), '2 h 10 min')
        self.assertEqual(duration_text(self.env, 3 * 86400 + 4 * 3600), '3 d 4 h')
        self.v_plate.sudo().x_eagle_asset_id = self.asset_plate
        self.asset_plate.status_since = fields.Datetime.now() - timedelta(minutes=95)
        self.assertEqual(self.v_plate.x_eagle_status_for, '1 h 35 min')
