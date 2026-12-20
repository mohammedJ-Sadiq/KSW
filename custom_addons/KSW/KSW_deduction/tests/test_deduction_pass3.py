# -*- coding: utf-8 -*-
"""Tests for Pass 3 — workflow confirmations, accountant snapshot,
monthly totals, and submit-button visibility."""
from odoo.exceptions import ValidationError

from .common import DeductionCommon


class TestDeductionPass3(DeductionCommon):
    """HR / Accountant approval gates + monthly totals + submit visibility."""

    # ==================================================================
    # HR and Accounting: the system runs the step's checks; approving is the
    # attestation (Dec 2026, replaced the two "tick before approving" gates)
    # ==================================================================
    def test_hr_approve_records_its_checks(self):
        """HR approval stamps the attestation and logs the checks it saw."""
        ded = self._make_deduction(self.type_loan, amount=1000, installments=2)
        ded.action_submit()
        ded.action_dm_approve()
        self.assertTrue(ded.x_hr_checks_html, 'HR sees its checks at its step')
        before = ded.message_ids
        ded.action_hr_approve()
        self.assertEqual(ded.approval_state, 'pending_acc')
        self.assertTrue(ded.x_hr_no_penalties_confirmed)
        note = (ded.message_ids - before).filtered(lambda m: 'Penalties on record' in (m.body or ''))
        self.assertTrue(note, 'the checks as HR saw them are in the chatter')

    def test_acc_approve_records_its_checks(self):
        """Accounting approval stamps the attestation and logs the checks it saw."""
        ded = self._make_deduction(self.type_loan, amount=1000, installments=2)
        ded.action_submit()
        ded.action_dm_approve()
        ded.action_hr_approve()
        self.assertTrue(ded.x_acc_checks_html, 'Accounting sees its checks at its step')
        before = ded.message_ids
        ded.action_acc_approve()
        self.assertEqual(ded.approval_state, 'pending_gm')
        self.assertTrue(ded.x_acc_budget_confirmed)
        note = (ded.message_ids - before).filtered(lambda m: 'Outstanding in Odoo' in (m.body or ''))
        self.assertTrue(note, 'the checks as Accounting saw them are in the chatter')

    def test_open_penalty_shows_as_a_warning_at_hr(self):
        pen = self._make_deduction(self.type_internal_pen, amount=300, installments=1)
        pen.action_submit()
        ded = self._make_deduction(self.type_loan, amount=1000, installments=2)
        ded.action_submit()
        ded.action_dm_approve()
        check = [c for c in ded._ksw_hr_checks() if c['label'] == 'Penalties on record'][0]
        self.assertEqual(check['status'], 'warn')

    def test_acc_snapshot_captured_on_entry(self):
        """Entering pending_acc snapshots amount & installments."""
        ded = self._make_deduction(self.type_loan, amount=1500, installments=6)
        ded.action_submit()
        ded.action_dm_approve()
        ded.x_hr_no_penalties_confirmed = True
        ded.action_hr_approve()  # → pending_acc
        self.assertEqual(ded.acc_original_amount, 1500.0)
        self.assertEqual(ded.acc_original_installments, 6)

    def test_acc_modification_logged_in_chatter(self):
        """Installment change by accountant is logged in chatter."""
        ded = self._make_deduction(self.type_loan, amount=1500, installments=6)
        ded.action_submit()
        ded.action_dm_approve()
        ded.x_hr_no_penalties_confirmed = True
        ded.action_hr_approve()
        # Accountant changes installments
        ded.installments = 10
        ded.x_acc_budget_confirmed = True
        ded.action_acc_approve()
        msgs = ded.message_ids.mapped('body')
        self.assertTrue(
            any('Installments: 6 → 10' in m for m in msgs),
            'Accountant modification should be logged in chatter',
        )

    # ==================================================================
    # Reset to draft clears confirmations
    # ==================================================================
    def test_reset_to_draft_clears_confirmations(self):
        ded = self._make_deduction(self.type_loan, amount=1000, installments=2)
        ded.action_submit()
        ded.action_dm_approve()
        ded.x_hr_no_penalties_confirmed = True
        ded.action_hr_approve()
        ded.x_acc_budget_confirmed = True
        ded.action_acc_approve()
        ded.action_cancel()
        ded.action_reset_to_draft()
        self.assertFalse(ded.x_hr_no_penalties_confirmed)
        self.assertFalse(ded.x_acc_budget_confirmed)
        self.assertEqual(ded.acc_original_amount, 0.0)
        self.assertEqual(ded.acc_original_installments, 0)

    # ==================================================================
    # x_can_submit visibility
    # ==================================================================
    def test_x_can_submit_true_for_creator(self):
        """A record's creator always sees the Submit button (draft state)."""
        ded = self._make_deduction()
        # self.env.uid == create_uid → can submit
        self.assertTrue(ded.x_can_submit)

    def test_x_can_submit_false_for_non_creator_non_officer(self):
        """A plain internal user who didn't create the record and isn't
        an officer cannot see the Submit button."""
        plain_user = self.env['res.users'].create({
            'name': 'KSWDED Plain Pass3',
            'login': 'kswded_plain_pass3',
            'email': 'plain_pass3@kswded.test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        ded = self._make_deduction()
        self.assertFalse(ded.with_user(plain_user).x_can_submit)

    # ==================================================================
    # Monthly total related field
    # ==================================================================
    def test_x_emp_monthly_total_related(self):
        """x_emp_monthly_total mirrors employee's current-month total."""
        # Create an active deduction with current-month line
        ded = self._make_deduction(amount=500, installments=1,
                                   start_month=self.this_month)
        ded.action_submit()
        self.assertEqual(ded.state, 'active')
        self.assertAlmostEqual(
            ded.x_emp_monthly_total,
            self.employee.x_deduction_monthly_total,
            places=2,
        )
        # The employee's total should include at least this deduction's line
        self.assertGreaterEqual(self.employee.x_deduction_monthly_total, 500.0)

    # ==================================================================
    # action_create_new_penalty
    # ==================================================================
    def test_action_create_new_penalty_returns_act_window(self):
        """Button returns an action defaulting employee_id."""
        ded = self._make_deduction()
        action = ded.action_create_new_penalty()
        self.assertEqual(action['type'], 'ir.actions.act_window')
        self.assertEqual(action['res_model'], 'ksw.deduction')
        self.assertEqual(
            action['context'].get('default_employee_id'),
            self.employee.id,
        )
        # Defaults to internal penalty type if defined
        self.assertEqual(
            action['context'].get('default_type_id'),
            self.type_internal_pen.id,
        )



class TestStepReview(DeductionCommon):
    """HR and Accounting approve through the step's review: every check that
    needs attention ticked as seen, the step's statement confirmed, all of it
    in the chatter (user, Dec 2026)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from odoo.tests import new_test_user
        cls.hr_user = new_test_user(cls.env, 'ded_review_hr',
                                    groups='base.group_user,KSW_deduction.group_loan_hr')

    def _at_hr(self):
        ded = self._make_deduction(self.type_loan, amount=1000, installments=2)
        ded.action_submit()
        ded.action_dm_approve()
        return ded

    def test_direct_approval_by_a_person_is_refused(self):
        ded = self._at_hr()
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            ded.with_user(self.hr_user).action_hr_approve()

    def test_review_needs_every_warning_ticked_and_the_statement(self):
        from odoo.exceptions import UserError
        pen = self._make_deduction(self.type_internal_pen, amount=300, installments=1)
        pen.action_submit()                       # an open penalty: a warning to tick
        ded = self._at_hr()
        action = ded.with_user(self.hr_user).action_open_step_review()
        review = self.env['ksw.loan.step.review'].with_user(self.hr_user).browse(action['res_id'])
        self.assertTrue(review.line_ids.filtered('needs_ack'))
        review.attested = True
        with self.assertRaises(UserError):
            review.action_approve()               # warning not ticked
        review.line_ids.filtered('needs_ack').write({'acknowledged': True})
        review.attested = False
        with self.assertRaises(UserError):
            review.action_approve()               # statement not confirmed
        review.attested = True
        review.note = 'Penalty agreed with the employee'
        before = ded.message_ids
        review.action_approve()
        self.assertEqual(ded.approval_state, 'pending_acc')
        body = ' '.join((ded.message_ids - before).mapped('body'))
        self.assertIn('seen', body)
        self.assertIn('No penalty is pending outside the system', body)
        self.assertIn('Penalty agreed with the employee', body)

    def test_exit_picture_shows_both_awards_and_the_result(self):
        ded = self._at_hr()
        html = str(ded.x_exit_picture_html)
        self.assertIn('Art. 85', html)
        self.assertIn('Art. 84, 87', html)
        self.assertIn('What he would owe', html)
