"""Commissions revision, round 1 (Dec 2026).

The exploit probe approved a row with a plain write, forged Accounting's
stamp, approved a batch and paid a month by sending the workflow's context
flag over RPC. A row, batch, department, sub-batch and month now change state
only through their own buttons; a client cannot forge the token they use.

And overtime gets a second look: claimed above what the fingerprint recorded
(attendance-sheet employees are not compared), above the monthly limit, or
hours worked back from a round amount (KSWCO: 28 bonus rows typed as hours).
"""
from datetime import datetime

from odoo.exceptions import UserError

from .test_submission import SubmissionCommon


class TestWorkflowGuard(SubmissionCommon):

    def _handed(self):
        batch = self._filled_batch(self.sup_a, self.dept_a, self.emp_a)
        batch.with_user(self.sup_a).action_submit()
        return batch

    def test_01_a_row_is_not_approved_by_writing_it(self):
        batch = self._batch(self.sup_a, self.dept_a)
        row = self._entry(batch, self.emp_a, user=self.sup_a)
        for ctx in ({}, {'ksw_entry_sync': True}, {'ksw_pay_step': True}):
            with self.assertRaises(UserError):
                row.with_user(self.sup_a).with_context(**ctx).write({'state': 'approved'})
        with self.assertRaises(UserError):
            row.with_user(self.sup_a).write({'x_acc_checked_by': self.accountant.id})
        with self.assertRaises(UserError):
            self._entry(batch, self.emp_a, user=self.sup_a, state='approved')

    def test_02_nor_a_batch_or_a_month(self):
        batch = self._filled_batch(self.sup_a, self.dept_a, self.emp_a)
        with self.assertRaises(UserError):
            batch.with_user(self.sup_a).with_context(ksw_entry_sync=True).write({'state': 'approved'})
        with self.assertRaises(UserError):
            batch.with_user(self.sup_a).write({'state': 'approved'})
        run = batch.sudo().submission_id.run_id
        with self.assertRaises(UserError):
            run.with_user(self.accountant).with_context(ksw_entry_sync=True).write({'state': 'paid'})
        with self.assertRaises(UserError):
            batch.sudo().submission_id.with_user(self.sup_a).write({'state': 'approved'})

    def test_03_the_buttons_still_move_it(self):
        batch = self._handed()
        submission = batch.sudo().submission_id
        submission.with_user(self.accountant).action_acc_check()
        submission.with_user(self.gm).action_approve()
        self.assertEqual(batch.entry_ids.mapped('state'), ['approved'])

    def test_03b_a_new_component_carries_its_starting_state(self):
        """The web client sends every default of a new record (KSWCO, 19 Dec 2026)."""
        Batch = self.env['ksw.pay.batch'].with_user(self.sup_a)
        vals = {'component_id': self.component.id, 'department_id': self.dept_a.id,
                'period': self.period}
        batch = Batch.create(dict(vals, state='draft', submitted_by=False, submitted_date=False))
        self.assertEqual(batch.state, 'draft')
        with self.assertRaises(UserError):
            Batch.create(dict(vals, state='approved'))
        with self.assertRaises(UserError):
            Batch.with_context(default_state='approved').create(vals)
        with self.assertRaises(UserError):
            Batch.create(dict(vals, submitted_by=self.sup_a.id))

    def test_03c_the_form_does_not_send_the_state(self):
        for model in ('ksw.pay.batch', 'ksw.pay.submission', 'ksw.pay.run',
                      'ksw.pay.sub.batch', 'ksw.pay.entry'):
            self.assertTrue(self.env[model]._fields['state'].readonly, model)

    def test_04_a_data_fix_as_superuser_still_works(self):
        batch = self._filled_batch(self.sup_a, self.dept_a, self.emp_a)
        batch.sudo().write({'state': 'submitted'})
        self.assertEqual(batch.entry_ids.state, 'submitted')


class TestOvertimeSecondLook(SubmissionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.component.sudo().write({'x_check_attendance': True, 'x_monthly_warn_qty': 60.0})
        cls.emp_a.sudo().x_is_attendance_sheet = False
        cls.emp_b.sudo().x_is_attendance_sheet = True
        # 10 hours of overtime recorded by the fingerprint in the month.
        cls.env['hr.attendance'].sudo().create({
            'employee_id': cls.emp_a.id,
            'check_in': datetime(2029, 3, 5, 6, 0), 'check_out': datetime(2029, 3, 5, 7, 0),
        })
        cls.recorded = cls.env['hr.attendance'].sudo().search([('employee_id', '=', cls.emp_a.id)], limit=1)
        cls.recorded.write({'validated_overtime_hours': 10.0})

    def test_10_more_than_the_fingerprint(self):
        batch = self._batch(self.sup_a, self.dept_a)
        row = self._entry(batch, self.emp_a, user=self.sup_a, quantity=14.0)
        self.assertIn('14', row.x_claim_check)
        self.assertIn('10', row.x_claim_check)
        ok = self._entry(self._batch(self.sup_b, self.dept_b), self.emp_b, user=self.sup_b, quantity=14.0)
        self.assertFalse(ok.x_claim_check, 'attendance-sheet employees are not compared')

    def test_11_within_the_fingerprint_is_quiet(self):
        row = self._entry(self._batch(self.sup_a, self.dept_a), self.emp_a, user=self.sup_a, quantity=8.0)
        self.assertFalse(row.x_claim_check)

    def test_12_above_the_monthly_limit(self):
        row = self._entry(self._batch(self.sup_b, self.dept_b), self.emp_b, user=self.sup_b, quantity=61.0)
        self.assertIn('60', row.x_claim_check)

    def test_13_hours_worked_back_from_an_amount(self):
        """4,800 ÷ 240 × 1.5 = 30 an hour: 13.33 hours is 399.90, a 400 typed as hours."""
        row = self._entry(self._batch(self.sup_b, self.dept_b), self.emp_b, user=self.sup_b, quantity=13.33)
        self.assertAlmostEqual(row.amount, 399.9, places=1)
        self.assertIn('round amount', row.x_claim_check)
