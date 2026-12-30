from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.service.model import call_kw
from odoo.tests import TransactionCase, tagged

HEAVY = 'نقل ثقيل'


@tagged('post_install', '-at_install')
class TestAddDocument(TransactionCase):
    """HR types a document in from the Documents app, the employee or a
    request: one dialog, confirmed at once (Dec 2026: a new driver's heavy
    licence had no clear way in)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.officer = Users.create({'name': 'ADD Officer', 'login': 'add_officer', 'group_ids': [
            (6, 0, [cls.env.ref('KSW_documents.group_document_officer').id, cls.env.ref('hr.group_hr_user').id])]})
        cls.plain = Users.create({'name': 'ADD Plain', 'login': 'add_plain',
                                  'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])]})
        cls.driver = cls.env['hr.employee'].create({'name': 'ADD Driver', 'ssnid': '2999000301'})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({'name': 'ADD-1', 'vehicle_type': 'isuzu',
                                                         'x_registration_type': 'public'})
        cls.licence = cls.env.ref('KSW_documents.type_driving_licence')
        cls.mvpi = cls.env['ksw.document.type'].search([('code', '=', 'mvpi')])
        cls.today = fields.Date.today()

    def _save(self, action, user=None, **vals):
        Wizard = self.env[action['res_model']].with_user(user or self.officer).with_context(action['context'])
        return Wizard.create(vals).action_renew()

    def _current(self, owner, doc_type):
        field = 'vehicle_id' if owner._name == 'ksw.fleet.vehicle' else 'employee_id'
        return self.env['ksw.document'].search([(field, '=', owner.id), ('type_id', '=', doc_type.id),
                                                ('state', '=', 'confirmed')])

    def test_list_buttons_open_when_clicked(self):
        """Called the way the browser does it, with the ticked rows' ids: from
        Python the methods worked while every click failed (KSWCO, 28 Dec 2026)."""
        for model, method, opens in (
                ('ksw.document', 'action_add_document', 'ksw.document.renew.wizard'),
                ('ksw.document.requirement', 'action_add_document', 'ksw.document.renew.wizard'),
                ('ksw.document', 'action_open_government_import', 'ksw.document.import')):
            Model = self.env[model].with_user(self.officer)
            for ids in ([], Model.search([], limit=2).ids):
                with self.subTest(model=model, method=method, ticked=len(ids)):
                    self.assertEqual(call_kw(Model, method, [ids], {})['res_model'], opens)

    def test_licence_from_the_documents_app(self):
        action = self.env['ksw.document'].with_user(self.officer).action_add_document()
        result = self._save(action, applies_to='employee', employee_id=self.driver.id, type_id=self.licence.id,
                            number='2999000301', license_class=HEAVY,
                            expiry_date=self.today + timedelta(days=700))
        self.assertEqual(result['params']['type'], 'success')
        doc = self._current(self.driver, self.licence)
        self.assertEqual((doc.license_class, doc.source, doc.confirmed_by_id), (HEAVY, 'manual', self.officer))

    def test_from_the_employee_number_comes_from_the_id(self):
        action = self.driver.with_user(self.officer).action_add_document()
        self.assertEqual(action['context']['default_employee_id'], self.driver.id)
        Wizard = self.env[action['res_model']].with_user(self.officer).with_context(action['context'])
        wizard = Wizard.new(dict(Wizard.default_get(list(Wizard._fields)), type_id=self.licence.id))
        wizard._onchange_number_from_id()
        self.assertEqual(wizard.number, '2999000301')

    def test_class_and_owner_are_asked(self):
        action = self.env['ksw.document.requirement'].with_user(self.officer).action_add_document()
        with self.assertRaises(UserError):  # no class
            self._save(action, employee_id=self.driver.id, type_id=self.licence.id, number='2999000301',
                       expiry_date=self.today + timedelta(days=700))
        with self.assertRaises(UserError):  # whose?
            self._save(action, type_id=self.licence.id, number='X', license_class=HEAVY,
                       expiry_date=self.today + timedelta(days=700))
        self.assertFalse(self._current(self.driver, self.licence))

    def test_only_hr_adds(self):
        action = self.env['ksw.document.renew.wizard']._open_new(employee=self.driver, doc_type=self.licence)
        with self.assertRaises(UserError):
            self._save(action, user=self.plain, license_class=HEAVY, expiry_date=self.today + timedelta(days=700))

    def test_replaces_the_current_one_never_a_newer_one(self):
        Doc = self.env['ksw.document']
        Doc._record_from_source(self.mvpi, self.truck, 'absher', expiry=self.today + timedelta(days=30))
        old = self._current(self.truck, self.mvpi)
        action = self.truck.with_user(self.officer).action_add_document()
        with self.assertRaises(UserError):
            self._save(action, type_id=self.mvpi.id, expiry_date=self.today + timedelta(days=10))
        self._save(action, type_id=self.mvpi.id, expiry_date=self.today + timedelta(days=365))
        self.assertEqual(old.state, 'replaced')
        self.assertEqual(self._current(self.truck, self.mvpi).expiry_date, self.today + timedelta(days=365))

    def test_request_is_answered_from_the_dialog(self):
        supervisor = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'ADD Supervisor', 'login': 'add_supervisor',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        request = self.env['ksw.document.request'].with_user(supervisor).create({
            'type_id': self.licence.id, 'employee_id': self.driver.id, 'reason': 'New driver of ADD-1'})
        action = request.with_user(self.officer).action_register()
        self.assertEqual(action['res_model'], 'ksw.document.renew.wizard')
        self._save(action, license_class=HEAVY, expiry_date=self.today + timedelta(days=700))
        doc = self._current(self.driver, self.licence)
        self.assertEqual((request.state, request.document_id, doc.number), ('done', doc, '2999000301'))
        self.assertTrue(any(request.name in (body or '') for body in doc.message_ids.mapped('body')))
