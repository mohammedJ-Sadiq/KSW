from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.KSW_fleet_allocation_eagle.models.ksw_fleet_vehicle import match_key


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
