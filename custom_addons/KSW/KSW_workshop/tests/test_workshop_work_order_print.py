"""The printed Work Order of a workshop request.

What matters on paper: the whole job reads off one sheet (vehicle, driver,
problem, work, parts, cost, signatures); the paper shows what the screen
shows, so a requester's print carries no repair report or cost; an open job
prints as a job card with blank rows to write on; and the imported history and
cash customers print too.
"""
from odoo.tests import TransactionCase, tagged


def _fill_report(env, request, odometer=1000):
    """The minimum repair report Complete asks for (Dec 2026): a labour line
    naming a technician, and an odometer reading."""
    ext = env.ref('KSW_workshop.technician_external_service_location')
    request.sudo().write({'labor_line_ids': [(0, 0, {'description': 'Work done (test)', 'technician_id': ext.id})],
                          'odometer_reading': request.sudo().odometer_reading or odometer})

REPORT = 'KSW_workshop.report_workshop_work_order'


@tagged('post_install', '-at_install')
class TestWorkshopWorkOrderPrint(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def _mkuser(name, login, group_xmlids=('base.group_user', 'KSW_workshop.group_workshop_requester')):
            return cls.env['res.users'].create({
                'name': name, 'login': login, 'email': f'{login}@wsprint.test',
                'group_ids': [(6, 0, [cls.env.ref(x).id for x in group_xmlids])],
            })

        cls.user_employee = _mkuser('WSPR Requester', 'wsprint_employee')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'WSPR Requester', 'user_id': cls.user_employee.id,
        })
        cls.user_manager = _mkuser(
            'WSPR Manager', 'wsprint_manager',
            group_xmlids=('base.group_user', 'KSW_workshop.group_workshop_manager'),
        )
        cls.env['hr.employee'].create({'name': 'WSPR Manager', 'user_id': cls.user_manager.id})

        cls.vehicle = cls.env['ksw.fleet.vehicle'].create({
            'name': 'WSPR-305', 'vehicle_type': 'isuzu', 'driver_id': cls.employee.id,
            'plate_number': 'أ ر ه 3841', 'x_vin': 'JALFVR34PRINT0001',
        })
        cls.part = cls.env['ksw.workshop.part'].create({
            'name': 'PRT-7781', 'description': 'Brake pad set', 'standard_cost': 120.0,
        })
        cls.external = cls.env.ref('KSW_workshop.technician_external_service_location')

    def _request(self, **vals):
        return self.env['ksw.workshop.request'].with_user(self.user_employee).create({
            'vehicle_id': self.vehicle.id, 'vehicle_type': 'isuzu',
            'driver_id': self.employee.id, 'description': 'Brakes grinding at the front',
            **vals,
        })

    def _completed_request(self):
        request = self._request()
        request.with_user(self.user_manager).action_start()
        manager = request.with_user(self.user_manager)
        manager.write({'odometer_reading': 184250, 'labor_cost': 150.0})
        self.env['ksw.workshop.labor.line'].with_user(self.user_manager).create({
            'request_id': request.id, 'description': 'Front brake pads replaced',
            'technician_id': self.external.id,
        })
        self.env['ksw.workshop.part.line'].with_user(self.user_manager).create({
            'request_id': request.id, 'part_id': self.part.id, 'quantity': 2.0,
        })
        _fill_report(self.env, manager)
        manager.action_complete()
        return request

    def _render(self, request, user):
        html, _fmt = self.env['ir.actions.report'].with_user(user)._render_qweb_html(REPORT, request.ids)
        return html.decode()

    def test_print_is_offered_on_the_request(self):
        action = self.env.ref('KSW_workshop.action_report_workshop_work_order')
        self.assertEqual(action.binding_model_id.model, 'ksw.workshop.request')
        self.assertEqual(action.binding_type, 'report')

    def test_completed_order_reads_off_one_sheet(self):
        request = self._completed_request()
        html = self._render(request, self.user_manager)
        for text in (request.name, 'WSPR-305', 'أ ر ه 3841', 'JALFVR34PRINT0001',
                     'WSPR Requester', 'Brakes grinding at the front',
                     'Front brake pads replaced', self.external.name,
                     'PRT-7781', '184,250', '150.00', '{:,.2f}'.format(request.total_cost),
                     'Vehicle Received Back By'):
            self.assertIn(text, html)
        self.assertNotIn('Job card', html)

    def test_requester_print_carries_no_repair_report(self):
        """The Repair Report page is hidden from a requester; so is its paper."""
        request = self._completed_request()
        html = self._render(request, self.user_employee)
        self.assertIn('Brakes grinding at the front', html)
        self.assertNotIn('Spare Parts Fitted', html)
        self.assertNotIn('PRT-7781', html)
        self.assertNotIn('Total Cost', html)

    def test_open_job_prints_as_a_job_card(self):
        request = self._request()
        request.with_user(self.user_manager).action_start()
        html = self._render(request, self.user_manager)
        self.assertIn('Job card', html)
        self.assertIn('class="blank"', html)
        self.assertIn('Vehicle Handed In By', html)
        self.assertNotIn('Total Cost', html)

    def test_cash_customer_prints_its_own_details(self):
        request = self.env['ksw.workshop.request'].with_user(self.user_manager).create({
            'is_cash_customer': True, 'vehicle_type': 'other',
            'x_cash_customer_name': 'Walk-in Customer Co.', 'x_cash_vehicle_number': 'CASH-9',
            'x_cash_plate_number': 'ب ب 1234', 'x_cash_driver_name': 'Cash Driver',
            'description': 'Tyre change',
        })
        html = self._render(request, self.user_manager)
        for text in ('Walk-in Customer Co.', 'CASH-9', 'ب ب 1234', 'Cash Driver', 'Cash customer'):
            self.assertIn(text, html)

    def test_legacy_sheet_text_prints(self):
        request = self._request()
        request.sudo().write({
            'state': 'completed', 'work_statement': 'Changed gearbox oil',
            'repairs_parts': 'Gear oil 20L', 'x_legacy_technician_name': 'Legacy Tech',
        })
        html = self._render(request, self.user_manager)
        for text in ('Recorded on the Legacy Sheet', 'Changed gearbox oil', 'Gear oil 20L', 'Legacy Tech'):
            self.assertIn(text, html)
