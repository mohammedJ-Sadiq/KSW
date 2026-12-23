"""Every water client with its location, and resetting a wrong one (Dec 2026).

A located client refuses every new pin, so before this a wrongly approved
location could not be corrected at all. Guarded: the list holds the priced
clients with the right state, a supervisor (and so an assistant holding the
Supervisor role) resets, a driver cannot, and after a reset the client can be
pinned and approved again.
"""
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_client_pin import TestClientLocationApproval
from .test_water_delivery import HERE


@tagged('post_install', '-at_install')
class TestClientLocationReset(TestClientLocationApproval):

    def _screen(self, user):
        return self.env['res.partner'].with_user(user).search([('x_is_water_client', '=', True)])

    def test_the_screen_lists_priced_clients_with_their_state(self):
        clients = self._screen(self.dispatcher_user)
        self.assertIn(self.customer, clients)
        self.assertEqual(self.customer.x_water_location_state, 'missing')
        self._send(self._pin())
        self.customer.invalidate_recordset()
        self.assertEqual(self.customer.x_water_location_state, 'pending')
        self._request().with_user(self.dispatcher_user).action_approve()
        self.customer.invalidate_recordset()
        self.assertEqual(self.customer.x_water_location_state, 'located')
        located = self.env['res.partner'].with_user(self.dispatcher_user).search(
            [('x_is_water_client', '=', True), ('x_water_location_state', 'in', ['located'])])
        self.assertIn(self.customer, located)
        missing = self.env['res.partner'].with_user(self.dispatcher_user).search(
            [('x_is_water_client', '=', True), ('x_water_location_state', 'in', ['missing'])])
        self.assertNotIn(self.customer, missing)

    def _reset(self, user=None, reason='Pinned at the main gate'):
        wizard_action = self.customer.with_user(user or self.dispatcher_user).action_water_reset_location()
        self.assertEqual(wizard_action['res_model'], 'ksw.water.location.reset.wizard')
        wizard = self.env['ksw.water.location.reset.wizard'].with_user(user or self.dispatcher_user) \
            .with_context(wizard_action['context']).create({'reason': reason})
        wizard.action_confirm()

    def test_a_reset_client_is_pinned_and_approved_again(self):
        self._send(self._pin())
        self._request().with_user(self.dispatcher_user).action_approve()
        self._reset()
        self.assertFalse(self.customer.partner_latitude)
        self.assertEqual(self.customer.x_water_location_state, 'reset')
        self.assertTrue(self.customer.message_ids.filtered(
            lambda m: 'Location reset by' in (m.body or '') and 'Pinned at the main gate' in (m.body or '')))
        [result] = self._send(self._pin(ref='p2'))
        self.assertEqual(result['status'], 'pending')
        self.customer.invalidate_recordset()
        self.assertEqual(self.customer.x_water_location_state, 'pending')
        self._request('p2').with_user(self.dispatcher_user).action_approve()
        self.assertAlmostEqual(self.customer.partner_latitude, HERE[0], places=5)
        self.customer.invalidate_recordset()
        self.assertEqual(self.customer.x_water_location_state, 'located')
        self.assertIn('Approved on', self.customer.x_water_location_last_change)

    def test_the_approved_request_keeps_the_trail(self):
        """Approved on a date, then reset: the request says who reset it, when
        and why, and so does the client's Last Change."""
        self._send(self._pin())
        request = self._request()
        request.with_user(self.dispatcher_user).action_approve()
        self._reset(reason='Tanks are at gate 3')
        self.assertEqual(request.state, 'reset')
        self.assertEqual(request.reviewed_by, self.dispatcher_user, 'who approved it stays')
        self.assertEqual(request.reset_by, self.dispatcher_user)
        self.assertTrue(request.reset_on)
        self.assertEqual(request.reset_reason, 'Tanks are at gate 3')
        self.customer.invalidate_recordset()
        self.assertIn('Reset on', self.customer.x_water_location_last_change)
        self.assertIn('Tanks are at gate 3', self.customer.x_water_location_last_change)
        found = self.env['res.partner'].with_user(self.dispatcher_user).search(
            [('x_is_water_client', '=', True), ('x_water_location_state', 'in', ['reset'])])
        self.assertIn(self.customer, found)

    def test_a_location_without_a_request_gets_one(self):
        self.customer.write({'partner_latitude': HERE[0], 'partner_longitude': HERE[1]})
        self._reset()
        request = self.Request.sudo().search([('partner_id', '=', self.customer.id)])
        self.assertEqual(request.state, 'reset')
        self.assertEqual(request.source, 'office')
        self.assertAlmostEqual(request.latitude, HERE[0], places=5)

    def test_a_reason_is_required(self):
        self._send(self._pin())
        self._request().with_user(self.dispatcher_user).action_approve()
        with self.assertRaisesRegex(UserError, 'why'):
            self.customer.with_user(self.dispatcher_user)._water_reset_location('  ')
        self.assertTrue(self.customer.partner_latitude)

    def test_a_driver_cannot_reset(self):
        self._send(self._pin())
        self._request().with_user(self.dispatcher_user).action_approve()
        with self.assertRaisesRegex(UserError, 'Only a supervisor'):
            self.customer.with_user(self.driver_user).action_water_reset_location()
        with self.assertRaisesRegex(UserError, 'Only a supervisor'):
            self.customer.with_user(self.driver_user)._water_reset_location('x')
        self.assertTrue(self.customer.partner_latitude)

    def test_nothing_to_reset_says_so(self):
        with self.assertRaisesRegex(UserError, 'no location to reset'):
            self.customer.with_user(self.dispatcher_user).action_water_reset_location()

    def test_the_screen_opens_for_a_supervisor(self):
        action = self.env.ref('KSW_water_delivery.action_water_client_locations')
        Partner = self.env['res.partner'].with_user(self.dispatcher_user)
        Partner.get_views([(action.view_id.id, 'list'), (action.search_view_id.id, 'search')])
        Partner.web_search_read(
            [('x_is_water_client', '=', True)],
            {'name': {}, 'x_water_branch_names': {}, 'x_water_location_state': {},
             'date_localization': {}, 'x_water_map_url': {}, 'x_water_location_last_change': {}})
        self.env['ksw.water.location.reset.wizard'].with_user(self.dispatcher_user).get_views(
            [(self.env.ref('KSW_water_delivery.view_water_location_reset_wizard_form').id, 'form')])

    def test_an_address_write_keeps_an_approved_location(self):
        """base_geolocalize zeroes coordinates on any address write; the BAS
        partner import writes the street on every client (KSWCO 12973)."""
        self._send(self._pin())
        self._request().with_user(self.dispatcher_user).action_approve()
        self.customer.write({'street': 'From BAS', 'country_id': self.env.ref('base.sa').id})
        self.assertAlmostEqual(self.customer.partner_latitude, HERE[0], places=5)
        other = self.env['res.partner'].create({
            'name': 'Geo Only', 'partner_latitude': 26.0, 'partner_longitude': 50.0})
        other.write({'street': 'Moved'})
        self.assertFalse(other.partner_latitude, 'without an approved request, stock behaviour')
