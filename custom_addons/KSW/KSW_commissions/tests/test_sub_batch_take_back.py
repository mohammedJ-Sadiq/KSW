"""Take a sub-batch back from Accounting, and the assistant's Send Early.

KSWCO SUB00021 (Supply Chain, Dec 2026): MUHAMMAD YOUNIS KHAN WALI was sent
early with his Location Allowance only; his trips for the same days had to
go with it. Nobody on the department side could pull the sub-batch back, so
Admin returned it from the Accounting review; the Manager Assistant then
pressed Submit on the Location Allowance component, which resent the
returned row straight to Accounting, still without the trips. And the
assistant had no Send Early at all.

Now: the supervisor or his assistant takes a sub-batch back while nobody
has decided it; the assistant prepares an early sub-batch and submits it
for review; only the supervisor sends it on; a component's Submit never
resends a returned sub-batch's rows.
"""
from odoo.exceptions import AccessError, UserError

from .test_sub_batch import SubBatchCommon


class TestSubBatchTakeBack(SubBatchCommon):

    def setUp(self):
        super().setUp()
        self.assistant = self.env['res.users'].sudo().create({
            'name': 'tb_asst', 'login': 'tb_asst',
            'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('KSW_base_security.group_manager_assistant').id,
                self.env.ref(
                    'KSW_base_security.group_hr_employee_subordinate').id,
            ])],
        })
        manager = self.env['hr.employee'].sudo().search(
            [('user_id', '=', self.sup_a.id)], limit=1)
        self.env['hr.employee'].sudo().create({
            'name': 'tb_asst', 'user_id': self.assistant.id,
            'department_id': self.dept_a.id, 'parent_id': manager.id,
        })

    def _sent(self, employees=None):
        """A sub-batch the supervisor sent: with Accounting."""
        sub = self._sub_batch(employees or self.emp_a)
        sub.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')
        return sub

    def _can(self, sub, user, field):
        sub.invalidate_recordset()
        return sub.with_user(user)[field]

    def _pending(self, sub, user):
        sub.invalidate_recordset()
        return sub.with_user(user).x_is_pending_my_action

    # -- take back ------------------------------------------------------
    def test_01_supervisor_takes_it_back_from_accounting(self):
        sub = self._sent()
        self.assertTrue(self._pending(sub, self.accountant))
        self.assertTrue(self._can(sub, self.sup_a, 'x_can_take_back'))
        sub.with_user(self.sup_a).action_take_back()
        self.assertEqual(sub.state, 'draft')
        self.assertFalse(sub.submitted_date)
        self.assertEqual(self.ot_a.state, 'draft')
        self.assertFalse(self.ot_a.x_return_reason)
        self.assertEqual(self.ot_a.x_sub_batch_id, sub)
        self.assertFalse(self._pending(sub, self.accountant))
        told = sub.message_ids[:1]
        self.assertIn(self.accountant.partner_id, told.partner_ids)

    def test_02_what_was_missing_joins_and_goes_with_it(self):
        """The SUB00021 case: add the missing pay, then send it again."""
        sub = self._sent()
        sub.with_user(self.sup_a).action_take_back()
        late = self._entry(self.ot, self.emp_a, user=self.sup_a,
                           quantity=2.0)
        self.assertEqual(late.x_sub_batch_id, sub)
        sub.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')
        self.assertEqual((self.ot_a | late).mapped('state'),
                         ['submitted', 'submitted'])
        self.assertEqual(self.ot.state, 'draft')

    def test_03_with_the_gm_before_he_decides(self):
        sub = self._sent()
        self._acc_check(sub)
        self.assertEqual(sub.state, 'submitted')
        self.assertTrue(self._pending(sub, self.gm))
        sub.with_user(self.sup_a).action_take_back()
        self.assertEqual(sub.state, 'draft')
        self.assertFalse(self.ot_a.x_acc_checked_by)
        self.assertFalse(self._pending(sub, self.gm))
        self.assertIn(self.gm.partner_id, sub.message_ids[:1].partner_ids)

    def test_04_not_once_the_gm_approved_part_of_it(self):
        sub = self._sent(self.emp_a | self.emp_a2)
        self._acc_check(sub)
        self._review(sub, 'return', self.emp_a2, approve_rest=True)
        self.assertEqual(self.ot_a.state, 'approved')
        self.assertFalse(self._can(sub, self.sup_a, 'x_can_take_back'))
        with self.assertRaises(UserError):
            sub.with_user(self.sup_a).action_take_back()

    def test_05_only_its_supervisor_or_his_assistant(self):
        sub = self._sent()
        for user in (self.accountant, self.gm):
            self.assertFalse(self._can(sub, user, 'x_can_take_back'),
                             user.login)
            with self.assertRaises(UserError):
                sub.with_user(user).action_take_back()
        # Another department's supervisor does not even see it.
        with self.assertRaises(AccessError):
            sub.with_user(self.sup_b).action_take_back()
        self.assertEqual(sub.state, 'checking')

    def test_06_the_assistant_takes_back_but_does_not_resend(self):
        sub = self._sent()
        self.assertTrue(self._can(sub, self.assistant, 'x_can_take_back'))
        sub.with_user(self.assistant).action_take_back()
        self.assertEqual(sub.state, 'draft')
        self.assertFalse(self._can(sub, self.assistant, 'x_can_submit'))
        with self.assertRaises(UserError):
            sub.with_user(self.assistant).action_submit()
        # He hands it to his supervisor, who sends it.
        self.assertTrue(
            self._can(sub, self.assistant, 'x_can_submit_for_review'))
        sub.with_user(self.assistant).action_submit_for_review()
        self.assertTrue(self._pending(sub, self.sup_a))
        self.assertFalse(self._pending(sub, self.assistant))
        found = self.env['ksw.pay.sub.batch'].with_user(self.sup_a).search(
            [('x_is_pending_my_action', '=', True)])
        self.assertIn(sub, found)
        sub.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')
        self.assertFalse(sub.x_prepared_date)
        self.assertFalse(self._pending(sub, self.sup_a))

    # -- the assistant's Send Early ---------------------------------------
    def _assistant_dialog(self, source):
        method = ('action_send_early' if source._name == 'ksw.pay.batch'
                  else 'action_submit_prompt')
        action = getattr(source.with_user(self.assistant), method)()
        return self.env['ksw.pay.submit.wizard'].with_user(
            self.assistant).browse(action['res_id'])

    def test_10_assistant_prepares_an_early_sub_batch(self):
        self.submission.invalidate_recordset()
        self.assertTrue(
            self.submission.with_user(self.assistant).x_can_send_early)
        self.assertFalse(self.submission.with_user(self.assistant).x_can_submit)
        wizard = self._assistant_dialog(self.ot)
        self.assertFalse(wizard.may_send)
        self.assertEqual(wizard.hand_over_user_id, self.sup_a)
        wizard.write({'employee_ids': [(6, 0, self.emp_a.ids)],
                      'note': 'Annual leave from the 12th'})
        with self.assertRaises(UserError):
            wizard.action_confirm()
        action = wizard.action_submit_for_review()
        sub = self.env['ksw.pay.sub.batch'].browse(
            action['params']['next']['res_id'])
        self.assertEqual(sub.state, 'draft')
        self.assertEqual(sub.x_prepared_by, self.assistant)
        self.assertEqual(self.ot_a.state, 'draft')
        self.assertTrue(self._pending(sub, self.sup_a))
        self.assertFalse(self._pending(sub, self.accountant))
        sub.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')
        self.assertEqual((self.ot_a | self.meal_a).mapped('state'),
                         ['submitted', 'submitted'])

    def test_11_supervisor_dialog_unchanged(self):
        wizard = self._wizard()
        self.assertTrue(wizard.may_send)

    def test_12_assistant_cannot_close_the_month_from_it(self):
        wizard = self._assistant_dialog(self.submission)
        self.assertEqual(wizard.mode, 'early')
        wizard.write({'mode': 'month'})
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertEqual(self.submission.state, 'draft')

    # -- a component's Submit leaves a returned sub-batch alone ----------
    def test_20_component_submit_does_not_resend_a_returned_sub_batch(self):
        """The 19 Dec 16:30 step of SUB00021."""
        sub = self._sent()
        self._acc_check(sub)
        self._review(sub, 'return', self.emp_a)
        self.assertEqual(sub.state, 'returned')
        for user in (self.assistant, self.sup_a):
            with self.assertRaises(UserError):
                self.ot.with_user(user).action_submit()
        self.assertEqual(self.ot_a.state, 'draft')
        self.assertEqual(sub.state, 'returned')
        # Resent from the sub-batch, as the return asked.
        sub.with_user(self.sup_a).action_submit()
        self.assertEqual(sub.state, 'checking')

    def test_21_no_route_lets_the_assistant_send(self):
        """The two keys hold where rows are submitted, not per button: a
        returned sub-batch row submitted by the assistant through any caller
        is refused; the supervisor's goes."""
        sub = self._sent()
        self._acc_check(sub)
        self._review(sub, 'return', self.emp_a)
        row = self.ot_a.with_user(self.assistant)
        with self.assertRaises(UserError):
            row._wf_submit()
        self.assertEqual(self.ot_a.state, 'draft')
        # Something still being prepared is his to submit for review.
        self.assertEqual(self.ot_a2.with_user(self.assistant)._wf_submit(),
                         self.ot_a2)

    def test_22_nothing_to_send_is_not_sent_for_review(self):
        """SUB00021 after the take back: the allowance left out, the trips
        not imported. The supervisor must not get an empty one."""
        sub = self._sent()
        sub.with_user(self.assistant).action_take_back()
        self.ot_a.with_user(self.assistant).action_leave_out_of_sub_batch()
        with self.assertRaises(UserError):
            sub.with_user(self.assistant).action_submit_for_review()
        self.assertFalse(self._pending(sub, self.sup_a))
        self.ot_a.with_user(self.assistant).action_put_back_in_sub_batch()
        sub.with_user(self.assistant).action_submit_for_review()
        told = len(sub.message_ids)
        sub.with_user(self.assistant).action_submit_for_review()
        self.assertEqual(len(sub.message_ids), told, 'told once, not twice')
        self.assertTrue(self._pending(sub, self.sup_a))
