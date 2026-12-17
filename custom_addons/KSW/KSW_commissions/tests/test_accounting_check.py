"""Accounting checks commissions before the General Manager (Nov 2026).

KSWCO SUB00013: a second sub-batch over the same October days imported two
drivers' trips again beside the rows SUB00008 had approved, the GM approved
it over the "Also in SUB00008" warning, and the accountant only noticed at
Step 4 of their vacation requests — after the GM. Three things changed, and
each has tests here:

* a handover goes to the department's Accounting Approvers first; the GM
  can act only on rows they checked, and a row sent back comes back
  unchecked;
* a sub-batch import skips days another handover already holds;
* the same imported days in two handovers are refused, not just flagged.
"""
from odoo import fields
from odoo.exceptions import UserError

from .test_sub_batch_dates import SendEarlyCommon


class AccountingCheckCommon(SendEarlyCommon):

    def setUp(self):
        super().setUp()
        # Another department's accountant: same group, wrong department.
        self.other_acc = self._user(
            'sub_acc_other', 'KSW_commissions.group_commission_accountant')
        other_emp = self.env['hr.employee'].sudo().create({
            'name': 'Other Acc Emp', 'user_id': self.other_acc.id})
        self.dept_b.sudo().write({'x_accountant_ids': [(6, 0, other_emp.ids)]})

    def _pending(self, model, user):
        return self.env[model].with_user(user).search(
            [('x_is_pending_my_action', '=', True)])


