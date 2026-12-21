from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged('post_install', '-at_install')
class TestRenewDocument(TransactionCase):
    """HR renews an expired document from the document itself; the alert
    stops at once, and the papers of someone who left stop asking."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.officer = Users.create({'name': 'REN Officer', 'login': 'ren_officer', 'group_ids': [
            (6, 0, [cls.env.ref('KSW_documents.group_document_officer').id, cls.env.ref('hr.group_hr_user').id])]})
        cls.plain = Users.create({'name': 'REN Plain', 'login': 'ren_plain',
                                  'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])]})
        cls.truck = cls.env['ksw.fleet.vehicle'].create({'name': 'REN-1', 'vehicle_type': 'isuzu',
                                                         'x_registration_type': 'public'})
        cls.driver = cls.env['hr.employee'].create({'name': 'REN Driver', 'country_id': cls.env.ref('base.in').id})
        cls.T = {code: cls.env['ksw.document.type'].search([('code', '=', code)]) for code in
                 ('mvpi', 'iqama', 'operation_card')}
        cls.today = fields.Date.today()

    def _current(self, code, owner, expiry, number=False):
        """As a government export records it: confirmed, no scan."""
        field = 'vehicle_id' if owner._name == 'ksw.fleet.vehicle' else 'employee_id'
        self.env['ksw.document']._record_from_source(self.T[code], owner, 'absher', number=number, expiry=expiry)
        return self.env['ksw.document'].search([('type_id', '=', self.T[code].id), (field, '=', owner.id),
                                                ('state', '=', 'confirmed')])

    def _renew(self, doc, user=None, **vals):
        action = doc.with_user(user or self.officer).action_renew()
        wizard = self.env[action['res_model']].with_user(user or self.officer).with_context(
            action['context']).create(vals)
        return wizard.action_renew()

    def test_renew_replaces_and_clears_the_todo_now(self):
        old = self._current('operation_card', self.truck, self.today - timedelta(days=5), number='11-001')
        self.env['ksw.document']._cron_document_alerts()
        Req = self.env['ksw.document.requirement'].with_user(self.officer)
        row = Req.search([('document_id', '=', old.id)])
        self.assertEqual(row.status, 'overdue')
        self.assertIn(row, Req.search([('x_is_pending_my_action', '=', True)]))
        Doc = self.env['ksw.document'].with_user(self.officer)
        result = self._renew(old, expiry_date=self.today + timedelta(days=365))
        self.assertEqual(result['params']['next']['type'], 'ir.actions.act_window_close')
        self.assertEqual(old.state, 'replaced')
        new = old.current_document_id
        self.assertEqual((new.number, new.state, new.source), ('11-001', 'confirmed', 'manual'))
        # Off HR's list straight away, not at tonight's cron.
        self.assertEqual((row.document_id, row.status), (new, 'valid'))
        self.assertNotIn(row, Req.search([('x_is_pending_my_action', '=', True)]))
        self.assertFalse(old.activity_ids | new.activity_ids)
        self.assertIn('Renewed by', old.message_ids[0].body)

    def test_inspection_without_number_renews(self):
        # Absher gives the periodic inspection no number (T126 on KSWCO).
        old = self._current('mvpi', self.truck, self.today - timedelta(days=60))
        self.assertFalse(old.number)
        self._renew(old, expiry_date=self.today + timedelta(days=300))
        self.assertEqual(old.state, 'replaced')
        self.assertEqual(old.current_document_id.expiry_date, self.today + timedelta(days=300))

    def test_renews_with_the_fields_the_dialog_sends(self):
        # The browser sends the owner fields (editable) but not the readonly
        # type; a type sharing their compute came out empty (KSWCO, 20 Dec 2026).
        old = self._current('operation_card', self.truck, self.today - timedelta(days=5), number='11-003')
        self._renew(old, applies_to='vehicle', employee_id=False, vehicle_id=self.truck.id,
                    number='11-003', expiry_date=self.today + timedelta(days=365))
        self.assertEqual(old.state, 'replaced')
        self.assertEqual(old.current_document_id.type_id, self.T['operation_card'])

    def test_number_still_required_when_there_was_one(self):
        old = self._current('iqama', self.driver, self.today + timedelta(days=10), number='2999000011')
        with self.assertRaises(UserError):
            self._renew(old, number=False, expiry_date=self.today + timedelta(days=365))
        self.assertEqual(old.state, 'confirmed')

    def test_refuses_what_is_not_a_renewal(self):
        old = self._current('mvpi', self.truck, self.today - timedelta(days=60))
        for expiry in (False, self.today, self.today - timedelta(days=90)):
            with self.assertRaises(UserError):
                self._renew(old, expiry_date=expiry)
        soon = self._current('operation_card', self.truck, self.today + timedelta(days=20), number='11-002')
        with self.assertRaises(UserError):  # earlier than the one it replaces
            self._renew(soon, expiry_date=self.today + timedelta(days=10))
        self.assertEqual(soon.state, 'confirmed')

    def test_only_hr_renews(self):
        old = self._current('mvpi', self.truck, self.today - timedelta(days=60))
        wizard = self.env['ksw.document.renew.wizard'].create(
            {'document_id': old.id, 'expiry_date': self.today + timedelta(days=300)})
        with self.assertRaises(UserError):
            wizard.with_user(self.plain).action_renew()

    def test_archived_owner_stops_asking(self):
        old = self._current('iqama', self.driver, self.today - timedelta(days=3), number='2999000012')
        Req = self.env['ksw.document.requirement'].with_user(self.officer)
        self.assertTrue(Req.search([('document_id', '=', old.id)]))
        self.driver.active = False
        self.assertFalse(Req.search([('employee_id', '=', self.driver.id)]))
        Doc = self.env['ksw.document'].with_user(self.officer)
        self.assertNotIn(old, Doc.search([('x_is_pending_my_action', '=', True)]))
        action = self.env.ref('KSW_documents.action_ksw_document_expiring')
        self.assertNotIn(old, Doc.search(safe_eval(action.domain)))
