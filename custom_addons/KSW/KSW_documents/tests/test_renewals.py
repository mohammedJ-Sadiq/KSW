from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestRenewals(TransactionCase):
    """Dec 2026: one Renewals row per document an employee or a vehicle must
    hold. A missing paper is a row like an expired one; HR records or renews
    it from the row; the list replaces the per-document to-dos."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.officer = Users.create({'name': 'RNW Officer', 'login': 'rnw_officer', 'email': 'rnw@doc.test',
                                    'group_ids': [(6, 0, [cls.env.ref('KSW_documents.group_document_officer').id])]})
        cls.plain = Users.create({'name': 'RNW Plain', 'login': 'rnw_plain',
                                  'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])]})
        cls.other = Users.create({'name': 'RNW Other', 'login': 'rnw_other',
                                  'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])]})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({'name': 'RNW-1', 'vehicle_type': 'isuzu',
                                                         'x_registration_type': 'public'})
        cls.driver = cls.env['hr.employee'].create({'name': 'RNW Driver', 'country_id': cls.env.ref('base.in').id,
                                                    'user_id': cls.plain.id})
        cls.truck._ksw_set_custodian(cls.driver)
        cls.T = {code: cls.env['ksw.document.type'].search([('code', '=', code)]) for code in
                 ('istimara', 'mvpi', 'operation_card', 'driving_licence', 'driver_card', 'iqama', 'passport')}
        cls.today = fields.Date.today()
        cls.Req = cls.env['ksw.document.requirement']

    def _row(self, owner, code=None, note=None):
        field = 'vehicle_id' if owner._name == 'ksw.fleet.vehicle' else 'employee_id'
        domain = [(field, '=', owner.id)]
        domain += [('type_id', '=', self.T[code].id)] if code else [('note', '=', note)]
        return self.Req.search(domain)

    def _record(self, row, user=None, **vals):
        action = row.with_user(user or self.officer).action_record()
        wizard = self.env[action['res_model']].with_user(user or self.officer).with_context(
            action['context']).create(vals)
        return wizard.action_renew()

    def test_missing_papers_are_rows(self):
        for code in ('istimara', 'mvpi', 'operation_card'):
            self.assertEqual(self._row(self.truck, code).status, 'missing', code)
        # The custodian of a public-transport vehicle needs a licence and a driver card; a non-Saudi an iqama.
        for code in ('driving_licence', 'driver_card', 'iqama', 'passport'):
            self.assertEqual(self._row(self.driver, code).status, 'missing', code)
        self.assertEqual(self._row(self.driver, 'iqama').department_id, self.driver.department_id)

    def test_record_a_missing_document_from_the_row(self):
        row = self._row(self.driver, 'iqama')
        result = self._record(row, number='2999000101', expiry_date=self.today + timedelta(days=300))
        self.assertEqual(result['params']['next']['type'], 'ir.actions.act_window_close')
        doc = row.document_id
        self.assertEqual((doc.number, doc.state, doc.source), ('2999000101', 'confirmed', 'manual'))
        self.assertEqual(row.status, 'valid')
        with self.assertRaises(UserError):  # a number is part of an iqama
            self._record(self._row(self.driver, 'passport'), expiry_date=self.today + timedelta(days=300))
        # The inspection comes from Absher without a number.
        self._record(self._row(self.truck, 'mvpi'), expiry_date=self.today + timedelta(days=200))
        self.assertEqual(self._row(self.truck, 'mvpi').status, 'valid')

    def test_only_hr_records(self):
        row = self._row(self.driver, 'iqama')
        wizard = self.env['ksw.document.renew.wizard'].create(
            {'requirement_id': row.id, 'number': '2999000102', 'expiry_date': self.today + timedelta(days=300)})
        with self.assertRaises(UserError):
            wizard.with_user(self.plain).action_renew()

    def test_statuses_follow_the_date(self):
        self.env['ksw.document']._record_from_source(self.T['istimara'], self.truck, 'absher', number='S1',
                                                     expiry=self.today + timedelta(days=10))
        row = self._row(self.truck, 'istimara')
        self.assertEqual((row.status, row.days_left), ('due_soon', 10))
        self.assertEqual(row.status_text, 'Due in 10 days')
        self.env['ksw.document']._record_from_source(self.T['operation_card'], self.truck, 'naql', number='OC1',
                                                     expiry=self.today - timedelta(days=4))
        self.assertEqual(self._row(self.truck, 'operation_card').status_text, 'Overdue 4 days')
        rows = self.Req.with_user(self.officer).search([('vehicle_id', '=', self.truck.id)])
        self.assertEqual(rows[0].status, 'overdue', 'worst first')

    def test_nationality_decides_and_is_asked_first(self):
        clerk = self.env['hr.employee'].create({'name': 'RNW Unknown'})
        info = self._row(clerk, note='Nationality not recorded')
        self.assertEqual(info.status, 'info')
        self.assertFalse(self._row(clerk, 'iqama'))
        clerk.country_id = self.env.ref('base.pk')
        self.assertFalse(info.exists())
        self.assertEqual(self._row(clerk, 'iqama').status, 'missing')
        clerk.country_id = self.env.ref('base.sa')
        self.assertFalse(self._row(clerk, 'iqama'))

    def test_leavers_and_retired_vehicles_drop_off(self):
        self.assertTrue(self._row(self.driver, 'iqama'))
        self.driver.active = False
        self.assertFalse(self.Req.search([('employee_id', '=', self.driver.id)]))
        self.truck.active = False
        self.assertFalse(self.Req.search([('vehicle_id', '=', self.truck.id)]))

    def test_a_request_takes_the_row_off_hr_list_until_it_closes(self):
        row = self._row(self.driver, 'driving_licence')
        Waiting = self.Req.with_user(self.officer)
        self.assertIn(row, Waiting.search([('x_is_pending_my_action', '=', True)]))
        request = self.env['ksw.document.request'].with_user(self.other).create(
            {'type_id': self.T['driving_licence'].id, 'employee_id': self.driver.id, 'reason': 'New driver'})
        self.assertEqual(row.request_id, request)
        self.assertNotIn(row, Waiting.search([('x_is_pending_my_action', '=', True)]))
        request.with_user(self.other).action_cancel()
        self.assertFalse(row.request_id)
        self.assertIn(row, Waiting.search([('x_is_pending_my_action', '=', True)]))

    def test_who_sees_which_rows(self):
        mine = self.Req.with_user(self.plain).search([])
        self.assertIn(self._row(self.driver, 'iqama'), mine)
        self.assertIn(self._row(self.truck, 'istimara'), mine, 'the vehicle in my custody')
        self.assertFalse(self.Req.with_user(self.other).search([('employee_id', '=', self.driver.id)]))
        self.assertFalse(self.Req.with_user(self.plain).search([('x_is_pending_my_action', '=', True)]))
        self.assertTrue(self.Req.with_user(self.officer).search([('employee_id', '=', self.driver.id)]))

    def test_no_todo_per_document_and_a_weekly_digest(self):
        doc_type = self.T['iqama']
        self.env['ksw.document']._record_from_source(doc_type, self.driver, 'muqeem', number='2999000103',
                                                     expiry=self.today - timedelta(days=2))
        doc = self._row(self.driver, 'iqama').document_id
        self.env['ksw.document']._cron_document_alerts()
        self.assertFalse(doc.activity_ids)
        before = self.env['mail.mail'].search([]).ids
        self.assertTrue(self.Req._cron_weekly_digest())
        mail = self.env['mail.mail'].search([('id', 'not in', before)])
        self.assertIn(self.officer.partner_id, mail.recipient_ids)
        self.assertIn('Overdue', mail.body_html)
        self.assertIn('action_ksw_document_requirement', mail.body_html)
