"""Audit H3 (Dec 2026): loans and deductions move only through their buttons.

Each attack below was accepted from an ordinary Deductions Supervisor (or an
approver) through a direct write, which is what any RPC call can do. The
legitimate route next to it must keep working.
"""
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import DeductionCommon, approve_through_review

FORGED_FLAGS = ({}, {'ksw_workflow': True}, {'_ksw_auto_generating': True, '_skip_installment_total_check': True})


@tagged('post_install', '-at_install')
class TestStatusOnlyByButtons(DeductionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def user(login, *groups):
            return new_test_user(cls.env, login + '_audit26', groups=','.join(
                ('base.group_user',) + tuple('KSW_deduction.' + g for g in groups)))
        cls.sup = user('h3_sup', 'group_deduction_supervisor')
        cls.officer = user('h3_officer', 'group_deduction_officer')
        cls.entry = user('h3_entry', 'group_acc_data_entry')
        cls.full = user('h3_full', 'group_installment_edit')
        cls.hr = user('h3_hr', 'group_loan_hr')
        cls.acc = user('h3_acc', 'group_loan_acc')
        cls.gm = user('h3_gm', 'group_loan_gm')
        cls.cashier = user('h3_cashier', 'group_loan_disbursement')
        cls.plain = user('h3_plain')
        Employee = cls.env['hr.employee'].sudo()
        cls.sup_emp = Employee.create({'name': 'H3 Supervisor', 'user_id': cls.sup.id})
        gm_emp = Employee.create({'name': 'H3 GM', 'user_id': cls.gm.id})
        cls.dept_h3 = cls.env['hr.department'].create({'name': 'H3 Dept', 'x_gm_id': gm_emp.id})
        cls.worker = Employee.create({
            'name': 'H3 Worker', 'parent_id': cls.sup_emp.id, 'department_id': cls.dept_h3.id,
            'user_id': cls.plain.id})

    def _loan(self, **kw):
        return self._make_deduction(self.type_loan, amount=1000, installments=4, employee=self.worker, **kw)

    def _penalty(self, submit=True):
        pen = self._make_deduction(self.type_gov_pen, amount=600, installments=3, employee=self.worker)
        if submit:
            pen.with_user(self.entry).action_submit()
        return pen

    # -- a draft is as locked as a submitted loan ---------------------------
    def test_a_draft_loan_is_not_approved_by_writing_it(self):
        loan = self._loan()
        for flags in FORGED_FLAGS:
            mine = loan.with_user(self.sup).with_context(**flags)
            for vals in ({'approval_state': 'pending_disbursement'}, {'state': 'active'},
                         {'gm_approved_by': self.sup_emp.id}, {'dm_approved_date': '2026-12-01 08:00:00'},
                         {'is_loan': False}, {'managed_by': 'acc_data_entry'}):
                with self.assertRaises(UserError):
                    mine.write(vals)
        self.assertEqual((loan.state, loan.approval_state), ('draft', False))
        # What he may change on it he still may.
        loan.with_user(self.sup).write({'reason': 'Rent', 'amount': 1200})
        self.assertEqual(loan.amount, 1200)

    def test_a_refused_loan_is_not_revived_by_writing_it(self):
        loan = self._loan()
        loan.with_user(self.sup).action_submit()
        loan.with_user(self.sup)._do_refuse('Too soon', 'pending_dm')
        self.assertEqual(loan.approval_state, 'refused')
        for approver in (self.sup, self.hr, self.cashier):
            with self.assertRaises(UserError):
                loan.with_user(approver).write({'approval_state': 'pending_disbursement'})

    def test_a_new_loan_starts_as_a_draft(self):
        Loan = self.env['ksw.deduction'].with_user(self.sup)
        vals = {'employee_id': self.worker.id, 'type_id': self.type_loan.id, 'amount': 900,
                'installments': 3, 'start_month': self.this_month}
        for forged in ({'approval_state': 'pending_disbursement'}, {'state': 'active'},
                       {'gm_approved_date': '2026-12-01 08:00:00'}):
            with self.assertRaises(UserError):
                Loan.create(dict(vals, **forged))
        with self.assertRaises(UserError):
            Loan.with_context(default_state='active').create(vals)
        # The web client sends the starting values; the type decides is_loan.
        loan = Loan.with_context(default_is_loan=True).create(
            dict(vals, state='draft', approval_state=False, is_loan=False))
        self.assertEqual((loan.state, loan.is_loan), ('draft', True))

    # -- the chain, each step by its own person -----------------------------
    def test_the_whole_chain_by_its_own_people(self):
        loan = self._loan()
        loan.with_user(self.sup).action_submit()
        loan.with_user(self.sup).action_dm_approve()
        approve_through_review(loan, self.hr)
        approve_through_review(loan, self.acc)
        loan.with_user(self.gm).action_gm_approve()
        loan.with_user(self.cashier).action_disbursement_confirm()
        self.assertEqual((loan.state, loan.approval_state), ('active', 'approved'))
        self.assertEqual(len(loan.line_ids), 4)

    def test_no_pay_out_without_the_approvals(self):
        loan = self._loan()
        loan.sudo().write({'approval_state': 'pending_disbursement'})
        with self.assertRaises(UserError):
            loan.with_user(self.cashier).action_disbursement_confirm()
        self.assertFalse(loan.line_ids)

    def test_the_employee_submits_again_after_a_refusal(self):
        loan = self._loan()
        loan.with_user(self.sup).action_submit()
        loan.with_user(self.sup)._do_refuse('Smaller amount please', 'pending_dm')
        mine = loan.with_user(self.plain)
        self.assertTrue(mine.x_can_reset)
        mine.action_reset_to_draft()
        mine.write({'amount': 500})
        mine.action_submit()
        self.assertEqual(loan.approval_state, 'pending_dm')
        with self.assertRaises(UserError):
            mine.write({'approval_state': 'pending_hr'})

    # -- a non-loan belongs to Accounting -----------------------------------
    def test_only_its_owner_starts_or_ends_a_non_loan(self):
        draft = self._penalty(submit=False)
        with self.assertRaises(UserError):
            draft.with_user(self.sup).action_submit()
        running = self._penalty()
        self.assertEqual(running.state, 'active')
        reason = {'ksw_cancel_reason': 'probe'}
        for other in (self.sup, self.officer):
            self.assertFalse(running.with_user(other).x_can_cancel)
            with self.assertRaises(UserError):
                running.with_user(other).with_context(**reason).action_cancel()
        self.assertTrue(running.with_user(self.entry).x_can_cancel)
        running.with_user(self.entry).with_context(**reason).action_cancel()
        self.assertEqual(running.state, 'cancelled')
        self.assertEqual(set(running.line_ids.mapped('state')), {'skipped'})

    def test_a_running_deduction_is_not_reset_by_its_team(self):
        running = self._penalty()
        for other in (self.sup, self.officer, self.entry):
            self.assertFalse(running.with_user(other).x_can_reset)
            with self.assertRaises(UserError):
                running.with_user(other).action_reset_to_draft()
        loan = self._loan()
        loan.with_user(self.sup).action_submit()
        with self.assertRaises(UserError):   # a request in its steps is returned, not reset
            loan.with_user(self.sup).action_reset_to_draft()

    # -- installments --------------------------------------------------------
    def test_an_installment_is_not_settled_by_writing_it(self):
        running = self._penalty()
        line = running.line_ids[0]
        other = self._penalty()
        slipless = ({'state': 'paid'}, {'state': 'skipped'}, {'is_manual': True},
                    {'manual_date': '2026-12-01'}, {'x_settlement_date': '2026-12-01'},
                    {'manual_note': 'Receipt 1'}, {'deduction_id': other.id})
        for user in (self.sup, self.officer, self.entry, self.full):
            for flags in FORGED_FLAGS:
                for vals in slipless:
                    with self.assertRaises(UserError):
                        line.with_user(user).with_context(**flags).write(vals)
        with self.assertRaises(UserError):   # nor through the parent form
            running.with_user(self.entry).write({'line_ids': [Command.update(line.id, {'state': 'paid'})]})
        self.assertEqual(line.state, 'pending')

    def test_installments_are_not_added_or_lowered_with_a_flag(self):
        running = self._penalty()
        flags = {'_ksw_auto_generating': True, '_skip_installment_total_check': True}
        with self.assertRaises(UserError):
            self.env['ksw.deduction.line'].with_user(self.sup).with_context(**flags).create({
                'deduction_id': running.id, 'year': 2027, 'month': 1, 'amount': 5, 'state': 'paid'})
        with self.assertRaises(Exception):
            running.line_ids[0].with_user(self.entry).with_context(**flags).write({'amount': 1})

    def test_accounting_still_moves_and_rebalances_installments(self):
        running = self._penalty()
        first, second = running.line_ids[:2]
        running.with_user(self.entry).write({'line_ids': [
            Command.update(first.id, {'amount': 150}), Command.update(second.id, {'amount': 250})]})
        self.assertEqual(running.line_ids.mapped('amount'), [150, 250, 200])

    def test_record_payment_still_settles(self):
        running = self._penalty()
        self.env['ksw.loan.payment.wizard'].with_user(self.entry).create({
            'deduction_id': running.id, 'payment_amount': 600, 'payment_method': 'cash',
            'note': 'Receipt 12'}).action_confirm()
        self.assertEqual(running.state, 'completed')
        self.assertEqual(set(running.line_ids.mapped('manual_by')), {self.entry})
