import base64
import io
from datetime import date, timedelta

from PIL import Image

from odoo import fields
from odoo.exceptions import RedirectWarning, UserError, ValidationError
from odoo.tools.safe_eval import safe_eval
from odoo.addons.KSW_base_security.tests.common import ksw_make_default_gm
from odoo.tests import TransactionCase, tagged


def _fill_report(env, request, odometer=1000):
    """The minimum repair report Complete asks for (Dec 2026): a labour line
    naming a technician, and an odometer reading."""
    ext = env.ref('KSW_workshop.technician_external_service_location')
    request.sudo().write({'labor_line_ids': [(0, 0, {'description': 'Work done (test)', 'technician_id': ext.id})],
                          'odometer_reading': request.sudo().odometer_reading or odometer})

def _register_papers(env, vehicle):
    """A company vehicle's handover papers, valid (the register as HR keeps it)."""
    for doc_type, _status in vehicle._ksw_handover_gaps().get(vehicle.id, []):
        env['ksw.document'].create({
            'type_id': doc_type.id, 'applies_to': 'vehicle', 'vehicle_id': vehicle.id,
            'number': 'P-%s-%s' % (vehicle.id, doc_type.id),
            'expiry_date': date.today() + timedelta(days=365)}).action_confirm()


def _page(color='white'):
    buf = io.BytesIO()
    Image.new('RGB', (40, 56), color).save(buf, 'JPEG')
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()