class TestCheckBeforeGm(AccountingCheckCommon):

    def test_01_a_sub_batch_goes_to_accounting_first(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        self.assertEqual(sub.state, 'checking')
        self.assertFalse(self.ot_a.x_acc_checked_by)
        self.assertTrue(sub.with_user(self.accountant).x_can_acc_check)
        self.assertFalse(sub.with_user(self.gm).x_can_review)
        with self.assertRaises(UserError):
            sub.with_user(self.gm).action_approve()
        self.assertEqual(self.ot_a.state, 'submitted')

    def test_02_checked_it_reaches_the_gm(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        sub.with_user(self.accountant).action_acc_check()
        self.assertEqual(sub.state, 'submitted')
        self.assertEqual(self.ot_a.x_acc_checked_by, self.accountant)
        self.assertTrue(sub.with_user(self.gm).x_can_review)
        sub.with_user(self.gm).action_approve()
        self.assertEqual(sub.state, 'approved')
        self.assertEqual(self.ot_a.state, 'approved')

    def test_03_only_this_departments_accountants_check(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        for user in (self.other_acc, self.gm, self.sup_a):
            with self.assertRaises(UserError, msg=user.login):
                sub.with_user(user).action_acc_check()
        self.assertFalse(sub.with_user(self.other_acc).x_can_acc_check)
        self.assertFalse(self.ot_a.x_acc_checked_by)

    def test_04_the_department_handover_goes_to_accounting_first(self):
        self.submission.with_user(self.sup_a).action_submit()
        self.assertEqual(self.submission.state, 'checking')
        with self.assertRaises(UserError):
            self.submission.with_user(self.gm).action_approve()
        self.submission.with_user(self.accountant).action_acc_check()
        self.assertEqual(self.submission.state, 'submitted')
        self.submission.with_user(self.gm).action_approve()
        self.assertEqual(self.submission.state, 'approved')

    def test_05_accounting_returns_and_the_resubmission_comes_back(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        action = self.env['ksw.pay.gm.review.wizard'].with_user(
            self.accountant)._open_for(sub, 'check')
        lines = self.env['ksw.pay.gm.review.line'].with_user(
            self.accountant).search(action['domain'])
        dialog = self.env['ksw.pay.gm.review.reason'].with_user(
            self.accountant).browse(lines.action_return()['res_id'])
        dialog.reason = 'Duplicate of SUB00008'
        dialog.action_confirm()
        self.assertEqual(self.ot_a.state, 'draft')
        self.assertEqual(self.ot_a.x_return_reason, 'Duplicate of SUB00008')
        self.assertEqual(sub.state, 'returned')
        sub.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')

    def test_06_a_gm_return_comes_back_unchecked(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        sub.with_user(self.accountant).action_acc_check()
        lines = self._lines(sub)
        self._send_back(lines.filtered(
            lambda l: l.employee_name == self.emp_a.name))
        self.assertEqual(self.ot_a.state, 'draft')
        self.assertFalse(self.ot_a.x_acc_checked_by)
        sub.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')

    def test_07_the_gm_review_screen_lists_only_checked_rows(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        with self.assertRaises(UserError):
            self._lines(sub)
        sub.with_user(self.accountant).action_acc_check()
        self.assertTrue(self._lines(sub))

    def test_08_accounting_cannot_approve_from_its_screen(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        action = self.env['ksw.pay.gm.review.wizard'].with_user(
            self.accountant)._open_for(sub, 'check')
        lines = self.env['ksw.pay.gm.review.line'].with_user(
            self.accountant).search(action['domain'])
        with self.assertRaises(UserError):
            lines.action_approve()
        self.assertEqual(self.ot_a.state, 'submitted')

    def test_09_no_accountant_no_handover(self):
        """A step nobody can clear is refused at the handover, not left to
        hang (the company has no default team in this fixture)."""
        self.dept_a.sudo().x_accountant_ids = [(5, 0, 0)]
        self.env.company.sudo().x_default_accountant_ids = [(5, 0, 0)]
        with self.assertRaises(UserError):
            self.submission.with_user(self.sup_a).action_submit()


class TestWaitingForYou(AccountingCheckCommon):

    def test_10_each_role_sees_its_step_and_stops_after_it(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        Sub, Dept = 'ksw.pay.sub.batch', 'ksw.pay.submission'
        self.assertIn(sub, self._pending(Sub, self.accountant))
        # One home per decision (Dec 2026): the sub-batch, not the month.
        self.assertNotIn(self.submission,
                         self._pending(Dept, self.accountant))
        self.assertNotIn(sub, self._pending(Sub, self.gm))
        self.assertNotIn(sub, self._pending(Sub, self.other_acc))

        sub.with_user(self.accountant).action_acc_check()
        self.assertNotIn(sub, self._pending(Sub, self.accountant))
        self.assertIn(sub, self._pending(Sub, self.gm))
        self.assertNotIn(self.submission, self._pending(Dept, self.gm))

        sub.with_user(self.gm).action_approve()
        self.assertNotIn(sub, self._pending(Sub, self.gm))
        self.assertNotIn(self.submission, self._pending(Dept, self.gm))

    def test_12_a_sub_batch_is_decided_on_the_sub_batch_only(self):
        """KSWCO SUB00018: Accounting checked the sub-batch's rows from the
        department page, so the GM's notification opened the whole month.
        The department page now only points at the sub-batch."""
        sub = self._send(self.ot, self.emp_a, check=False)
        dept = self.submission.with_user(self.accountant)
        self.assertFalse(dept.x_can_acc_check)
        self.assertEqual(dept.x_sub_batch_waiting_count,
                         len(sub.entry_ids.filtered(
                             lambda e: e.state == 'submitted')))
        self.assertTrue(dept.x_sub_batch_waiting_count)
        with self.assertRaises(UserError):
            dept.action_acc_check()
        self.assertFalse(self.ot_a.x_acc_checked_by)
        action = dept.action_open_sub_batches()
        self.assertEqual((action['res_model'], action.get('res_id')),
                         ('ksw.pay.sub.batch', sub.id))

        before = sub.message_ids.ids
        sub.with_user(self.accountant).action_acc_check()
        told = sub.message_ids.filtered(
            lambda m: m.id not in before
            and self.gm.partner_id in m.partner_ids)
        self.assertTrue(told, 'the GM is told on the sub-batch itself')
        dept = self.submission.with_user(self.gm)
        self.assertFalse(dept.x_can_approve)
        with self.assertRaises(UserError):
            dept.action_approve()
        # The month cannot close over it all the same.
        self.assertIn(self.submission,
                      self.submission.run_id._waiting_submissions())
        sub.with_user(self.gm).action_approve()
        self.assertEqual(self.ot_a.state, 'approved')
        self.assertNotIn(self.submission,
                         self.submission.run_id._waiting_submissions())

    def test_11_the_negative_filter_is_the_complement(self):
        sub = self._send(self.ot, self.emp_a, check=False)
        others = self.env['ksw.pay.sub.batch'].with_user(
            self.accountant).search([('x_is_pending_my_action', '=', False)])
        self.assertNotIn(sub, others)


class TestTripsNotImportedTwice(AccountingCheckCommon):
    """KSWCO SUB00013: the second sub-batch over the same days."""

    def _approved(self, employees, date_from, date_to):
        sub = self._send(self.trips_batch, employees, date_from, date_to,
                         check=False)
        sub.with_user(self.accountant).action_acc_check()
        sub.with_user(self.gm).action_approve()
        return sub

    def test_20_a_second_sub_batch_skips_the_days_already_approved(self):
        first = self._approved(self.driver_1, '2029-03-01', '2029-03-31')
        row = self._rows(self.driver_1)
        self.assertEqual(len(row), 1)
        # His meals, say, still to send: a second sub-batch, same days.
        self._entry(self.meals_batch, self.driver_1, user=self.sup_a)
        second = self._send(self.meals_batch, self.driver_1,
                            '2029-03-01', '2029-03-31')
        self.assertEqual(self._rows(self.driver_1), row)
        self.assertEqual(row.x_sub_batch_id, first)
        self.assertFalse(second.entry_ids.filtered(
            lambda e: e.component_id == self.trips))

    def test_21_only_the_days_not_yet_handed_over_are_imported(self):
        self._approved(self.driver_1, '2029-03-01', '2029-03-15')
        self._entry(self.meals_batch, self.driver_1, user=self.sup_a)
        second = self._send(self.meals_batch, self.driver_1,
                            '2029-03-01', '2029-03-31')
        trips = second.entry_ids.filtered(
            lambda e: e.component_id == self.trips)
        self.assertEqual(
            (trips.x_window_from, trips.x_window_to),
            (fields.Date.to_date('2029-03-16'),
             fields.Date.to_date('2029-03-31')))
        self.assertFalse(trips.x_overlap_note)

    def test_22_the_same_imported_days_twice_are_refused(self):
        """Whatever route made it: submit, check and approve all refuse."""
        first = self._approved(self.driver_1, '2029-03-01', '2029-03-31')
        dup = self.env['ksw.pay.entry'].sudo().create({
            'batch_id': self.trips_batch.id,
            'employee_id': self.driver_1.id, 'quantity': 40.0,
            'x_window_from': '2029-03-01', 'x_window_to': '2029-03-31',
        })
        self.assertIn(first.name, dup.x_overlap_note)
        with self.assertRaises(UserError):
            dup._wf_submit()
        self.assertEqual(dup.state, 'draft')

    def test_23_typed_rows_stay_a_warning(self):
        """Meals before a vacation and after the return are both real."""
        sub = self._send(self.meals_batch, self.emp_a, check=False)
        self._acc_check(sub)
        sub.with_user(self.gm).action_approve()
        self._entry(self.meals_batch, self.emp_a, user=self.sup_a)
        second = self._send(self.meals_batch, self.emp_a, check=False)
        self.assertEqual(second.state, 'checking')
        self.assertTrue(second.x_overlap_count)


class TestPartialReturn(AccountingCheckCommon):
    """One row sent back is one row, not the department (KSWCO PR000008,
    Tabuk, 2026-12-02: the accountant returned one employee's 50 SAR mobile
    allowance and the department read "Returned for Correction" as a whole
    — and stayed that way after the supervisor fixed and resent it)."""

    def _acc_lines(self, sub):
        action = self.env['ksw.pay.gm.review.wizard'].with_user(
            self.accountant)._open_for(sub, 'check')
        return self.env['ksw.pay.gm.review.line'].with_user(
            self.accountant).search(action['domain'])

    def _acc_return(self, lines, reason='Why a mobile allowance?'):
        dialog = self.env['ksw.pay.gm.review.reason'].with_user(
            self.accountant).browse(lines.action_return()['res_id'])
        dialog.reason = reason
        dialog.action_confirm()

    def _handed(self):
        self.submission.with_user(self.sup_a).action_submit()
        self.assertEqual(self.submission.state, 'checking')

    def test_30_one_row_back_names_the_row_not_the_department(self):
        self._handed()
        lines = self._acc_lines(self.submission)
        self._acc_return(lines.filtered(
            lambda l: l.employee_name == self.emp_a.name
            and l.component_id == self.ot.component_id))
        sub = self.submission
        self.assertEqual(self.ot_a.state, 'draft')
        self.assertEqual(self.ot_a.x_returned_by, self.accountant)
        self.assertTrue(self.ot_a.x_returned_date)
        self.assertEqual(sub.state, 'checking',
                         'the rest is still with Accounting')
        self.assertEqual(sub.x_return_scope, 'partial')
        self.assertEqual(sub.x_returned_entry_ids, self.ot_a)
        self.assertEqual(sub.x_returned_entry_count, 1)
        self.assertIn('1 of 3 entries', sub.x_return_summary)
        self.assertFalse(sub.return_reason)
        self.assertEqual(self.ot_a2.state, 'submitted')
        self.assertIn(self.ot_a2, sub.acc_entry_ids)

    def test_36_the_answer_is_beside_the_return(self):
        """The reason is on the department, the supervisor answers on the
        batch: his note and the resend are copied to the department."""
        self._handed()
        lines = self._acc_lines(self.submission)
        self._acc_return(lines.filtered(
            lambda l: l.employee_name == self.emp_a.name
            and l.component_id == self.ot.component_id),
            reason='Why a mobile allowance?')
        dept = self.submission
        before = dept.message_ids.ids
        batch = self.ot_a.batch_id
        batch.with_user(self.sup_a).message_post(
            body='He covers the mechanic now', message_type='comment',
            subtype_xmlid='mail.mt_note')
        answer = dept.message_ids.filtered(
            lambda m: m.id not in before and 'covers the mechanic' in m.body)
        self.assertEqual(answer.author_id, self.sup_a.partner_id)
        self.assertIn(batch.name, answer.body)

        batch.with_user(self.sup_a).action_submit()
        resent = dept.message_ids.filtered(
            lambda m: m.id not in before and 'Why a mobile allowance?' in m.body)
        self.assertTrue(resent, 'the resend names the row and its reason')
        self.assertIn(self.emp_a.name, resent.body)
        # ...carries the answer, and is in the accountant's inbox.
        self.assertIn('covers the mechanic', resent.body)
        self.assertIn(self.accountant.partner_id, resent.partner_ids)
        self.assertTrue(resent.notification_ids.filtered(
            lambda n: n.res_partner_id == self.accountant.partner_id))
        # Nothing is returned any more: a later note stays on the batch.
        before = dept.message_ids.ids
        batch.with_user(self.sup_a).message_post(
            body='unrelated', message_type='comment',
            subtype_xmlid='mail.mt_note')
        self.assertFalse(dept.message_ids.filtered(
            lambda m: m.id not in before and 'unrelated' in m.body))

    def test_31_resending_the_batch_puts_the_department_back(self):
        self._handed()
        lines = self._acc_lines(self.submission)
        self._acc_return(lines.filtered(
            lambda l: l.employee_name == self.emp_a.name
            and l.component_id == self.ot.component_id))
        self.assertEqual(self.ot.state, 'draft')
        self.ot.with_user(self.sup_a).action_submit()
        sub = self.submission
        self.assertEqual(self.ot_a.state, 'submitted')
        self.assertFalse(self.ot_a.x_returned_by)
        self.assertFalse(self.ot_a.x_return_reason)
        self.assertEqual(sub.state, 'checking')
        self.assertFalse(sub.x_return_scope)
        self.assertFalse(sub.x_returned_entry_count)
        self.assertFalse(sub.return_reason)

    def test_32_everything_back_reads_returned_with_its_reason(self):
        self._handed()
        self._acc_return(self._acc_lines(self.submission), 'Start again')
        sub = self.submission
        self.assertEqual(sub.state, 'returned')
        self.assertEqual(sub.x_return_scope, 'all')
        self.assertEqual(sub.x_returned_entry_count, sub.entry_count)
        self.assertEqual(sub.return_reason, 'Start again')
        self.assertEqual(sub.returned_by, self.accountant)
        # Resending one batch of two: the department is in front of
        # Accounting again, and only the other batch's row is still out.
        self.ot.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')
        self.assertEqual(sub.x_return_scope, 'partial')
        self.assertEqual(sub.x_returned_entry_ids, self.meal_a)
        self.assertFalse(sub.return_reason)

    def test_33_gm_return_all_reads_returned_with_his_reason(self):
        self._handed()
        sub = self.submission
        sub.with_user(self.accountant).action_acc_check()
        self.assertEqual(sub.state, 'submitted')
        sub.with_user(self.gm).write({'return_reason': 'Hours wrong'})
        sub.with_user(self.gm).action_return()
        self.assertEqual(sub.state, 'returned')
        self.assertEqual(sub.x_return_scope, 'all')
        self.assertEqual(sub.return_reason, 'Hours wrong')
        self.assertEqual(sub.returned_by, self.gm)
        self.assertEqual(self.ot_a.x_returned_by, self.gm)
        self.assertIn('all 3 entries', sub.x_return_summary)

    def test_34_the_supervisor_sees_the_correction_and_stops_after(self):
        Dept = 'ksw.pay.submission'
        self._handed()
        self.assertNotIn(self.submission, self._pending(Dept, self.sup_a))
        lines = self._acc_lines(self.submission)
        self._acc_return(lines.filtered(
            lambda l: l.employee_name == self.emp_a.name
            and l.component_id == self.ot.component_id))
        self.assertIn(self.submission, self._pending(Dept, self.sup_a))
        self.assertTrue(
            self.submission.with_user(self.sup_a).x_is_pending_my_action)
        # Still the accountant's too: the other rows wait on him.
        self.assertIn(self.submission, self._pending(Dept, self.accountant))
        self.assertNotIn(self.submission, self._pending(Dept, self.other_acc))
        action = self.submission.action_open_returned_batches()
        self.assertEqual(action['res_id'], self.ot.id)
        self.ot.with_user(self.sup_a).action_submit()
        self.assertNotIn(self.submission, self._pending(Dept, self.sup_a))

    def test_35_taking_back_his_own_row_is_not_a_return(self):
        """No reason, no stamp: the supervisor pulling a row back before
        anyone looked is not Accounting or the GM refusing it."""
        self._handed()
        self.ot_a._wf_return()
        self.assertFalse(self.ot_a.x_returned_by)
        self.assertNotIn(self.ot_a, self.submission.x_returned_entry_ids)

    # The batch's status says how much of it (Dec 2026): KSWCO Workshop Nov,
    # "Returned for Correction" for 22 of 71 rows (one man's overtime) with
    # 49 approved; Disouky Nov, "With Accounting" with half approved early.
    def _return_ot_a(self):
        self._handed()
        self._acc_return(self._acc_lines(self.submission).filtered(
            lambda l: l.employee_name == self.emp_a.name
            and l.component_id == self.ot.component_id))

    def test_37_status_counts_the_rows_where_it_waits(self):
        self._return_ot_a()
        sub = self.submission
        sub.invalidate_recordset()
        self.assertEqual(sub.state, 'checking')
        self.assertEqual(sub.x_status_label,
                         'With Accounting: 2 of 3 rows · 1 back with supervisor')
        self.assertFalse(sub.x_approved_amount)

    def test_38_rest_approved_reads_back_with_supervisor_for_its_part(self):
        self._return_ot_a()
        sub = self.submission
        self._acc_check(sub)
        sub.with_user(self.gm).action_approve()
        sub.invalidate_recordset()
        self.assertEqual(sub.state, 'returned')
        self.assertEqual(sub.x_status_label,
                         'Back with Supervisor: 1 of 3 rows · 2 approved')
        self.assertAlmostEqual(sub.x_approved_amount,
                               self.ot_a2.amount + self.meal_a.amount)
        self.assertEqual(sub.x_open_summary, '%s: %s' % (
            self.ot.component_id.name, self.emp_a.name))
        track = sub.with_user(self.gm).x_track_html
        self.assertIn('Back with Supervisor', track)
        self.assertIn('1 returned', track)
        nxt = sub.with_user(self.gm).x_next_html
        self.assertIn(self.emp_a.name, nxt)
        self.assertIn('2 rows already approved', nxt)

    def test_39_early_approval_shows_beside_the_handover(self):
        early = self._send(self.ot, self.emp_a)
        early.with_user(self.gm).action_approve()
        self.submission.with_user(self.sup_a).action_submit()
        sub = self.submission
        sub.invalidate_recordset()
        approved = sub.batch_ids.entry_ids.filtered(lambda e: e.state == 'approved')
        self.assertTrue(approved)
        self.assertEqual(sub.state, 'checking')
        self.assertIn(' approved', sub.x_status_label)
        self.assertTrue(sub.x_status_label.startswith('With Accounting: '))
        self.assertAlmostEqual(sub.x_approved_amount, sum(approved.mapped('amount')))
        self.assertIn(early.name, sub.with_user(self.gm).x_track_html)
