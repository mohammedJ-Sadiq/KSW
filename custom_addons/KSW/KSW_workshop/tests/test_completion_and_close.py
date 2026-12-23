from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCompletionAndClose(TransactionCase):
    """Workshop revision (Dec 2026): Complete asks for the minimum repair
    report; "Close: No Work Needed" replaces the misuse of Return; returned
    requests close themselves; the manager's work is on Home."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.nabiya = cls.env.ref('KSW_workshop.workshop_nabiya')
        cls.tabuk = cls.env.ref('KSW_workshop.workshop_tabuk')
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, groups, workshops=()):
            user = Users.create({'name': login, 'login': login, 'email': f'{login}@close.test',
                                 'group_ids': [(6, 0, [cls.env.ref(g).id for g in groups])],
                                 'x_workshop_ids': [(6, 0, [w.id for w in workshops])]})
            cls.env['hr.employee'].create({'name': login, 'user_id': user.id})
            return user

        cls.requester = _user('cl_req', ('KSW_workshop.group_workshop_requester',))
        cls.manager = _user('cl_mgr', ('KSW_workshop.group_workshop_manager',), [cls.nabiya])
        cls.manager_tabuk = _user('cl_mgr_t', ('KSW_workshop.group_workshop_manager',), [cls.tabuk])
        cls.external = cls.env.ref('KSW_workshop.technician_external_service_location')
        cls.vehicle = cls.env['ksw.fleet.vehicle'].create({
            'name': 'CLOSE-1', 'vehicle_type': 'isuzu', 'driver_id': cls.requester.employee_id.id,
            'client_id': cls.env.company.partner_id.id})

    def _request(self, description='Brakes squeak'):
        return self.env['ksw.workshop.request'].with_user(self.requester).create({
            'vehicle_type': 'isuzu', 'vehicle_id': self.vehicle.id,
            'driver_id': self.requester.employee_id.id, 'description': description})

    # Completion -------------------------------------------------------------
    def test_complete_needs_the_minimum_report(self):
        request = self._request()
        request.with_user(self.manager).action_start()
        self.assertIn('labour line', request.x_completion_missing)
        with self.assertRaises(UserError):
            request.with_user(self.manager).action_complete()
        request.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Pads replaced', 'technician_id': self.external.id})],
            'odometer_reading': 120000})
        self.assertFalse(request.x_completion_missing)
        request.with_user(self.manager).action_complete()
        self.assertEqual(request.state, 'completed')
        self.assertTrue(request.exit_datetime, 'the exit time defaults to the completion')

    def test_odometer_cannot_go_below_the_last_visit(self):
        first = self._request()
        first.with_user(self.manager).action_start()
        first.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Oil', 'technician_id': self.external.id})],
            'odometer_reading': 150000})
        first.with_user(self.manager).action_complete()
        second = self._request('Tyres')
        second.with_user(self.manager).action_start()
        second.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Tyres', 'technician_id': self.external.id})],
            'odometer_reading': 140000})
        self.assertIn(first.name, second.x_completion_missing)
        with self.assertRaises(UserError):
            second.with_user(self.manager).action_complete()

    def test_odometer_restarted_after_999999(self):
        first = self._request()
        first.with_user(self.manager).action_start()
        first.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Oil', 'technician_id': self.external.id})],
            'odometer_reading': 964833})
        first.with_user(self.manager).action_complete()
        second = self._request('Brakes')
        second.with_user(self.manager).action_start()
        second.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Brakes', 'technician_id': self.external.id})],
            'odometer_reading': 201565})
        self.assertTrue(second.x_odometer_below_last, 'the Odometer Restarted tick is offered')
        self.assertIn(first.name, second.x_completion_missing)
        second.with_user(self.manager).write({'x_odometer_restarted': True})
        self.assertFalse(second.x_completion_missing)
        second.with_user(self.manager).action_complete()
        self.assertEqual(second.state, 'completed')
        # The restarted reading is the next visit's baseline.
        third = self._request('Tyres')
        third.with_user(self.manager).action_start()
        third.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Tyres', 'technician_id': self.external.id})],
            'odometer_reading': 150000})
        self.assertIn(second.name, third.x_completion_missing)

    def test_odometer_restart_needs_a_six_digit_last_reading(self):
        first = self._request()
        first.with_user(self.manager).action_start()
        first.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Oil', 'technician_id': self.external.id})],
            'odometer_reading': 8227718})
        first.with_user(self.manager).action_complete()
        second = self._request('Tyres')
        second.with_user(self.manager).action_start()
        second.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Tyres', 'technician_id': self.external.id})],
            'odometer_reading': 840725, 'x_odometer_restarted': True})
        self.assertFalse(second.x_odometer_below_last)
        self.assertIn(first.name, second.x_completion_missing)

    def test_tedder_completes_without_an_odometer(self):
        tedder = self.env['ksw.fleet.vehicle'].create({
            'name': 'CLOSE-T', 'vehicle_type': 'tank', 'driver_id': self.requester.employee_id.id,
            'client_id': self.env.company.partner_id.id})
        # A tedder is booked by whoever has the trailer pulling it.
        tedder._ksw_couple(self.env['ksw.fleet.vehicle'].create({
            'name': 'CLOSE-H', 'vehicle_type': 'trailer', 'driver_id': self.requester.employee_id.id,
            'client_id': self.env.company.partner_id.id}))
        request = self.env['ksw.workshop.request'].with_user(self.requester).create({
            'vehicle_type': 'tank', 'vehicle_id': tedder.id,
            'driver_id': self.requester.employee_id.id, 'description': 'Valve leaks'})
        request.with_user(self.manager).action_start()
        request.with_user(self.manager).write({
            'labor_line_ids': [(0, 0, {'description': 'Valve seal', 'technician_id': self.external.id})]})
        self.assertFalse(request.x_completion_missing)
        request.with_user(self.manager).action_complete()
        self.assertEqual(request.state, 'completed')

    # Close: No Work Needed ----------------------------------------------------
    def test_manager_closes_a_request_that_needs_no_work(self):
        request = self._request()
        with self.assertRaises(UserError):
            request.with_user(self.requester).action_close_no_work('duplicate')
        request.with_user(self.manager).action_close_no_work('duplicate', 'Same as the one raised this morning')
        self.assertEqual((request.state, request.x_close_reason), ('rejected', 'duplicate'))
        self.assertTrue(request.completion_date)
        with self.assertRaises(UserError):
            request.with_user(self.manager).action_close_no_work('other')

    def test_requester_withdraws_a_returned_request(self):
        request = self._request()
        request.with_user(self.manager).action_return('Which tyre?')
        self.assertTrue(request.x_returned_date)
        request.with_user(self.requester).action_withdraw()
        self.assertEqual((request.state, request.x_close_reason), ('rejected', 'withdrawn'))

    def test_returned_request_closes_itself_after_14_days(self):
        request = self._request()
        request.with_user(self.manager).action_return('Which tyre?')
        request.sudo().x_returned_date = fields.Datetime.now() - timedelta(days=15)
        fresh = self._request('Lights')
        fresh.with_user(self.manager).action_return('Which light?')
        self.env['ksw.workshop.request']._cron_close_stale_returned()
        self.assertEqual((request.state, request.x_close_reason), ('rejected', 'not_resubmitted'))
        self.assertEqual(fresh.state, 'returned')

    # Home ----------------------------------------------------------------------
    def test_manager_and_requester_see_their_step_and_stop_seeing_it(self):
        Request = self.env['ksw.workshop.request']
        request = self._request()
        pending = [('x_is_pending_my_action', '=', True)]
        self.assertIn(request, Request.with_user(self.manager).search(pending), 'new: triage')
        self.assertNotIn(request, Request.with_user(self.manager_tabuk).search(pending), 'another workshop')
        self.assertNotIn(request, Request.with_user(self.requester).search(pending))
        request.with_user(self.manager).action_return('Which tyre?')
        self.assertIn(request, Request.with_user(self.requester).search(pending), 'returned: the requester')
        self.assertNotIn(request, Request.with_user(self.manager).search(pending))
        request.with_user(self.requester).action_resubmit()
        request.with_user(self.manager).action_start()
        self.assertIn(request, Request.with_user(self.manager).search(pending), 'in progress: complete')
        request.with_user(self.manager).action_close_no_work('no_fault')
        self.assertNotIn(request, Request.with_user(self.manager).search(pending))

    # Same vehicle -----------------------------------------------------------
    def test_a_second_request_for_the_same_vehicle_is_flagged(self):
        first = self._request()
        second = self._request('Brakes again')
        self.assertIn(first.name, second.x_duplicate_note)
        first.with_user(self.manager).action_close_no_work('duplicate')
        second.invalidate_recordset()
        self.assertFalse(second.x_duplicate_note, 'a closed request is not a duplicate source')

    def test_a_completed_request_is_not_an_open_one(self):
        """KSWCO 2026-12-22: the Tabuk manager recorded three past visits of
        T177 in one evening; each one he completed was then reported to him as
        an open request to add to (WS20280, WS20283, WS20294)."""
        first = self._request()
        draft = self.env['ksw.workshop.request'].with_user(self.manager).new({'vehicle_id': self.vehicle.id})
        self.assertIn(first.name, draft._onchange_vehicle_same_requests()['warning']['message'])
        first.sudo().write({'state': 'completed', 'completion_date': fields.Datetime.now()})
        self.assertFalse(draft._onchange_vehicle_same_requests(), 'nothing can be added to a completed request')
        self.assertFalse(self._request('Tyres').x_duplicate_note)