@tagged('post_install', '-at_install')
class TestVehicleCustody(TransactionCase):
    """Two requests, each with only its own steps (user, 2026-12-07):

    - the vehicle receipt (a workshop request raised by itself): the vehicle
      comes in, leaves its driver's custody, is checked (an Isuzu always
      inspected, any other vehicle only for misuse);
    - the vehicle handover form: the workshop hands it to the new user (an
      Isuzu's inspection signed by him first).

    Sometimes only the receipt (the GM keeps it at the workshop), sometimes
    only the handover (a vehicle nobody holds), sometimes both: the finished
    receipt issues the handover and waits for it."""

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
        ksw_make_default_gm(cls.env, cls.gm)  # the GM of the (default) unit, not just the group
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
    PENDING = [('x_is_pending_my_action', '=', True)]

    def _release(self, decision, need=None, **vals):
        """Supervisor releases the truck; the GM decides at once. A transfer
        goes to an open request of Bravo. Returns the request and the
        receipt (the workshop request the decision raised)."""
        request = self.env['ksw.fleet.request'].with_user(self.user_a).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'Contract ended',
            'release_line_ids': [(0, 0, {'vehicle_id': self.truck.id, 'note': 'Not needed'})]})
        request.action_submit()
        self.assertEqual(request.state, 'submitted')
        if decision == 'transfer':
            addition = self.env['ksw.fleet.request'].with_user(self.user_b).create({
                'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'More work',
                'addition_line_ids': [(0, 0, {'vehicle_type': 'isuzu', 'quantity': 1, 'need': need or 'vehicle'})]})
            addition.action_submit()
            vals['addition_line_id'] = addition.addition_line_ids.id
        self.env['ksw.fleet.release.decision.wizard'].with_user(self.gm).create(dict(
            {'release_line_ids': [(6, 0, request.release_line_ids.ids)], 'decision': decision}, **vals)
        ).action_confirm()
        return request, self._receipt_of(self.truck)

    def _receipt_of(self, vehicle):
        return self.env['ksw.workshop.request'].search(
            [('vehicle_id', '=', vehicle.id), ('x_receipt_reason', '!=', False)], order='id desc', limit=1)

    def _wizard(self, employee, vehicle=None, user=None, reason='vacation'):
        return self.env['ksw.vehicle.driver.change.wizard'].with_user(user or self.user_a).create({
            'vehicle_id': (vehicle or self.truck).id, 'new_employee_id': employee.id, 'change_reason': reason})

    def _change(self, employee, vehicle=None, user=None):
        """Change a Driver: the receipt or the handover it raised."""
        action = self._wizard(employee, vehicle, user).action_confirm()
        return self.env[action['res_model']].browse(action['res_id'])

    def _findings(self, inspection, user=None):
        """The workshop records its findings and sends them on: the receipt
        is done there."""
        user = user or self.workshop
        for line in inspection.line_ids:
            if line.line_type == 'tank' and not line.tank_state:
                line.with_user(user).tank_state = 'sound'
            elif line.line_type == 'text' and not line.text_value:
                line.with_user(user).text_value = 'OK'
        if not inspection.line_ids:
            inspection.with_user(user).write({'line_ids': [(0, 0, {'name': 'Body', 'text_value': 'Scratched'})]})
        inspection.with_user(user).action_send_to_accounting()

    def _values(self, inspection, values=None):
        for line in inspection.line_ids:
            vals = {'value': (values or {}).get(line.name, 0.0)}
            if line.line_type == 'accounting':
                vals['last_change_date'] = date.today() - timedelta(days=90)
            line.with_user(self.accounting).write(vals)
        inspection.with_user(self.accounting).action_confirm_values()

    def _receive(self, receipt, user=None, misuse=None):
        """The workshop receives the vehicle: an Isuzu is inspected, any other
        vehicle is in good condition (or misuse is reported and inspected)."""
        user = user or self.workshop
        receipt.with_user(user).action_start()
        if receipt.x_receipt_step == 'check':
            if misuse:
                receipt.with_user(user).action_receipt_misuse()
            else:
                receipt.with_user(user).action_receipt_good()
        if receipt.x_receipt_step == 'inspection':
            self._findings(receipt.x_inspection_id, user)
        self.assertIn(receipt.x_receipt_step, ('handover', 'done'))
        return receipt.x_custody_request_ids.filtered(lambda f: f.state in ('draft', 'workshop'))

    def _hand_over(self, form, user=None):
        """The workshop hands it over; an Isuzu with an inspection is signed
        by the new user first."""
        user = user or self.workshop
        if form.x_needs_signed_copy:
            form.inspection_id.with_user(user).action_upload_signed_scan([_page()])
        form.with_user(user).action_confirm_handover()
        self.assertEqual(form.state, 'done')
        return form

    def _trailer(self, custodian):
        trailer = self.env['ksw.fleet.vehicle'].create({'name': 'VC-T1', 'vehicle_type': 'trailer',
                                                        'x_department_id': self.dept_a.id})
        trailer._ksw_set_custodian(custodian)
        _register_papers(self.env, trailer)
        return trailer

    # Receipt only: the GM keeps an Isuzu at the workshop ----------------
    def test_sent_to_the_workshop_is_a_receipt_only(self):
        request, receipt = self._release('holding')
        Receipt, Inspection = self.env['ksw.workshop.request'], self.env['ksw.vehicle.inspection']
        self.assertEqual((receipt.x_receipt_reason, receipt.x_receipt_step, receipt.state),
                         ('workshop', 'arrival', 'new'))
        self.assertEqual((receipt.x_outgoing_employee_id, receipt.x_receipt_department_id), (self.ahmed, self.dept_a))
        self.assertEqual(receipt, self.truck.x_checkup_request_id)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)  # still his until it comes in
        self.assertIn(receipt, Receipt.with_user(self.workshop).search(self.PENDING))
        self.assertNotIn(receipt, Receipt.with_user(self.hr).search(self.PENDING))
        # The department follows it (read only); a receipt is not returned to its requester.
        self.assertEqual(Receipt.with_user(self.user_a).search([('id', '=', receipt.id)]), receipt)
        self.assertFalse(receipt.with_user(self.user_a).has_access('write'))
        with self.assertRaisesRegex(UserError, 'not returned'):
            receipt.with_user(self.workshop).action_open_return_wizard()
        with self.assertRaisesRegex(UserError, 'buttons'):
            receipt.with_user(self.workshop).write({'x_receipt_step': 'done'})
        # In: out of Ahmed's custody, into the workshop's; an Isuzu is inspected at once.
        receipt.with_user(self.workshop).action_start()
        self.assertFalse(self.truck.x_custodian_id)
        self.assertEqual(self.truck.x_received_request_id, receipt)
        self.assertEqual(self.truck.x_custody_ids.sorted('id')[-1:].employee_id, self.ahmed)
        inspection = receipt.x_inspection_id
        self.assertEqual((receipt.x_receipt_step, inspection.kind, inspection.state),
                         ('inspection', 'checklist', 'workshop'))
        self.assertEqual((inspection.vehicle_id, inspection.previous_employee_id), (self.truck, self.ahmed))
        self.assertNotIn(receipt, Receipt.with_user(self.workshop).search(self.PENDING))  # on the inspection now
        self.assertIn(inspection, Inspection.with_user(self.workshop).search(self.PENDING))
        self.assertEqual(inspection.line_ids.mapped('line_type'), ['percent'] * 6 + ['tank', 'accounting',
                                                                                         'accounting', 'text'])
        with self.assertRaisesRegex(UserError, 'Receive VC-IS1 first'):
            receipt.with_user(self.workshop).action_complete()
        clutch, tank = inspection.line_ids[0], inspection.line_ids[6]
        clutch.with_user(self.workshop).percent = 20
        clutch.with_user(self.workshop).value = 120  # the workshop may propose a value
        with self.assertRaisesRegex(UserError, 'entered by Accounting'):
            inspection.line_ids[7].with_user(self.workshop).last_change_date = date.today()
        with self.assertRaisesRegex(ValidationError, 'Water tank'):
            inspection.with_user(self.workshop).action_send_to_accounting()
        tank.with_user(self.workshop).tank_state = 'leak'
        inspection.line_ids[9].with_user(self.workshop).text_value = 'Bent'
        inspection.with_user(self.workshop).action_send_to_accounting()
        # The findings finish the receipt: kept at the workshop, nothing follows.
        self.assertEqual((receipt.x_receipt_step, receipt.state), ('done', 'completed'))
        self.assertFalse(receipt.x_custody_request_ids)
        self.assertFalse(self.truck.x_checkup_open)  # may be given out from the pool now
        # Accounting values in parallel, and the outgoing driver is charged.
        self.assertIn(inspection, Inspection.with_user(self.accounting).search(self.PENDING))
        with self.assertRaisesRegex(UserError, 'recorded by the workshop'):
            clutch.with_user(self.accounting).percent = 50
        clutch.with_user(self.accounting).value = 150
        with self.assertRaisesRegex(ValidationError, 'last change'):
            inspection.with_user(self.accounting).action_confirm_values()
        for line in inspection.line_ids.filtered(lambda l: l.line_type == 'accounting'):
            line.with_user(self.accounting).last_change_date = date.today() - timedelta(days=200)
        inspection.with_user(self.accounting).action_confirm_values()
        self.assertEqual((inspection.state, inspection.charge_kind, inspection.charge_employee_id),
                         ('done', 'clearance', self.ahmed))
        self.assertFalse(self.truck.x_custodian_id)
        # Every list opens on "Waiting for Me" (the Home rule).
        for xmlid in ('action_ksw_vehicle_custody', 'action_ksw_vehicle_custody_workshop',
                      'action_ksw_vehicle_inspection', 'action_ksw_vehicle_receipts'):
            context = safe_eval(self.env.ref('KSW_vehicle_custody.' + xmlid).context)
            self.assertTrue(context.get('search_default_filter_mine') or context.get('search_default_filter_waiting_for_me'),
                            xmlid)

    # Both: a trailer's driver change --------------------------------------
    def test_trailer_driver_change_receipt_then_handover(self):
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        Form, Receipt = self.env['ksw.vehicle.custody.request'], self.env['ksw.workshop.request']
        self.assertEqual(receipt._name, 'ksw.workshop.request')
        self.assertEqual((receipt.x_receipt_reason, receipt.x_new_employee_id, receipt.x_outgoing_employee_id),
                         ('driver_change', self.khalid, self.trailer_driver))
        self.assertEqual(receipt.employee_id, self.user_a.employee_id)  # raised by the supervisor
        self.assertFalse(Form.search([('vehicle_id', '=', trailer.id)]))  # no handover before it is received
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)
        receipt.with_user(self.workshop).action_start()
        self.assertEqual((receipt.x_receipt_step, trailer.x_custodian_id.id), ('check', False))
        self.assertIn(receipt, Receipt.with_user(self.workshop).search(self.PENDING))
        self.assertFalse(receipt.with_user(self.user_a).x_can_receipt)
        receipt.with_user(self.workshop).action_receipt_good()
        form = receipt.x_custody_request_ids
        # Issued by the receipt, which waits for it.
        self.assertEqual((form.kind, form.state, form.new_employee_id, form.previous_employee_id),
                         ('driver_change', 'workshop', self.khalid, self.trailer_driver))
        self.assertEqual((receipt.x_receipt_step, receipt.state, form.workshop_request_id),
                         ('handover', 'in_progress', receipt))
        self.assertFalse(form.inspection_id or form.x_needs_signed_copy)
        with self.assertRaisesRegex(UserError, 'Hand the vehicle over first'):
            receipt.with_user(self.workshop).action_complete()
        self.assertIn(form, Form.with_user(self.workshop).search(self.PENDING))
        self.assertNotIn(form, Form.with_user(self.user_a).search(self.PENDING))
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual(form.state, 'done')
        self.assertEqual((trailer.x_custodian_id, trailer.driver_id), (self.khalid, self.khalid))
        self.assertEqual((receipt.x_receipt_step, receipt.state), ('done', 'completed'))
        self.assertEqual(trailer.x_custody_ids.sorted('id')[-1].source, form.name)
        # HR updates logisti.sa and TAMM: its only part, on Home.
        self.assertEqual(form.x_waiting_on, 'gov_update')
        self.assertIn(form, Form.with_user(self.hr).search(self.PENDING))
        with self.assertRaises(UserError):
            form.with_user(self.workshop).action_gov_tamm()
        form.with_user(self.hr).action_gov_logisti()
        form.with_user(self.hr).action_gov_tamm()
        self.assertNotIn(form, Form.with_user(self.hr).search(self.PENDING))
        self.assertEqual(form.x_waiting_on, 'done')
        wizard = self.env['ksw.vehicle.handover.report.wizard'].with_user(self.hr).create(
            {'date_from': date.today(), 'date_to': date.today()})
        self.assertIn(form, wizard._forms())
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.action_report_vehicle_handover_period', wizard.ids)[0].decode()
        self.assertIn(form.name, html)

    def test_misuse_is_inspected_and_accounting_does_not_hold_the_vehicle(self):
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        receipt.with_user(self.workshop).action_start()
        with self.assertRaises(UserError):  # the workshop's button
            receipt.with_user(self.user_a).action_receipt_misuse()
        # Nothing to describe first (user, 2026-12-07): straight to the inspection.
        action = receipt.with_user(self.workshop).action_receipt_misuse()
        inspection = receipt.x_inspection_id
        self.assertEqual((action['res_model'], action['res_id']), ('ksw.vehicle.inspection', inspection.id))
        self.assertEqual((receipt.x_receipt_step, inspection.kind, inspection.misuse_note),
                         ('inspection', 'misuse', False))
        self.assertFalse(inspection.line_ids)  # no checklist outside an Isuzu
        with self.assertRaisesRegex(ValidationError, 'at least one line'):
            inspection.with_user(self.workshop).action_send_to_accounting()
        inspection.with_user(self.workshop).write({'line_ids': [(0, 0, {'name': 'Seat', 'text_value': 'Gearbox forced, seat torn'})]})
        inspection.with_user(self.workshop).action_send_to_accounting()
        # Findings in: the handover is issued while Accounting still values.
        form = receipt.x_custody_request_ids
        self.assertEqual((inspection.state, form.state, form.inspection_id), ('accounting', 'workshop', inspection))
        self.assertFalse(form.x_needs_signed_copy)  # only an Isuzu's form is signed at the handover
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual(trailer.x_custodian_id, self.khalid)
        self.assertEqual(inspection.new_employee_id, self.khalid)
        self._values(inspection, values={'Seat': 300})
        self.assertEqual((inspection.total_value, inspection.charge_employee_id), (300, self.trailer_driver))
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.action_report_vehicle_inspection', inspection.ids)[0].decode()
        self.assertIn('seat torn', html)
        self.assertIn('300.00', html)
        self.assertIn(receipt.name, html)
        # Signed by the outgoing driver, the incoming driver and the inspector.
        self.assertIn('التوقيع', html)
        for signer in (self.trailer_driver.name, self.khalid.name, inspection.inspected_by_id.name):
            self.assertIn(signer, html)
        self.assertIn('o_ksw_record_qr', html)

    def test_misuse_reported_by_mistake_is_received_as_condition_good(self):
        """VIF/2026/0007 (2026-12-13): Report Misuse pressed instead of
        Condition Good. One click on the form undoes it."""
        Inspection = self.env['ksw.vehicle.inspection']
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        receipt.with_user(self.workshop).action_start()
        receipt.with_user(self.workshop).action_receipt_misuse()
        inspection = receipt.x_inspection_id
        self.assertIn(inspection, Inspection.with_user(self.workshop).search(self.PENDING))
        with self.assertRaises(UserError):  # the workshop's button
            inspection.with_user(self.user_a).action_condition_good()
        inspection.with_user(self.workshop).action_condition_good()
        self.assertEqual(inspection.state, 'cancelled')
        self.assertFalse(receipt.x_inspection_id)
        self.assertNotIn(inspection, Inspection.with_user(self.workshop).search(self.PENDING))
        # Received exactly as Condition Good: the handover is issued, no one charged.
        form = receipt.x_custody_request_ids
        self.assertEqual((receipt.x_receipt_step, form.state, form.inspection_id),
                         ('handover', 'workshop', Inspection))
        with self.assertRaises(UserError):  # once only
            inspection.with_user(self.workshop).action_condition_good()

    def test_isuzu_checklist_cannot_be_withdrawn_as_condition_good(self):
        receipt = self._change(self.khalid)
        receipt.with_user(self.workshop).action_start()
        with self.assertRaises(UserError):
            receipt.x_inspection_id.with_user(self.workshop).action_condition_good()
        self.assertEqual(receipt.x_inspection_id.state, 'workshop')

    def test_isuzu_handover_needs_the_new_users_signed_copy(self):
        receipt = self._change(self.khalid)
        receipt.with_user(self.workshop).action_start()
        inspection = receipt.x_inspection_id
        # Scanned at the receipt (the outgoing driver signs): not the new user's copy.
        inspection.with_user(self.workshop).action_upload_signed_scan([_page()])
        self._findings(inspection)
        form = receipt.x_custody_request_ids
        self.assertEqual((form.state, form.inspection_id), ('workshop', inspection))
        self.assertTrue(form.x_needs_signed_copy)
        form.sudo().x_step_since = form.x_step_since + timedelta(seconds=5)  # reached the workshop after that scan
        form.invalidate_recordset(['x_signed_copy_ok'])
        self.assertFalse(form.x_signed_copy_ok)
        with self.assertRaisesRegex(UserError, 'upload the signed copy'):
            form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual(form.with_user(self.workshop).action_print_inspection()['report_name'],
                         'KSW_vehicle_custody.report_vehicle_inspection')
        self.assertEqual(form.with_user(self.workshop).action_upload_signed_copy()['tag'],
                         'ksw_vehicle_custody.document_scanner')
        with self.assertRaises(UserError):
            form.with_user(self.user_a).action_upload_signed_copy()
        form.sudo().x_step_since = form.x_step_since - timedelta(seconds=10)
        inspection.with_user(self.workshop).action_upload_signed_scan([_page()])
        form.invalidate_recordset(['x_signed_copy_ok'])
        self.assertTrue(form.x_signed_copy_ok)
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual((form.state, self.truck.x_custodian_id), ('done', self.khalid))
        self.assertEqual(receipt.state, 'completed')

    # Handover only: nobody holds the vehicle --------------------------------
    def test_a_vehicle_nobody_holds_is_only_handed_over(self):
        self.truck._ksw_set_custodian(self.env['hr.employee'])
        form = self._change(self.khalid)
        self.assertEqual(form._name, 'ksw.vehicle.custody.request')
        self.assertEqual((form.kind, form.state, form.new_employee_id), ('driver_change', 'workshop', self.khalid))
        self.assertEqual(form.workshop_request_id.x_receipt_reason, 'handover')  # its card: nothing to receive
        self.assertFalse(form._ksw_last_receipt(self.truck))
        self.assertFalse(form.x_needs_signed_copy)  # no inspection to sign
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        self.assertEqual(form.workshop_request_id.state, 'completed')

    # Both, across departments: the GM's transfer ------------------------------
    def test_transfer_receipt_then_receiving_departments_handover(self):
        request, receipt = self._release('transfer')
        self.assertEqual(receipt.x_receipt_reason, 'transfer')
        receipt.with_user(self.workshop).action_start()
        self._findings(receipt.x_inspection_id)
        move = self.truck.x_pending_move_id
        form = move.sudo().x_custody_request_ids
        self.assertEqual((form.kind, form.state, form.department_id, form.workshop_request_id),
                         ('receive', 'draft', self.dept_b, receipt))
        self.assertEqual((receipt.x_receipt_step, receipt.state), ('handover', 'in_progress'))
        self.assertIn(form, self.env['ksw.vehicle.custody.request'].with_user(self.user_b).search(self.PENDING))
        self.assertFalse(self.env['ksw.vehicle.custody.request'].with_user(self.user_a).search([('id', '=', form.id)]))
        form.with_user(self.user_b).write({'new_employee_id': self.khalid.id})
        with self.assertRaisesRegex(UserError, 'not in VC Bravo'):  # the receiving department's own driver
            form.with_user(self.user_b).action_submit()
        form.with_user(self.user_b).write({'new_employee_id': self.bravo_driver.id})
        form.with_user(self.user_b).action_submit()
        self.assertEqual((form.state, form.license_type, form.inspection_id), ('workshop', 'نقل ثقيل',
                                                                               receipt.x_inspection_id))
        self._hand_over(form)
        self.assertEqual(move.state, 'done')  # arrival: no separate confirmation
        self.assertEqual((self.truck.x_department_id, self.truck.x_custodian_id), (self.dept_b, self.bravo_driver))
        self.assertEqual(receipt.state, 'completed')

    def test_pool_vehicle_is_only_handed_over_with_its_inspection(self):
        request, receipt = self._release('holding')
        self._receive(receipt)
        addition = self.env['ksw.fleet.request'].with_user(self.user_b).create({
            'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'More work',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'isuzu', 'quantity': 1, 'need': 'vehicle'})]})
        addition.action_submit()
        self.env['ksw.fleet.allocate.wizard'].with_user(self.gm).create({
            'addition_line_id': addition.addition_line_ids.id, 'mode': 'internal',
            'vehicle_ids': [(6, 0, self.truck.ids)]}).action_confirm()
        form = self.env['ksw.vehicle.custody.request'].search([('vehicle_id', '=', self.truck.id), ('kind', '=', 'receive')])
        self.assertFalse(form.workshop_request_id)  # no second receipt: it is already in
        self.assertEqual(form.inspection_id, receipt.x_inspection_id)  # what the new user signs
        self.assertIn('holding pool', form.previous_holder)
        form.with_user(self.user_b).write({'new_employee_id': self.bravo_driver.id})
        form.with_user(self.user_b).action_submit()
        self._hand_over(form)
        self.assertEqual(self.truck.x_custodian_id, self.bravo_driver)

    def test_admin_unblocks_every_step(self):
        """The system administrator can move each step on; the steps stay in
        their owners' inbox, not the administrator's."""
        admin = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_admin', 'login': 'vc_admin',
            'group_ids': [(6, 0, [self.env.ref('base.group_system').id])]})
        request, receipt = self._release('transfer')
        self._receive(receipt)  # starting a workshop request is the workshop manager's (KSW_workshop)
        form = self.truck.x_pending_move_id.sudo().x_custody_request_ids
        mine = form.with_user(admin)
        self.assertTrue(mine.x_is_admin and mine.x_can_supervisor)
        self.assertFalse(form.with_user(self.user_b).x_is_admin)
        mine.write({'new_employee_id': self.bravo_driver.id})
        mine.action_submit()
        self.assertNotIn(form, self.env['ksw.vehicle.custody.request'].with_user(admin).search(self.PENDING))
        self._hand_over(form, user=admin)

    def test_previous_user_is_who_holds_the_vehicle(self):
        """Never typed: the custodian, the driver a workshop visit holds it for,
        the receipt that holds it, or why nobody holds it."""
        Form = self.env['ksw.vehicle.custody.request']
        self.assertEqual(Form._ksw_previous_holder(self.truck)['previous_holder'], 'VC Ahmed')
        visit = self._visit()
        visit.with_user(self.workshop).action_start()
        self.truck.invalidate_recordset(['x_at_workshop_request_id'])
        self.assertIn(visit.name, Form._ksw_previous_holder(self.truck)['previous_holder'])
        _fill_report(self.env, visit)
        visit.with_user(self.workshop).action_complete()
        self.truck.invalidate_recordset(['x_at_workshop_request_id'])
        receipt = self._change(self.khalid)
        self.assertEqual(receipt.x_outgoing_holder, 'VC Ahmed')
        receipt.with_user(self.workshop).action_start()
        self.truck.invalidate_recordset(['x_received_request_id'])
        self.assertIn(receipt.name, Form._ksw_previous_holder(self.truck)['previous_holder'])
        self._findings(receipt.x_inspection_id)
        form = receipt.x_custody_request_ids
        self.assertEqual((form.previous_employee_id, form.previous_iqama), (self.ahmed, '2400000001'))
        with self.assertRaisesRegex(UserError, 'not typed'):
            form.with_user(self.user_a).write({'previous_employee_id': self.khalid.id})
        # Stopped: not offered for a driver change at all.
        trailer = self._trailer(self.trailer_driver)
        trailer.with_user(self.user_a).action_mark_stopped()
        self.assertNotIn(trailer, self._wizard(self.khalid, self.truck).allowed_vehicle_ids)
        self.assertIn('stopped', Form._ksw_previous_holder(trailer)['previous_holder'])

    def test_keep_opens_nothing(self):
        request, receipt = self._release('keep', note='Still needed')
        self.assertFalse(receipt)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    def test_handover_forms_are_never_raised_by_hand(self):
        Form = self.env['ksw.vehicle.custody.request']
        for kind in ('driver_change', 'hand_in', 'receive'):
            with self.assertRaisesRegex(UserError, 'not raised by hand'):
                Form.with_user(self.user_a).create({'kind': kind, 'vehicle_id': self.truck.id})
        with self.assertRaisesRegex(UserError, 'not a vehicle of your departments'):
            self._change(self.bravo_driver, user=self.user_b)
        menu = self.env.ref('KSW_vehicle_custody.menu_vehicle_custody_driver_change')
        self.assertEqual(menu.action, self.env.ref('KSW_vehicle_custody.action_ksw_vehicle_driver_change_wizard'))

    def test_inspection_starts_from_the_last_reading(self):
        """The clutch was 20% when Khalid took it and 30% when he hands it back:
        10% happened under him."""
        first = self._change(self.khalid)
        first.with_user(self.workshop).action_start()
        self.assertFalse(first.x_inspection_id.baseline_id)  # nothing earlier: it is the starting point
        clutch = first.x_inspection_id.line_ids[:1]
        clutch.with_user(self.workshop).percent = 20
        self._findings(first.x_inspection_id)
        self._values(first.x_inspection_id)
        self._hand_over(first.x_custody_request_ids)
        self.assertEqual((clutch.previous_percent, clutch.percent_change), (0, 20))
        self._licence(self.ahmed)
        second = self._change(self.ahmed)
        second.with_user(self.workshop).action_start()
        line = second.x_inspection_id.line_ids.filtered(lambda l: l.item_id == clutch.item_id)
        self.assertEqual(second.x_inspection_id.baseline_id, first.x_inspection_id)
        self.assertEqual((line.previous_percent, line.percent, line.percent_change), (20, 20, 0))
        line.with_user(self.workshop).percent = 30
        self.assertEqual(line.percent_change, 10)
        self.assertEqual(second.x_inspection_id.previous_employee_id, self.khalid)
        report = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.action_report_vehicle_inspection', second.x_inspection_id.ids)[0].decode()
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
        form = self.env['ksw.vehicle.custody.request']._ksw_issue(self.truck, 'driver_change')
        self.assertEqual(form.history_start, self.truck.x_custody_ids.filtered(
            lambda c: c.employee_id == self.ahmed).date_from)
        html = str(form.with_user(self.user_a).history_html)  # read as the department, no workshop access
        self.assertIn(repair.name, html)
        self.assertIn('Clutch plate', html)
        self.assertNotIn('فلتر زيت', html)
        self.assertNotIn(service.name, html)
        self.assertNotIn(oil_change.name, html)
        self.assertIn('2 oil / filter services', html)
        self.assertIn('500.00', html)

    def test_workshop_returns_the_handover_to_the_supervisor(self):
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        form = self._receive(receipt)
        with self.assertRaises(UserError):  # HR has no step to return from
            self.env['ksw.vehicle.custody.refuse.wizard'].with_user(self.hr).create(
                {'request_id': form.id, 'reason': 'x'}).action_confirm()
        self.env['ksw.vehicle.custody.refuse.wizard'].with_user(self.workshop).create(
            {'request_id': form.id, 'reason': 'Driver did not come'}).action_confirm()
        self.assertEqual((form.state, form.refuse_reason), ('draft', 'Driver did not come'))
        self.assertIn(form, self.env['ksw.vehicle.custody.request'].with_user(self.user_a).search(self.PENDING))
        self.assertFalse(trailer.x_custodian_id)  # still at the workshop
        # The supervisor keeps it at the workshop for now: the receipt closes.
        form.with_user(self.user_a).action_park()
        self.assertEqual((form.state, receipt.state), ('cancelled', 'completed'))
        self.assertFalse(trailer.x_custodian_id)
        # Later: nobody holds it, so a driver change is a handover only.
        later = self._change(self.khalid, trailer)
        self.assertEqual((later._name, later.state), ('ksw.vehicle.custody.request', 'workshop'))
        later.with_user(self.workshop).action_confirm_handover()
        self.assertEqual(trailer.x_custodian_id, self.khalid)

    def test_one_driver_one_vehicle(self):
        other = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS2', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        other._ksw_set_custodian(self.khalid)
        wizard = self._wizard(self.khalid)
        self.assertNotIn(self.khalid.id, wizard.allowed_new_employee_ids.ids)  # not even offered
        self.assertNotIn(self.ahmed.id, wizard.allowed_new_employee_ids.ids)  # the current custodian
        with self.assertRaisesRegex(UserError, 'already answers for VC-IS2'):
            wizard.action_confirm()
        with self.assertRaisesRegex(UserError, 'as many vehicles as he may hold'):
            self.truck._ksw_set_custodian(self.khalid)
        tedder = self.env['ksw.fleet.vehicle'].create({'name': 'VC-TD1', 'vehicle_type': 'tank'})
        tedder._ksw_set_custodian(self.khalid)  # a Tedder is nobody's second vehicle

    def test_vehicle_papers_before_it_changes_hands(self):
        bare = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS9', 'vehicle_type': 'isuzu',
                                                     'x_department_id': self.dept_a.id})
        bare.sudo().write({'client_id': self.env.company.partner_id.id, 'state': 'confirmed',
                           'x_registration_type': 'public'})
        bare._ksw_set_custodian(self.env['hr.employee'].create({'name': 'VC Bare', 'department_id': self.dept_a.id}))
        codes = {t.code for t, _s in bare._ksw_handover_gaps()[bare.id]}
        self.assertTrue({'istimara', 'insurance', 'mvpi', 'operation_card'} <= codes)
        wizard = self._wizard(self.khalid, bare)
        with self.assertRaisesRegex(RedirectWarning, r'VC-IS9: Operation Card \(missing\)'):
            wizard.action_confirm()
        wizard.action_request_documents()
        requests = self.env['ksw.document.request'].search([('vehicle_id', '=', bare.id)])
        self.assertEqual(set(requests.type_id.mapped('code')), codes)
        self.assertTrue(all(r.requested_by_id == self.user_a for r in requests))
        with self.assertRaisesRegex(UserError, 'HR has DR/'):
            wizard.action_confirm()
        for request in requests:
            action = request.action_register()  # the Add Document dialog, owner and type filled
            self.env[action['res_model']].with_context(action['context']).create({
                'number': 'N-%s' % request.id, 'expiry_date': date.today() + timedelta(days=200)}).action_renew()
        receipt = self.env['ksw.workshop.request'].browse(wizard.action_confirm()['res_id'])
        self._hand_over(self._receive(receipt))
        self.assertEqual(bare.x_custodian_id, self.khalid)

    def test_a_paper_hr_does_not_block_on_lets_the_handover_go(self):
        """IS363, 2026-12-23: the tank licence cannot be issued for now. HR
        sets it to Warn Only: the driver change goes on, says what is
        missing, and the done form keeps it on record."""
        tank_licence = self.env.ref('KSW_documents.type_water_tank_licence')
        tank_licence.write({'required_for': 'water_tankers', 'handover_rule': 'block'})
        tanker = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS363', 'vehicle_type': 'isuzu',
                                                       'x_department_id': self.dept_a.id})
        tanker.sudo().write({'client_id': self.env.company.partner_id.id, 'state': 'confirmed',
                             'x_registration_type': 'public'})
        tanker._ksw_set_custodian(self.env['hr.employee'].create({'name': 'VC Tanker', 'department_id': self.dept_a.id}))
        _register_papers(self.env, tanker)
        self.env['ksw.document'].search([('vehicle_id', '=', tanker.id), ('type_id', '=', tank_licence.id)]).unlink()
        wizard = self._wizard(self.khalid, tanker)
        with self.assertRaisesRegex(RedirectWarning, r'VC-IS363: Water Tank Licence \(missing\)'):
            wizard.action_confirm()
        self.assertFalse(wizard.document_warning)

        tank_licence.handover_rule = 'warn'
        wizard = self._wizard(self.khalid, tanker)
        self.assertEqual(wizard.document_warning, 'VC-IS363: Water Tank Licence (missing)')
        form = self._receive(self.env['ksw.workshop.request'].browse(wizard.action_confirm()['res_id']))
        self.assertEqual(form.with_user(self.workshop).x_document_warning, 'VC-IS363: Water Tank Licence (missing)')
        self._hand_over(form)
        self.assertEqual(tanker.x_custodian_id, self.khalid)
        self.assertFalse(form.x_document_warning)
        self.assertIn('Water Tank Licence (missing)', ''.join(form.message_ids.mapped('body')))
        # Still HR's to get: it stays on the Renewals list.
        self.assertEqual(self.env['ksw.document.requirement'].search(
            [('vehicle_id', '=', tanker.id), ('type_id', '=', tank_licence.id)]).status, 'missing')

        tank_licence.handover_rule = 'none'
        self.assertFalse(self._wizard(self.khalid, tanker).document_warning)

    def test_the_licence_check_follows_the_page_everywhere(self):
        """The picker, the class check and the register check read one rule."""
        licence = self.env.ref('KSW_documents.type_driving_licence')
        licence.write({'required_for': 'custodians', 'handover_rule': 'block'})
        rookie = self.env['hr.employee'].create({'name': 'VC Rookie', 'department_id': self.dept_a.id})
        wizard = self._wizard(rookie)
        self.assertNotIn(rookie.id, wizard.allowed_new_employee_ids.ids)
        licence.handover_rule = 'warn'
        wizard = self._wizard(rookie)
        self.assertIn(rookie.id, wizard.allowed_new_employee_ids.ids)
        self.assertIn('VC Rookie: Driving Licence (missing)', wizard.document_warning)
        self._licence(rookie, licence_class='خاصة')  # a private licence does not drive a truck
        wizard = self._wizard(rookie)
        self.assertIn('needs', wizard.document_warning)
        self._hand_over(self._receive(self.env['ksw.workshop.request'].browse(wizard.action_confirm()['res_id'])))
        self.assertEqual(self.truck.x_custodian_id, rookie)

    def test_lists_offer_the_named_department_only(self):
        """KSWCO: the GM is named on Sales, above three branches with their
        own supervisors: he was offered 115 vehicles instead of Sales' 6."""
        branch = self.env['hr.department'].create(
            {'name': 'VC Branch', 'parent_id': self.dept_a.id, 'x_fleet_holder': True})
        theirs = self.env['ksw.fleet.vehicle'].create(
            {'name': 'VC-IS8', 'vehicle_type': 'isuzu', 'x_department_id': branch.id})
        theirs._ksw_set_custodian(self.trailer_driver)
        for model in ('ksw.vehicle.driver.change.wizard', 'ksw.vehicle.replacement.wizard'):
            Wizard = self.env[model]
            mine = Wizard.with_user(self.user_a).new({}).allowed_vehicle_ids._origin.ids
            self.assertIn(self.truck.id, mine)
            self.assertNotIn(theirs.id, mine)
            self.assertIn(theirs.id, Wizard.with_user(self.hr).new({}).allowed_vehicle_ids._origin.ids)
        with self.assertRaises(UserError):
            self._wizard(self.khalid, theirs).action_confirm()
        # What the branch waits for still reaches whoever is named above it.
        self.assertIn(self.user_a, branch._ksw_fleet_users())

    def test_hr_allows_one_driver_two_vehicles(self):
        other = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS4', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        other._ksw_set_custodian(self.khalid)
        with self.assertRaisesRegex(UserError, 'Say why'):
            self.khalid.write({'x_vehicle_limit': 2})
        self.khalid.write({'x_vehicle_limit': 2, 'x_vehicle_limit_reason': 'Runs two Isuzus on one route'})
        self.assertIn(self.khalid.id, self._wizard(self.khalid).allowed_new_employee_ids.ids)
        self._hand_over(self._receive(self._change(self.khalid)))
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        third = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS5', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        with self.assertRaisesRegex(UserError, r'may hold \(2\)'):
            third._ksw_set_custodian(self.khalid)

    def test_new_user_spoken_for_and_one_open_request(self):
        spare = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS3', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        spare._ksw_set_custodian(self.env['hr.employee'].create({'name': 'VC Spare', 'department_id': self.dept_a.id}))
        _register_papers(self.env, spare)
        receipt = self._change(self.khalid)
        with self.assertRaisesRegex(UserError, 'already'), self.env.cr.savepoint():  # one open request per vehicle
            self._change(self._new_driver())
        # Khalid is spoken for by the receipt that will hand VC-IS1 to him.
        self.assertNotIn(self.khalid.id, self._wizard(self._new_driver(), spare).allowed_new_employee_ids.ids)
        with self.assertRaisesRegex(UserError, 'already the new user of VC-IS1'), self.env.cr.savepoint():
            self._change(self.khalid, spare)
        # The department drops its own driver change before the vehicle comes in.
        with self.assertRaises(UserError):
            receipt.with_user(self.workshop).action_cancel_receipt()
        receipt.with_user(self.user_a).action_cancel_receipt()
        self.assertEqual(receipt.state, 'rejected')
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertEqual(self._change(self.khalid, spare)._name, 'ksw.workshop.request')

    def _new_driver(self):
        employee = self.env['hr.employee'].create({'name': 'VC New %s' % self.env['hr.employee'].search_count([]),
                                                   'department_id': self.dept_a.id})
        self._licence(employee)
        return employee

    def test_new_user_licence_from_the_register(self):
        newcomer = self.env['hr.employee'].create({'name': 'VC Newcomer', 'department_id': self.dept_a.id})
        wizard = self._wizard(newcomer)
        with self.assertRaises(RedirectWarning) as caught:
            wizard.action_confirm()
        self.assertEqual(caught.exception.args[1], 'KSW_vehicle_custody.action_request_driver_change_documents')
        wizard.action_request_documents()
        dr = self.env['ksw.document.request'].search([('employee_id', '=', newcomer.id)])
        self.assertEqual(dr.state, 'requested')
        with self.assertRaisesRegex(UserError, 'HR has DR/'):
            wizard.action_confirm()
        self._licence(newcomer, licence_class='خاصة')  # a private licence does not drive a truck
        with self.assertRaisesRegex(UserError, 'needs'):
            wizard.action_confirm()
        self._licence(newcomer, licence_class='نقل خفيف', expiry=date.today() + timedelta(days=400))
        self._hand_over(self._receive(self.env['ksw.workshop.request'].browse(wizard.action_confirm()['res_id'])))
        self.assertEqual(self.truck.x_custodian_id, newcomer)

    def test_new_driver_offered_only_with_a_licence_for_the_vehicle(self):
        """The picker offers who may drive it: a trailer heavy, an Isuzu light
        or heavy, a private car any class. No licence, not offered."""
        Employee = self.env['hr.employee']
        none, private, light, heavy = (Employee.create({'name': 'VC Lic %s' % n, 'department_id': self.dept_a.id})
                                       for n in ('none', 'private', 'light', 'heavy'))
        self._licence(private, licence_class='خاصة')
        self._licence(light, licence_class='نقل خفيف')
        self._licence(heavy, licence_class='نقل ثقيل')
        Vehicle = self.env['ksw.fleet.vehicle']
        car = Vehicle.create({'name': 'VC-CAR1', 'vehicle_type': 'other', 'x_registration_type': 'private',
                              'x_department_id': self.dept_a.id})
        for vehicle, offered in ((self._trailer(self.trailer_driver), {heavy}), (self.truck, {light, heavy}),
                                 (car, {private, light, heavy})):
            allowed = set(self.env['hr.employee'].browse(
                self._wizard(self.khalid, vehicle).allowed_new_employee_ids.ids)) & {none, private, light, heavy}
            self.assertEqual(allowed, offered, vehicle.name)

    def test_handover_form_prints_in_the_company_layout(self):
        form = self._receive(self._change(self.khalid))
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.report_vehicle_custody', form.ids)[0].decode()
        self.assertIn('Vehicle Handover Form', html)
        self.assertIn('VC Khalid', html)
        self.assertNotIn('التوقيع', html)  # the handover form is not signed by hand
        self.assertIn('o_report_layout', html)
        self.assertIn('o_ksw_record_qr', html)
        self.assertIn('Not complete', html)

    def test_signed_copy_scanned_from_the_phone(self):
        """Scanned pages become one PDF on the inspection; a refusal needs a
        reason; only the workshop uploads, and never by a plain write."""
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        receipt.with_user(self.workshop).action_start()
        receipt.with_user(self.workshop).action_receipt_misuse()
        inspection = receipt.x_inspection_id.with_user(self.workshop)
        self.assertTrue(inspection.x_can_scan)
        self.assertEqual(inspection.action_scan_signed_copy()['tag'], 'ksw_vehicle_custody.document_scanner')
        with self.assertRaisesRegex(UserError, 'did not sign'):
            inspection.action_upload_signed_scan([_page()], refused_to_sign=True)
        inspection.action_upload_signed_scan([_page(), _page('grey')], refused_to_sign=True,
                                             refusal_reason='Asked twice, left the workshop')
        scan = inspection.signed_scan_ids
        self.assertEqual((len(scan), scan.mimetype), (1, 'application/pdf'))
        self.assertTrue(scan.raw.startswith(b'%PDF'))
        self.assertEqual((inspection.signed_scan_by_id, inspection.refused_to_sign), (self.workshop, True))
        html = self.env['ir.actions.report']._render_qweb_html(
            'KSW_vehicle_custody.action_report_vehicle_inspection', inspection.ids)[0].decode()
        self.assertIn('Asked twice, left the workshop', html)
        inspection.action_upload_signed_scan([_page()])
        self.assertNotEqual(inspection.signed_scan_ids, scan)
        self.assertFalse(inspection.refused_to_sign)
        with self.assertRaisesRegex(UserError, 'buttons'):
            inspection.write({'refused_to_sign': True})
        with self.assertRaisesRegex(UserError, 'workshop that holds'):
            receipt.x_inspection_id.with_user(self.user_a).action_upload_signed_scan([_page()])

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

    def test_the_intent_goes_straight_to_the_gm(self):
        request = self.env['ksw.fleet.request'].with_user(self.user_a).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'x',
            'release_line_ids': [(0, 0, {'vehicle_id': self.truck.id})]})
        request.action_submit()
        pending = [('x_is_pending_my_action', '=', True)]
        Requests = self.env['ksw.fleet.request']
        self.assertIn(request, Requests.with_user(self.gm).search(pending))
        self.assertNotIn(request, Requests.with_user(self.hr).search(pending))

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
        _fill_report(self.env, visit)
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
        # A tedder follows the trailer pulling it, leave included.
        head, tedder = self.env['ksw.fleet.vehicle'].create([
            {'name': 'VC-T1', 'vehicle_type': 'trailer', 'x_department_id': self.dept_a.id},
            {'name': 'VC-K1', 'vehicle_type': 'tank'}])
        tedder._ksw_couple(head)
        head.with_context(ksw_custody_unchecked=True)._ksw_set_custodian(self.khalid)
        self.assertEqual(Request._custody_driver(tedder), self.khalid)
        head.with_context(ksw_custody_unchecked=True)._ksw_set_custodian(self.ahmed)
        self.assertFalse(Request._custody_driver(tedder))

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

    def test_todos_skip_admin(self):
        """admin holds the workshop and HR roles for system access: no to-do for him."""
        admin = self.env.ref('base.user_admin')
        admin.sudo().group_ids = [(4, self.env.ref('KSW_workshop.group_workshop_manager').id),
                                  (4, self.env.ref('KSW_vehicle_custody.group_custody_hr').id),
                                  (4, self.env.ref('KSW_vehicle_custody.group_custody_accounting').id)]
        receipt = self._change(self.khalid)
        receipt.with_user(self.workshop).action_start()
        inspection = receipt.x_inspection_id
        self.assertIn(self.workshop, inspection.activity_ids.user_id)
        self.assertNotIn(admin, inspection.activity_ids.user_id)
        self._findings(inspection)
        self.assertIn(self.accounting, inspection.activity_ids.user_id)
        form = receipt.x_custody_request_ids
        self.assertIn(self.workshop, form.activity_ids.user_id)
        self.assertNotIn(self.hr, form.activity_ids.user_id)  # HR has no step before Done
        self.assertNotIn(admin, form.activity_ids.user_id)
        self._hand_over(form)
        self.assertIn(self.hr, form.activity_ids.user_id)  # logisti.sa and TAMM
        self.assertNotIn(admin, form.activity_ids.user_id)

    def test_workshop_staff_see_their_own_workshop_only(self):
        Workshop = self.env['ksw.workshop']
        nabiya, other = Workshop._main(), Workshop.create({'name': 'VC Other Workshop'})
        self.dept_a.x_workshop_id = other
        other_mgr = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_other_ws', 'login': 'vc_other_ws',
            'group_ids': [(6, 0, [self.env.ref('KSW_workshop.group_workshop_manager').id])],
            'x_workshop_ids': [(6, 0, other.ids)]})
        self.workshop.sudo().x_workshop_ids = [(6, 0, nabiya.ids)]
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        self.assertEqual(receipt.workshop_id, other)
        Receipt, Form = self.env['ksw.workshop.request'], self.env['ksw.vehicle.custody.request']
        self.assertIn(receipt, Receipt.with_user(other_mgr).search(self.PENDING))
        self.assertNotIn(receipt, Receipt.with_user(self.workshop).search(self.PENDING))
        form = self._receive(receipt, user=other_mgr)
        self.assertEqual(form.workshop_id, other)
        self.assertIn(form, Form.with_user(other_mgr).search(self.PENDING))
        self.assertNotIn(form, Form.with_user(self.workshop).search(self.PENDING))
        self.assertFalse(Form.with_user(self.workshop).search([('id', '=', form.id)]))
        with self.assertRaises(UserError):
            form.with_user(self.workshop).action_confirm_handover()
        form.with_user(other_mgr).action_confirm_handover()

    def test_custody_passes_to_the_workshop_when_the_vehicle_comes_in(self):
        """User, 2026-12-07: from the moment the receipt is started the
        vehicle is out of the driver's custody and in the workshop's; it
        passes to the new user at the handover."""
        receipt = self._change(self.khalid)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        receipt.with_user(self.workshop).action_start()
        self.assertFalse(self.truck.x_custodian_id)
        history = self.truck.x_custody_ids.sorted('id')
        self.assertTrue(history[-1].date_to)  # Ahmed's custody closed
        self._findings(receipt.x_inspection_id)
        self.assertFalse(self.truck.x_custodian_id)
        self._hand_over(receipt.x_custody_request_ids)
        self.assertEqual(self.truck.x_custodian_id, self.khalid)

    def test_isuzu_damage_goes_to_the_leave_clearance(self):
        request, receipt = self._release('holding')
        self._receive(receipt)
        inspection = receipt.x_inspection_id
        self._values(inspection, values={inspection.line_ids[0].name: 400})
        self.assertEqual((inspection.charge_kind, inspection.charge_employee_id, inspection.clearance_state),
                         ('clearance', self.ahmed, 'pending'))
        clearance = self.env.ref('KSW_vehicle_custody.action_ksw_vehicle_inspection_clearance')
        self.assertIn(inspection, self.env['ksw.vehicle.inspection'].with_user(self.accounting).search(
            safe_eval(clearance.domain) + [('clearance_state', '=', 'pending')]))

    def test_nothing_to_charge_without_a_value(self):
        request, receipt = self._release('holding')
        self._receive(receipt)
        self._values(receipt.x_inspection_id)
        self.assertEqual(receipt.x_inspection_id.charge_kind, 'none')

    def test_release_refused_while_a_request_is_open(self):
        receipt = self._change(self.khalid)
        request = self.env['ksw.fleet.request'].with_user(self.user_a).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'x',
            'release_line_ids': [(0, 0, {'vehicle_id': self.truck.id})]})
        with self.assertRaisesRegex(UserError, 'finish or cancel it before releasing'):
            request.action_submit()
        receipt.with_user(self.user_a).action_cancel_receipt()
        request.action_submit()
        self.assertEqual(request.state, 'submitted')

    def _vacation(self, employee):
        if 'x_return_state' not in self.env['hr.leave']._fields:
            self.skipTest('No return tracking (KSW_annual_leave) installed.')
        leave_type = self.env['hr.leave.type'].create({'name': 'VC Vacation', 'requires_allocation': False})
        return self.env['hr.leave'].sudo().create({
            'employee_id': employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date.today(), 'request_date_to': date.today() + timedelta(days=30)})

    def _vacation_relief_on(self):
        self.env['ir.config_parameter'].sudo().set_param('KSW_vehicle_custody.vacation_relief', 'True')

    def test_vacation_raises_nothing_and_the_supervisor_decides(self):
        """User, 2026-12-26: no automatic receipt; the vehicle stays with its
        driver, on vacation or not, until its supervisor changes it."""
        Form, Receipt = self.env['ksw.vehicle.custody.request'], self.env['ksw.workshop.request']
        leave = self._vacation(self.ahmed)
        leave.sudo().write({'x_return_state': 'on_vacation'})
        self.assertFalse(Receipt.search([('vehicle_id', '=', self.truck.id)]))
        self.assertFalse(Form.search([('vehicle_id', '=', self.truck.id)]))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        # The supervisor's own decision still works while he is away.
        receipt = self._change(self.khalid)
        self.assertEqual((receipt.x_receipt_reason, receipt.x_change_reason), ('driver_change', 'vacation'))
        self._hand_over(self._receive(receipt))
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        # Back: nothing by itself either.
        leave.sudo().write({'x_return_state': 'hr_confirmed'})
        self.assertFalse(Receipt.search([('vehicle_id', '=', self.truck.id), ('state', 'in', ('new', 'in_progress'))]))
        self.assertEqual(self.truck.x_custodian_id, self.khalid)

    def test_vacation_relief_and_return_go_through_the_workshop(self):
        self._vacation_relief_on()
        leave = self._vacation(self.ahmed)
        Form, Receipt = self.env['ksw.vehicle.custody.request'], self.env['ksw.workshop.request']
        leave.sudo().write({'x_return_state': 'on_vacation'})
        receipt = Receipt.search([('x_leave_id', '=', leave.id)])
        self.assertEqual((receipt.x_receipt_reason, receipt.vehicle_id, receipt.x_outgoing_employee_id),
                         ('relief', self.truck, self.ahmed))
        self.assertFalse(Form.search([('leave_id', '=', leave.id)]))  # no handover before it is received
        leave.sudo().write({'x_return_state': 'on_vacation'})  # again: no second receipt
        self.assertEqual(Receipt.search_count([('x_leave_id', '=', leave.id)]), 1)
        relief = self._receive(receipt)
        self.assertEqual((relief.kind, relief.state, relief.owner_employee_id), ('relief', 'draft', self.ahmed))
        self.assertIn(relief, Form.with_user(self.user_a).search(self.PENDING))
        self.assertTrue(relief.activity_ids.filtered(lambda a: a.user_id == self.user_a))
        relief.with_user(self.user_a).new_employee_id = self.khalid
        relief.with_user(self.user_a).action_submit()
        self._hand_over(relief)
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        # Another relief driver: the vehicle comes in again first.
        other = self.env['hr.employee'].create({'name': 'VC Relief 2', 'department_id': self.dept_a.id})
        self._licence(other)
        relief.with_user(self.user_a).action_change_relief_driver()
        again = Receipt.search([('x_leave_id', '=', leave.id), ('state', '=', 'new')])
        self.assertEqual((again.x_receipt_reason, again.x_outgoing_employee_id), ('relief', self.khalid))
        second = self._receive(again)
        second.with_user(self.user_a).new_employee_id = other
        second.with_user(self.user_a).action_submit()
        self._hand_over(second)
        self.assertEqual(self.truck.x_custodian_id, other)
        # Back: it comes in from the relief driver and goes to Ahmed.
        self._licence(self.ahmed)
        leave.sudo().write({'x_return_state': 'hr_confirmed'})
        back_receipt = Receipt.search([('x_leave_id', '=', leave.id), ('x_receipt_reason', '=', 'relief_return')])
        self.assertEqual((back_receipt.x_outgoing_employee_id, back_receipt.x_new_employee_id), (other, self.ahmed))
        back = self._receive(back_receipt)
        self.assertEqual((back.kind, back.state, back.new_employee_id), ('relief_return', 'workshop', self.ahmed))
        self._hand_over(back)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    def test_vacation_relief_kept_at_the_workshop_then_handed_back(self):
        self._vacation_relief_on()
        leave = self._vacation(self.ahmed)
        leave.sudo().write({'x_return_state': 'on_vacation'})
        receipt = self.env['ksw.workshop.request'].search([('x_leave_id', '=', leave.id)])
        relief = self._receive(receipt)
        relief.with_user(self.user_a).action_park()
        self.assertEqual((relief.state, relief.relief_parked, receipt.state), ('cancelled', True, 'completed'))
        self.assertFalse(self.truck.x_custodian_id)  # waits for its driver at the workshop
        self._licence(self.ahmed)
        leave.sudo().write({'x_return_state': 'hr_confirmed'})
        back = self.env['ksw.vehicle.custody.request'].search([('leave_id', '=', leave.id), ('kind', '=', 'relief_return')])
        self.assertEqual((back.state, back.new_employee_id, back.workshop_request_id.x_receipt_reason),
                         ('workshop', self.ahmed, 'handover'))
        self._hand_over(back)  # a handover only: it never left the workshop
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    def test_vacation_over_before_the_vehicle_came_in(self):
        self._vacation_relief_on()
        leave = self._vacation(self.ahmed)
        leave.sudo().write({'x_return_state': 'on_vacation'})
        receipt = self.env['ksw.workshop.request'].search([('x_leave_id', '=', leave.id)])
        leave.sudo().write({'x_return_state': 'hr_confirmed'})
        self.assertEqual(receipt.state, 'rejected')
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    def _told(self, record, before):
        return record.message_ids.filtered(lambda m: m.id not in before).partner_ids

    def test_a_step_waiting_too_long_reminds_whoever_holds_it(self):
        """User, 2026-12-26: three days on, the holder; never the GMs."""
        Form = self.env['ksw.vehicle.custody.request']
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        receipt.sudo().message_subscribe(self.gm.partner_id.ids)  # his decision may have opened it
        receipt.sudo().x_receipt_since = fields.Datetime.now() - timedelta(days=4)
        before = receipt.message_ids.ids
        Form._cron_escalate()
        told = receipt.message_ids.filtered(lambda m: m.id not in before)
        self.assertIn('Waiting 4 days', told.body)
        # still to come in: the department brings it, the workshop receives it
        self.assertTrue({self.user_a.partner_id, self.workshop.partner_id} <= set(told.partner_ids))
        self.assertNotIn(self.gm.partner_id, told.notified_partner_ids)
        self.assertNotIn(self.user_b.partner_id, told.partner_ids)
        # at the workshop's handover: the workshop alone, on its own request
        form = self._receive(receipt)
        form.sudo().x_step_since = form.x_step_since - timedelta(days=4)
        form.invalidate_recordset(['x_step_days'])
        self.assertEqual(form.x_step_days, 4)
        before, card_before = form.message_ids.ids, receipt.message_ids.ids
        Form._cron_escalate()
        self.assertIn('Waiting 4 days', form.message_ids.filtered(lambda m: m.id not in before).body)
        self.assertFalse(self._told(form, before))
        self.assertIn(self.workshop.partner_id, self._told(receipt, card_before))
        self.assertNotIn(self.user_a.partner_id, self._told(receipt, card_before))
        Form._cron_escalate()  # not again the same day
        self.assertEqual(len(form.message_ids.filtered(lambda m: m.id not in before)), 1)

    def test_gm_gets_one_daily_list_of_his_own_unit(self):
        """One message a day: his undecided requests after 3 days, his unit's
        steps stuck for 7; another unit's go to its own GM."""
        Form, Message = self.env['ksw.vehicle.custody.request'], self.env['mail.message']
        Param = self.env['ir.config_parameter'].sudo()
        other_gm = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_gm_b', 'login': 'vc_gm_b', 'email': 'vc_gm_b@vc.test',
            'group_ids': [(6, 0, [self.env.ref('KSW_fleet_allocation.group_fleet_allocation_gm').id])]})
        boss = self.env['hr.employee'].create({'name': 'vc_gm_b', 'user_id': other_gm.id})
        self.dept_b.sudo().x_business_unit_id = self.env['ksw.business.unit'].sudo().create(
            {'name': 'VC Unit B', 'gm_id': boss.id})
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        request = self.env['ksw.fleet.request'].with_user(self.user_a).create({
            'request_type': 'release', 'department_id': self.dept_a.id, 'reason': 'x',
            'release_line_ids': [(0, 0, {'vehicle_id': self.truck.id})]})
        request.action_submit()

        def sent(user, days_stuck, days_undecided):
            Param.set_param('KSW_vehicle_custody.gm_report_sent_on', '')
            receipt.sudo().x_receipt_since = fields.Datetime.now() - timedelta(days=days_stuck)
            request.sudo().submitted_date = fields.Datetime.now() - timedelta(days=days_undecided)
            last = Message.search([], order='id desc', limit=1).id
            Form._cron_escalate()
            return Message.search([('id', '>', last), ('partner_ids', 'in', user.partner_id.ids)])

        early = sent(self.gm, 6, 2)
        self.assertNotIn(receipt.name, ' '.join(early.mapped('body')))
        self.assertNotIn(request.name, ' '.join(early.mapped('body')))
        report = sent(self.gm, 8, 4)
        self.assertEqual(len(report), 1)  # one list, not one message per vehicle
        self.assertIn(receipt.name, report.body)
        self.assertIn(request.name, report.body)
        self.assertIn(self.user_a.name, report.body)  # who holds it
        self.assertNotIn('nobody is named', report.body.split(receipt.name)[1].split('</li>')[0])
        self.assertFalse(sent(other_gm, 8, 4))  # not his unit
        last = Message.search([], order='id desc', limit=1).id
        Form._cron_escalate()  # not again the same day
        self.assertFalse(Message.search([('id', '>', last), ('partner_ids', 'in', self.gm.partner_id.ids)]))
        # The department moves to the other unit: its GM is told, not the first.
        self.dept_a.sudo().x_business_unit_id = self.dept_b.x_business_unit_id
        self.assertIn(receipt.name, sent(other_gm, 8, 4).body)
        self.assertNotIn(receipt.name, ' '.join(sent(self.gm, 8, 4).mapped('body')))
        # Nobody named for the department: the list says so.
        step = {'record': receipt, 'vehicle': trailer, 'department': self.dept_a, 'users': self.env['res.users'],
                'since': receipt.x_receipt_since, 'days': 8}
        last = Message.search([], order='id desc', limit=1).id
        Form._ksw_send_gm_report(self.gm, [], [step], 7)
        self.assertIn('nobody is named', Message.search([('id', '>', last), ('partner_ids', 'in', self.gm.partner_id.ids)]).body)

    def test_gm_list_leaves_out_the_government_update(self):
        """logisti.sa / TAMM is HR's alone (user, 2026-12-10)."""
        Form = self.env['ksw.vehicle.custody.request']
        form = self._hand_over(self._receive(self._change(self.khalid, self._trailer(self.trailer_driver))))
        form.sudo().x_step_since = fields.Datetime.now() - timedelta(days=20)
        self.assertEqual(form.x_waiting_on, 'gov_update')
        self.assertNotIn(form, [s['record'] for s in Form._ksw_stuck_steps(7)])

    def test_overdue_government_update_goes_to_hr_alone_in_one_list(self):
        # KSWCO 2026-12-10: the GM got eight emails for HR's logisti.sa / TAMM step.
        Form = self.env['ksw.vehicle.custody.request']
        forms = Form
        omar = self.env['hr.employee'].create({'name': 'VC Omar', 'identification_id': '2400000009',
                                               'department_id': self.dept_a.id})
        self._licence(omar)
        for name, driver in (('VC-T1', self.khalid), ('VC-T2', omar)):
            trailer = self.env['ksw.fleet.vehicle'].create({'name': name, 'vehicle_type': 'trailer',
                                                            'x_department_id': self.dept_a.id})
            trailer._ksw_set_custodian(self.trailer_driver)
            _register_papers(self.env, trailer)
            forms |= self._hand_over(self._receive(self._change(driver, trailer)))
        self.assertEqual(set(forms.mapped('x_waiting_on')), {'gov_update'})
        (Form.sudo().search([('state', '=', 'done')]) - forms).write({'logisti_done': True, 'tamm_done': True})
        forms.sudo().x_step_since = fields.Datetime.now() - timedelta(days=4)
        Message = self.env['mail.message']
        before = Message.search([]).ids
        Form._cron_escalate()
        new = Message.search([('id', 'not in', before), ('model', '=', Form._name), ('res_id', 'in', forms.ids)])
        told = new.filtered('partner_ids')
        # one list per reader (one per language), both forms in it, HR alone
        hr = Form._gov_update_users().partner_id
        self.assertIn(self.hr.partner_id, hr)
        self.assertEqual(told.partner_ids, hr)
        for partner in hr:
            self.assertEqual(len(told.filtered(lambda m: partner in m.partner_ids)), 1)
        self.assertTrue(all(f.name in m.body for f in forms for m in told))
        self.assertNotIn(self.gm.partner_id, new.partner_ids)
        self.assertNotIn(self.user_a.partner_id, new.partner_ids)
        self.assertEqual(len(new.filtered(lambda m: 'HR has been reminded' in m.body)), 2)  # a note on each form
        Form._cron_escalate()  # not again the same day
        self.assertEqual(Message.search_count([('id', 'not in', before + new.ids), ('model', '=', Form._name),
                                               ('res_id', 'in', forms.ids)]), 0)

    def test_open_requests_overview_follows_each_apps_scope(self):
        mine = self._change(self.khalid)
        bravo_truck = self.env['ksw.fleet.vehicle'].create({'name': 'VC-B9', 'vehicle_type': 'trailer',
                                                            'x_department_id': self.dept_b.id})
        bravo_truck._ksw_set_custodian(self.bravo_driver)
        _register_papers(self.env, bravo_truck)
        other = self.env['hr.employee'].create({'name': 'VC Bravo 2', 'department_id': self.dept_b.id})
        self._licence(other)
        theirs = self._change(other, bravo_truck, user=self.user_b)
        Overview = self.env['ksw.vehicle.request.overview']
        Overview.init()
        rows = Overview.with_user(self.user_a).search([('res_model', '=', 'ksw.workshop.request')])
        self.assertIn(mine.id, rows.mapped('res_id'))
        self.assertNotIn(theirs.id, rows.mapped('res_id'))
        row = rows.filtered(lambda r: r.res_id == mine.id)
        self.assertEqual(row.waiting_for, 'Waiting for the Vehicle')
        self.assertFalse(row.x_is_pending_my_action)  # the workshop's step
        workshop_rows = Overview.with_user(self.workshop).search([('x_is_pending_my_action', '=', True)])
        self.assertIn(mine.id, workshop_rows.filtered(lambda r: r.res_model == 'ksw.workshop.request').mapped('res_id'))
        self.assertEqual(row.action_open()['res_id'], mine.id)

    def test_menu_sections_and_every_item_is_reachable(self):
        root = self.env.ref('KSW_vehicle_custody.menu_vehicle_custody_root')
        Menu = self.env['ir.ui.menu']
        expect = {
            self.user_a: {'menu_vehicle_custody_overview', 'menu_vehicle_custody_driver_change',
                          'menu_vehicle_custody_replacement',
                          'menu_vehicle_custody_receipts', 'menu_vehicle_custody_forms',
                          'menu_vehicle_custody_history', 'menu_vehicle_custody_documents'},
            self.accounting: {'menu_vehicle_custody_overview', 'menu_vehicle_custody_forms',
                              'menu_vehicle_custody_inspections', 'menu_vehicle_custody_clearance'},
            self.workshop: {'menu_vehicle_custody_overview', 'menu_vehicle_custody_receipts',
                            'menu_vehicle_custody_forms', 'menu_vehicle_custody_inspections',
                            'menu_vehicle_custody_history', 'menu_ksw_workshop_receipts'},
        }
        for user, items in expect.items():
            visible = Menu.with_user(user)._visible_menu_ids()
            top = Menu.browse(visible).filtered(lambda m: m.parent_id == root)
            self.assertLessEqual(len(top), 6, user.login)
            for xmlid in items:
                self.assertIn(self.env.ref('KSW_vehicle_custody.' + xmlid).id, visible, '%s: %s' % (user.login, xmlid))

    def test_receipts_are_on_home(self):
        source = self.env.ref('KSW_backend_theme.inbox_vehicle_receipts', raise_if_not_found=False)
        if not source:
            self.skipTest('Home (KSW_backend_theme) not installed.')
        receipt = self._change(self.khalid)
        domain = safe_eval(source.domain)
        Receipt = self.env['ksw.workshop.request']
        self.assertIn(receipt, Receipt.with_user(self.workshop).search(domain))
        receipt.with_user(self.workshop).action_start()  # an Isuzu: its step is on the inspection form now
        self.assertNotIn(receipt, Receipt.with_user(self.workshop).search(domain))

    def test_every_role_opens_its_forms_as_the_browser_does(self):
        """web_read with each form view's own field list, as each role: a field
        a role cannot read takes the whole form down (gotchas #31, implicit reads)."""
        receipt = self._change(self.khalid)
        receipt.with_user(self.workshop).action_start()
        inspection = receipt.x_inspection_id
        self._findings(inspection)
        form = receipt.x_custody_request_ids

        def open_as(user, record):
            Model = self.env[record._name].with_user(user)
            views = Model.get_views([(False, 'form')])
            fields = views['models'][record._name]['fields']
            spec = {f: {} for f in fields if fields[f]['type'] not in ('one2many', 'many2many')}
            return Model.browse(record.ids).web_read(spec)

        for user in (self.user_a, self.workshop, self.hr, self.accounting, self.gm):
            open_as(user, receipt)
        for user in (self.user_a, self.workshop, self.hr):
            open_as(user, form)
        for user in (self.user_a, self.workshop, self.hr, self.accounting, self.gm):
            open_as(user, inspection)
        wizard = self.env['ksw.vehicle.driver.change.wizard'].with_user(self.user_a)
        views = wizard.get_views([(self.env.ref('KSW_vehicle_custody.view_ksw_vehicle_driver_change_wizard_form').id, 'form')])
        spec = {f: {} for f in views['models'][wizard._name]['fields']}
        wizard.onchange({'vehicle_id': self.truck.id}, ['vehicle_id'], spec)

    def test_request_raised_before_the_receipt_completes_with_its_form(self):
        """WS48645 / HR12/2026/0672: a workshop request opened before
        2026-12-07 carries its handover form without being a receipt; once
        the form is done, the request completes like a receipt."""
        trailer = self._trailer(self.trailer_driver)
        old = self.env['ksw.workshop.request'].sudo().create({
            'employee_id': self.trailer_driver.id, 'client_id': trailer.client_id.id, 'vehicle_type': 'trailer',
            'vehicle_id': trailer.id, 'driver_id': self.trailer_driver.id,
            'workshop_id': self.env['ksw.workshop']._for_department(self.dept_a).id, 'description': 'Old checkup'})
        form = self.env['ksw.vehicle.custody.request'].sudo().create({
            'kind': 'driver_change', 'vehicle_id': trailer.id, 'new_employee_id': self.khalid.id,
            'state': 'workshop', 'workshop_request_id': old.id, 'workshop_id': old.workshop_id.id})
        old.with_user(self.workshop).action_start()
        self.assertFalse(old.x_receipt_reason)
        with self.assertRaisesRegex(UserError, 'Hand the vehicle over first'):
            _fill_report(self.env, old)
            old.with_user(self.workshop).action_complete()
        form.with_user(self.workshop).action_confirm_handover()
        self.assertEqual((form.state, old.state), ('done', 'completed'))
        # An ordinary visit is never completed by this.
        visit = self._visit()
        visit.with_user(self.workshop).action_start()
        visit._ksw_handover_closed()
        self.assertEqual(visit.state, 'in_progress')

    def test_inspection_shows_what_is_still_to_fill_and_the_plate_is_optional(self):
        """VIF 768: the workshop could not see where to write or what was missing;
        the plate may stay empty (user, 2026-12-07)."""
        receipt = self._change(self.khalid)
        receipt.with_user(self.workshop).action_start()
        inspection = receipt.x_inspection_id
        tank = inspection.line_ids.filtered(lambda l: l.line_type == 'tank')
        plate = inspection.line_ids.filtered(lambda l: l.line_type == 'text')
        self.assertTrue(plate.is_optional)
        self.assertEqual((tank.x_missing, tank.x_todo, plate.x_missing), (True, 'To fill', False))
        self.assertIn(tank.name, inspection.x_missing_names)
        with self.assertRaisesRegex(ValidationError, 'To fill'):
            inspection.with_user(self.workshop).action_send_to_accounting()
        tank.with_user(self.workshop).tank_state = 'sound'
        self.assertFalse(inspection.x_missing_names)
        inspection.with_user(self.workshop).action_send_to_accounting()  # the plate left empty
        dated = inspection.line_ids.filtered(lambda l: l.line_type == 'accounting')
        self.assertTrue(all(dated.mapped('x_missing')))  # now Accounting's dates are what is missing
        self.assertFalse(tank.x_missing)

    def test_workshop_adds_a_finding_with_every_column_sent(self):
        """The form sends a new line with all its columns, Accounting's empty
        date among them: that is not the workshop writing Accounting's field."""
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        receipt.with_user(self.workshop).action_start()
        receipt.with_user(self.workshop).action_receipt_misuse()
        inspection = receipt.x_inspection_id
        inspection.with_user(self.workshop).write({'line_ids': [(0, 0, {
            'name': 'Mirror', 'line_type': 'text', 'text_value': 'Broken', 'last_change_date': False,
            'value': 0, 'remark': False, 'percent': 0, 'tank_state': False, 'photo': False})]})
        self.assertEqual(inspection.line_ids.name, 'Mirror')
        with self.assertRaisesRegex(UserError, 'entered by Accounting'):  # a real date still is Accounting's
            inspection.with_user(self.workshop).write({'line_ids': [(0, 0, {
                'name': 'Battery', 'line_type': 'text', 'last_change_date': '2026-01-01'})]})

    def test_inspection_points_the_workshop_to_its_next_step(self):
        """The workshop sees where it goes after the inspection: the handover
        (blue while it waits), or nothing when the GM keeps the vehicle."""
        receipt = self._change(self.khalid)
        receipt.with_user(self.workshop).action_start()
        inspection = receipt.x_inspection_id.with_user(self.workshop)
        self.assertEqual((inspection.x_next_step, inspection.x_next_user_name), ('handover_coming', 'VC Khalid'))
        self._findings(inspection)
        inspection.invalidate_recordset(['x_next_step', 'x_next_handover_name'])
        form = receipt.x_custody_request_ids
        self.assertEqual((inspection.x_next_step, inspection.x_next_handover_name), ('handover_open', form.name))
        self.assertEqual(inspection.action_open_handover()['res_id'], form.id)
        self._hand_over(form)
        inspection.invalidate_recordset(['x_next_step'])
        self.assertEqual(inspection.x_next_step, 'handover_done')
        # Kept at the workshop: no handover to point at.
        other = self.env['ksw.fleet.vehicle'].create({'name': 'VC-IS7', 'vehicle_type': 'isuzu',
                                                      'x_department_id': self.dept_a.id})
        other._ksw_set_custodian(self.ahmed.browse())
        kept = self.env['ksw.workshop.request'].sudo()._ksw_open_receipt(
            other, 'workshop', {}, description='Check then hold', requester=self.gm.employee_id)
        kept.with_user(self.workshop).action_start()
        self.assertEqual(kept.x_inspection_id.x_next_step, 'kept')
        self.assertEqual(dict(kept._fields['x_receipt_reason']._description_selection(self.env))['workshop'],
                         'Sent to Workshop: Check then Hold')

    def test_board_columns_receipts_apart_and_empty_ones_folded(self):
        """The workshop board groups by Stage: receipts in columns of their own,
        the open ones always there, an empty one folded."""
        self._change(self.khalid)  # one receipt waiting for the vehicle
        Request = self.env['ksw.workshop.request'].with_user(self.workshop).with_context(read_group_expand=True)  # as the board asks
        groups = Request.web_read_group([('state', 'in', ('new', 'in_progress'))], ['x_list_status'], ['__count'],
                                        auto_unfold=True, unfold_read_specification={'id': {}})['groups']
        by_stage = {g['x_list_status']: g for g in groups}
        for stage in ('new', 'in_progress', 'arrival', 'check', 'inspection', 'handover'):
            self.assertIn(stage, by_stage)
        self.assertGreaterEqual(by_stage['arrival']['__count'], 1)
        self.assertIn('__records', by_stage['arrival'])  # a column with cards opens
        empty = [g for g in groups if not g['__count']]
        self.assertTrue(empty)
        self.assertFalse([g for g in empty if '__records' in g])  # an empty one stays folded

    def test_all_requests_opens_with_the_receipts(self):
        """All Requests never opens on repairs only: that hid 16 open receipts
        on KSWCO (user, 2026-12-24)."""
        context = self.env.ref('KSW_workshop.action_ksw_workshop_request_all').context
        self.assertIn('search_default_filter_new', context)
        self.assertNotIn('filter_repairs', context)

    def _all_requests(self, user):
        """What Workshop, All Requests shows him when it opens."""
        return self.env['ksw.workshop.request'].with_user(user).search([('state', 'in', ('new', 'in_progress'))])

    def test_everything_waiting_for_the_workshop_is_on_all_requests(self):
        """User, 2026-12-24: anything still pending to the workshop manager is
        on All Requests: a repair, a receipt, an inspection, a handover, also
        the handover of a vehicle nobody holds (KSWCO VHF/2026/0032)."""
        Form = self.env['ksw.vehicle.custody.request'].with_user(self.workshop)
        Inspection = self.env['ksw.vehicle.inspection'].with_user(self.workshop)
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, self.truck)
        self.assertIn(receipt, self._all_requests(self.workshop))
        receipt.with_user(self.workshop).action_start()  # an Isuzu: its inspection waits
        self.assertIn(receipt.x_inspection_id, Inspection.search(self.PENDING))
        trailer._ksw_set_custodian(self.env['hr.employee'])
        self._licence(self.trailer_driver)
        form = self._change(self.trailer_driver, trailer)
        card = form.workshop_request_id
        self.assertEqual((card.x_list_status, card.state, card.workshop_id, card.x_new_employee_id),
                         ('handover', 'in_progress', form.workshop_id, self.trailer_driver))
        shown = self._all_requests(self.workshop)
        for waiting in (Form.search(self.PENDING), Inspection.search(self.PENDING)):
            mine = waiting.filtered(lambda r: r.vehicle_id in self.truck | trailer)
            self.assertTrue(mine)
            self.assertLessEqual(mine.workshop_request_id, shown)
        self.assertIn('Vehicle to hand over: VC-T1', ''.join(card.message_ids.mapped('body')))
        self.assertNotIn('New workshop request', ''.join(card.message_ids.mapped('body')))
        action = card.with_user(self.workshop).action_open_custody_forms()
        self.assertEqual(action['res_id'], form.id)
        # Returned to the supervisor and sent again: the same card; cancelled: it closes.
        self.env['ksw.vehicle.custody.refuse.wizard'].with_user(self.workshop).create(
            {'request_id': form.id, 'reason': 'Did not come'}).action_confirm()
        form.with_user(self.user_a).action_submit()
        self.assertEqual((form.state, form.workshop_request_id), ('workshop', card))
        form._ksw_cancel('Not needed')
        self.assertEqual((card.state, card.x_list_status), ('completed', 'done'))

    # ---- whose turn it is (user, 2026-12-24) --------------------------------
    def test_request_says_whose_turn_it_is(self):
        """VA/2026/0007 read "Waiting for GM" for 14 days after the GM had
        decided: a decided request says it is being carried out, and names
        who holds each vehicle's step."""
        waiting = self.env['ksw.fleet.request'].with_user(self.user_b).create({
            'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'More work',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'trailer', 'quantity': 1, 'need': 'vehicle'})]})
        self.assertEqual(waiting.x_progress, 'draft')
        waiting.action_submit()
        self.assertEqual(waiting.x_progress, 'gm')
        line = waiting._ksw_standing_lines()
        self.assertEqual((len(line), line[0]['record']), (1, waiting))
        self.assertIn(self.gm, line[0]['users'])

        request, receipt = self._release('transfer')
        self.assertEqual((request.state, request.x_progress), ('submitted', 'carrying'))
        line = request._ksw_standing_lines()
        self.assertEqual([l['record'] for l in line], [receipt])
        self.assertIn(self.workshop, line[0]['users'])
        self.assertNotIn(self.user_a, line[0]['users'])
        receipt.with_user(self.workshop).action_start()
        self._findings(receipt.x_inspection_id)
        form = self.truck.x_pending_move_id.sudo().x_custody_request_ids
        addition = self.truck.x_pending_move_id.sudo().addition_line_id.request_id
        for document in (request, addition):
            line = document._ksw_standing_lines()
            self.assertEqual([l['record'] for l in line], [form])
            self.assertIn(self.user_b, line[0]['users'])  # names the driver
            self.assertNotIn(self.gm, line[0]['users'])
            self.assertIn(form.name, document.with_user(self.user_a if document == request else self.user_b).x_standing_html)
        row = self.env['ksw.vehicle.request.overview'].search(
            [('res_model', '=', 'ksw.fleet.request'), ('res_id', '=', addition.id)])
        self.assertEqual(row.waiting_for, 'Decided: Being Carried Out')
        self.assertIn('vc_user_b', row.waiting_users)
        form.with_user(self.user_b).write({'new_employee_id': self.bravo_driver.id})
        form.with_user(self.user_b).action_submit()
        self.assertIn(self.workshop, addition._ksw_standing_lines()[0]['users'])
        self._hand_over(form)
        self.assertEqual((addition.x_progress, addition.x_standing_html), ('done', False))
        note = ''.join(addition.message_ids.mapped('body'))
        self.assertIn('names the driver on the vehicle handover form', note)
        self.assertNotIn('Transfers to Receive', note)

    def test_driver_not_listed_hr_registers_and_the_form_goes_on(self):
        """VHF/2026/0030 offered nobody and said nothing: the form says why
        each person is not offered, the supervisor asks HR for his driver's
        documents, and once they are registered the form names him and goes
        to the workshop by itself."""
        request, receipt = self._release('holding')
        self._receive(receipt)
        addition = self.env['ksw.fleet.request'].with_user(self.user_b).create({
            'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'More work',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'isuzu', 'quantity': 1, 'need': 'vehicle'})]})
        addition.action_submit()
        self.env['ksw.fleet.allocate.wizard'].with_user(self.gm).create({
            'addition_line_id': addition.addition_line_ids.id, 'mode': 'internal',
            'vehicle_ids': [(6, 0, self.truck.ids)]}).action_confirm()
        Form = self.env['ksw.vehicle.custody.request']
        form = Form.search([('vehicle_id', '=', self.truck.id), ('kind', '=', 'receive')])
        officer = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'vc_doc_officer', 'login': 'vc_doc_officer', 'email': 'vc_doc_officer@vc.test', 'group_ids': [(6, 0, [
                self.env.ref('KSW_documents.group_document_officer').id, self.env.ref('hr.group_hr_user').id])]})
        hire = self.env['hr.employee'].create({'name': 'VC New Hire', 'identification_id': '2400000009',
                                               'department_id': self.dept_b.id})
        busy = self.env['hr.employee'].create({'name': 'VC Busy', 'department_id': self.dept_b.id})
        self._licence(busy)
        self._trailer(busy)  # already answers for a vehicle
        self.env.invalidate_all()
        unlisted = form._ksw_unlisted()
        self.assertEqual((unlisted[hire.id][2], unlisted[busy.id][2]), (True, False))
        self.assertNotIn(self.bravo_driver.id, unlisted)  # he can be named
        page = form.with_user(self.user_b).x_unlisted_html
        self.assertIn('VC New Hire', page)
        self.assertIn('HR can register it', page)
        self.assertIn('already answers for VC-T1', page)
        Wizard = self.env['ksw.vehicle.custody.unlisted.wizard'].with_user(self.user_b)
        refused = Wizard.create({'request_id': form.id, 'employee_id': busy.id})
        self.assertFalse(refused.can_request)
        with self.assertRaises(UserError):
            refused.action_confirm()
        wizard = Wizard.create({'request_id': form.id, 'employee_id': hire.id})
        self.assertTrue(wizard.can_request)
        self.assertIn(hire.id, wizard.allowed_employee_ids.ids)
        wizard.action_confirm()
        self.assertEqual((form.state, form.x_awaited_employee_id, form.x_waiting_on), ('draft', hire, 'documents'))
        self.assertIn('VC New Hire', form.with_user(self.user_b).x_awaited_summary)
        asked = self.env['ksw.document.request'].search([('employee_id', '=', hire.id)])
        self.assertEqual((asked.requested_by_id, asked.state), (self.user_b, 'requested'))
        # HR's step now, not the supervisor's; the request he raised says so.
        self.assertNotIn(form, Form.with_user(self.user_b).search(self.PENDING))
        self.assertIn('Waiting for HR', dict(form._fields['x_waiting_on']._description_selection(self.env))[form.x_waiting_on])
        line = addition._ksw_standing_lines()[0]
        self.assertEqual((line['record'], line['step']), (form, 'Waiting for HR: Driver Documents'))
        self.assertIn(officer, line['users'])  # by name: HR holds it
        self.assertNotIn(self.user_b, line['users'])
        told = asked.message_ids.filtered(lambda m: 'Document to register' in (m.body or ''))
        self.assertIn(officer.partner_id, told.partner_ids)  # HR is told, not left to find a counter
        form.sudo().write({'x_step_since': fields.Datetime.now() - timedelta(days=4)})
        before = form.message_ids.ids
        Form._cron_escalate()
        chased = form.message_ids.filtered(lambda m: m.id not in before).partner_ids
        self.assertIn(officer.partner_id, chased)
        self.assertNotIn(self.user_b.partner_id, chased)
        self._licence(hire, licence_class='نقل خفيف')  # HR registers it
        self.assertEqual((form.state, form.new_employee_id, form.x_awaited_employee_id.id),
                         ('workshop', hire, False), form.message_ids[:1].body)
        self.assertEqual(asked.state, 'done')
        self._hand_over(form)
        self.assertEqual(self.truck.x_custodian_id, hire)

    def test_driver_not_listed_request_dropped_goes_back_to_the_supervisor(self):
        trailer = self._trailer(self.trailer_driver)
        receipt = self._change(self.khalid, trailer)
        form = self._receive(receipt)
        self.env['ksw.vehicle.custody.refuse.wizard'].with_user(self.workshop).create(
            {'request_id': form.id, 'reason': 'Did not come'}).action_confirm()
        hire = self.env['hr.employee'].create({'name': 'VC Hire Two', 'department_id': self.dept_a.id})
        form.with_user(self.user_a)._ksw_await_documents(hire)
        Form = self.env['ksw.vehicle.custody.request'].with_user(self.user_a)
        self.assertNotIn(form, Form.search(self.PENDING))
        self.env['ksw.document.request'].search([('employee_id', '=', hire.id)]).with_user(self.user_a).action_cancel()
        self.assertFalse(form.x_awaited_employee_id)
        self.assertIn(form, Form.search(self.PENDING))
        form.with_user(self.user_a)._ksw_await_documents(hire)
        form.with_user(self.user_a).action_stop_awaiting()  # he names someone else instead
        self.assertIn(form, Form.search(self.PENDING))

    def test_receipt_of_a_vehicle_already_in_for_repair_says_so(self):
        """KSWCO T132 / T133: "waiting for the vehicle" while under repair."""
        visit = self._under_repair(self.truck, self.ahmed)
        receipt = self._change(self.khalid)
        self.assertEqual((receipt.x_receipt_step, receipt.x_receipt_repair_id), ('arrival', visit))
        self.assertIn('already at the workshop under repair (%s)' % visit.name, ''.join(receipt.message_ids.mapped('body')))
        receipt.with_user(self.workshop).action_start()
        self.assertFalse(receipt.x_receipt_repair_id)  # received: nothing left to say

    def test_request_waiting_for_an_outside_vehicle_says_so(self):
        waiting = self.env['ksw.fleet.request'].with_user(self.user_b).create({
            'request_type': 'addition', 'department_id': self.dept_b.id, 'reason': 'More work',
            'addition_line_ids': [(0, 0, {'vehicle_type': 'trailer', 'quantity': 1, 'need': 'vehicle'})]})
        waiting.action_submit()
        waiting.addition_line_ids.sudo().write({'external_quantity': 1})
        self.assertEqual((waiting.addition_line_ids.status, waiting.x_progress), ('waiting_external', 'carrying'))
        line = waiting._ksw_standing_lines()
        self.assertEqual(len(line), 1)
        self.assertIn('outside vehicle', line[0]['step'])
        self.assertIn('outside vehicle', waiting.x_standing_html)

    def test_the_workshop_is_told_in_its_own_words(self):
        """A receipt arrived titled "New workshop request" like a repair, and
        a handover only as an email from its form."""
        receipt = self._change(self.khalid)
        bodies = ''.join(receipt.message_ids.mapped('body'))
        self.assertIn('Vehicle to receive: VC-IS1', bodies)
        self.assertIn('press Vehicle Received', bodies)
        self.assertNotIn('New workshop request', bodies)
        told = receipt.message_ids.filtered(lambda m: 'Vehicle to receive' in (m.body or ''))
        self.assertIn(self.workshop.partner_id, told.partner_ids)
        form = self._receive(receipt)
        told = receipt.message_ids.filtered(lambda m: 'Vehicle to hand over: VC-IS1 to VC Khalid' in (m.body or ''))
        self.assertEqual(len(told), 1)
        self.assertIn(form.name, told.body)
        self.assertIn(self.workshop.partner_id, told.partner_ids)
        # An ordinary repair is still told as one.
        visit = self.env['ksw.workshop.request'].sudo().create({
            'employee_id': self.khalid.id, 'client_id': self.truck.client_id.id, 'vehicle_type': 'isuzu',
            'vehicle_id': self.truck.id, 'driver_id': self.khalid.id,
            'workshop_id': self.env['ksw.workshop']._for_department(self.dept_a).id, 'description': 'Brakes'})
        self.assertIn('New workshop request', ''.join(visit.sudo().message_ids.mapped('body')))

    # ---- replacement vehicle while under repair (user, 2026-12-08) ---------
    def _spare(self, name, vehicle_type='isuzu', department=None):
        """A free vehicle of the department: in it, nobody's custody."""
        spare = self.env['ksw.fleet.vehicle'].create({'name': name, 'vehicle_type': vehicle_type,
                                                      'x_department_id': (department or self.dept_a).id})
        _register_papers(self.env, spare)
        return spare

    def _under_repair(self, vehicle, driver):
        visit = self.env['ksw.workshop.request'].sudo().create({
            'employee_id': driver.id, 'client_id': vehicle.client_id.id, 'vehicle_type': vehicle.vehicle_type,
            'vehicle_id': vehicle.id, 'driver_id': driver.id,
            'workshop_id': self.env['ksw.workshop']._for_department(self.dept_a).id, 'description': 'Gearbox'})
        visit.with_user(self.workshop).action_start()
        self.env.invalidate_all()  # "at the workshop" is computed, not stored
        return visit

    def _replace(self, vehicle, spare, user=None):
        wizard = self.env['ksw.vehicle.replacement.wizard'].with_user(user or self.user_a).create({
            'vehicle_id': vehicle.id, 'replacement_id': spare.id})
        wizard.action_confirm()
        return self._receipt_of(spare)

    def test_replacement_while_under_repair_then_back_to_its_driver(self):
        """Ahmed's Isuzu is under repair: he takes the department's free Isuzu,
        checked and inspected at the workshop. Repaired, his Isuzu is checked
        and inspected again; the supervisor gives it back to him, and the
        replacement comes back in first and stays in the department, free."""
        self._licence(self.ahmed)
        spare = self._spare('VC-IS9')
        visit = self._under_repair(self.truck, self.ahmed)
        receipt = self._replace(self.truck, spare)
        self.assertEqual((receipt.x_receipt_reason, receipt.x_new_employee_id, receipt.x_repair_request_id),
                         ('replacement', self.ahmed, visit))
        self.assertFalse(self.truck.x_custodian_id)
        self.assertEqual(self.truck.x_department_id, self.dept_a)
        self.assertEqual(visit.x_replacement_vehicle_id, spare)
        self.assertIn('under repair', self.env['ksw.vehicle.custody.request']._ksw_previous_holder(self.truck)
                      ['previous_holder'])
        # Its driver is named when the repair is done, not by a driver change.
        with self.assertRaises(UserError):
            self._change(self.khalid)
        self._hand_over(self._receive(receipt))
        self.assertEqual(spare.x_custodian_id, self.ahmed)

        _fill_report(self.env, visit)
        visit.with_user(self.workshop).action_complete()
        after = self._receipt_of(self.truck)
        self.assertEqual((after.x_receipt_reason, after.state, after.x_receipt_step),
                         ('after_repair', 'in_progress', 'inspection'))
        self._findings(after.x_inspection_id)
        form = after.x_custody_request_ids
        self.assertEqual((form.state, form.kind, form.x_back_to_driver_id), ('draft', 'driver_change', self.ahmed))
        self.assertEqual(form.x_back_returns_vehicle, spare.name)
        Form = self.env['ksw.vehicle.custody.request']
        self.assertIn(form, Form.with_user(self.user_a).search(self.PENDING))  # Home: who drives it?
        # Ahmed still holds the replacement: Send to the Workshop cannot name him.
        self.assertNotIn(self.ahmed.id, form.with_user(self.user_a).allowed_new_employee_ids.ids)

        form.with_user(self.user_a).action_back_to_driver()
        back = self._receipt_of(spare)
        self.assertEqual((back.x_receipt_reason, form.x_waiting_receipt_id, form.state),
                         ('replacement_return', back, 'draft'))
        self.assertNotIn(form, Form.with_user(self.user_a).search(self.PENDING))
        self.assertFalse(form.with_user(self.user_a).x_can_supervisor)
        self.assertIn(back, self.env['ksw.workshop.request'].with_user(self.workshop).search(self.PENDING))
        self.assertFalse(self._receive(back))  # nothing to hand over: the replacement stays free
        self.assertEqual((back.x_receipt_step, back.state), ('done', 'completed'))
        self.assertFalse(spare.x_custodian_id)
        self.assertEqual(spare.x_department_id, self.dept_a)
        self.assertEqual(form.state, 'workshop')  # sent on by itself
        self._hand_over(form)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertEqual(after.state, 'completed')

    def test_replacement_trailer_condition_check_then_repaired_one_to_another_driver(self):
        """A replacement trailer gets the trailer's usual condition check (its
        inspection), not the Isuzu's form (user, 2026-12-10, WS20039); misuse
        opens the form. The supervisor gives the repaired trailer to someone
        else; the driver keeps his replacement."""
        self._licence(self.trailer_driver)
        trailer = self._trailer(self.trailer_driver)
        spare = self._spare('VC-T9', 'trailer')
        visit = self._under_repair(trailer, self.trailer_driver)
        receipt = self._replace(trailer, spare)
        receipt.with_user(self.workshop).action_start()
        self.assertEqual((receipt.x_receipt_step, receipt.x_inspection_id.id), ('check', False))
        receipt.with_user(self.workshop).action_receipt_good()
        self._hand_over(receipt.x_custody_request_ids)
        self.assertEqual(spare.x_custodian_id, self.trailer_driver)

        _fill_report(self.env, visit)
        visit.with_user(self.workshop).action_complete()
        after = self._receipt_of(trailer)
        self.assertEqual((after.state, after.x_receipt_step), ('in_progress', 'check'))  # already in
        after.with_user(self.workshop).action_receipt_misuse()
        self.assertEqual((after.x_receipt_step, after.x_inspection_id.kind), ('inspection', 'misuse'))
        self.assertFalse(after.x_inspection_id.line_ids)
        self._findings(after.x_inspection_id)
        form = after.x_custody_request_ids
        form.with_user(self.user_a).write({'new_employee_id': self.khalid.id})
        form.with_user(self.user_a).action_submit()
        self.assertFalse(self.env['ksw.vehicle.custody.request'].with_user(self.user_a).search(
            self.PENDING).filtered(lambda f: f == form))
        self._hand_over(form)
        self.assertEqual(trailer.x_custodian_id, self.khalid)
        self.assertEqual(spare.x_custodian_id, self.trailer_driver)

    def _replacement_not_taken(self, name='VC-T40'):
        """T151 / T123 (KSWCO, 10 Dec 2026): the replacement is checked and at
        its handover; its driver never came for it."""
        self._licence(self.trailer_driver)
        trailer = self._trailer(self.trailer_driver)
        spare = self._spare(name, 'trailer')
        visit = self._under_repair(trailer, self.trailer_driver)
        receipt = self._replace(trailer, spare)
        return trailer, spare, visit, receipt, self._receive(receipt)

    def _repaired(self, visit):
        _fill_report(self.env, visit)
        visit.with_user(self.workshop).action_complete()

    def test_repaired_before_the_replacement_is_taken(self):
        """The reason for the replacement is gone: it is withdrawn, he has his
        own vehicle back, and nobody is asked anything (user, 2026-12-26)."""
        trailer, spare, visit, receipt, form = self._replacement_not_taken()
        form.with_user(self.workshop)._refuse('He did not come')
        self.assertEqual((form.state, form.new_employee_id), ('draft', self.trailer_driver))
        self.assertIn('withdrawn', visit.x_replacement_note)
        before = visit.message_ids.ids
        self._repaired(visit)
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)
        self.assertEqual((form.state, receipt.state, receipt.x_receipt_step), ('cancelled', 'completed', 'done'))
        self.assertFalse(spare.x_custodian_id)
        self.assertEqual(spare.x_department_id, self.dept_a)
        self.assertFalse(self._receipt_of(trailer))
        Form = self.env['ksw.vehicle.custody.request']
        self.assertFalse(Form.with_user(self.user_a).search(self.PENDING).filtered(
            lambda f: f.vehicle_id in (trailer | spare)))
        self.assertIn(self.user_a.partner_id, self._told(visit, before))  # his decision: he is told
        # Free again: it can be given to someone else at once.
        self._licence(self.khalid)
        self.assertEqual(self._change(self.khalid, spare).new_employee_id, self.khalid)

    def test_repaired_while_the_replacement_goes_to_someone_else(self):
        """The supervisor gave the replacement to another driver meanwhile:
        that handover goes on; the repaired one goes back to its driver."""
        trailer, spare, visit, receipt, form = self._replacement_not_taken()
        self._licence(self.khalid)
        form.with_user(self.workshop)._refuse('He did not come')
        form.with_user(self.user_a).new_employee_id = self.khalid
        form.with_user(self.user_a).action_submit()
        self._repaired(visit)
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)
        self.assertEqual((form.state, receipt.state), ('workshop', 'in_progress'))
        self._hand_over(form)
        self.assertEqual(spare.x_custodian_id, self.khalid)
        self.assertEqual(receipt.state, 'completed')

    def test_repaired_before_the_replacement_is_checked(self):
        """Not in yet: its receipt is dropped. In already: its inspection is
        finished, and nothing is handed over after it."""
        self._licence(self.ahmed)
        spare = self._spare('VC-IS41')
        visit = self._under_repair(self.truck, self.ahmed)
        receipt = self._replace(self.truck, spare)
        self._repaired(visit)
        self.assertEqual((receipt.state, self.truck.x_custodian_id), ('rejected', self.ahmed))

        visit = self._under_repair(self.truck, self.ahmed)
        receipt = self._replace(self.truck, spare)
        receipt.with_user(self.workshop).action_start()
        self.assertEqual(receipt.x_receipt_step, 'inspection')
        self._repaired(visit)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self._findings(receipt.x_inspection_id)
        self.assertEqual((receipt.x_receipt_step, receipt.state), ('done', 'completed'))
        self.assertFalse(receipt.x_custody_request_ids)
        self.assertFalse(spare.x_custodian_id)

    def test_repaired_before_the_gm_vehicle_is_taken(self):
        """A vehicle the GM gave still comes to the department, his decision:
        its supervisor names another driver."""
        self._licence(self.ahmed)
        visit = self._under_repair(self.truck, self.ahmed)
        request = self._ask_gm(self.truck)
        pool = self._pool('VC-IS42')
        self._allocate(request, pool)
        form = self._receive(self._receipt_of(pool))
        self._repaired(visit)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertEqual((form.state, form.new_employee_id), ('draft', self.env['hr.employee']))
        self.assertIn(form, self.env['ksw.vehicle.custody.request'].with_user(self.user_a).search(self.PENDING))
        self._licence(self.khalid)
        form.with_user(self.user_a).new_employee_id = self.khalid
        form.with_user(self.user_a).action_submit()
        self._hand_over(form)
        self.assertEqual((pool.x_custodian_id, pool.x_department_id), (self.khalid, self.dept_a))

    def test_repaired_but_its_driver_holds_another_vehicle(self):
        """He cannot take his own back: its supervisor names who drives it."""
        trailer, spare, visit, receipt, form = self._replacement_not_taken()
        other = self._spare('VC-T43', 'trailer')
        other.with_context(ksw_custody_unchecked=True)._ksw_set_custodian(self.trailer_driver)
        self._repaired(visit)
        self.assertEqual(form.state, 'cancelled')
        self.assertFalse(trailer.x_custodian_id)
        self.assertEqual(self._receipt_of(trailer).x_receipt_reason, 'after_repair')

    def test_repair_closed_before_the_replacement_is_taken(self):
        """Closed as "no work needed": the same end as a completed repair."""
        trailer, spare, visit, receipt, form = self._replacement_not_taken()
        visit.with_user(self.workshop).action_close_no_work('no_fault')
        self.assertEqual((visit.state, form.state, receipt.state), ('rejected', 'cancelled', 'completed'))
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)

    def test_a_request_and_its_handover_form_close_together(self):
        """T123 (KSWCO, 26 Dec 2026): closed "not received" while its form
        stayed open. Now the form goes back to whoever named the driver."""
        trailer, spare, visit, receipt, form = self._replacement_not_taken()
        card = receipt.with_user(self.workshop)
        self.assertTrue(card.x_can_return_handover)
        self.assertEqual(card.action_open_close_wizard()['res_model'], 'ksw.vehicle.custody.refuse.wizard')
        with self.assertRaises(UserError):
            card.write({'state': 'rejected'})
        card.action_close_no_work('other', 'Not received')
        self.assertEqual((receipt.state, form.state, form.refuse_reason), ('in_progress', 'draft', 'Not received'))
        self.assertIn(form, self.env['ksw.vehicle.custody.request'].with_user(self.user_a).search(self.PENDING))
        self.assertFalse(card.x_can_return_handover)
        with self.assertRaisesRegex(UserError, 'is with its supervisor'):
            card.action_open_close_wizard()
        form.with_user(self.user_a).action_park()
        self.assertEqual((form.state, receipt.state), ('cancelled', 'completed'))

    def test_replacement_only_from_the_departments_free_vehicles(self):
        """Only the department's own free vehicles (user, 2026-12-08): not one
        someone holds, not another department's, not the holding pool; and only
        for a vehicle actually under repair with its driver."""
        Wizard = self.env['ksw.vehicle.replacement.wizard']
        free = self._spare('VC-IS10')
        held = self._spare('VC-IS11')
        held._ksw_set_custodian(self.khalid)
        bravo = self._spare('VC-IS12', department=self.dept_b)
        self._under_repair(self.truck, self.ahmed)
        wizard = Wizard.with_user(self.user_a).new({'vehicle_id': self.truck.id})
        self.assertIn(self.truck.id, wizard.allowed_vehicle_ids._origin.ids)
        self.assertIn(free.id, wizard.allowed_replacement_ids._origin.ids)
        for vehicle in (held, bravo, self.truck):
            self.assertNotIn(vehicle.id, wizard.allowed_replacement_ids._origin.ids)
        self.assertNotIn(self.truck.id, Wizard.with_user(self.user_b).new({}).allowed_vehicle_ids._origin.ids)
        with self.assertRaises(UserError):
            Wizard.with_user(self.user_a).create({'vehicle_id': self.truck.id, 'replacement_id': bravo.id}
                                                 ).action_confirm()
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)  # nothing moved

    def test_replacement_refused_rolls_everything_back(self):
        """A driver who cannot take the replacement (no licence on the register)
        keeps his vehicle under repair: nothing is opened, nothing moves."""
        spare = self._spare('VC-IS13')
        visit = self._under_repair(self.truck, self.ahmed)  # Ahmed has no licence on the register
        with self.assertRaises(UserError):
            self._replace(self.truck, spare)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertFalse(visit.x_replacement_vehicle_id)
        self.assertFalse(self._receipt_of(spare))

    # ---- one wizard: fix or release, a free vehicle or the GM (user, 2026-12-10)
    def _wizard_for(self, vehicle, user=None, **vals):
        vals = dict({'vehicle_id': vehicle.id, 'note': 'Injectors'}, **vals)
        action = self.env['ksw.vehicle.replacement.wizard'].with_user(user or self.user_a).create(vals).action_confirm()
        return self.env['ksw.vehicle.request.overview'].search(action['domain'])

    def _ask_gm(self, vehicle, vehicle_type='isuzu', user=None, outcome='fix'):
        self._wizard_for(vehicle, user=user, outcome=outcome, source='gm', vehicle_type=vehicle_type)
        return self.env['ksw.fleet.request'].search([('request_type', '=', 'addition')], order='id desc', limit=1)

    def _pool(self, name, vehicle_type='isuzu'):
        """A vehicle in the GM's holding pool, its checkup finished."""
        pool = self.env['ksw.fleet.vehicle'].create({'name': name, 'vehicle_type': vehicle_type,
                                                     'x_allocation_state': 'holding'})
        _register_papers(self.env, pool)
        return pool

    def _allocate(self, request, vehicle):
        self.env['ksw.fleet.allocate.wizard'].with_user(self.gm).create({
            'addition_line_id': request.addition_line_ids.id, 'mode': 'internal',
            'vehicle_ids': [(6, 0, vehicle.ids)]}).action_confirm()

    def test_replacement_from_the_gm_pool_then_back_to_its_driver(self):
        """Nothing free in the department: the supervisor asks the GM. The
        vehicle under repair is never released; Ahmed keeps it until the GM
        gives a pool vehicle, which is checked and inspected at the workshop,
        handed over to him there (the transfer's arrival) and stays in the
        department after he gets his own back."""
        self._licence(self.ahmed)
        visit = self._under_repair(self.truck, self.ahmed)
        wizard = self.env['ksw.vehicle.replacement.wizard'].with_user(self.user_a).new({'vehicle_id': self.truck.id})
        wizard._onchange_vehicle_source()
        self.assertEqual((wizard.source, wizard.vehicle_type, wizard.repair_name), ('gm', 'isuzu', visit.name))
        request = self._ask_gm(self.truck)
        line = request.addition_line_ids
        self.assertEqual((request.state, line.quantity, line.x_for_employee_id, line.x_repair_request_id),
                         ('submitted', 1, self.ahmed, visit))
        self.assertIn('under repair', request.with_user(self.gm).x_replacement_summary)
        self.assertIn(request, self.env['ksw.fleet.request'].with_user(self.gm).search(self.PENDING))
        self.assertFalse(self.env['ksw.fleet.release.line'].search([('vehicle_id', '=', self.truck.id)]))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)  # nothing moved yet
        # Asked once: neither a second replacement nor a driver change meanwhile.
        Wizard = self.env['ksw.vehicle.replacement.wizard']
        self.assertNotIn(self.truck.id, Wizard.with_user(self.user_a).new({}).allowed_vehicle_ids._origin.ids)
        with self.assertRaises(UserError):
            self._change(self.khalid)

        pool = self._pool('VC-IS20')
        self._allocate(request, pool)
        receipt = self._receipt_of(pool)
        self.assertEqual((receipt.x_receipt_reason, receipt.x_new_employee_id, receipt.x_receipt_department_id),
                         ('replacement', self.ahmed, self.dept_a))
        self.assertFalse(self.truck.x_custodian_id)  # in for its repair already
        self.assertEqual(visit.x_replacement_vehicle_id, pool)
        form = self._receive(receipt)
        self.assertEqual((form.kind, form.new_employee_id, form.state), ('receive', self.ahmed, 'workshop'))
        self.assertEqual(receipt.x_inspection_id.kind, 'checklist')
        self._hand_over(form)
        self.assertEqual((pool.x_custodian_id, pool.x_department_id, pool.x_allocation_state),
                         (self.ahmed, self.dept_a, 'assigned'))
        self.assertEqual(form.move_id.state, 'done')

        _fill_report(self.env, visit)
        visit.with_user(self.workshop).action_complete()
        after = self._receipt_of(self.truck)
        self._findings(after.x_inspection_id)
        back = after.x_custody_request_ids
        self.assertEqual((back.x_back_to_driver_id, back.x_back_returns_vehicle), (self.ahmed, pool.name))
        back.with_user(self.user_a).action_back_to_driver()
        self.assertFalse(self._receive(self._receipt_of(pool)))
        self._hand_over(back)
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertEqual((pool.x_custodian_id, pool.x_department_id), (self.env['hr.employee'], self.dept_a))

    def test_replacement_raises_the_repair_and_waits_for_the_vehicle(self):
        """No workshop request yet: the wizard raises it. The free trailer is
        checked and inspected, but handed over only once his own trailer is
        in: he never holds both."""
        self._licence(self.trailer_driver)
        trailer = self._trailer(self.trailer_driver)
        spare = self._spare('VC-T30', 'trailer')
        # Every supervisor on KSWCO raises workshop requests (2026-12-10).
        self.user_a.group_ids = [(4, self.env.ref('KSW_workshop.group_workshop_requester').id)]
        raised = self._wizard_for(trailer, replacement_id=spare.id, repair_description='Brakes')
        repair = self.env['ksw.workshop.request'].search([('vehicle_id', '=', trailer.id),
                                                          ('x_receipt_reason', '=', False)])
        self.assertEqual((repair.state, repair.description, repair.x_replacement_vehicle_id), ('new', 'Brakes', spare))
        self.assertIn(self._receipt_of(spare).name, raised.mapped('name'))
        form = self._receive(self._receipt_of(spare))
        self.assertEqual((form.state, form.x_waits_for_vehicle_id), ('draft', trailer))
        self.assertEqual(trailer.x_custodian_id, self.trailer_driver)
        Form = self.env['ksw.vehicle.custody.request']
        self.assertNotIn(form, Form.with_user(self.user_a).search(self.PENDING))  # nothing for him to do
        self.assertFalse(form.with_user(self.user_a).x_can_supervisor)
        repair.with_user(self.workshop).action_start()
        self.assertFalse(trailer.x_custodian_id)
        self.assertEqual((form.state, form.x_waits_for_vehicle_id), ('workshop', self.env['ksw.fleet.vehicle']))
        self._hand_over(form)
        self.assertEqual(spare.x_custodian_id, self.trailer_driver)

    def test_release_for_good_with_a_free_vehicle_waits_for_the_hand_in(self):
        """Released for good: the usual release request, and the free vehicle
        goes to him once the GM's decision has taken his own in. The GM keeping
        his vehicle cancels the other handover."""
        self._licence(self.ahmed)
        spare = self._spare('VC-IS31')
        self._wizard_for(self.truck, outcome='release', replacement_id=spare.id)
        release = self.env['ksw.fleet.request'].search([('request_type', '=', 'release')], order='id desc', limit=1)
        self.assertEqual((release.state, release.release_line_ids.vehicle_id), ('submitted', self.truck))
        form = self.env['ksw.vehicle.custody.request'].search([('vehicle_id', '=', spare.id)])
        self.assertEqual((form.state, form.new_employee_id, form.x_waits_for_vehicle_id),
                         ('draft', self.ahmed, self.truck))
        self.assertIn(spare.name, release.with_user(self.gm).x_replacement_summary)
        self.env['ksw.fleet.release.decision.wizard'].with_user(self.gm).create(
            {'release_line_ids': [(6, 0, release.release_line_ids.ids)], 'decision': 'holding'}).action_confirm()
        self._receive(self._receipt_of(self.truck))
        self.assertEqual(form.state, 'workshop')
        self._hand_over(form)
        self.assertEqual(spare.x_custodian_id, self.ahmed)

        # The GM keeps the vehicle: the other one stays free.
        self._licence(self.khalid)
        other = self._spare('VC-IS32')
        held = self._spare('VC-IS33')
        held._ksw_set_custodian(self.khalid)
        self._wizard_for(held, outcome='release', replacement_id=other.id)
        release = self.env['ksw.fleet.request'].search([('request_type', '=', 'release')], order='id desc', limit=1)
        form = self.env['ksw.vehicle.custody.request'].search([('vehicle_id', '=', other.id)])
        self.env['ksw.fleet.release.decision.wizard'].with_user(self.gm).create(
            {'release_line_ids': [(6, 0, release.release_line_ids.ids)], 'decision': 'keep',
             'note': 'Still needed'}).action_confirm()
        self.assertEqual(form.state, 'cancelled')
        self.assertEqual((held.x_custodian_id, other.x_custodian_id), (self.khalid, self.env['hr.employee']))

    def test_release_for_good_with_a_gm_vehicle(self):
        """Released for good, another asked of the GM: two requests, each the
        usual one; the GM's vehicle goes to him once his own is in."""
        self._licence(self.ahmed)
        request = self._ask_gm(self.truck, outcome='release')
        release = self.env['ksw.fleet.request'].search([('request_type', '=', 'release')], order='id desc', limit=1)
        self.assertEqual(release.release_line_ids.vehicle_id, self.truck)
        self.assertEqual(request.addition_line_ids.x_replaces_vehicle_id, self.truck)
        self.assertIn(request.name, release.with_user(self.gm).x_replacement_summary)
        self.assertIn('for good', request.with_user(self.gm).x_replacement_summary)
        pool = self._pool('VC-IS34')
        self._allocate(request, pool)
        form = self.env['ksw.vehicle.custody.request'].search([('vehicle_id', '=', pool.id), ('kind', '=', 'receive')])
        self.assertEqual((form.state, form.new_employee_id, form.x_waits_for_vehicle_id),
                         ('draft', self.ahmed, self.truck))
        self.env['ksw.fleet.release.decision.wizard'].with_user(self.gm).create(
            {'release_line_ids': [(6, 0, release.release_line_ids.ids)], 'decision': 'holding'}).action_confirm()
        self._receive(self._receipt_of(self.truck))
        self.assertEqual(form.state, 'workshop')
        self._hand_over(form)
        self.assertEqual((pool.x_custodian_id, pool.x_department_id), (self.ahmed, self.dept_a))

    def test_replacement_from_the_gm_released_vehicle_is_checked(self):
        """The GM gives a trailer another department released: its receipt
        before the transfer takes the trailer's usual condition check (user,
        2026-12-10), and its handover goes to the driver."""
        self._licence(self.trailer_driver)
        trailer = self._trailer(self.trailer_driver)
        self._under_repair(trailer, self.trailer_driver)
        request = self._ask_gm(trailer, 'trailer')
        bravo_trailer = self._spare('VC-T21', 'trailer', department=self.dept_b)
        release = self.env['ksw.fleet.request'].with_user(self.user_b).create({
            'request_type': 'release', 'department_id': self.dept_b.id, 'reason': 'Not needed',
            'release_line_ids': [(0, 0, {'vehicle_id': bravo_trailer.id})]})
        release.action_submit()
        self._allocate(request, bravo_trailer)
        receipt = self._receipt_of(bravo_trailer)
        self.assertEqual(receipt.x_receipt_reason, 'transfer')
        receipt.with_user(self.workshop).action_start()
        self.assertEqual((receipt.x_receipt_step, receipt.x_inspection_id.id), ('check', False))
        receipt.with_user(self.workshop).action_receipt_good()
        form = receipt.x_custody_request_ids.filtered(lambda f: f.state == 'workshop')
        self.assertEqual((form.kind, form.new_employee_id), ('receive', self.trailer_driver))
        self.assertFalse(trailer.x_custodian_id)
        self._hand_over(form)
        self.assertEqual((bravo_trailer.x_custodian_id, bravo_trailer.x_department_id),
                         (self.trailer_driver, self.dept_a))

    def test_replacement_asked_of_the_gm_withdrawn_or_refused(self):
        """Repaired before the GM decides: the request is withdrawn and the
        driver keeps his vehicle. Refused: he keeps it too, and the supervisor
        may ask again."""
        self._licence(self.ahmed)
        visit = self._under_repair(self.truck, self.ahmed)
        request = self._ask_gm(self.truck)
        _fill_report(self.env, visit)
        visit.with_user(self.workshop).action_complete()
        self.assertEqual(request.state, 'cancelled')
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.assertFalse(self._receipt_of(self.truck))  # no after-repair receipt: nothing was given

        self._under_repair(self.truck, self.ahmed)
        request = self._ask_gm(self.truck)
        self.env['ksw.fleet.allocate.wizard'].with_user(self.gm).create({
            'addition_line_id': request.addition_line_ids.id, 'mode': 'refuse', 'decide_quantity': 1,
            'note': 'None free'}).action_confirm()
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        self.env.invalidate_all()
        Wizard = self.env['ksw.vehicle.replacement.wizard']
        self.assertIn(self.truck.id, Wizard.with_user(self.user_a).new({}).allowed_vehicle_ids._origin.ids)

    def test_replacement_hr_gives_a_free_vehicle_only(self):
        """HR gives a department's free vehicle during a repair; releasing and
        asking the GM are the supervisor's (Vehicle Allocation)."""
        self._licence(self.ahmed)
        self._under_repair(self.truck, self.ahmed)
        Wizard = self.env['ksw.vehicle.replacement.wizard']
        self.assertTrue(Wizard.with_user(self.user_a).new({'vehicle_id': self.truck.id}).can_request)
        hr_wizard = Wizard.with_user(self.hr).new({'vehicle_id': self.truck.id})
        self.assertFalse(hr_wizard.can_request)
        hr_wizard._onchange_vehicle_source()
        self.assertEqual(hr_wizard.source, 'department')
        with self.assertRaises(UserError):
            self._ask_gm(self.truck, user=self.hr)
        self.assertFalse(self.env['ksw.fleet.request'].search([('department_id', '=', self.dept_a.id)]))

    # ---- not serviced by the workshop (user, 2026-12-14) -------------------
    def _no_workshop(self, vehicle=None):
        (vehicle or self.truck).x_no_workshop = True  # as the administrator

    def test_no_workshop_driver_change_passes_at_once(self):
        """No receipt, no inspection, no workshop handover: the supervisor's
        decision is the handover; HR still updates logisti.sa and TAMM."""
        self._no_workshop()
        wizard = self._wizard(self.khalid)
        self.assertIn('Not serviced by the workshop', wizard.route)
        form = self._change(self.khalid)
        self.assertEqual(form._name, 'ksw.vehicle.custody.request')
        self.assertEqual((form.kind, form.state, form.gov_update_required, form.handover_by_id),
                         ('driver_change', 'done', True, self.user_a))
        self.assertEqual(self.truck.x_custodian_id, self.khalid)
        self.assertFalse(self.env['ksw.workshop.request'].search([('vehicle_id', '=', self.truck.id)]))
        self.assertFalse(self.env['ksw.vehicle.inspection'].search([('vehicle_id', '=', self.truck.id)]))
        self.assertFalse(form.with_user(self.workshop).x_can_workshop)

    def test_no_workshop_vacation_leaves_the_vehicle_with_its_driver(self):
        self._vacation_relief_on()
        self._no_workshop()
        leave = self._vacation(self.ahmed)
        leave.sudo().write({'x_return_state': 'on_vacation'})
        self.assertFalse(self.env['ksw.workshop.request'].search([('vehicle_id', '=', self.truck.id)]))
        self.assertFalse(self.env['ksw.vehicle.custody.request'].search([('vehicle_id', '=', self.truck.id)]))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)
        leave.sudo().write({'x_return_state': 'hr_confirmed'})
        self.assertFalse(self.env['ksw.workshop.request'].search([('vehicle_id', '=', self.truck.id)]))
        self.assertEqual(self.truck.x_custodian_id, self.ahmed)

    def test_no_workshop_refuses_every_workshop_request(self):
        self._no_workshop()
        Request = self.env['ksw.workshop.request']
        vals = {'employee_id': self.ahmed.id, 'client_id': self.truck.client_id.id, 'vehicle_type': 'isuzu',
                'vehicle_id': self.truck.id, 'driver_id': self.ahmed.id, 'description': 'Brakes'}
        with self.assertRaisesRegex(UserError, 'not serviced by the workshop'):
            Request.with_user(self.workshop).create(dict(vals))
        with self.assertRaisesRegex(UserError, 'not serviced by the workshop'):
            Request.sudo().create(dict(vals))  # a receipt or a GM checkup, too
        picker = Request._fields['vehicle_id'].domain
        self.assertIn("('x_no_workshop', '=', False)", picker)
        # Imported history is still recorded.
        self.assertTrue(Request.sudo().create(dict(vals, x_imported=True)))
        # Neither the repair nor the replacement of a replacement vehicle.
        self.assertFalse(self.env['ksw.vehicle.replacement.wizard']._usable(self.truck))

    def test_no_workshop_is_the_administrators_and_waits_for_open_steps(self):
        for user in (self.user_a, self.hr, self.workshop):
            with self.assertRaises(UserError):  # Water Delivery's own guard may refuse first
                self.truck.with_user(user).x_no_workshop = True
        self.assertFalse(self.truck.x_no_workshop)
        receipt = self._change(self.khalid)  # in to the workshop first
        self.assertEqual(receipt._name, 'ksw.workshop.request')
        with self.assertRaisesRegex(UserError, receipt.name):
            self._no_workshop()
        receipt.with_user(self.user_a).action_cancel_receipt()
        self._no_workshop()
        self.assertTrue(self.truck.x_no_workshop)

    def test_no_workshop_release_to_holding_without_a_checkup(self):
        self._no_workshop()
        request, receipt = self._release('holding')
        self.assertFalse(receipt)
        move = self.truck.x_move_ids.filtered(lambda m: m.kind == 'holding')
        self.assertFalse(move.workshop_request_id)
        self.assertEqual((self.truck.x_allocation_state, self.truck.x_custodian_id), ('holding', self.ahmed.browse()))
        self.assertIn('no checkup', ' '.join(request.message_ids.mapped('body')))

    def test_no_workshop_transfer_moves_at_once_and_arrives_on_submit(self):
        self._no_workshop()
        request, receipt = self._release('transfer')
        self.assertFalse(receipt)
        move = self.truck.x_pending_move_id
        self.assertEqual(move.kind, 'transfer')
        form = move.sudo().x_custody_request_ids
        self.assertEqual((form.kind, form.state, form.workshop_request_id), ('receive', 'draft', receipt))
        form.with_user(self.user_b).write({'new_employee_id': self.bravo_driver.id})
        form.with_user(self.user_b).action_submit()
        self.assertEqual(form.state, 'done')
        self.assertEqual(move.state, 'done')
        self.assertEqual((self.truck.x_department_id, self.truck.x_custodian_id), (self.dept_b, self.bravo_driver))
