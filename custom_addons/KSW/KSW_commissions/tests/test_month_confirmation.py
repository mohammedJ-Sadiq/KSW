"""A component's Submit sends it; the month is finished only when the
supervisor says so (Dec 2026).

Supervisors pressed Submit on a component and believed it was with the GM:
it stopped at "submitted" and reached nobody (KSWCO PB000196, Equipment
Rental Oct 2026, 4,478.00 for a week). Submit now sends the component to
Accounting. The department stays open — the user's decision was an explicit
Confirm Month Complete, never inferred from every component being sent,
because a supervisor may still add one. That confirmation is on his Home
until he gives it, and the GM's Finalise is on the GM's Home once every
department has confirmed and been approved.
"""
from datetime import date
from unittest.mock import patch

from odoo import fields

from .test_submission import SubmissionCommon

PAST = '2025-06-01'


class TestMonthConfirmation(SubmissionCommon):

    def _past_batch(self, user=None, department=None, employee=None):
        user = user or self.sup_a
        batch = self._batch(user, department or self.dept_a, period=PAST)
        self._entry(batch, employee or self.emp_a, user=user)
        return batch

    # -- Submit sends ----------------------------------------------------
    def test_01_submit_sends_the_component_to_accounting(self):
        batch = self._past_batch()
        batch.with_user(self.sup_a).action_submit()
        entries = batch.sudo().entry_ids
        self.assertEqual(entries, entries._handed_over(),
                         'A submitted component must reach Accounting.')
        submission = batch.sudo().submission_id
        submission.invalidate_recordset()
        self.assertTrue(submission.acc_entry_count)
        self.assertTrue(
            submission.with_user(self.accountant).x_is_pending_my_action)
        # The department is still open for more components.
        self.assertEqual(submission.state, 'draft')

    def test_02_department_submit_sends_once(self):
        """The department's own Submit hands the month over itself: its
        batches must not each post a "components sent" note as well."""
        batch = self._past_batch()
        submission = batch.sudo().submission_id
        before = submission.message_ids.ids
        submission.with_user(self.sup_a).action_submit()
        new = submission.message_ids.filtered(lambda m: m.id not in before)
        self.assertFalse(new.filtered(
            lambda m: 'Components sent' in (m.body or '')))
        self.assertEqual(submission.state, 'checking')

    # -- The supervisor's confirmation ---------------------------------
    def test_03_unconfirmed_month_is_on_the_supervisors_home(self):
        batch = self._past_batch()
        batch.with_user(self.sup_a).action_submit()
        submission = batch.sudo().submission_id
        submission.invalidate_recordset()
        mine = submission.with_user(self.sup_a)
        # Every component sent, still not confirmed: still his.
        self.assertTrue(mine.x_is_pending_my_action)
        self.assertTrue(mine.x_needs_confirmation)
        found = self.env['ksw.pay.submission'].with_user(self.sup_a).search(
            [('x_is_pending_my_action', '=', True)])
        self.assertIn(submission, found)
        # Not another supervisor's.
        self.assertFalse(
            submission.with_user(self.sup_b).x_is_pending_my_action)

        mine.action_submit()
        submission.invalidate_recordset()
        self.assertFalse(
            submission.with_user(self.sup_a)._is_confirm_pending_for(
                self.sup_a))
        self.assertFalse(submission.with_user(self.sup_a).x_needs_confirmation)

    def test_04_a_month_still_running_asks_nothing(self):
        batch = self._filled_batch(self.sup_a, self.dept_a, self.emp_a)
        submission = batch.sudo().submission_id
        self.assertFalse(submission._is_confirm_pending_for(self.sup_a))

    # -- The GM's Finalise ------------------------------------------------
    def test_05_finalise_is_on_the_gms_home_once_all_confirmed(self):
        batch_a = self._past_batch()
        batch_b = self._past_batch(self.sup_b, self.dept_b, self.emp_b)
        sub_a = batch_a.sudo().submission_id
        sub_b = batch_b.sudo().submission_id
        run = sub_a.run_id
        self.assertEqual(run, sub_b.run_id)
        Run = self.env['ksw.pay.run'].with_user(self.gm)

        sub_a.with_user(self.sup_a).action_submit()
        self._acc_check(sub_a)
        sub_a.with_user(self.gm).action_approve()
        run.invalidate_recordset()
        # Department B never confirmed: not ready.
        self.assertNotIn(run, Run.search([('x_is_pending_my_action', '=', True)]))

        sub_b.with_user(self.sup_b).action_submit()
        self._acc_check(sub_b)
        sub_b.with_user(self.gm).action_approve()
        run.invalidate_recordset()
        self.assertIn(run, Run.search([('x_is_pending_my_action', '=', True)]))
        self.assertTrue(run.with_user(self.gm).x_is_pending_my_action)
        # The supervisor has no Finalise to do.
        self.assertFalse(run.with_user(self.sup_a).x_is_pending_my_action)

    # -- The reminder ---------------------------------------------------
    def _run_cron_on(self, day):
        with patch.object(fields.Date, 'context_today',
                          lambda *a, **k: day):
            self.env['ksw.pay.submission']._cron_month_confirm_reminders()

    def test_06_one_reminder_then_one_list_to_the_gm(self):
        batch = self._past_batch()
        submission = batch.sudo().submission_id
        run = submission.run_id
        sup_partner = self.sup_a.partner_id
        gm_partner = self.gm.partner_id

        def notified(record, partner, before):
            return record.message_ids.filtered(
                lambda m: m.id not in before and partner in m.partner_ids)

        before = submission.message_ids.ids
        self._run_cron_on(date(2025, 7, 4))
        self.assertFalse(notified(submission, sup_partner, before),
                         'Not before the reminder day.')
        self._run_cron_on(date(2025, 7, 5))
        self.assertEqual(len(notified(submission, sup_partner, before)), 1)
        self.assertEqual(submission.x_confirm_reminded_on, date(2025, 7, 5))
        self._run_cron_on(date(2025, 7, 6))
        self.assertEqual(len(notified(submission, sup_partner, before)), 1,
                         'Once, not daily.')

        run_before = run.message_ids.ids
        self._run_cron_on(date(2025, 7, 7))
        self.assertFalse(notified(run, gm_partner, run_before))
        self._run_cron_on(date(2025, 7, 8))
        sent = notified(run, gm_partner, run_before)
        self.assertEqual(len(sent), 1)
        self.assertIn(submission.display_name, sent.body)
        self._run_cron_on(date(2025, 7, 9))
        self.assertEqual(len(notified(run, gm_partner, run_before)), 1)

    def test_07_a_confirmed_month_gets_no_reminder(self):
        batch = self._past_batch()
        submission = batch.sudo().submission_id
        submission.with_user(self.sup_a).action_submit()
        before = submission.message_ids.ids
        self._run_cron_on(date(2025, 7, 5))
        self.assertFalse(submission.message_ids.filtered(
            lambda m: m.id not in before
            and self.sup_a.partner_id in m.partner_ids
            and 'Confirm your month' in (m.body or '')))
