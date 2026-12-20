"""A Manager Assistant prepares a department's pay; its supervisor sends it on.

Two keys, as in time off and loans (KSW_base_security): the assistant
creates, fills and submits components for the manager he assists; sending
the department to Accounting and the General Manager is the supervisor's
approval, so every handover route refuses the assistant. The supervisor
sees the prepared component on Home and either sends it on or sends it back
with a reason, which lands on the assistant's Home.
"""
from odoo.exceptions import UserError

from .test_submission import SubmissionCommon


class TestManagerAssistantCommissions(SubmissionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.assistant = cls.env['res.users'].sudo().create({
            'name': 'sub_asst', 'login': 'sub_asst',
            'group_ids': [(6, 0, [
                cls.env.ref('base.group_user').id,
                cls.env.ref('KSW_commissions.group_commission_supervisor').id,
                cls.env.ref('KSW_base_security.group_manager_assistant').id,
            ])],
        })
        # The automatic link: the assistant reports to the manager.
        sup_a_employee = cls.env['hr.employee'].sudo().search(
            [('user_id', '=', cls.sup_a.id)], limit=1)
        cls.env['hr.employee'].sudo().create({
            'name': 'sub_asst', 'user_id': cls.assistant.id,
            'department_id': cls.dept_a.id,
            'parent_id': sup_a_employee.id,
        })

    def _prepared(self):
        """A component the assistant typed and submitted for review."""
        batch = self._filled_batch(self.assistant, self.dept_a, self.emp_a)
        batch.with_user(self.assistant).action_submit()
        return batch

    def _pending(self, submission, user):
        submission.invalidate_recordset()
        return submission.with_user(user).x_is_pending_my_action

    # -- scope ------------------------------------------------------------
    def test_00_manager_assistant_role_brings_the_supervisor_role(self):
        """Dec 2026: one role does it all; HR sets nothing else."""
        user = self.env['res.users'].sudo().create({
            'name': 'sub_asst_only', 'login': 'sub_asst_only',
            'group_ids': [(6, 0, [self.env.ref('KSW_base_security.group_manager_assistant').id])]})
        self.assertTrue(user.has_group('KSW_commissions.group_commission_supervisor'))
        self.assertFalse(user.has_group('KSW_commissions.group_commission_gm'))


    def test_01_reporting_to_the_manager_is_enough(self):
        allowed = self.env['ksw.pay.batch'].with_user(
            self.assistant)._allowed_departments()
        self.assertEqual(allowed, self.dept_a)

    def test_02_explicit_link_reaches_another_manager(self):
        self.assistant.sudo().x_assisted_manager_ids = [(4, self.sup_b.id)]
        allowed = self.env['ksw.pay.batch'].with_user(
            self.assistant)._allowed_departments()
        self.assertEqual(allowed, self.dept_a | self.dept_b)

    def test_03_a_link_without_the_assistant_right_grants_nothing(self):
        """Commissions reads the same list as time off: no Manager
        Assistant group, no delegated scope."""
        plain = self._user(
            'sub_plain', 'KSW_commissions.group_commission_supervisor')
        plain.sudo().x_assisted_manager_ids = [(4, self.sup_b.id)]
        allowed = self.env['ksw.pay.batch'].with_user(
            plain)._allowed_departments()
        self.assertFalse(allowed)

    # -- the assistant prepares ------------------------------------------
    def test_10_assistant_submits_for_review_and_it_stays_in_department(self):
        batch = self._prepared()
        self.assertEqual(batch.state, 'submitted')
        self.assertEqual(batch.submission_id.state, 'draft')
        self.assertFalse(batch.entry_ids._handed_over())
        self.assertTrue(batch.with_user(self.assistant).x_waits_on_supervisor)
        self.assertFalse(batch.with_user(self.assistant).x_can_hand_over)

    def test_11_supervisor_is_told_and_sees_it_on_home(self):
        batch = self._prepared()
        submission = batch.submission_id
        self.assertTrue(self._pending(submission, self.sup_a))
        self.assertFalse(self._pending(submission, self.assistant))
        found = self.env['ksw.pay.submission'].with_user(self.sup_a).search(
            [('x_is_pending_my_action', '=', True)])
        self.assertIn(submission, found)
        told = submission.message_ids.filtered(
            lambda m: self.sup_a.partner_id in m.partner_ids)
        self.assertTrue(told)
        self.assertTrue(batch.with_user(self.sup_a).x_can_send_back)

    def test_12_supervisor_own_submit_is_not_waiting_on_him(self):
        batch = self._filled_batch(self.sup_a, self.dept_a, self.emp_a)
        batch.with_user(self.sup_a).action_submit()
        self.assertFalse(self._pending(batch.submission_id, self.sup_a))
        self.assertFalse(batch.with_user(self.sup_a).x_can_send_back)

    # -- every handover route refuses the assistant ----------------------
    def test_20_department_submit_refused(self):
        batch = self._prepared()
        submission = batch.submission_id.with_user(self.assistant)
        self.assertFalse(submission.x_can_submit)
        self.assertTrue(submission.x_waits_on_supervisor)
        with self.assertRaises(UserError):
            submission.action_submit()
        # Send Early… opens for him, to prepare only (Dec 2026, SUB00021).
        wizard = self.env['ksw.pay.submit.wizard'].with_user(
            self.assistant).browse(submission.action_submit_prompt()['res_id'])
        self.assertFalse(wizard.may_send)

    def test_21_submit_my_entries_refused(self):
        batch = self._prepared()
        run = batch.submission_id.run_id.with_user(self.assistant)
        self.assertFalse(run.x_can_submit_mine)
        with self.assertRaises(UserError):
            run.action_submit_my_departments()

    def test_22_component_send_and_send_early_refused(self):
        batch = self._filled_batch(self.assistant, self.dept_a, self.emp_a)
        with self.assertRaises(UserError):
            batch.with_user(self.assistant).action_hand_over()
        # Send Early… opens to prepare; sending stays the supervisor's.
        action = batch.with_user(self.assistant).action_send_early()
        self.assertFalse(self.env['ksw.pay.submit.wizard'].browse(
            action['res_id']).may_send)
        self.assertEqual(batch.state, 'draft')

    def test_23_sub_batch_submit_refused(self):
        batch = self._filled_batch(self.assistant, self.dept_a, self.emp_a)
        sub = self.env['ksw.pay.sub.batch'].sudo().create({
            'submission_id': batch.submission_id.id,
            'date_from': '2029-03-01', 'date_to': '2029-03-31',
            'note': 'early',
        })
        sub._add_employees(self.emp_a)
        self.assertFalse(sub.with_user(self.assistant).x_can_submit)
        with self.assertRaises(UserError):
            sub.with_user(self.assistant).action_submit()

    # -- the supervisor decides -------------------------------------------
    def test_30_supervisor_sends_it_on(self):
        batch = self._prepared()
        submission = batch.submission_id
        submission.with_user(self.sup_a).action_submit()
        self.assertEqual(submission.state, 'checking')
        self.assertFalse(self._pending(submission, self.sup_a))
        self.assertTrue(self._pending(submission, self.accountant))
        # And taking it back is his too, not the assistant's.
        with self.assertRaises(UserError):
            submission.with_user(self.assistant).action_reset_to_draft()

    def test_31_send_back_lands_on_the_assistant(self):
        batch = self._prepared()
        submission = batch.submission_id
        acc_partner = self.accountant.partner_id
        before = submission.message_ids.ids
        batch.with_user(self.sup_a).action_send_back('Hours are wrong')
        self.assertEqual(batch.state, 'draft')
        self.assertEqual(batch.return_reason, 'Hours are wrong')
        self.assertEqual(batch.entry_ids.x_return_reason, 'Hours are wrong')
        self.assertEqual(submission.state, 'draft')
        self.assertTrue(self._pending(submission, self.assistant))
        # His own return does not wait on him.
        self.assertFalse(self._pending(submission, self.sup_a))

        # Corrected and resubmitted: back with the supervisor, and
        # Accounting is not told about a department it never had.
        batch.with_user(self.assistant).action_submit()
        self.assertTrue(self._pending(submission, self.sup_a))
        self.assertFalse(self._pending(submission, self.assistant))
        new = submission.message_ids.filtered(lambda m: m.id not in before)
        self.assertFalse(new.filtered(lambda m: acc_partner in m.partner_ids))

    def test_32_send_back_needs_a_reason_and_the_supervisor(self):
        batch = self._prepared()
        with self.assertRaises(UserError):
            batch.with_user(self.sup_a).action_send_back('  ')
        with self.assertRaises(UserError):
            batch.with_user(self.assistant).action_send_back('mine')
        with self.assertRaises(UserError):
            batch.with_user(self.sup_b).action_send_back('not his')
        self.assertEqual(batch.state, 'submitted')

    def test_33_assistant_cannot_resend_into_a_handed_department(self):
        """A GM return keeps the department handed over; a batch Submit
        there goes straight to Accounting, so it is the supervisor's."""
        batch = self._prepared()
        submission = batch.submission_id
        submission.with_user(self.sup_a).action_submit()
        self._acc_check(submission)
        submission.with_user(self.gm).write({'return_reason': 'Fix it'})
        submission.with_user(self.gm).action_return()
        self.assertEqual(batch.state, 'draft')
        self.assertTrue(self._pending(submission, self.assistant))
        with self.assertRaises(UserError):
            batch.with_user(self.assistant).action_submit()
        batch.with_user(self.sup_a).action_submit()
        self.assertEqual(batch.state, 'submitted')
