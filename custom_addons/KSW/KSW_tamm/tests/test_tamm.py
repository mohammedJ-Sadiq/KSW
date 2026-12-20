from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.KSW_tamm.models.ksw_tamm_request import (
    PATH_ADD, PATH_ADD_VEHICLE, PATH_ADD_VERIFY, PATH_REMOVE, PATH_REMOVE_VERIFY, tamm_mobile)
from odoo.addons.KSW_tamm.models.tamm_client import TammError


class FakeTamm:
    """Records every call; answers like TAMM. `current` is the vehicle's
    actual driver id in TAMM (None: none); `fail` maps a path to an error."""

    def __init__(self, current=None, fail=None):
        self.calls = []
        self.current = current
        self.fail = fail or {}

    def call(self, method, path, payload=None, conversation=None, params=None):
        self.calls.append((method, path, payload, conversation, params))
        if path in self.fail:
            raise TammError(self.fail[path], status=400)
        if path == PATH_REMOVE_VERIFY:
            if self.current is None:
                raise TammError('No actual driver', status=404)
            return {'id': 'rm-1', 'deleteActualDriverDtoWithVehicleDto': {
                'actualDriverDto': {'idNumber': self.current, 'name': 'Old Driver', 'isRemoved': False}}}
        if path == PATH_REMOVE:
            self.current = None
            return {}
        if path == PATH_ADD_VEHICLE:
            return {'id': 'add-1'}
        if path == PATH_ADD_VERIFY:
            return {'id': 'add-1', 'actualDriverDtoWithPrice': {'price': '50', 'otpId': 'otp-9'}}
        if path == PATH_ADD:
            return {'result': 1}
        raise AssertionError(path)

    def paths(self):
        return [c[1] for c in self.calls]


