from datetime import date, timedelta

from odoo.exceptions import RedirectWarning, UserError, ValidationError
from odoo.tools.safe_eval import safe_eval
from odoo.tests import TransactionCase, tagged

def _register_papers(env, vehicle):
    """A company vehicle's handover papers, valid (the register as HR keeps it)."""
    for doc_type, _status in vehicle._ksw_handover_gaps().get(vehicle.id, []):
        env['ksw.document'].create({
            'type_id': doc_type.id, 'applies_to': 'vehicle', 'vehicle_id': vehicle.id,
            'number': 'P-%s-%s' % (vehicle.id, doc_type.id),
            'expiry_date': date.today() + timedelta(days=365)}).action_confirm()


@tagged('post_install', '-at_install')
class TestVehicleCustody(TransactionCase):
    """The vehicle handover form for its three kinds (hand in, receive,
    driver change), one sequence: Supervisor → Workshop confirms the
    handover → [Vehicle Inspection Form: workshop, then Accounting] → Done."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Department = cls.env['hr.department']
        cls.dept_a = Department.create({'name': 'VC Alpha', 'x_fleet_holder': True})
        cls.dept_b = Department.create({'name': 'VC Bravo', 'x_fleet_holder': True})
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, group, departments=()):
            user = Users.create({'name': login, 'login': login, 'email': f'{login}@vc.test',
                                 'group_ids': [(6, 0, [cls.env.ref(group).id])],
                                 'x_fleet_department_ids': [(6, 0, [d.id for d in departments])]})
            cls.env['hr.employee'].create({'name': login, 'user_id': user.id})
            return user

        cls.user_a = _user('vc_user_a', 'KSW_fleet_allocation.group_fleet_allocation_user', [cls.dept_a])
        cls.user_b = _user('vc_user_b', 'KSW_fleet_allocation.group_fleet_allocation_user', [cls.dept_b])
        cls.gm = _user('vc_gm', 'KSW_fleet_allocation.group_fleet_allocation_gm')
        cls.hr = _user('vc_hr', 'KSW_vehicle_custody.group_custody_hr')
        cls.accounting = _user('vc_acc', 'KSW_vehicle_custody.group_custody_accounting')
        cls.workshop = _user('vc_ws', 'KSW_workshop.group_workshop_manager')
        Employee = cls.env['hr.employee']
        cls.ahmed = Employee.create({'name': 'VC Ahmed', 'identification_id': '2400000001',
                                     'mobile_phone': '0500000001', 'department_id': cls.dept_a.id})
        cls.khalid = Employee.create({'name': 'VC Khalid', 'identification_id': '2400000002',
                                      'department_id': cls.dept_a.id})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({'name': 'VC-IS1', 'vehicle_type': 'isuzu',
                                                         'x_department_id': cls.dept_a.id})
        cls.truck._ksw_set_custodian(cls.ahmed)
        _register_papers(cls.env, cls.truck)
        cls.bravo_driver = Employee.create({'name': 'VC Bravo Driver', 'identification_id': '2400000003',
                                            'department_id': cls.dept_b.id})
        cls.trailer_driver = Employee.create({'name': 'VC Trailer Driver', 'department_id': cls.dept_a.id})
        for employee in (cls.khalid, cls.bravo_driver):
            cls._licence(employee)
        # TAMM's own module (when installed and switched on) ticks TAMM by itself.
        cls.env['ir.config_parameter'].sudo().set_param('ksw_tamm.enabled', 'False')

    @classmethod
    def _licence(cls, employee, licence_class='نقل ثقيل', expiry=None):
        doc = cls.env['ksw.document'].create({
            'type_id': cls.env.ref('KSW_documents.type_driving_licence').id, 'applies_to': 'employee',
            'employee_id': employee.id, 'number': f'L{employee.id}', 'license_class': licence_class,
            'expiry_date': expiry or date.today() + timedelta(days=365)})
        doc.action_confirm()
        return doc

    # helpers ----------------------------------------------------------
    def _release(self, decision, need=None, **vals):
        """Supervisor releases the truck; the GM decides at once (no HR step
        on an intent). A transfer goes to an open request of Bravo."""
        request = self.env['ksw.fleet.request'].with_user(self.user_a).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'Contract ended',
            'release_line_ids': [(0, 0, {'vehicle_id': self.truck.id, 'note': 'Not needed'})]})
        request.action_submit()
        self.assertEqual(request.state, 'submitted')
        self.assertFalse(request.sudo().x_custody_request_ids)  # nothing before the decision
        if decision == 'transfer':
            addition = self.env['ksw.fleet.request'].with_user(self.user_b).create({
                'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'More work',
                'addition_line_ids': [(0, 0, {'vehicle_type': 'isuzu', 'quantity': 1, 'need': need or 'vehicle'})]})
            addition.action_submit()
            vals['addition_line_id'] = addition.addition_line_ids.id
        self.env['ksw.fleet.release.decision.wizard'].with_user(self.gm).create(dict(
            {'release_line_ids': [(6, 0, request.release_line_ids.ids)], 'decision': decision}, **vals)
        ).action_confirm()
        return request, request.sudo().x_custody_request_ids

    def _inspect(self, inspection, values=None):
        """The workshop records its findings, Accounting its values."""
        for line in inspection.line_ids:
            if line.line_type == 'tank':
                line.with_user(self.workshop).tank_state = 'sound'
            elif line.line_type == 'text' and not line.text_value:
                line.with_user(self.workshop).text_value = 'OK'
        inspection.with_user(self.workshop).action_send_to_accounting()
        for line in inspection.line_ids:
            vals = {'value': (values or {}).get(line.name, 0.0)}
            if line.line_type == 'accounting':
                vals['last_change_date'] = date.today() - timedelta(days=90)
            line.with_user(self.accounting).write(vals)
        inspection.with_user(self.accounting).action_confirm_values()

    def _complete(self, form, workshop_user=None):
        """An Isuzu (or misuse) is inspected and valued first; then the
        workshop confirms the handover, which finishes the form."""
        user = workshop_user or self.workshop
        if form.x_needs_inspection:
            form.with_user(user).action_start_inspection()
            self._inspect(form.inspection_id)
        form.with_user(user).action_confirm_handover()
        self.assertEqual(form.state, 'done')
        return form

    def _trailer(self, custodian):
        trailer = self.env['ksw.fleet.vehicle'].create({'name': 'VC-T1', 'vehicle_type': 'trailer',
                                                        'x_department_id': self.dept_a.id})
        trailer._ksw_set_custodian(custodian)
        _register_papers(self.env, trailer)
        return trailer

    # Flow 1: hand in an Isuzu: workshop handover, inspection, Accounting --
    def test_hand_in_isuzu_inspection_then_accounting(self):
        request, form = self._release('holding')
        self.assertEqual((form.kind, form.state, form.x_waiting_on), ('hand_in', 'workshop', 'workshop'))
        self.assertEqual((form.previous_name, form.previous_iqama, form.previous_phone),
                         ('VC Ahmed', '2400000001', '0500000001'))
        self.assertEqual(form.supervisor_id, self.user_a.employee_id)
        self.assertEqual(form.workshop_request_id, self.truck.x_checkup_request_id)
        pending = [('x_is_pending_my_action', '=', True)]
        Form, Inspection = self.env['ksw.vehicle.custody.request'], self.env['ksw.vehicle.inspection']
        # HR has no step on a handover any more.
        self.assertNotIn(form, Form.with_user(self.hr).search(pending))
        self.assertIn(form, Form.with_user(self.workshop).search(pending))
        checkup = form.workshop_request_id.sudo()
        with self.assertRaisesRegex(UserError, 'Confirm the handover first'):
            checkup.with_user(self.workshop).action_complete()
        with self.assertRaises(UserError):  # the workshop's button, nobody else's
            form.with_user(self.hr).action_start_inspection()
        self.assertFalse(form.document_ids)  # vehicle documents are electronic: nothing to tick
        with self.assertRaisesRegex(UserError, 'Inspect VC-IS1 first'):
            form.with_user(self.workshop).action_confirm_handover()  # an Isuzu is inspected first
        form.with_user(self.workshop).action_start_inspection()
        inspection = form.inspection_id
        self.assertEqual((form.state, inspection.kind, inspection.state), ('inspection', 'checklist', 'workshop'))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertNotIn(form, Form.with_user(self.workshop).search(pending))
        self.assertIn(inspection, Inspection.with_user(self.workshop).search(pending))
        self.assertNotIn(inspection, Inspection.with_user(self.accounting).search(pending))
        self.assertEqual(inspection.line_ids.mapped('line_type'), ['percent'] * 6 + ['tank', 'accounting',
                                                                                         'accounting', 'text'])
        checkup.with_user(self.workshop).action_start()
        with self.assertRaisesRegex(UserError, 'Confirm the handover first'):
            checkup.with_user(self.workshop).action_complete()  # not before the handover
        clutch, tank = inspection.line_ids[0], inspection.line_ids[6]
        clutch.with_user(self.workshop).percent = 20
        clutch.with_user(self.workshop).value = 120  # the workshop may propose a value
        with self.assertRaisesRegex(UserError, 'entered by Accounting'):
            inspection.line_ids[7].with_user(self.workshop).last_change_date = date.today()
        with self.assertRaisesRegex(ValidationError, 'Water tank'):
            inspection.with_user(self.workshop).action_send_to_accounting()  # tank condition missing
        tank.with_user(self.workshop).tank_state = 'leak'
        inspection.line_ids[9].with_user(self.workshop).text_value = 'Bent'
        inspection.with_user(self.workshop).action_send_to_accounting()
        self.assertEqual(form.x_waiting_on, 'accounting')
        self.assertIn(inspection, Inspection.with_user(self.accounting).search(pending))
        with self.assertRaisesRegex(UserError, 'recorded by the workshop'):
            clutch.with_user(self.accounting).percent = 50
        clutch.with_user(self.accounting).value = 150
        with self.assertRaisesRegex(ValidationError, 'last change'):
            inspection.with_user(self.accounting).action_confirm_values()
        for line in inspection.line_ids.filtered(lambda l: l.line_type == 'accounting'):
            line.with_user(self.accounting).last_change_date = date.today() - timedelta(days=200)
        inspection.with_user(self.accounting).action_confirm_values()
        # Valued: back to the workshop, which now hands the vehicle over.
        self.assertEqual((inspection.state, form.state, form.x_waiting_on), ('done', 'workshop', 'handover'))
        self.assertIn(form, Form.with_user(self.workshop).search(pending))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        with self.assertRaises(UserError):  # done is locked
            clutch.with_user(self.accounting).value = 10
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual((form.state, form.inspection_total), ('done', 150))
        self.assertFalse(self.truck.x_custodian_id)  # handed in: nobody's
        checkup.with_user(self.workshop).action_complete()  # the vehicle may leave the workshop now
        # HR updates logisti.sa and TAMM: its only part, on Home.
        self.assertEqual(form.x_waiting_on, 'gov_update')
        self.assertIn(form, Form.with_user(self.hr).search(pending))
        self.assertTrue(form.activity_ids.filtered(lambda a: a.user_id == self.hr))
        with self.assertRaises(UserError):
            form.with_user(self.workshop).action_gov_tamm()
        form.with_user(self.hr).action_gov_logisti()
        self.assertIn(form, Form.with_user(self.hr).search(pending))  # TAMM still to do
        form.with_user(self.hr).action_gov_tamm()
        self.assertNotIn(form, Form.with_user(self.hr).search(pending))
        self.assertEqual((form.x_waiting_on, form.tamm_by_id), ('done', self.hr))
        self.assertFalse(form.activity_ids.filtered(lambda a: a.user_id == self.hr))
        # Every handover list opens on "Waiting for Me" (the Home rule).
        for xmlid in ('action_ksw_vehicle_custody', 'action_ksw_vehicle_custody_workshop',
                      'action_ksw_vehicle_custody_driver_change', 'action_ksw_vehicle_inspection'):
            context = safe_eval(self.env.ref('KSW_vehicle_custody.' + xmlid).context)
            self.assertTrue(context.get('search_default_filter_mine'), xmlid)
        # HR's period report lists it, with the government updates.
        wizard = self.env['ksw.vehicle.handover.report.wizard'].with_user(self.hr).create(
            {'date_from': date.today(), 'date_to': date.today()})
        self.assertIn(form, wizard._forms())
        self.assertIn(form, Form.with_user(self.hr).search(wizard.action_view()['domain']))
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.action_report_vehicle_handover_period', wizard.ids)[0].decode()
        self.assertIn(form.name, html)
        wizard.only_not_updated = True
        self.assertNotIn(form, wizard._forms())  # both updated

    # Any other vehicle: done at the workshop, unless misuse is reported --
    def test_trailer_driver_change_done_at_the_handover(self):
        trailer = self._trailer(self.trailer_driver)
        form = self.env['ksw.vehicle.custody.request'].with_user(self.user_a).create({
            'kind': 'driver_change', 'vehicle_id': trailer.id, 'new_employee_id': self.khalid.id,
            'change_reason': 'vacation'})
        form.with_user(self.user_a).action_submit()
        # Every driver change is handed over at the workshop (user, 2026-12-06).
        self.assertEqual(form.state, 'workshop')
        self.assertTrue(form.workshop_request_id)
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual(form.state, 'done')
        self.assertFalse(form.inspection_id)
        self.assertEqual((trailer.x_custodian_id, trailer.driver_id), (self.khalid, self.khalid))
        self.assertEqual(form.handover_by_id, self.workshop)
        self.assertTrue(form.gov_update_required)

    def test_misuse_opens_a_blank_inspection(self):
        trailer = self._trailer(self.trailer_driver)
        form = self.env['ksw.vehicle.custody.request'].with_user(self.user_a).create({
            'kind': 'driver_change', 'vehicle_id': trailer.id, 'new_employee_id': self.khalid.id,
            'change_reason': 'other'})
        form.with_user(self.user_a).action_submit()
        form.with_user(self.workshop).misuse_detected = True
        with self.assertRaisesRegex(UserError, 'Inspect VC-T1 first'):
            form.with_user(self.workshop).action_confirm_handover()  # misuse: inspected first
        with self.assertRaisesRegex(UserError, 'Describe the misuse'):
            form.with_user(self.workshop).action_start_inspection()
        form.with_user(self.workshop).misuse_note = 'Gearbox forced, seat torn'
        form.with_user(self.workshop).action_start_inspection()
        inspection = form.inspection_id
        self.assertEqual((form.state, inspection.kind), ('inspection', 'misuse'))
        self.assertFalse(inspection.line_ids)  # no checklist outside an Isuzu
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)
        with self.assertRaisesRegex(ValidationError, 'at least one line'):
            inspection.with_user(self.workshop).action_send_to_accounting()
        inspection.with_user(self.workshop).write({'line_ids': [(0, 0, {'name': 'Seat', 'text_value': 'Torn'})]})
        self.assertEqual(inspection.line_ids.line_type, 'text')
        self._inspect(inspection, values={'Seat': 300})
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)  # passes at the handover
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual((form.state, form.inspection_total), ('done', 300))
        self.assertEqual(trailer.x_custodian_id, self.khalid)
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.action_report_vehicle_inspection', inspection.ids)[0].decode()
        self.assertIn('Gearbox forced', html)
        self.assertIn('300.00', html)

    def test_admin_unblocks_every_step_of_a_receipt(self):
        """The system administrator can move each step on; the steps stay in
        their owners' inbox, not the administrator's."""
        admin = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_admin', 'login': 'vc_admin',
            'group_ids': [(6, 0, [self.env.ref('base.group_system').id])]})
        request, hand_in = self._release('transfer')
        self._complete(hand_in, workshop_user=admin)
        hand_in.workshop_request_id.with_user(self.workshop).action_start()
        hand_in.workshop_request_id.with_user(self.workshop).action_complete()
        form = self.truck.x_pending_move_id.sudo().x_custody_request_ids
        Form = self.env['ksw.vehicle.custody.request']
        self.assertIn('holding pool', form.previous_holder)
        mine = form.with_user(admin)
        self.assertTrue(mine.x_is_admin and mine.x_can_supervisor)
        self.assertFalse(form.with_user(self.user_b).x_is_admin)
        mine.write({'new_employee_id': self.bravo_driver.id})
        mine.action_submit()
        self.assertEqual(form.state, 'workshop')
        self.assertNotIn(form, Form.with_user(admin).search([('x_is_pending_my_action', '=', True)]))
        mine.action_start_inspection()
        self.assertEqual(form.state, 'inspection')

    def test_previous_user_is_who_holds_the_vehicle(self):
        """Never typed: the custodian, the driver a workshop visit holds it for,
        or why nobody holds it (stopped, holding pool)."""
        Form = self.env['ksw.vehicle.custody.request']
        form = self._driver_change(self.khalid)
        self.assertEqual((form.previous_employee_id, form.previous_holder, form.previous_iqama),
                         (self.ahmed, 'VC Ahmed', '2400000001'))
        with self.assertRaisesRegex(UserError, 'not typed'):
            form.with_user(self.user_a).write({'previous_employee_id': self.khalid.id})
        smuggled = Form.with_user(self.user_a).create({   # a value sent anyway is ignored
            'kind': 'driver_change', 'vehicle_id': self._trailer(self.trailer_driver).id,
            'previous_employee_id': self.khalid.id, 'previous_name': 'Someone'})
        self.assertEqual((smuggled.previous_employee_id, smuggled.previous_name),
                         (self.trailer_driver, 'VC Trailer Driver'))
        form.with_user(self.user_a).action_cancel_draft()
        # At the workshop on an ordinary visit: held for Ahmed.
        visit = self._visit()
        visit.with_user(self.workshop).action_start()
        at_workshop = self._driver_change(self.khalid)
        self.assertEqual(at_workshop.previous_employee_id, self.ahmed)
        self.assertIn(visit.name, at_workshop.previous_holder)
        at_workshop.with_user(self.user_a).action_cancel_draft()
        visit.with_user(self.workshop).action_complete()
        # Stopped: nobody, and the form says why.
        self.truck.with_user(self.user_a).action_mark_stopped()
        stopped = self._driver_change(self.khalid)
        self.assertFalse(stopped.previous_employee_id)
        self.assertIn('stopped', stopped.previous_holder)

    def test_keep_opens_no_form(self):
        request, form = self._release('keep', note='Still needed')
        self.assertFalse(form)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    # Flow 2: receive: the workshop's handover is the arrival -------------
    def test_receive_handover_is_arrival(self):
        request, hand_in = self._release('transfer')
        self._complete(hand_in)
        checkup = hand_in.workshop_request_id.sudo()
        checkup.with_user(self.workshop).action_start()
        checkup.with_user(self.workshop).action_complete()
        move = self.truck.x_pending_move_id
        form = move.sudo().x_custody_request_ids
        self.assertEqual((form.kind, form.state, form.department_id), ('receive', 'draft', self.dept_b))
        self.assertFalse(self.env['ksw.vehicle.custody.request'].with_user(self.user_a).search([('id', '=', form.id)]))
        form.with_user(self.user_b).write({'new_employee_id': self.khalid.id})
        with self.assertRaisesRegex(UserError, 'not in VC Bravo'):  # the receiving department's own driver
            form.with_user(self.user_b).action_submit()
        form.with_user(self.user_b).write({'new_employee_id': self.bravo_driver.id})
        self.assertEqual(form.new_iqama, '2400000003')
        form.with_user(self.user_b).action_submit()
        # No HR step: the licence comes from the register at Submit.
        self.assertEqual((form.state, form.license_type), ('workshop', 'نقل ثقيل'))
        handover = form.workshop_request_id.sudo()
        self.assertIn('Handover to', handover.description)  # the addition's own workshop request
        form.with_user(self.workshop).action_start_inspection()
        self.assertEqual(form.state, 'inspection')
        # The inspection starts from the hand-in's reading.
        self.assertEqual(form.inspection_id.baseline_id, hand_in.inspection_id)
        self._inspect(form.inspection_id)
        self.assertEqual((move.state, self.truck.x_custodian_id.id), ('in_transfer', False))
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual(move.state, 'done')  # arrival: no separate confirmation
        self.assertEqual(self.truck.x_department_id, self.dept_b)
        self.assertEqual(self.truck.x_custodian_id, self.bravo_driver)
        self.assertEqual(self.truck.driver_id, self.bravo_driver)

    # Flow 3: driver change, the department's own: done at submit, HR told --
    def _driver_change(self, employee, user=None):
        return self.env['ksw.vehicle.custody.request'].with_user(user or self.user_a).create({
            'kind': 'driver_change', 'vehicle_id': self.truck.id, 'new_employee_id': employee.id,
            'change_reason': 'vacation'})

    def test_driver_change_from_menu_without_kind(self):
        # The form sends no `kind` (readonly): it comes from the Driver Change
        # action's default_kind, exactly as web_save delivers it.
        form = self.env['ksw.vehicle.custody.request'].with_user(self.user_a).with_context(
            default_kind='driver_change').create({
                'vehicle_id': self.truck.id, 'new_employee_id': self.khalid.id,
                'change_reason': 'vacation'})
        self.assertEqual(form.kind, 'driver_change')
        with self.assertRaises(UserError):  # the default cannot smuggle in another kind
            self.env['ksw.vehicle.custody.request'].with_user(self.user_a).with_context(
                default_kind='hand_in').create({'vehicle_id': self.truck.id})

    def test_driver_change_route(self):
        Form = self.env['ksw.vehicle.custody.request']
        with self.assertRaises(UserError):  # hand-ins are not raised by hand
            Form.with_user(self.user_a).create({'kind': 'hand_in', 'vehicle_id': self.truck.id})
        with self.assertRaises(UserError):  # not his department's vehicle
            Form.with_user(self.user_b).create({'kind': 'driver_change', 'vehicle_id': self.truck.id})
        form = self._driver_change(self.khalid)
        self.assertEqual((form.previous_employee_id, form.department_id), (self.ahmed, self.dept_a))
        with self.assertRaises(UserError):  # not the supervisor's to move
            form.with_user(self.user_a).write({'state': 'done'})
        form.with_user(self.user_a).action_submit()
        checkup = form.workshop_request_id.sudo()
        self.assertEqual((form.state, checkup.vehicle_id, form.workshop_id), ('workshop', self.truck, checkup.workshop_id))
        self.assertIn(form, Form.with_user(self.workshop).search([('x_is_pending_my_action', '=', True)]))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)  # nothing has passed yet
        checkup.with_user(self.workshop).action_start()
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)  # a handover's request moves no custody
        self._complete(form)
        history = self.truck.x_custody_ids.sorted('id')
        self.assertEqual(history.mapped('employee_id'), self.ahmed | self.khalid)
        self.assertEqual(history[-1].source, form.name)
        self.assertEqual(self.truck.x_department_id, self.dept_a)
        checkup.with_user(self.workshop).action_complete()
        self.assertEqual(self.truck.x_custodian_id, self.khalid)

    def test_inspection_starts_from_the_last_reading(self):
        """The clutch was 20% when Khalid took it and 30% when he hands it back:
        10% happened under him."""
        first = self._driver_change(self.khalid)
        first.with_user(self.user_a).action_submit()
        first.with_user(self.workshop).action_start_inspection()
        self.assertFalse(first.inspection_id.baseline_id)  # nothing earlier: it is the starting point
        clutch = first.inspection_id.line_ids[:1]
        clutch.with_user(self.workshop).percent = 20
        self._inspect(first.inspection_id)
        first.with_user(self.workshop).action_confirm_handover()
        self.assertEqual((clutch.previous_percent, clutch.percent_change), (0, 20))
        self._licence(self.ahmed)
        second = self._driver_change(self.ahmed)
        second.with_user(self.user_a).action_submit()
        second.with_user(self.workshop).action_start_inspection()
        line = second.inspection_id.line_ids.filtered(lambda l: l.item_id == clutch.item_id)
        self.assertEqual(second.inspection_id.baseline_id, first.inspection_id)
        # Untouched lines start at the last reading: no change unless the workshop changes it.
        self.assertEqual((line.previous_percent, line.percent, line.percent_change), (20, 20, 0))
        line.with_user(self.workshop).percent = 30
        self.assertEqual(line.percent_change, 10)
        report = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.action_report_vehicle_inspection', second.inspection_id.ids)[0].decode()
        self.assertIn('+10', report)

    def test_history_since_the_custodian_took_it(self):
        """Repairs and parts while Ahmed held the truck, without oil and filters."""
        Part = self.env['ksw.workshop.part']
        oil = Part.create({'name': 'VC-OIL', 'description': 'فلتر زيت', 'x_routine_service': True})
        clutch = Part.create({'name': 'VC-CLU', 'description': 'Clutch plate'})
        workshop = self.env['ksw.workshop']._for_department(self.dept_a)

        def visit(lines, description):
            return self.env['ksw.workshop.request'].create({
                'employee_id': self.ahmed.id, 'client_id': self.truck.client_id.id, 'vehicle_type': 'isuzu',
                'vehicle_id': self.truck.id, 'driver_id': self.ahmed.id, 'workshop_id': workshop.id,
                'description': description,
                'part_line_ids': [(0, 0, {'part_id': p.id, 'quantity': 1, 'unit_cost': c}) for p, c in lines]})
        repair = visit([(clutch, 500.0), (oil, 40.0)], 'Clutch slipping')
        service = visit([(oil, 40.0)], 'Service')
        oil_change = visit([], 'Change oil')  # the history's way: tagged Oil & Filters, no parts
        form = self._driver_change(self.khalid)
        self.assertEqual(form.history_start, self.truck.x_custody_ids.filtered(
            lambda c: c.employee_id == self.ahmed).date_from)
        html = str(form.with_user(self.user_a).history_html)  # read as the department, no workshop access
        self.assertIn(repair.name, html)
        self.assertIn('Clutch plate', html)
        self.assertNotIn('فلتر زيت', html)
        self.assertNotIn(service.name, html)
        self.assertNotIn(oil_change.name, html)
        self.assertIn('2 oil / filter services', html)
        self.assertIn('500.00', html)  # the repair's cost without its oil filter

    def test_driver_change_refused_by_the_workshop(self):
        form = self._driver_change(self.khalid)
        form.with_user(self.user_a).action_submit()
        with self.assertRaises(UserError):  # HR has no step to refuse from
            self.env['ksw.vehicle.custody.refuse.wizard'].with_user(self.hr).create(
                {'request_id': form.id, 'reason': 'x'}).action_confirm()
        self.env['ksw.vehicle.custody.refuse.wizard'].with_user(self.workshop).create(
            {'request_id': form.id, 'reason': 'Driver did not come'}).action_confirm()
        self.assertEqual(form.state, 'refused')
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    def test_one_driver_one_vehicle(self):
        other = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS2', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        other._ksw_set_custodian(self.khalid)
        form = self._driver_change(self.ahmed.browse())
        self.assertNotIn(self.khalid.id, form.allowed_new_employee_ids.ids)  # not even offered
        self.assertNotIn(self.ahmed.id, form.allowed_new_employee_ids.ids)  # the current custodian
        form.with_user(self.user_a).new_employee_id = self.khalid
        with self.assertRaisesRegex(UserError, 'already answers for VC-IS2'):
            form.with_user(self.user_a).action_submit()
        # The custody move itself refuses it, whatever route reached it.
        with self.assertRaisesRegex(UserError, 'as many vehicles as he may hold'):
            self.truck._ksw_set_custodian(self.khalid)
        # A Tedder is pulled by its head: it is nobody's second vehicle.
        tedder = self.env['ksw.fleet.vehicle'].create({'name': 'VC-TD1', 'vehicle_type': 'tank'})
        tedder._ksw_set_custodian(self.khalid)

    def test_vehicle_papers_before_it_changes_hands(self):
        """The operation card, insurance, istimara... of a company vehicle are
        in the register before it changes hands, or HR is asked for them."""
        bare = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS9', 'vehicle_type': 'isuzu',
                                                     'x_department_id': self.dept_a.id})
        bare.sudo().write({'client_id': self.env.company.partner_id.id, 'state': 'confirmed',
                           'x_registration_type': 'public'})
        bare._ksw_set_custodian(self.env['hr.employee'].create({'name': 'VC Bare', 'department_id': self.dept_a.id}))
        self.truck = bare
        needed = self.truck._ksw_handover_gaps()[self.truck.id]
        codes = {t.code for t, _s in needed}
        self.assertTrue({'istimara', 'insurance', 'mvpi', 'operation_card'} <= codes)
        self.assertNotIn('driver_card', codes)  # not checked until HR switches it on
        form = self._driver_change(self.khalid)
        with self.assertRaisesRegex(RedirectWarning, r'VC-IS9: Operation Card \(missing\)'):
            form.with_user(self.user_a).action_submit()
        form.with_user(self.user_a).action_request_documents()
        requests = self.env['ksw.document.request'].search([('vehicle_id', '=', self.truck.id)])
        self.assertEqual(set(requests.type_id.mapped('code')), codes)
        self.assertTrue(all(r.requested_by_id == self.user_a for r in requests))
        with self.assertRaisesRegex(UserError, 'HR has DR/'):
            form.with_user(self.user_a).action_submit()
        # HR registers them, from the requests: each closes, then it goes.
        for request in requests:
            doc = self.env['ksw.document'].browse(request.action_register()['res_id'])
            doc.write({'number': 'N-%s' % request.id, 'expiry_date': date.today() + timedelta(days=200)})
            doc.action_confirm()
        self.assertEqual(set(requests.mapped('state')), {'done'})
        form.with_user(self.user_a).action_submit()
        self._complete(form)
        self.assertEqual(self.truck.x_custodian_id, self.khalid)

    def test_document_access_follows_the_departments(self):
        """Read only, same rule for vehicles and employees: a supervisor reads
        his departments' papers, the GM everybody's; neither changes anything."""
        bravo_truck = self.env['ksw.fleet.vehicle'].create({'name': 'VC-B1', 'vehicle_type': 'isuzu',
                                                            'x_department_id': self.dept_b.id})
        _register_papers(self.env, bravo_truck)
        Doc = self.env['ksw.document']
        alpha = Doc.search([('vehicle_id', '=', self.truck.id)])
        bravo = Doc.search([('vehicle_id', '=', bravo_truck.id)])
        licence = Doc.search([('employee_id', '=', self.khalid.id)])
        self.assertTrue(alpha and bravo and licence)
        # Same rule for employees: Khalid is in VC Alpha, so user_a reads his
        # licence; Bravo's driver's is not his to read.
        bravo_licence = Doc.search([('employee_id', '=', self.bravo_driver.id)])
        everything = alpha | bravo | licence | bravo_licence
        seen_a = Doc.with_user(self.user_a).search([('id', 'in', everything.ids)])
        self.assertEqual(seen_a, alpha | licence)
        seen_gm = Doc.with_user(self.gm).search([('id', 'in', everything.ids)])
        self.assertEqual(seen_gm, everything)
        self.assertFalse(alpha[:1].with_user(self.user_a).has_access('write'))
        self.assertFalse(alpha[:1].with_user(self.gm).has_access('write'))
        # The read-only list, read as the browser does, by a supervisor who is
        # no HR user (employee names come through the public profile).
        self.assertFalse(self.user_a.has_group('hr.group_hr_user'))
        Readonly = Doc.with_user(self.user_a)
        views = Readonly.get_views([(self.env.ref('KSW_vehicle_custody.view_ksw_document_list_readonly').id, 'list'),
                                    (self.env.ref('KSW_vehicle_custody.view_ksw_document_form_readonly').id, 'form')])
        spec = {f: {} for f in views['models']['ksw.document']['fields']
                if views['models']['ksw.document']['fields'][f]['type'] not in ('one2many', 'many2many')}
        rows = Readonly.web_search_read([('id', 'in', everything.ids)], spec)['records']
        self.assertEqual({r['id'] for r in rows}, set((alpha | licence).ids))
        Readonly.browse(licence.ids).web_read(spec)
        # The read-only list is offered to both, and lists what they may read.
        menu = self.env.ref('KSW_vehicle_custody.menu_vehicle_custody_documents')
        for user in (self.user_a, self.gm):
            self.assertIn(menu.id, self.env['ir.ui.menu'].with_user(user)._visible_menu_ids())

    def test_hr_allows_one_driver_two_vehicles(self):
        """An approved exception (the Azmi brothers each run two Isuzus)."""
        other = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS4', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        other._ksw_set_custodian(self.khalid)
        with self.assertRaisesRegex(UserError, 'Say why'):
            self.khalid.write({'x_vehicle_limit': 2})
        self.khalid.write({'x_vehicle_limit': 2, 'x_vehicle_limit_reason': 'Runs two Isuzus on one route'})
        form = self._driver_change(self.khalid)
        self.assertIn(self.khalid.id, form.allowed_new_employee_ids.ids)
        form.with_user(self.user_a).action_submit()
        self._complete(form)
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        # A third is still refused.
        third = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS5', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        with self.assertRaisesRegex(UserError, r'may hold \(2\)'):
            third._ksw_set_custodian(self.khalid)

    def test_new_user_spoken_for_and_one_open_form(self):
        spare = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS3', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        driver = self.env['hr.employee'].create({'name': 'VC Spare', 'department_id': self.dept_a.id})
        spare._ksw_set_custodian(driver)
        first = self._driver_change(self.khalid)
        # The supervisor reads his picker (no HR rights: the public model).
        self.assertIn(self.khalid.id, first.with_user(self.user_a).allowed_new_employee_ids.ids)
        picked = self.env['hr.employee'].with_user(self.user_a).name_search(
            'VC', domain=[('id', 'in', first.with_user(self.user_a).allowed_new_employee_ids.ids)])
        self.assertIn(self.khalid.id, [i for i, _n in picked])
        self.assertNotIn(driver.id, [i for i, _n in picked])  # holds VC-IS3
        with self.assertRaisesRegex(UserError, 'already has'), self.env.cr.savepoint():  # one open per vehicle
            self._driver_change(self.khalid)
        second = self.env['ksw.vehicle.custody.request'].with_user(self.user_a).create({
            'kind': 'driver_change', 'vehicle_id': spare.id, 'change_reason': 'vacation'})
        # A draft driver change is only an intention: both offer him, the first confirmed wins.
        self.assertIn(self.khalid.id, second.allowed_new_employee_ids.ids)
        second.with_user(self.user_a).new_employee_id = self.khalid
        first.with_user(self.user_a).action_submit()
        with self.assertRaisesRegex(UserError, 'already the new user of VC-IS1'), self.env.cr.savepoint():
            second.with_user(self.user_a).action_submit()  # spoken for once submitted
        self._complete(first)
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        with self.assertRaisesRegex(UserError, 'already answers for VC-IS1'):
            second.with_user(self.user_a).action_submit()
        second.with_user(self.user_a).action_cancel_draft()
        self.assertEqual(second.state, 'cancelled')

    def test_new_user_licence_from_the_register(self):
        newcomer = self.env['hr.employee'].create({'name': 'VC Newcomer', 'department_id': self.dept_a.id})
        form = self._driver_change(newcomer)
        with self.assertRaises(RedirectWarning) as caught:
            form.with_user(self.user_a).action_submit()
        self.assertEqual(caught.exception.args[1], 'KSW_vehicle_custody.action_request_new_user_licence')
        form.with_user(self.user_a).action_request_documents()
        dr = self.env['ksw.document.request'].search([('employee_id', '=', newcomer.id)])
        self.assertEqual((dr.state, dr.origin), ('requested', form.name))
        with self.assertRaisesRegex(UserError, 'HR has DR/'):
            form.with_user(self.user_a).action_submit()
        # A private licence does not drive a truck: HR cannot fix that by registering it.
        self._licence(newcomer, licence_class='خاصة')
        self.assertEqual(dr.state, 'done')
        with self.assertRaisesRegex(UserError, 'needs'):
            form.with_user(self.user_a).action_submit()
        self._licence(newcomer, licence_class='نقل خفيف', expiry=date.today() + timedelta(days=400))
        form.with_user(self.user_a).action_submit()
        self._complete(form)
        self.assertEqual(self.truck.x_custodian_id, newcomer)

    def test_handover_form_prints_without_signatures(self):
        form = self._driver_change(self.khalid)
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.report_vehicle_custody', form.ids)[0].decode()
        self.assertIn('Vehicle Handover Form', html)
        self.assertIn('VC Khalid', html)
        self.assertNotIn('التوقيع', html)  # nothing is signed by hand any more
        self.assertNotIn('Vehicle Inspection Form', html)  # a separate form

    def test_the_intent_goes_straight_to_the_gm(self):
        request = self.env['ksw.fleet.request'].with_user(self.user_a).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'x',
            'release_line_ids': [(0, 0, {'vehicle_id': self.truck.id})]})
        request.action_submit()
        pending = [('x_is_pending_my_action', '=', True)]
        Requests = self.env['ksw.fleet.request']
        self.assertIn(request, Requests.with_user(self.gm).search(pending))
        self.assertNotIn(request, Requests.with_user(self.hr).search(pending))

    def test_todos_skip_admin(self):
        """admin holds the workshop and HR roles for system access: no to-do for him."""
        admin = self.env.ref('base.user_admin')
        admin.sudo().group_ids = [(4, self.env.ref('KSW_workshop.group_workshop_manager').id),
                                  (4, self.env.ref('KSW_vehicle_custody.group_custody_hr').id),
                                  (4, self.env.ref('KSW_vehicle_custody.group_custody_accounting').id)]
        request, form = self._release('holding')
        users = form.activity_ids.user_id
        self.assertIn(self.workshop, users)
        self.assertNotIn(self.hr, users)  # HR has no step on the handover
        self.assertNotIn(admin, users)
        form.with_user(self.workshop).action_start_inspection()
        inspection = form.inspection_id
        self.assertIn(self.workshop, inspection.activity_ids.user_id)
        self.assertNotIn(admin, inspection.activity_ids.user_id)
        self._inspect(inspection)
        self.assertIn(self.workshop, form.activity_ids.user_id)  # back for the handover
        form.with_user(self.workshop).action_confirm_handover()
        self.assertIn(self.hr, form.activity_ids.user_id)  # logisti.sa and TAMM
        self.assertNotIn(admin, form.activity_ids.user_id)

    def test_workshop_staff_see_their_own_workshop_only(self):
        """The Tabuk manager handles Tabuk's forms; the Nabiya manager does not
        see, get, or complete them (as with workshop requests)."""
        Workshop = self.env['ksw.workshop']
        nabiya, other = Workshop._main(), Workshop.create({'name': 'VC Other Workshop'})
        self.dept_a.x_workshop_id = other
        other_mgr = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_other_ws', 'login': 'vc_other_ws',
            'group_ids': [(6, 0, [self.env.ref('KSW_workshop.group_workshop_manager').id])],
            'x_workshop_ids': [(6, 0, other.ids)]})
        self.workshop.sudo().x_workshop_ids = [(6, 0, nabiya.ids)]
        request, form = self._release('holding')
        self.assertEqual(form.workshop_id, other)
        Form = self.env['ksw.vehicle.custody.request']
        pending = [('x_is_pending_my_action', '=', True)]
        self.assertIn(form, Form.with_user(other_mgr).search(pending))
        self.assertNotIn(form, Form.with_user(self.workshop).search(pending))
        self.assertFalse(Form.with_user(self.workshop).search([('id', '=', form.id)]))
        self.assertEqual(form.activity_ids.filtered(lambda a: a.user_id.has_group(
            'KSW_workshop.group_workshop_manager')).user_id, other_mgr)
        with self.assertRaises(UserError):
            form.with_user(self.workshop).action_start_inspection()
        form.with_user(other_mgr).action_start_inspection()
        Inspection = self.env['ksw.vehicle.inspection']
        self.assertIn(form.inspection_id, Inspection.with_user(other_mgr).search(pending))
        self.assertFalse(Inspection.with_user(self.workshop).search([('id', '=', form.inspection_id.id)]))

    def test_custody_history_follows_the_supervisor_scope(self):
        """Who Answers for What: a supervisor reads his departments' vehicles
        and employees only (Disouky read every vehicle, 2026-11-26)."""
        Employee, Vehicle = self.env['hr.employee'], self.env['ksw.fleet.vehicle']
        bravo_truck = Vehicle.create({'name': 'VC-IS2', 'vehicle_type': 'isuzu', 'x_department_id': self.dept_b.id})
        bravo_truck._ksw_set_custodian(self.bravo_driver)
        # An Alpha employee holding a Bravo vehicle: both supervisors answer for it.
        lent_truck = Vehicle.create({'name': 'VC-IS3', 'vehicle_type': 'isuzu', 'x_department_id': self.dept_b.id})
        lent_truck._ksw_set_custodian(self.khalid)
        own, bravo, lent = (v.x_custody_ids for v in (self.truck, bravo_truck, lent_truck))
        History = self.env['ksw.fleet.vehicle.custody']
        mine = [('id', 'in', (own | bravo | lent).ids)]
        self.assertEqual(History.with_user(self.user_a).search(mine), own | lent)
        self.assertEqual(History.with_user(self.user_b).search(mine), bravo | lent)
        for user in (self.gm, self.hr, self.accounting, self.workshop):
            self.assertEqual(History.with_user(user).search(mine), own | bravo | lent, user.login)
        # A plain employee reads only his own custody.
        driver_user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_driver', 'login': 'vc_driver', 'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        self.bravo_driver.user_id = driver_user
        self.assertEqual(History.with_user(driver_user).search(mine), bravo)
        # The vehicle form's history tab reads through the same rule, no error.
        self.assertFalse(bravo_truck.with_user(self.user_a).x_custody_ids)


    # ---- custody follows the workshop request (user, 2026-11-26) ----------
    def _visit(self):
        return self.env['ksw.workshop.request'].sudo().create({
            'employee_id': self.ahmed.id, 'client_id': self.truck.client_id.id, 'vehicle_type': 'isuzu',
            'vehicle_id': self.truck.id, 'driver_id': self.ahmed.id,
            'workshop_id': self.env['ksw.workshop']._for_department(self.dept_a).id, 'description': 'Brakes'})

    def test_ordinary_visit_keeps_the_custodian(self):
        """User, 2026-12-06: a visit no longer takes the vehicle from its
        driver; the vehicle shows it is at the workshop."""
        visit = self._visit()
        visit.with_user(self.workshop).action_start()
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertEqual(self.truck.x_at_workshop_request_id, visit)
        visit.with_user(self.workshop).action_complete()
        self.truck.invalidate_recordset(['x_at_workshop_request_id'])
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertFalse(self.truck.x_at_workshop_request_id)

    def test_custodian_on_leave_is_not_forced_as_driver(self):
        """IS278 / IS387: the custodian abroad was forced as the driver of the
        visit; the one who brings the vehicle in may be named."""
        Request = self.env['ksw.workshop.request']
        self.assertEqual(Request._custody_driver(self.truck), self.ahmed)
        leave_type = self.env['hr.leave.type'].create({'name': 'VC Leave', 'requires_allocation': False})
        leave = self.env['hr.leave'].sudo().create({
            'employee_id': self.ahmed.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date.today() - timedelta(days=2), 'request_date_to': date.today() + timedelta(days=5)})
        leave.sudo().write({'state': 'validate'})
        self.assertTrue(self.ahmed._ksw_is_away())
        self.assertFalse(Request._custody_driver(self.truck))

    def test_custody_passes_only_at_the_handover(self):
        """User, 2026-12-06: inspection and values first, then the workshop's
        handover, which is when the custody passes."""
        request, hand_in = self._release('holding')
        checkup = hand_in.workshop_request_id.sudo()
        checkup.with_user(self.workshop).action_start()
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        hand_in.with_user(self.workshop).action_start_inspection()
        self._inspect(hand_in.inspection_id)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        hand_in.with_user(self.workshop).action_confirm_handover()
        self.assertFalse(self.truck.x_custodian_id)
        checkup.with_user(self.workshop).action_complete()
        self.assertFalse(self.truck.x_custodian_id)  # a release does not give it back

    def test_driver_with_several_vehicles_is_shown_and_announced(self):
        self.ahmed.sudo().write({'x_vehicle_limit': 2, 'x_vehicle_limit_reason': 'Two Isuzus'})
        second = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS3', 'vehicle_type': 'isuzu',
                                                        'x_department_id': self.dept_a.id})
        before = self.ahmed.message_ids.ids
        second._ksw_set_custodian(self.ahmed)
        self.assertEqual((self.ahmed.x_vehicles_held_count, self.ahmed.x_holds_several), (2, True))
        self.assertFalse(self.ahmed.x_over_vehicle_limit)    # allowed: shown, not a to-do
        self.assertEqual(self.truck.x_custodian_vehicle_count, 2)
        told = self.ahmed.message_ids.filtered(lambda m: m.id not in before)
        self.assertIn(self.hr.partner_id, told.partner_ids)
        Employee = self.env['hr.employee'].with_user(self.hr)
        self.assertIn(self.ahmed, Employee.search([('x_holds_several', '=', True)]))
        self.assertNotIn(self.ahmed, Employee.search([('x_vehicles_pending_my_action', '=', True)]))
        # Over the limit (only an unchecked route can do it): a to-do for HR.
        third = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS4', 'vehicle_type': 'isuzu'})
        third.with_context(ksw_custody_unchecked=True)._ksw_set_custodian(self.ahmed)
        self.assertIn(self.ahmed, Employee.search([('x_vehicles_pending_my_action', '=', True)]))

    # ---- who pays, vacation relief, escalation, one form per vehicle ----
    def test_isuzu_damage_goes_to_the_leave_clearance(self):
        request, form = self._release('holding')
        form.with_user(self.workshop).action_start_inspection()
        inspection = form.inspection_id
        self._inspect(inspection, values={inspection.line_ids[0].name: 400})
        self.assertEqual((inspection.charge_kind, inspection.charge_employee_id, inspection.clearance_state),
                         ('clearance', self.ahmed, 'pending'))
        clearance = self.env.ref('KSW_vehicle_custody.action_ksw_vehicle_inspection_clearance')
        self.assertIn(inspection, self.env['ksw.vehicle.inspection'].with_user(self.accounting).search(
            safe_eval(clearance.domain) + [('clearance_state', '=', 'pending')]))

    def test_nothing_to_charge_without_a_value(self):
        request, form = self._release('holding')
        form.with_user(self.workshop).action_start_inspection()
        self._inspect(form.inspection_id)
        self.assertEqual(form.inspection_id.charge_kind, 'none')

    def test_release_refused_while_a_form_is_open(self):
        form = self._driver_change(self.khalid)  # a draft is enough
        request = self.env['ksw.fleet.request'].with_user(self.user_a).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'x',
            'release_line_ids': [(0, 0, {'vehicle_id': self.truck.id})]})
        with self.assertRaisesRegex(UserError, 'finish or cancel it before releasing'):
            request.action_submit()
        form.with_user(self.user_a).action_cancel_draft()
        request.action_submit()
        self.assertEqual(request.state, 'submitted')

    def _vacation(self, employee):
        if 'x_return_state' not in self.env['hr.leave']._fields:
            self.skipTest('No return tracking (KSW_annual_leave) installed.')
        leave_type = self.env['hr.leave.type'].create({'name': 'VC Vacation', 'requires_allocation': False})
        return self.env['hr.leave'].sudo().create({
            'employee_id': employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date.today(), 'request_date_to': date.today() + timedelta(days=30)})

    def test_vacation_relief_and_return(self):
        leave = self._vacation(self.ahmed)
        Form = self.env['ksw.vehicle.custody.request']
        leave.sudo().write({'x_return_state': 'on_vacation'})
        relief = Form.search([('leave_id', '=', leave.id)])
        self.assertEqual((relief.kind, relief.state, relief.vehicle_id, relief.previous_employee_id),
                         ('relief', 'draft', self.truck, self.ahmed))
        self.assertIn(relief, Form.with_user(self.user_a).search([('x_is_pending_my_action', '=', True)]))
        self.assertTrue(relief.activity_ids.filtered(lambda a: a.user_id == self.user_a))
        leave.sudo().write({'x_return_state': 'on_vacation'})  # again: no second form
        self.assertEqual(Form.search_count([('leave_id', '=', leave.id)]), 1)
        relief.with_user(self.user_a).new_employee_id = self.khalid
        relief.with_user(self.user_a).action_submit()
        self.assertEqual(relief.state, 'workshop')
        self._complete(relief)
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        # The supervisor changes the relief driver for the rest of the vacation.
        other = self.env['hr.employee'].create({'name': 'VC Relief 2', 'department_id': self.dept_a.id})
        self._licence(other)
        action = relief.with_user(self.user_a).action_change_relief_driver()
        second = Form.browse(action['res_id'])
        self.assertEqual((second.kind, second.previous_employee_id, second.owner_employee_id),
                         ('relief', self.khalid, self.ahmed))
        second.with_user(self.user_a).new_employee_id = other
        second.with_user(self.user_a).action_submit()
        self._complete(second)
        self.assertEqual(self.truck.x_custodian_id, other)
        # Back: the vehicle goes home through the workshop.
        self._licence(self.ahmed)
        leave.sudo().write({'x_return_state': 'hr_confirmed'})
        back = Form.search([('leave_id', '=', leave.id), ('kind', '=', 'relief_return')])
        self.assertEqual((back.state, back.previous_employee_id, back.new_employee_id), ('workshop', other, self.ahmed))
        self.assertTrue(back.workshop_request_id)
        self._complete(back)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    def test_vacation_relief_parked_and_cancelled_on_return(self):
        leave = self._vacation(self.ahmed)
        leave.sudo().write({'x_return_state': 'on_vacation'})
        relief = self.env['ksw.vehicle.custody.request'].search([('leave_id', '=', leave.id)])
        relief.with_user(self.user_a).action_park()
        self.assertEqual((relief.state, relief.relief_parked), ('cancelled', True))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)  # waits for its driver
        leave.sudo().write({'x_return_state': 'hr_confirmed'})
        self.assertFalse(self.env['ksw.vehicle.custody.request'].search(
            [('leave_id', '=', leave.id), ('kind', '=', 'relief_return')]))

    def test_a_step_waiting_too_long_is_escalated(self):
        form = self._driver_change(self.khalid)
        form.with_user(self.user_a).action_submit()
        form.sudo().x_step_since = form.x_step_since - timedelta(days=4)
        form.invalidate_recordset(['x_step_days'])
        self.assertEqual(form.x_step_days, 4)
        before = form.message_ids.ids
        self.env['ksw.vehicle.custody.request']._cron_escalate()
        told = form.message_ids.filtered(lambda m: m.id not in before)
        self.assertIn('Waiting 4 days', told.body)
        self.assertTrue({self.user_a.partner_id, self.gm.partner_id} <= set(told.partner_ids))
        self.env['ksw.vehicle.custody.request']._cron_escalate()  # not again the same day
        self.assertEqual(len(form.message_ids.filtered(lambda m: m.id not in before)), 1)

    def test_exchange_runs_two_separate_tracks(self):
        """Ahmed gives VC-IS1 back and gets a pool Isuzu: the old one goes to the
        workshop, the new one is requested for him and handed over at the
        workshop once the old one is in."""
        self._licence(self.ahmed)
        pool = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS8', 'vehicle_type': 'isuzu'})
        _register_papers(self.env, pool)
        wizard = self.env['ksw.vehicle.exchange.wizard'].with_user(self.user_a).create(
            {'vehicle_id': self.truck.id, 'vehicle_type': 'isuzu', 'reason': 'Gearbox worn'})
        self.assertEqual(wizard.driver_id, self.ahmed)
        requests = self.env['ksw.fleet.request'].search(wizard.action_confirm()['domain'])
        release = requests.filtered(lambda r: r.request_type == 'release')
        addition = requests - release
        self.assertEqual((release.state, addition.state), ('submitted', 'submitted'))
        self.assertEqual(release.x_exchange_request_id, addition)
        self.assertEqual(addition.addition_line_ids.x_for_employee_id, self.ahmed)
        # The GM gives the pool vehicle: its receipt names Ahmed, and waits
        # while he still holds VC-IS1.
        self.env['ksw.fleet.allocate.wizard'].with_user(self.gm).create({
            'addition_line_id': addition.addition_line_ids.id, 'mode': 'internal',
            'vehicle_ids': [(6, 0, pool.ids)]}).action_confirm()
        receipt = self.env['ksw.vehicle.custody.request'].search([('vehicle_id', '=', pool.id), ('kind', '=', 'receive')])
        self.assertEqual((receipt.state, receipt.new_employee_id), ('draft', self.ahmed))
        # The GM sends VC-IS1 to the workshop; once handed in, the receipt goes on by itself.
        self.env['ksw.fleet.release.decision.wizard'].with_user(self.gm).create(
            {'release_line_ids': [(6, 0, release.release_line_ids.ids)], 'decision': 'holding'}).action_confirm()
        self._complete(release.sudo().x_custody_request_ids)
        self.assertFalse(self.truck.x_custodian_id)
        self.assertEqual(receipt.state, 'workshop')
        self._complete(receipt)
        self.assertEqual(pool.x_custodian_id, self.ahmed)

    def test_open_requests_overview_follows_each_apps_scope(self):
        mine = self._driver_change(self.khalid)
        bravo_truck = self.env['ksw.fleet.vehicle'].create({'name': 'VC-B9', 'vehicle_type': 'trailer',
                                                            'x_department_id': self.dept_b.id})
        bravo_truck._ksw_set_custodian(self.bravo_driver)
        theirs = self.env['ksw.vehicle.custody.request'].with_user(self.user_b).create({
            'kind': 'driver_change', 'vehicle_id': bravo_truck.id, 'change_reason': 'other'})
        Overview = self.env['ksw.vehicle.request.overview']
        Overview.init()
        rows = Overview.with_user(self.user_a).search([('res_model', '=', 'ksw.vehicle.custody.request')])
        self.assertIn(mine.id, rows.mapped('res_id'))
        self.assertNotIn(theirs.id, rows.mapped('res_id'))
        row = rows.filtered(lambda r: r.res_id == mine.id)
        self.assertTrue(row.x_is_pending_my_action)
        self.assertEqual(row.waiting_for, 'Waiting for Supervisor')
        self.assertIn(row, Overview.with_user(self.user_a).search([('x_is_pending_my_action', '=', True)]))
        self.assertEqual(row.action_open()['res_id'], mine.id)
        self.assertEqual(self.truck.x_handover_count, 1)  # the vehicle's smart button

    def test_menu_has_five_sections_and_every_item_is_reachable(self):
        """User, 2026-12-07: ten flat items were too many. Each role sees the
        sections it works in, and every item it may use is still reachable
        (an item under a narrower section would vanish, gotcha #41)."""
        root = self.env.ref('KSW_vehicle_custody.menu_vehicle_custody_root')
        Menu = self.env['ir.ui.menu']
        self.assertEqual(root.action, self.env.ref('KSW_vehicle_custody.action_ksw_vehicle_request_overview'))
        expect = {
            self.user_a: {'menu_vehicle_custody_overview', 'menu_vehicle_custody_driver_change',
                          'menu_vehicle_custody_relief', 'menu_vehicle_custody_exchange',
                          'menu_vehicle_custody_forms', 'menu_vehicle_custody_history',
                          'menu_vehicle_custody_documents'},
            self.accounting: {'menu_vehicle_custody_overview', 'menu_vehicle_custody_forms',
                              'menu_vehicle_custody_inspections', 'menu_vehicle_custody_clearance'},
            self.workshop: {'menu_vehicle_custody_overview', 'menu_vehicle_custody_forms',
                            'menu_vehicle_custody_inspections', 'menu_vehicle_custody_history'},
        }
        for user, items in expect.items():
            visible = Menu.with_user(user)._visible_menu_ids()
            top = Menu.browse(visible).filtered(lambda m: m.parent_id == root)
            self.assertLessEqual(len(top), 6, user.login)
            for xmlid in items:
                self.assertIn(self.env.ref('KSW_vehicle_custody.' + xmlid).id, visible, '%s: %s' % (user.login, xmlid))
