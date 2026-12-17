"""The IT asset register, run as the real roles.

The first half is the Sep 2026 suite (deleted by commit 2b2834bc8 on 15 Sep
2026 together with the warranty fixes it guarded), ported to today's code.
The second half is the Dec 2026 uplift: repair while assigned, the end of
an asset, useful life, the custody check and leaving holders.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

AGENT = 'KSW_helpdesk.group_helpdesk_agent'
PENDING = [('x_is_pending_my_action', '=', True)]


@tagged('post_install', '-at_install')
class TestItAssets(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        mk = lambda login, groups='base.group_user': new_test_user(  # noqa: E731
            env, login=login, groups=groups, email='%s@example.com' % login, password=login + '_pass_2026')
        cls.agent = mk('ia_agent', 'base.group_user,' + AGENT)
        cls.agent2 = mk('ia_agent2', 'base.group_user,' + AGENT)
        cls.u_emp = mk('ia_emp')
        cls.u_other = mk('ia_other')
        Emp = env['hr.employee'].sudo()
        cls.dept = env['hr.department'].sudo().create({'name': 'Ia Dept'})
        cls.emp = Emp.create({'name': 'Ia Holder', 'user_id': cls.u_emp.id, 'department_id': cls.dept.id})
        cls.other = Emp.create({'name': 'Ia Other', 'user_id': cls.u_other.id})
        cls.category = env['it.asset.category'].sudo().create({'name': 'Ia Laptops', 'x_useful_life_years': 4})
        cls.Asset = env['it.asset'].with_user(cls.agent)

    def _new_asset(self, **vals):
        return self.Asset.create(dict({'name': 'Ia Laptop', 'category_id': self.category.id}, **vals))

    def _assign(self, asset, employee):
        self.env['it.asset.assignment'].with_user(self.agent).create(
            {'asset_id': asset.id, 'employee_id': employee.id})
        return asset

    def _return(self, asset, **vals):
        self.env['it.asset.return.wizard'].with_user(self.agent).create(
            dict({'asset_id': asset.id}, **vals)).action_confirm()
        return asset

    def _repair(self, asset, **vals):
        return self.env['it.asset.maintenance'].with_user(self.agent).create(
            dict({'asset_id': asset.id, 'issue': 'Screen flickers'}, **vals))

    def _end(self, asset, mode, method, reason='Because'):
        field = 'lost_method' if mode == 'lost' else 'method'
        self.env['it.asset.end.wizard'].with_user(self.agent).create(
            {'asset_id': asset.id, 'mode': mode, field: method, 'reason': reason}).action_confirm()

    # ------------------------------------------------------------------ identification
    def test_asset_tag_comes_from_the_sequence(self):
        asset = self._new_asset()
        self.assertNotEqual(asset.asset_tag, 'New')
        self.assertEqual(asset.display_name, f'[{asset.asset_tag}] {asset.name}')

    def test_asset_found_by_serial_number(self):
        asset = self._new_asset(serial_number='SN-IA-FIND-ME')
        self.assertIn(asset.id, [i[0] for i in self.env['it.asset'].name_search('SN-IA-FIND-ME')])

    def test_category_asset_count(self):
        self._new_asset()
        self._new_asset(name='Second')
        self.category.invalidate_recordset()
        self.assertEqual(self.category.asset_count, 2)

    # ------------------------------------------------------------------ custody
    def test_assign_and_return(self):
        asset = self._assign(self._new_asset(), self.emp)
        self.assertEqual((asset.state, asset.employee_id, asset.department_id), ('assigned', self.emp, self.dept))
        self.assertEqual(asset.assignment_ids.x_department_id, self.dept)
        with self.assertRaises(UserError):
            self._assign(asset, self.other)
        with self.assertRaises(UserError):
            asset.action_open_assign_wizard()
        self._return(asset, condition_in='fair')
        self.assertEqual((asset.state, asset.employee_id.id), ('available', False))
        self.assertEqual((asset.assignment_ids.state, asset.assignment_ids.condition_in), ('returned', 'fair'))
        with self.assertRaises(UserError):
            self._return(asset)

    def test_custody_history_survives_a_second_assignment(self):
        asset = self._new_asset()
        self._assign(asset, self.emp)
        self._return(asset)
        self._assign(asset, self.other)
        self.assertEqual(asset.assignment_count, 2)
        self.assertEqual(len(asset.assignment_ids.filtered(lambda a: a.state == 'active')), 1)

    def test_a_ticket_can_point_at_the_holders_asset(self):
        asset = self._assign(self._new_asset(), self.emp)
        ticket = self.env['helpdesk.ticket'].with_user(self.u_emp).create({
            'name': 'Broken', 'description': '<p>x</p>', 'employee_id': self.emp.id, 'asset_id': asset.id,
            'category_id': self.env.ref('KSW_helpdesk.ticket_category_hardware').id})
        self.assertEqual(ticket.asset_id, asset)

    # ------------------------------------------------------------------ repair
    def test_an_assigned_asset_goes_to_repair_and_comes_back_to_its_holder(self):
        asset = self._assign(self._new_asset(), self.emp)
        repair = self._repair(asset, expected_date=fields.Date.today() + timedelta(days=3))
        self.assertEqual((asset.state, asset.employee_id, repair.employee_id), ('maintenance', self.emp, self.emp))
        with self.assertRaises(UserError):
            self._repair(asset)
        asset.with_user(self.agent).action_return_from_maintenance()
        self.assertEqual((asset.state, asset.employee_id, repair.state), ('assigned', self.emp, 'done'))
        self.assertTrue(repair.date_end)

    def test_finishing_the_repair_record_brings_the_asset_back(self):
        asset = self._new_asset()
        repair = self._repair(asset)
        repair.with_user(self.agent).action_done()
        self.assertEqual(asset.state, 'available')
        with self.assertRaises(UserError):
            asset.with_user(self.agent).action_return_from_maintenance()

    def test_a_holder_hands_back_an_asset_in_repair(self):
        asset = self._assign(self._new_asset(), self.emp)
        repair = self._repair(asset)
        self._return(asset)
        self.assertEqual((asset.state, asset.employee_id.id), ('maintenance', False))
        repair.with_user(self.agent).action_done()
        self.assertEqual(asset.state, 'available', 'back to the store, not to the person who left')

    def test_a_vendor_hand_over_sends_the_asset_and_resolving_brings_it_back(self):
        asset = self._assign(self._new_asset(), self.emp)
        ticket = self.env['helpdesk.ticket'].with_user(self.u_emp).create({
            'name': 'Broken', 'description': '<p>x</p>', 'employee_id': self.emp.id, 'asset_id': asset.id,
            'category_id': self.env.ref('KSW_helpdesk.ticket_category_hardware').id})
        ticket.with_user(self.agent).action_take()
        vendor = self.env['res.partner'].sudo().create({'name': 'Ia Vendor'})
        self.env['helpdesk.ticket.handover.wizard'].with_user(self.agent).create({
            'ticket_id': ticket.id, 'mode': 'vendor', 'vendor_id': vendor.id, 'note': 'Fix it',
            'expected_date': fields.Date.today() + timedelta(days=2)}).action_hand_over()
        repair = asset.maintenance_ids
        self.assertEqual((asset.state, repair.ticket_id, repair.vendor_id), ('maintenance', ticket, vendor))
        ticket.with_user(self.agent).action_take_back()
        ticket.with_user(self.agent)._do_resolve('<p>Replaced the screen.</p>')
        self.assertEqual((asset.state, asset.employee_id, repair.state), ('assigned', self.emp, 'done'))

    def test_a_late_repair_waits_for_the_it_team(self):
        asset = self._new_asset()
        repair = self._repair(asset, expected_date=fields.Date.today() + timedelta(days=1))
        self.assertNotIn(asset, self.Asset.search(PENDING))
        repair.sudo().write({'expected_date': fields.Date.today() - timedelta(days=1)})
        self.assertIn(asset, self.Asset.search(PENDING))
        self.assertIn(asset, self.env['it.asset'].with_user(self.agent2).search(PENDING))

    # ------------------------------------------------------------------ end of life
    def test_lost_closes_the_assignment_and_keeps_who_held_it(self):
        asset = self._assign(self._new_asset(), self.emp)
        with self.assertRaises(UserError):
            self._end(asset, 'lost', 'stolen', '   ')
        self._end(asset, 'lost', 'stolen', 'Taken from the car')
        self.assertEqual((asset.state, asset.employee_id.id, asset.x_lost_employee_id), ('lost', False, self.emp))
        self.assertEqual(asset.x_end_method, 'stolen')
        self.assertEqual(asset.assignment_ids.state, 'returned')
        self._end(asset, 'retire', 'other', 'Written off')
        self.assertEqual((asset.state, asset.active, asset.x_end_method), ('retired', False, 'stolen'))

    def test_retire_records_the_disposal_and_reactivate_clears_it(self):
        asset = self._new_asset()
        self._end(asset, 'retire', 'donated', 'Given to the school')
        self.assertEqual((asset.state, asset.x_end_method), ('retired', 'donated'))
        asset.with_user(self.agent).action_reactivate()
        self.assertEqual((asset.state, asset.active, asset.x_end_method), ('available', True, False))

    def test_an_assigned_asset_cannot_be_retired(self):
        asset = self._assign(self._new_asset(), self.emp)
        with self.assertRaises(UserError):
            self._end(asset, 'retire', 'scrapped')

    def test_only_it_ends_an_asset(self):
        asset = self._assign(self._new_asset(), self.emp)
        with self.assertRaises(UserError):
            asset.with_user(self.u_emp)._do_lost('lost', 'x')

    # ------------------------------------------------------------------ warranty (fixes lost on 15 Sep 2026)
    def _warranty_assets(self):
        today = fields.Date.today()
        return {
            'none': self._new_asset(name='No warranty'),
            'expired': self._new_asset(name='Expired', warranty_expiry_date=today - timedelta(days=1)),
            'expiring': self._new_asset(name='Expiring', warranty_expiry_date=today + timedelta(days=10)),
            'valid': self._new_asset(name='Valid', warranty_expiry_date=today + timedelta(days=365)),
        }

    def test_warranty_status_compute_and_search(self):
        assets = self._warranty_assets()
        ids = [a.id for a in assets.values()]
        for status, asset in assets.items():
            self.assertEqual(asset.warranty_status, status)
            self.assertEqual(self.env['it.asset'].search([('id', 'in', ids), ('warranty_status', '=', status)]),
                             asset, status)
        found = self.env['it.asset'].search([('id', 'in', ids), ('warranty_status', '!=', 'valid')])
        self.assertNotIn(assets['valid'], found)
        self.assertIn(assets['expired'], found)
        self.assertEqual(self.env['it.asset'].search([('id', 'in', ids),
                                                      ('warranty_status', 'in', ['expired', 'expiring'])]),
                         assets['expired'] | assets['expiring'])
        self.assertFalse(self.env['it.asset'].search([('id', 'in', ids), ('warranty_status', '=', 'nonsense')]))
        self.assertIs(self.env['it.asset']._search_warranty_status('like', 'valid'), NotImplemented)

    def test_warranty_cron_reminds_the_it_team_and_skips_archived(self):
        due = self._new_asset(name='Due', warranty_expiry_date=fields.Date.today() + timedelta(days=30))
        retired = self._new_asset(name='Retired', warranty_expiry_date=fields.Date.today() + timedelta(days=30))
        self._end(retired, 'retire', 'scrapped')
        self.env['it.asset']._cron_warranty_expiry_reminder()
        todo = self.env['mail.activity'].search([('res_model', '=', 'it.asset'), ('res_id', '=', due.id)])
        self.assertIn(self.agent, todo.user_id)
        self.assertIn(self.agent2, todo.user_id)
        self.assertNotIn(self.u_emp, todo.user_id)
        self.assertFalse(self.env['mail.activity'].search([('res_model', '=', 'it.asset'),
                                                           ('res_id', '=', retired.id)]))

    # ------------------------------------------------------------------ useful life
    def test_replacement_date_follows_the_category(self):
        asset = self._new_asset(purchase_date=fields.Date.today() - timedelta(days=5 * 365))
        self.assertEqual(asset.x_replace_on, asset.purchase_date.replace(year=asset.purchase_date.year + 4))
        self.assertGreater(asset.x_age_years, 4.9)
        self.assertIn(asset, self.env['it.asset'].search([('x_replace_on', '<=', fields.Date.today())]))

    # ------------------------------------------------------------------ custody check
    def test_custody_check_falls_due_a_year_after_assignment_and_the_holder_confirms(self):
        asset = self._assign(self._new_asset(), self.emp)
        self.assertEqual(asset.x_next_verification, fields.Date.today() + timedelta(days=365))
        self.assertNotIn(asset, self.env['it.asset'].with_user(self.u_emp).search(PENDING), 'not due the day it ships')
        asset.assignment_ids.sudo().write({'date_assigned': fields.Date.today() - timedelta(days=400)})
        self.env.flush_all()
        self.env.cr.execute("UPDATE it_asset SET create_date = now() - interval '400 days' WHERE id = %s",
                            (asset.id,))
        asset.invalidate_recordset(['create_date'])
        self.env.add_to_compute(asset._fields['x_next_verification'], asset)
        asset.flush_recordset()
        self.assertIn(asset, self.env['it.asset'].with_user(self.u_emp).search(PENDING))
        with self.assertRaises(AccessError):
            asset.with_user(self.u_other).action_confirm_custody()
        asset.with_user(self.u_emp).action_confirm_custody()
        self.assertEqual((asset.x_last_verified, asset.x_verified_how), (fields.Date.today(), 'holder'))
        self.assertNotIn(asset, self.env['it.asset'].with_user(self.u_emp).search(PENDING))

    # ------------------------------------------------------------------ leaving holders
    def test_assets_of_a_leaving_holder_wait_for_the_it_team(self):
        asset = self._assign(self._new_asset(), self.emp)
        self.assertNotIn(asset, self.Asset.search(PENDING))
        self.emp.sudo().write({'active': False})
        self.assertTrue(asset.x_holder_leaving)
        self.assertIn(asset, self.Asset.search(PENDING))
        self.assertIn(asset, self.Asset.search([('x_holder_leaving', '=', True)]))
        self._return(asset)
        self.assertNotIn(asset, self.Asset.search(PENDING), 'collected: nothing left to do')

    def test_my_assets_report_a_problem_opens_a_ticket_about_it(self):
        asset = self._assign(self._new_asset(), self.emp)
        action = asset.with_user(self.u_emp).action_report_problem()
        self.assertEqual(action['context']['default_asset_id'], asset.id)
        self.assertEqual(action['context']['default_employee_id'], self.emp.id)