@tagged('post_install', '-at_install')
class TestTamm(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        param = cls.env['ir.config_parameter'].sudo()
        param.set_param('ksw_tamm.enabled', 'True')
        cls.vehicle = cls.env['ksw.fleet.vehicle'].create({
            'name': 'TAMMTEST-1', 'plate_number': 'أ ص ل 5743', 'x_registration_type': 'private_transport',
        })
        cls.old = cls.env['hr.employee'].create({
            'name': 'Old Driver', 'ssnid': '2999000001', 'birthday': date(1985, 3, 1),
            'private_phone': '0555000001'})
        cls.new = cls.env['hr.employee'].create({
            'name': 'New Driver', 'ssnid': '2999000002', 'birthday': date(1990, 6, 1),
            'private_phone': '+966 55 500 0002'})
        cls.vehicle.with_context(ksw_custody_unchecked=True)._ksw_set_custodian(cls.old, source='seed')
        cls.Request = cls.env['ksw.tamm.request']
        cls.Request.search([('vehicle_id', '=', cls.vehicle.id)]).write({'state': 'done'})
        cls.operator = new_test_user(cls.env, login='ksw_tamm_operator',
                                     groups='base.group_user,KSW_tamm.group_tamm_operator')
        cls.clerk = new_test_user(cls.env, login='ksw_tamm_clerk', groups='base.group_user')

    def _open(self):
        return self.Request.search([('vehicle_id', '=', self.vehicle.id), ('state', '!=', 'done')])

    def _with(self, fake):
        return patch.object(type(self.Request), '_tamm_client', lambda self: fake)

    def _pending(self, user):
        # As Home counts: a model the user cannot read is skipped.
        Request = self.Request.with_user(user)
        if not Request.has_access('read'):
            return self.Request.browse()
        return Request.search([('x_is_pending_my_action', '=', True)])

    # Queueing ---------------------------------------------------------
    def test_custody_change_queues_one_update(self):
        self.vehicle._ksw_set_custodian(self.new, source='HR12/TEST')
        req = self._open()
        self.assertEqual(len(req), 1)
        self.assertEqual((req.kind, req.employee_from_id, req.employee_to_id, req.source),
                         ('change', self.old, self.new, 'HR12/TEST'))

    def test_disabled_queues_nothing(self):
        self.env['ir.config_parameter'].sudo().set_param('ksw_tamm.enabled', 'False')
        self.vehicle._ksw_set_custodian(self.new, source='HR12/TEST')
        self.assertFalse(self._open())

    def test_newer_change_replaces_open_update(self):
        self.vehicle._ksw_set_custodian(self.env['hr.employee'], source='A')
        first = self._open()
        self.vehicle._ksw_set_custodian(self.new, source='B')
        self.assertEqual(first.state, 'cancelled')
        self.assertEqual(self._open().filtered(lambda r: r.state != 'cancelled').source, 'B')

    # Payload ----------------------------------------------------------
    def test_plate_and_driver_payload(self):
        self.vehicle._ksw_set_custodian(self.new)
        req = self._open()
        self.assertEqual(req._tamm_plate(), {
            'text1': 'أ', 'text2': 'ص', 'text3': 'ل', 'number': 5743,
            'type': {'code': 2, 'nameAr': 'نقل خاص', 'nameEn': 'Private Transport'}})
        self.assertEqual(req._tamm_driver(), {
            'idNumber': 2999000002, 'residentIqamaId': 2999000002, 'type': '3', 'crossValidationBy': 1,
            'birthYear': 1990, 'mobileNumber': '00966555000002'})

    def test_plate_typed_in_english(self):
        vehicle = self.env['ksw.fleet.vehicle'].create({
            'name': 'TAMMTEST-2', 'x_plate_en': 'LXA 5743', 'x_registration_type': 'private'})
        vehicle._ksw_set_custodian(self.new)
        plate = self.Request.search([('vehicle_id', '=', vehicle.id)])._tamm_plate()
        self.assertEqual(plate['number'], 5743)
        self.assertEqual((plate['text1'], plate['text2'], plate['text3']), ('أ', 'ص', 'ل'))

    def test_mobile_formats(self):
        emp = self.new.sudo()
        for raw, expected in (('0555000002', '00966555000002'), ('966555000002', '00966555000002'),
                              ('٠٥٥٥٠٠٠٠٠٢', '00966555000002'), ('0138000000', '')):
            emp.private_phone = raw
            self.assertEqual(tamm_mobile(emp), expected, raw)

    # Removal: automatic ------------------------------------------------
    def test_hand_in_removed_by_scheduler(self):
        self.vehicle._ksw_set_custodian(self.env['hr.employee'], source='HR12/IN')
        req = self._open()
        self.assertFalse(self._pending(self.operator), 'A removal needs no one.')
        fake = FakeTamm(current=2999000001)
        with self._with(fake):
            self.Request._cron_send_removals()
        self.assertEqual(fake.paths(), [PATH_REMOVE_VERIFY, PATH_REMOVE])
        self.assertEqual(fake.calls[1][3], 'rm-1', 'Removal sends the conversation id back.')
        self.assertEqual(req.state, 'done')

    def test_removal_with_no_driver_in_tamm(self):
        self.vehicle._ksw_set_custodian(self.env['hr.employee'])
        fake = FakeTamm(current=None)
        with self._with(fake):
            self.Request._cron_send_removals()
        self.assertEqual(fake.paths(), [PATH_REMOVE_VERIFY])
        self.assertEqual(self.Request.search([('vehicle_id', '=', self.vehicle.id)], limit=1).state, 'done')

    # Change: code ------------------------------------------------------
    def test_change_waits_for_operator_then_code(self):
        self.vehicle._ksw_set_custodian(self.new, source='HR12/RX')
        req = self._open()
        self.assertIn(req, self._pending(self.operator))
        self.assertNotIn(req, self._pending(self.clerk))
        fake = FakeTamm(current=2999000001)
        with self._with(fake):
            self.Request._cron_send_removals()
            self.assertFalse(fake.calls, 'The scheduler leaves a change to the operator.')
            req.with_user(self.operator).action_send()
            self.assertEqual(fake.paths(), [PATH_REMOVE_VERIFY, PATH_REMOVE, PATH_ADD_VEHICLE, PATH_ADD_VERIFY])
            self.assertEqual(fake.calls[3][3], 'add-1')
            self.assertEqual((req.state, req.price, req.otp_id), ('otp_sent', '50', 'otp-9'))
            self.assertIn(req, self._pending(self.operator))
            wizard = self.env['ksw.tamm.otp.wizard'].with_user(self.operator).create(
                {'request_id': req.id, 'otp': ' 1234 '})
            wizard.action_confirm()
        self.assertEqual(fake.calls[-1][1:4], (PATH_ADD, {'otp': '1234'}, 'add-1'))
        self.assertEqual(req.state, 'done')
        self.assertNotIn(req, self._pending(self.operator))

    def test_wrong_code_keeps_waiting(self):
        self.vehicle._ksw_set_custodian(self.new)
        req = self._open()
        fake = FakeTamm(current=None, fail={PATH_ADD: 'Invalid OTP'})
        with self._with(fake):
            req.with_user(self.operator).action_send()
            with self.assertRaises(UserError):
                req.with_user(self.operator)._tamm_confirm_code('0000')
        self.assertEqual(req.state, 'otp_sent')

    def test_failure_after_removal_keeps_removal(self):
        """TAMM removed the old driver, then refused the new one: the removal
        stays recorded and a retry does not remove again."""
        self.vehicle._ksw_set_custodian(self.new)
        req = self._open()
        fake = FakeTamm(current=2999000001, fail={PATH_ADD_VERIFY: 'Mobile not his'})
        with self._with(fake):
            req.with_user(self.operator).action_send()
        self.assertEqual((req.state, req.removal_done), ('failed', True))
        self.assertIn('Mobile not his', req.last_error)
        self.assertIn(req, self._pending(self.operator))
        fake2 = FakeTamm(current=None)
        with self._with(fake2):
            req.with_user(self.operator).action_send()
        self.assertEqual(fake2.paths(), [PATH_ADD_VEHICLE, PATH_ADD_VERIFY])
        self.assertEqual(req.state, 'otp_sent')

    def test_same_driver_already_in_tamm(self):
        self.vehicle._ksw_set_custodian(self.new)
        req = self._open()
        fake = FakeTamm(current=2999000002)
        with self._with(fake):
            req.with_user(self.operator).action_send()
        self.assertEqual(fake.paths(), [PATH_REMOVE_VERIFY])
        self.assertEqual(req.state, 'done')

    def test_missing_data_fails_without_calling(self):
        self.new.sudo().write({'birthday': False, 'private_phone': False})
        self.vehicle._ksw_set_custodian(self.new)
        req = self._open()
        fake = FakeTamm(current=2999000001)
        with self._with(fake):
            req.with_user(self.operator).action_send()
        self.assertFalse(fake.calls)
        self.assertEqual(req.state, 'failed')
        self.assertIn('date of birth', req.last_error)
        self.assertIn('mobile', req.last_error)

    def test_only_operator_sends(self):
        self.vehicle._ksw_set_custodian(self.new)
        req = self._open()
        with self.assertRaises(UserError):
            req.with_user(self.clerk)._check_operator()
        req.with_user(self.operator)._check_operator()

    def test_done_directly_on_tamm(self):
        self.vehicle._ksw_set_custodian(self.new)
        req = self._open()
        req.with_user(self.operator).action_mark_done()
        self.assertEqual(req.state, 'done')
        self.assertNotIn(req, self._pending(self.operator))

    def test_finished_tamm_update_ticks_the_handover_form(self):
        """One home: with this module on, the handover form's TAMM tick comes
        from the TAMM update, and its manual button is not offered."""
        form = self.env['ksw.vehicle.custody.request'].sudo().create({
            'kind': 'driver_change', 'vehicle_id': self.vehicle.id, 'state': 'done', 'gov_update_required': True})
        self.assertTrue(form.x_tamm_auto)
        self.vehicle._ksw_set_custodian(self.new, source=form.name)
        req = self._open().filtered(lambda r: r.source == form.name)
        req.with_user(self.operator).action_mark_done()
        self.assertTrue(form.tamm_done)
