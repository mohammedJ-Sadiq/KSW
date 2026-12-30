# -*- coding: utf-8 -*-
"""A salary left out of this transfer (models/payslip_postponed.py).

The Payroll Manager lists who is not paid with this bank file. The payslip
stays in its batch and the salary stays owed: no bank file carries it, Mark
As Done leaves it, and the batch stays open until it is paid with a later
file, which then carries only the payslips not paid yet.
"""
import base64
import io
import zipfile
from datetime import date

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class PostponedCommon(TransactionCase):
    """Three payslips in one batch: two paid from one account, one from
    another. Shared with the browser test of the dialog."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Postponed Calendar', 'tz': 'Asia/Riyadh'})
        partner = cls.env.company.partner_id
        Bank = cls.env['res.partner.bank']
        cls.bank_1 = Bank.create({
            'acc_number': 'POSTPONE-WPS-1', 'partner_id': partner.id,
            'x_file_type': 'wps', 'x_wps_cic_number': '1111111',
            'x_wps_debit_account': 'SA0000000000000000000001',
            'x_wps_mol_id': '001-000001'})
        cls.bank_2 = Bank.create({
            'acc_number': 'POSTPONE-WPS-2', 'partner_id': partner.id,
            'x_file_type': 'wps', 'x_wps_cic_number': '2222222',
            'x_wps_debit_account': 'SA0000000000000000000002',
            'x_wps_mol_id': '001-000002'})
        cls.emp_a, cls.emp_b, cls.emp_c = cls.env['hr.employee'].create([
            {'name': 'POSTPONE ADAM', 'resource_calendar_id': cls.calendar.id},
            {'name': 'POSTPONE BASIM', 'resource_calendar_id': cls.calendar.id},
            {'name': 'POSTPONE CAMIL', 'resource_calendar_id': cls.calendar.id},
        ])
        for employee, bank in ((cls.emp_a, cls.bank_1), (cls.emp_b, cls.bank_1),
                               (cls.emp_c, cls.bank_2)):
            employee.current_version_id.write({
                'date_version': date(2025, 1, 1),
                'contract_date_start': date(2025, 1, 1),
                'resource_calendar_id': cls.calendar.id,
                'wage': 2000.0, 'hra': 600.0, 'other_allowance': 600.0,
                'travel_allowance': 0.0, 'mobile_allowance': 0.0, 'da': 0.0,
                'meal_allowance': 0.0, 'medical_allowance': 0.0,
                'struct_id': cls.env.ref('om_hr_payroll.structure_base').id,
            })
            employee._compute_current_version_id()
            employee.x_salary_bank_account_id = bank

        def _mkuser(login, *groups):
            return cls.env['res.users'].create({
                'name': login, 'login': login, 'email': login + '@p.test',
                'password': login,
                'group_ids': [(6, 0, [cls.env.ref(g).id for g in (
                    'base.group_user',) + groups])]})
        # Computing a payslip reads the contract wage (HR Administrator).
        cls.manager = _mkuser('postpone_mgr', 'hr.group_hr_manager',
                              'om_hr_payroll.group_hr_payroll_manager')
        cls.officer = _mkuser('postpone_off',
                              'om_hr_payroll.group_hr_payroll_user')

    def setUp(self):
        super().setUp()
        self.run = self.env['hr.payslip.run'].create({
            'name': 'Postponed Batch',
            'date_start': date(2026, 7, 1), 'date_end': date(2026, 7, 31),
        })
        self.slip_a, self.slip_b, self.slip_c = self.env['hr.payslip'].create([{
            'employee_id': employee.id,
            'name': 'Postponed slip',
            'date_from': date(2026, 7, 1), 'date_to': date(2026, 7, 31),
            'struct_id': self.env.ref('om_hr_payroll.structure_base').id,
            'version_id': employee.current_version_id.id,
            'payslip_run_id': self.run.id,
        } for employee in (self.emp_a, self.emp_b, self.emp_c)])
        (self.slip_a | self.slip_b | self.slip_c).compute_sheet()
        self.net = self.slip_b._ksw_net_amount()
        self.assertGreater(self.net, 0)
        # The checks before the bank file are not what is under test.
        if 'x_analysis_date' in self.run._fields:
            self.run.sudo().write({'x_analysis_date': fields.Datetime.now()})
            self.run.sudo().x_finding_ids.unlink()

    # ------------------------------------------------------------------
    def _wizard(self, postponed=None, reason='Account being changed',
                mode='all_txt', user=None, **vals):
        """The Export Bank File dialog. ``postponed`` is the list as the
        manager leaves it; None keeps the list the dialog opened with."""
        vals.update(payslip_run_id=self.run.id, export_mode=mode)
        if postponed is not None:
            vals.update(postponed_slip_ids=[(6, 0, postponed.ids)],
                        postpone_reason=reason)
        return self.env['ksw.bank.file.export.wizard'].with_user(
            user or self.manager).create(vals)

    def _files(self, action):
        """{file name: text} of what an export downloaded."""
        att_id = int(action['url'].split('/web/content/')[1].split('?')[0])
        att = self.env['ir.attachment'].browse(att_id)
        data = base64.b64decode(att.datas)
        if att.mimetype == 'application/zip':
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                return {n: zf.read(n).decode() for n in zf.namelist()}
        return {att.name: data.decode()}

    def _export(self, postponed=None, **kwargs):
        action = self._wizard(postponed, **kwargs).action_export()
        self.env.invalidate_all()
        return self._files(action)

    def _total(self, bank):
        return self.run.x_bank_total_ids.filtered(
            lambda t: t.bank_account_id == bank)


class TestPostponedPayments(PostponedCommon):

    def test_01_postponed_is_in_no_text_file_and_keeps_his_payslip(self):
        # A batch with nobody postponed reads zero (it once failed to open).
        self.assertEqual(
            (self.run.x_postponed_count, self.run.x_postponed_net), (0, 0.0))
        self.assertFalse(self.run.x_postponed_names)
        files = self._export(self.slip_b)
        text = '\n'.join(files.values())
        self.assertEqual(len(files), 2, 'One text file per paying account.')
        self.assertIn('POSTPONE ADAM', text)
        self.assertIn('POSTPONE CAMIL', text)
        self.assertNotIn('POSTPONE BASIM', text)
        self.assertTrue(self.slip_b.x_payment_postponed)
        self.assertEqual(self.slip_b.x_postpone_reason, 'Account being changed')
        self.assertEqual(self.slip_b.x_postponed_by, self.manager)
        self.assertEqual(self.slip_b.state, 'draft')
        self.assertEqual(self.slip_b.payslip_run_id, self.run,
                         'His payslip stays in the batch: the salary is owed.')
        self.assertEqual(self.slip_b._ksw_net_amount(), self.net)
        # Not in a text file, so not frozen: what changes for him applies.
        self.assertFalse(self.slip_b.x_bank_frozen)
        self.assertTrue(self.slip_a.x_bank_frozen)
        self.assertEqual(self.run.x_postponed_count, 1)
        self.assertIn('POSTPONE BASIM', self.run.x_postponed_names)
        # The month's journal still books his right.
        self.assertIn(self.slip_b, self.run._bas_journal_slips())

    def test_02_mark_as_done_leaves_him_and_the_batch_stays_open(self):
        self._export(self.slip_b)
        action = self.run.action_open_done_wizard()
        dialog = self.env[action['res_model']].browse(action['res_id'])
        self.assertEqual(sum(dialog.line_ids.mapped('slip_count')), 2)
        self.assertEqual(dialog.postponed_count, 1)
        dialog.action_confirm()
        self.assertEqual(self.slip_a.state, 'done')
        self.assertEqual(self.slip_c.state, 'done')
        self.assertEqual(self.slip_b.state, 'draft')
        self.assertEqual(self.run.state, 'draft',
                         'A batch with a postponed payslip is not done.')
        self.env.invalidate_all()
        self.assertEqual(self._total(self.bank_1).confirm_state, 'postponed')
        self.assertEqual(self._total(self.bank_2).confirm_state, 'done')
        self.assertEqual(self.run.x_run_step, 'paid')
        self.assertIn('POSTPONE BASIM', self.run.x_run_next)
        with self.assertRaises(UserError) as error:
            self.run.action_open_done_wizard()
        self.assertIn('POSTPONE BASIM', str(error.exception))
        self.assertEqual(self.slip_b.state, 'draft')

    def test_03_taken_off_the_list_he_is_the_next_file_alone(self):
        self._export(self.slip_b)
        self.run.action_open_done_wizard()
        dialog = self.env['ksw.payslip.run.done.wizard'].search(
            [('run_id', '=', self.run.id)], order='id desc', limit=1)
        dialog.action_confirm()
        # The manager removes him from the list and exports again.
        files = self._export(self.slip_b.browse())
        text = '\n'.join(files.values())
        self.assertEqual(len(files), 1)
        self.assertIn('POSTPONE BASIM', text)
        self.assertNotIn('POSTPONE ADAM', text,
                         'A payslip already paid is never in a later file.')
        self.assertNotIn('POSTPONE CAMIL', text)
        self.assertFalse(self.slip_b.x_payment_postponed)
        self.assertFalse(self.slip_b.x_postpone_reason)
        self.assertTrue(self.slip_b.x_bank_frozen)
        self.run.action_open_done_wizard()
        self.assertEqual(self.slip_b.state, 'done')
        self.assertEqual(self.run.state, 'done')

    def test_04_the_list_opens_with_who_is_postponed(self):
        self._export(self.slip_b)
        wizard = self._wizard()
        self.assertEqual(wizard.postponed_slip_ids, self.slip_b)
        self.assertFalse(wizard.has_new_postponement)
        self.assertEqual(wizard.unpaid_slip_ids,
                         self.slip_a | self.slip_b | self.slip_c)
        # A dialog made without the list (the off-cycle file) changes nothing.
        self._wizard(mode='all_excel').action_export()
        self.assertTrue(self.slip_b.x_payment_postponed)

    def test_05_the_manager_a_reason_and_an_unpaid_payslip(self):
        # AccessError is a UserError too: the message says which rule spoke.
        with self.assertRaises(UserError) as error:
            self._wizard(self.slip_b, user=self.officer).action_export()
        self.assertIn('Payroll Manager', str(error.exception))
        with self.assertRaises(UserError) as error:
            self._wizard(self.slip_b, reason='  ').action_export()
        self.assertIn('why', str(error.exception))
        self.assertFalse(self.slip_b.x_payment_postponed)
        # A payslip already paid cannot be postponed.
        self.slip_c.action_payslip_done()
        with self.assertRaises(UserError) as error:
            self.run.with_user(self.manager)._ksw_postpone_slips(
                self.slip_c, 'Too late')
        self.assertIn('not paid yet', str(error.exception))
        # Nor resumed by an Officer.
        self._export(self.slip_b)
        with self.assertRaises(UserError) as error:
            self.run.with_user(self.officer)._ksw_resume_slips(self.slip_b)
        self.assertIn('Payroll Manager', str(error.exception))
        self.assertTrue(self.slip_b.x_payment_postponed)

    def test_06_already_sent_needs_the_tick_and_ends_the_freeze(self):
        self._export()
        self.assertTrue(self.slip_b.x_bank_frozen)
        wizard = self._wizard(self.slip_b)
        self.assertIn('POSTPONE BASIM', wizard.sent_new_names)
        with self.assertRaises(UserError) as error:
            wizard.action_export()
        self.assertIn('did not pay', str(error.exception))
        self.assertFalse(self.slip_b.x_payment_postponed)
        files = self._export(self.slip_b, confirm_not_paid=True)
        self.assertNotIn('POSTPONE BASIM', '\n'.join(files.values()))
        self.assertTrue(self.slip_b.x_payment_postponed)
        self.assertFalse(self.slip_b.x_bank_exported_date,
                         'Postponed says the bank did not pay it: not frozen.')
        self.assertTrue(self.slip_a.x_bank_frozen)

    def test_07_everyone_left_postponed_saves_the_list_without_a_file(self):
        everyone = self.slip_a | self.slip_b | self.slip_c
        before = self.env['ir.attachment'].search_count(
            [('res_model', '=', 'hr.payslip.run'), ('res_id', '=', self.run.id)])
        action = self._wizard(everyone).action_export()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertEqual(self.run.x_postponed_count, 3)
        self.assertEqual(self.env['ir.attachment'].search_count(
            [('res_model', '=', 'hr.payslip.run'), ('res_id', '=', self.run.id)]),
            before)
        with self.assertRaises(UserError) as error:
            self._wizard().action_export()
        self.assertIn('POSTPONE BASIM', str(error.exception))
        with self.assertRaises(UserError):
            self.run.action_open_done_wizard()

    def test_08_not_confirmed_and_not_deleted_while_postponed(self):
        self._export(self.slip_b)
        with self.assertRaises(UserError) as error:
            self.slip_b.with_user(self.manager).action_payslip_done()
        self.assertIn('postponed', str(error.exception))
        self.assertEqual(self.slip_b.state, 'draft')
        with self.assertRaises(UserError) as error:
            self.slip_b.with_user(self.manager).unlink()
        self.assertIn('postponed', str(error.exception))
        with self.assertRaises(UserError) as error:
            self.run.with_user(self.manager).action_unlink_with_payslips()
        self.assertIn('postponed', str(error.exception))
        self.assertTrue(self.slip_b.exists())
        self.assertTrue(self.run.exists())

    def test_09_resumed_on_todays_figures(self):
        self._export(self.slip_b)
        # Something changed while he waited (a deduction of 100).
        self.env['hr.payslip.input'].create({
            'name': 'Arrived while postponed', 'payslip_id': self.slip_b.id,
            'code': 'KSW_DED_9999', 'amount': 100.0,
            'version_id': self.emp_b.current_version_id.id,
        })
        self.assertEqual(self.slip_b._ksw_net_amount(), self.net)
        self.run.with_user(self.manager)._ksw_resume_slips(self.slip_b)
        self.assertEqual(self.slip_b._ksw_net_amount(), self.net - 100.0,
                         'The later file carries what is right today.')
        self.assertFalse(self.slip_b.x_payment_postponed)

    def test_10_the_review_sheet_and_the_totals_say_so(self):
        self._export(self.slip_b, reason='Has not come back')
        rows = {slip: (status, reason) for slip, status, reason in
                self.run._classify_export_slips(self.slip_a | self.slip_b)}
        self.assertEqual(rows[self.slip_b][0], 'excluded_other')
        self.assertIn('Has not come back', rows[self.slip_b][1])
        self.assertEqual(rows[self.slip_a][0], 'warning')   # no IBAN in this fixture
        total = self._total(self.bank_1)
        self.assertEqual(total.postponed_count, 1)
        self.assertEqual(total.postponed_net, self.net)
        self.assertEqual(total.payable_count, 1)
        self.assertEqual(total.total_net, self.slip_a._ksw_net_amount(),
                         'Total NET is what the bank debits now.')
        self.assertEqual(self.run.x_postponed_net, self.net)
        # The Excel still lists him: the reviewer sees who was left out.
        files = self._wizard(mode='all_excel').action_export()
        self.assertTrue(files.get('url'))

    def test_11_waits_on_home_for_the_manager(self):
        Run = self.env['hr.payslip.run']
        pending = [('x_is_pending_my_action', '=', True)]
        self.assertFalse(self.run.with_user(self.manager).x_is_pending_my_action)
        self._export(self.slip_b)
        self.assertTrue(self.run.with_user(self.manager).x_is_pending_my_action)
        self.assertIn(self.run, Run.with_user(self.manager).search(pending))
        self.assertFalse(self.run.with_user(self.officer).x_is_pending_my_action)
        self.assertNotIn(self.run, Run.with_user(self.officer).search(pending))
        self.assertNotIn(self.run, Run.with_user(self.manager).search(
            [('x_is_pending_my_action', '=', False)]))
        self.run.with_user(self.manager)._ksw_resume_slips(self.slip_b)
        self.env.invalidate_all()
        self.assertFalse(self.run.with_user(self.manager).x_is_pending_my_action)
        self.assertNotIn(self.run, Run.with_user(self.manager).search(pending))

    def test_12_a_partly_confirmed_batch_exports_the_rest_only(self):
        """No postponement at all: one account is confirmed, the other is
        exported again. Its file must not carry the payslips already paid."""
        self._export()
        action = self.run.action_open_done_wizard()
        dialog = self.env[action['res_model']].browse(action['res_id'])
        for line in dialog.line_ids:
            line.selected = line.bank_account_id == self.bank_2
        dialog.action_confirm()
        self.assertEqual(self.slip_c.state, 'done')
        files = self._export()
        text = '\n'.join(files.values())
        self.assertEqual(len(files), 1)
        self.assertIn('POSTPONE ADAM', text)
        self.assertIn('POSTPONE BASIM', text)
        self.assertNotIn('POSTPONE CAMIL', text)
        with self.assertRaises(UserError):
            self._wizard(mode='specific_txt',
                         bank_account_id=self.bank_2.id).action_export()
        # Fully confirmed, a batch exports as before: a copy of what was paid.
        self.run.action_open_done_wizard()
        self.assertEqual(self.run.state, 'done')
        files = self._export()
        self.assertEqual(len(files), 2)
        self.assertIn('POSTPONE CAMIL', '\n'.join(files.values()))
