"""The pay run as one document with steps (Dec 2026 UI review).

The step is derived from what the batch records: payslips generated, checks
cleared (when KSW_payroll_analyst is installed), the bank text file sent,
payslips confirmed. Recompute All refreshes a draft batch in place (the reason
people built copy batches); Close and Refund are for the administrator only.
"""
from datetime import date

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPayRunSteps(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        calendar = cls.env['resource.calendar'].create({'name': 'Steps Calendar', 'tz': 'Asia/Riyadh'})
        cls.employee = cls.env['hr.employee'].create({'name': 'Steps Employee',
                                                      'resource_calendar_id': calendar.id})
        cls.version = cls.employee.current_version_id
        cls.version.write({
            'date_version': date(2025, 1, 1), 'contract_date_start': date(2025, 1, 1),
            'resource_calendar_id': calendar.id, 'wage': 2000.0, 'hra': 600.0,
            'other_allowance': 600.0, 'travel_allowance': 0.0, 'mobile_allowance': 0.0, 'da': 0.0,
            'meal_allowance': 0.0, 'medical_allowance': 0.0,
            'struct_id': cls.env.ref('om_hr_payroll.structure_base').id,
        })
        cls.employee._compute_current_version_id()
        cls.bank = cls.env['res.partner.bank'].create({
            'acc_number': 'STEPS-WPS', 'partner_id': cls.env.company.partner_id.id, 'x_file_type': 'wps'})
        cls.employee.x_salary_bank_account_id = cls.bank

        def _user(login, *groups):
            return cls.env['res.users'].create({
                'name': login, 'login': login, 'email': login + '@steps.test',
                'group_ids': [(6, 0, [cls.env.ref(g).id for g in ('base.group_user',) + groups])]})
        cls.manager = _user('steps_mgr', 'hr.group_hr_manager', 'om_hr_payroll.group_hr_payroll_manager')

    def setUp(self):
        super().setUp()
        self.run = self.env['hr.payslip.run'].create({
            'name': 'Steps Batch', 'date_start': date(2026, 7, 1), 'date_end': date(2026, 7, 31)})

    def _slip(self):
        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee.id, 'name': 'Steps slip',
            'date_from': date(2026, 7, 1), 'date_to': date(2026, 7, 31),
            'struct_id': self.env.ref('om_hr_payroll.structure_base').id,
            'version_id': self.version.id, 'payslip_run_id': self.run.id})
        slip.compute_sheet()
        return slip

    def _clear_checks(self):
        if 'x_analysis_date' in self.run._fields:
            self.run.sudo().write({'x_analysis_date': fields.Datetime.now()})
            self.run.sudo().x_finding_ids.unlink()
        self.run.invalidate_recordset()

    def test_steps_follow_what_the_batch_records(self):
        self.assertEqual(self.run.x_run_step, 'generate')
        slip = self._slip()
        self.run.invalidate_recordset()
        if 'x_analysis_date' in self.run._fields:
            self.assertEqual(self.run.x_run_step, 'check', 'not checked yet')
        self._clear_checks()
        self.assertEqual(self.run.x_run_step, 'bank')
        self.assertEqual(self.run.x_slip_count, 1)
        self.assertTrue(self.run.x_total_net)
        self.assertAlmostEqual(self.run.x_total_gross - self.run.x_total_deductions, self.run.x_total_net)
        wizard = self.env['ksw.bank.file.export.wizard'].create({
            'payslip_run_id': self.run.id, 'export_mode': 'specific_txt', 'bank_account_id': self.bank.id})
        self.run._ksw_stamp_bank_export(wizard._exported_slips())
        self.run.invalidate_recordset()
        self.assertEqual(self.run.x_run_step, 'paid', 'the text file is out: confirm')
        self.assertEqual(self.run.x_sent_count, 1)
        slip.with_context(_ksw_skip_bank_refresh=True).action_payslip_done()
        self.run.write({'state': 'done'})
        self.run.invalidate_recordset()
        self.assertIn(self.run.x_run_step, ('post', 'done'))

    def test_recompute_all_refreshes_draft_payslips_only(self):
        slip = self._slip()
        slip.line_ids.unlink()
        self.assertFalse(slip.line_ids)
        self.run.with_user(self.manager).action_recompute_all()
        self.assertTrue(slip.line_ids, 'the draft payslip was recomputed in place')

    def test_close_and_refund_are_for_the_administrator(self):
        with self.assertRaises(UserError):
            self.run.with_user(self.manager).close_payslip_run()
        slip = self._slip()
        slip.write({'state': 'done'})
        with self.assertRaises(UserError):
            slip.with_user(self.manager).refund_sheet()
