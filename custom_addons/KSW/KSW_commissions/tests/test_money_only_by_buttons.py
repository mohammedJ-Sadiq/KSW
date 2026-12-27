"""Audit H5 (Dec 2026): whose approval a commission month needs, what the
register pays and who is marked Paid come from the buttons only."""
from unittest.mock import patch

from odoo.exceptions import UserError

from .test_submission import SubmissionCommon


class TestMoneyOnlyByButtons(SubmissionCommon):

    def _handed(self, user=None, dept=None, emp=None):
        batch = self._filled_batch(user or self.sup_a, dept or self.dept_a, emp or self.emp_a)
        submission = batch.sudo().submission_id
        submission.with_user(user or self.sup_a).action_submit()
        return batch, submission

    def test_01_a_supervisor_cannot_name_himself_the_approver(self):
        batch = self._filled_batch(self.sup_a, self.dept_a, self.emp_a)
        submission = batch.sudo().submission_id
        for flags in ({}, {'ksw_pay_step': True}, {'ksw_entry_sync': True}):
            for vals in ({'gm_id': self.sup_a.id}, {'responsible_id': self.sup_a.id},
                         {'department_id': self.dept_b.id}):
                with self.assertRaises(UserError):
                    submission.with_user(self.sup_a).with_context(**flags).write(vals)
        with self.assertRaises(UserError):
            submission.run_id.with_user(self.sup_a).write({'gm_id': self.sup_a.id})
        self.assertEqual(submission.gm_id, self.gm)

    def test_02_nor_at_creation(self):
        with self.assertRaises(UserError):
            self.env['ksw.pay.run'].with_user(self.sup_a).create({
                'period': '2029-07-01', 'gm_id': self.sup_a.id})
        batch = self._filled_batch(self.sup_a, self.dept_a, self.emp_a)
        with self.assertRaises(UserError):
            batch.with_user(self.sup_a).write({'handed_over_date': '2029-03-02 08:00:00'})
        with self.assertRaises(UserError):
            self.env['ksw.pay.submission'].with_user(self.sup_a).create({
                'run_id': batch.sudo().submission_id.run_id.id, 'department_id': self.dept_a.id,
                'gm_id': self.sup_a.id})

    def test_03_a_data_fix_or_a_substitute_moves_it_as_superuser(self):
        _batch, submission = self._handed()
        submission.sudo().write({'gm_id': self.sup_b.id})
        self.assertEqual(submission.gm_id, self.sup_b)

    def test_04_the_register_is_not_typed(self):
        _batch, submission = self._handed()
        submission.with_user(self.accountant).action_acc_check()
        submission.with_user(self.gm).action_approve()
        run = submission.run_id
        line = run.line_ids.filtered(lambda l: l.employee_id == self.emp_a)
        self.assertTrue(line)
        before = line.earnings
        for user in (self.accountant, self.gm):
            for flags in ({}, {'ksw_pay_step': True}):
                mine = line.with_user(user).with_context(**flags)
                for vals in ({'earnings': before + 5000}, {'x_paid': True}, {'loan_offset': 0},
                             {'net_payable': before + 5000}, {'bank_account_id': False}):
                    with self.assertRaises(UserError):
                        mine.write(vals)
        with self.assertRaises(UserError):
            self.env['ksw.pay.run.line'].with_user(self.gm).create({
                'run_id': run.id, 'employee_id': self.emp_b.id, 'earnings': 9000})
        self.assertEqual(line.earnings, before)

    def test_05_mark_paid_still_does(self):
        _batch, submission = self._handed()
        submission.with_user(self.accountant).action_acc_check()
        submission.with_user(self.gm).action_approve()
        run = submission.run_id
        run.with_user(self.gm).action_close_month()
        self.assertEqual(run.state, 'approved')
        # Posting the payment to BAS has its own tests.
        with patch.object(type(self.env['ksw.pay.settlement']), '_post_payment', lambda rec, *a, **k: rec.browse()):
            run.with_user(self.accountant).action_mark_paid()
        self.assertEqual(run.state, 'paid')
        self.assertTrue(all(run.line_ids.mapped('x_paid')))

    def test_06_the_review_reaches_only_its_own_department(self):
        """Another GM's rows put on the lines of my own review screen."""
        _mine, submission = self._handed()
        theirs, other = self._handed(self.sup_b, self.dept_b, self.emp_b)
        gm_b = self._user('h5_gm_b', 'KSW_commissions.group_commission_gm')
        gm_b_emp = self.env['hr.employee'].sudo().create({'name': 'H5 GM B', 'user_id': gm_b.id})
        self.dept_b.sudo().x_gm_id = gm_b_emp
        for sub in submission | other:
            sub.with_user(self.accountant).action_acc_check()
        action = self.env['ksw.pay.gm.review.wizard'].with_user(self.gm)._open_for(
            submission.with_user(self.gm), 'review')
        line = self.env['ksw.pay.gm.review.line'].with_user(self.gm).search(action['domain'])
        self.assertTrue(line)
        line = line[:1]
        line.sudo().entry_ids = [(6, 0, theirs.sudo().entry_ids.ids)]
        with self.assertRaises(UserError):
            line.action_approve()
        self.assertEqual(set(theirs.sudo().entry_ids.mapped('state')), {'submitted'})
        dialog = line.action_return()
        picks = self.env[dialog['res_model']].sudo().browse(dialog['res_id']).pick_ids
        self.assertFalse(picks, 'the return dialog must not show another department\'s amounts')

    def test_07_commission_only_is_not_set_by_a_flag(self):
        entry = self._user('h5_entry', 'KSW_deduction.group_acc_data_entry')
        deduction = self.env['ksw.deduction'].with_user(entry).create({
            'employee_id': self.emp_a.id, 'type_id': self.env.ref('KSW_deduction.type_gov_penalty').id,
            'amount': 100, 'installments': 1, 'start_month': '2029-03-01'})
        with self.assertRaises(UserError):
            deduction.with_context(_ksw_commission_only_decision=True).write({'x_commission_only': True})
        self.assertFalse(deduction.x_commission_only)
