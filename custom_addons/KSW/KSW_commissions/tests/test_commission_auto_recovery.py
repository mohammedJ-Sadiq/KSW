"""Non-loan deductions are taken out of approved, unpaid commission first.

The floor case (KSWCO, Oct 2026): August commission approved on the 31st
and paid in October; a government fee charged in September left the
September payslip at zero. A non-loan deduction now takes its installment
out of any commission month that is approved and not yet marked Paid,
oldest first, the moment it is activated. What the commission cannot cover
stays a plain pending installment: the next payslip or the next approved
commission month collects it, whichever comes first. A personal loan is
never touched.

In BAS the commission is first credited in full to the accrual pool, and
each deduction is its own Dr accrual / Cr advance record: in the month
voucher if the debt existed on the month end, on its own voucher dated the
day it was charged otherwise.
"""
from dateutil.relativedelta import relativedelta
from freezegun import freeze_time

from odoo import fields

from .test_bas_journal_entry import BasJournalCommon


class AutoRecoveryCommon(BasJournalCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.type_gov_pen = cls.env.ref('KSW_deduction.type_gov_penalty')
        cls.type_loan = cls.env.ref('KSW_deduction.type_loan')
        cls.this_month = fields.Date.context_today(
            cls.env['ksw.deduction']).replace(day=1)
        # Only the automatic step is under test: the same-month sweep at
        # approval would take the installments first and hide it.
        (cls.emp_a | cls.emp_b).sudo().write(
            {'x_deduct_commission_priority': False})

    def _penalty(self, employee, amount):
        ded = self.env['ksw.deduction'].create({
            'employee_id': employee.id,
            'type_id': self.type_gov_pen.id,
            'amount': amount,
            'installments': 1,
            'start_month': self.this_month,
            'reason': 'Government fee',
        })
        ded.action_submit()
        self.assertIn(ded.state, ('active', 'completed'))
        return ded

    def _register_line(self, run, employee):
        return run.line_ids.filtered(lambda l: l.employee_id == employee)


class TestTakenAtActivation(AutoRecoveryCommon):

    def test_01_whole_installment_from_an_approved_month(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 1000.0)

        line = ded.line_ids
        self.assertEqual(line.state, 'paid')
        self.assertEqual(line.x_recover_from_run_id, run)
        # It keeps its own due month — no relabelling.
        self.assertEqual((line.year, line.month),
                         (self.this_month.year, self.this_month.month))
        reg = self._register_line(run, self.emp_a)
        self.assertEqual(line.x_paid_via_pay_run_line_id, reg)
        self.assertAlmostEqual(reg.loan_offset, 1000.0)
        self.assertAlmostEqual(reg.net_payable, 1456.0)
        self.assertEqual(line.x_settlement_date,
                         line._recovery_posting_date())

    def test_02_what_the_commission_cannot_cover_stays_on_payroll(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 3376.0)

        paid = ded.line_ids.filtered(lambda l: l.state == 'paid')
        left = ded.line_ids.filtered(lambda l: l.state == 'pending')
        self.assertAlmostEqual(paid.amount, 2456.0)
        self.assertAlmostEqual(left.amount, 920.0)
        self.assertFalse(left.x_awaiting_commission,
                         'the payslip must still be able to collect it')
        self.assertFalse(left.x_recover_from_run_id)
        self.assertAlmostEqual(
            self._register_line(run, self.emp_a).net_payable, 0.0)

    def test_03_a_personal_loan_is_never_touched(self):
        self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        loan = self.env['ksw.deduction'].sudo().create({
            'employee_id': self.emp_a.id, 'type_id': self.type_loan.id,
            'amount': 1000.0, 'installments': 1,
            'start_month': self.this_month, 'reason': 'Loan'})
        loan._activate_and_generate_lines()
        self.assertEqual(loan.line_ids.state, 'pending')
        self.assertFalse(loan.line_ids.x_recover_from_run_id)

    def test_04_a_month_marked_paid_is_not_used(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        run.sudo().write({'state': 'paid'})
        ded = self._penalty(self.emp_a, 1000.0)
        self.assertEqual(ded.line_ids.state, 'pending')
        self.assertFalse(ded.line_ids.x_awaiting_commission)

    def test_05_an_open_month_is_not_used(self):
        entry = self._commission_entry(self.emp_a, 2456.0)
        entry.batch_id.submission_id.sudo().action_submit()
        self._acc_check(entry.batch_id.submission_id)
        ded = self._penalty(self.emp_a, 1000.0)
        self.assertEqual(ded.line_ids.state, 'pending')
        self.assertFalse(ded.line_ids.x_recover_from_run_id)

    def test_06_another_employees_commission_is_not_used(self):
        self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_b, 1000.0)
        self.assertEqual(ded.line_ids.state, 'pending')


class TestRemainderByTheNextCommission(AutoRecoveryCommon):

    def test_01_the_next_approved_month_collects_the_remainder(self):
        self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 3376.0)
        left = ded.line_ids.filtered(lambda l: l.state == 'pending')
        self.assertAlmostEqual(left.amount, 920.0)

        next_period = (fields.Date.to_date(self.period)
                       + relativedelta(months=1))
        batch = self._batch(self.sup_a, self.dept_a, component=self.meals,
                            period=next_period)
        self._entry(batch, self.emp_a, user=self.sup_a,
                    quantity=1.0, amount_override=1500.0)
        run2 = self._approve(batch)

        self.assertEqual(left.state, 'paid')
        self.assertEqual(left.x_recover_from_run_id, run2)
        self.assertAlmostEqual(
            self._register_line(run2, self.emp_a).net_payable, 580.0)

    def test_02_reopening_the_month_keeps_the_recovery_for_reapproval(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 1000.0)
        run.sudo().action_reopen()
        self.assertEqual(ded.line_ids.state, 'pending')
        self.assertEqual(ded.line_ids.x_recover_from_run_id, run)
        self.assertTrue(ded.line_ids.x_awaiting_commission)


class TestRecoveryJournal(AutoRecoveryCommon):

    def test_01_charged_after_the_month_end_is_its_own_voucher(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 2306.0)
        month_end = run._bas_journal_date()
        charged = month_end + relativedelta(days=29)
        ded.sudo().x_charge_date = charged

        month_rows = run._bas_journal_rows()
        self.assertFalse(self._by_code(month_rows, '1205010385'),
                         'a later debt is never back-dated into the month')
        self.assertAlmostEqual(
            sum(r['credit'] for r in self._by_code(month_rows, '2107010001')),
            2456.0, msg='the pool carries his full right')

        by_date = run._bas_recovery_rows()
        self.assertEqual(list(by_date), [charged])
        rows = by_date[charged]
        self.assertEqual([r['code'] for r in rows],
                         ['2107010001', '1205010385'])
        self.assertAlmostEqual(rows[0]['debit'], 2306.0)
        self.assertAlmostEqual(rows[1]['credit'], 2306.0)
        self.assertIn(ded.name, rows[0]['ref'])

    def test_02_existing_on_the_month_end_is_a_record_in_the_month(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 1000.0)
        ded.sudo().x_charge_date = run._bas_journal_date()

        rows = run._bas_journal_rows()
        self.assertEqual([r['code'] for r in rows],
                         ['3201010006', '2107010001',
                          '2107010001', '1205010385'])
        self.assertAlmostEqual(rows[1]['credit'], 2456.0)
        self.assertAlmostEqual(rows[2]['debit'], 1000.0)
        self.assertFalse(run._bas_recovery_rows())
        self.env['ksw.bas.journal'].check_balanced(rows)


class TestSpreadNonLoanByMonth(AutoRecoveryCommon):
    """Nov 2026: a non-loan may be spread over several months. Only the
    installments already due are taken; each later one is offered to an
    approved, unpaid commission month when its own month arrives."""

    def _spread_penalty(self, employee, amount, installments):
        ded = self.env['ksw.deduction'].create({
            'employee_id': employee.id,
            'type_id': self.type_gov_pen.id,
            'amount': amount,
            'installments': installments,
            'start_month': self.this_month,
            'reason': 'Government fee in three',
        })
        ded.action_submit()
        return ded

    def _cron_on(self, month):
        with freeze_time(month + relativedelta(days=1)):
            self.env['ksw.deduction']._cron_recover_newly_due_installments()

    def test_01_future_installments_wait_for_their_month(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._spread_penalty(self.emp_a, 900.0, 3)
        lines = ded.line_ids.sorted('period_date')
        self.assertEqual(lines.mapped('state'), ['paid', 'pending', 'pending'])
        self.assertEqual(lines[0].x_recover_from_run_id, run)
        self.assertFalse(lines[1:].filtered('x_awaiting_commission'))
        # Running the pass again in the same month takes nothing more.
        self._cron_on(self.this_month)
        self.assertEqual(lines.mapped('state'), ['paid', 'pending', 'pending'])

    def test_02_next_month_takes_from_the_still_unpaid_month(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._spread_penalty(self.emp_a, 900.0, 3)
        lines = ded.line_ids.sorted('period_date')
        self._cron_on(self.this_month + relativedelta(months=1))
        self.assertEqual(lines.mapped('state'), ['paid', 'paid', 'pending'])
        self.assertEqual(lines[1].x_recover_from_run_id, run)
        # It keeps its own due month.
        nxt = self.this_month + relativedelta(months=1)
        self.assertEqual((lines[1].year, lines[1].month), (nxt.year, nxt.month))
        self.assertAlmostEqual(
            self._register_line(run, self.emp_a).net_payable, 2456.0 - 600.0)

    def test_03_a_month_marked_paid_in_between_is_final(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._spread_penalty(self.emp_a, 900.0, 3)
        run.sudo().write({'state': 'paid'})
        reg = self._register_line(run, self.emp_a)
        before = reg.net_payable
        self._cron_on(self.this_month + relativedelta(months=1))
        lines = ded.line_ids.sorted('period_date')
        self.assertEqual(lines.mapped('state'), ['paid', 'pending', 'pending'])
        self.assertFalse(lines[1].x_recover_from_run_id)
        self.assertAlmostEqual(reg.net_payable, before)

    def test_04_export_takes_what_fell_due_before_the_daily_pass(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._spread_penalty(self.emp_a, 900.0, 3)
        lines = ded.line_ids.sorted('period_date')
        reg = self._register_line(run, self.emp_a)
        with freeze_time(self.this_month + relativedelta(months=1, days=1)):
            wizard = self.env['ksw.commission.bank.export.wizard'].sudo(
            ).create({'run_id': run.id, 'export_mode': 'journal_entry',
                      'journal_number': '26007265'})
            wizard.action_export()
        self.assertEqual(lines.mapped('state'), ['paid', 'paid', 'pending'])
        self.assertEqual(lines[1].x_recover_from_run_id, run)
        self.assertAlmostEqual(reg.net_payable, 2456.0 - 600.0)


class TestOpenMonthShowsTheRecovery(AutoRecoveryCommon):
    """KSWCO PE00226 / PR000008 (Dec 2026): 5,793 still owed on an October
    penalty, 2,377 of commission in the November month, still open. Nothing
    is taken before the GM approves the month — but the open month showed
    net 2,377 and the deduction said nothing, as if no deduction applied.
    Both now show what approval will take, from one helper."""

    def _open_month(self, amount):
        entry = self._commission_entry(self.emp_a, amount)
        entry.batch_id.submission_id.sudo().action_submit()
        self._acc_check(entry.batch_id.submission_id)
        run = entry.batch_id.submission_id.run_id
        reg = self._register_line(run, self.emp_a)
        self.assertTrue(reg, 'the open month must have a preview line')
        return run, reg

    def _close(self, run):
        self._acc_check(run)
        run.with_user(self.gm).action_approve()
        run.sudo().action_close_month()

    def test_01_both_sides_show_what_approval_will_take(self):
        run, reg = self._open_month(2377.0)
        ded = self._penalty(self.emp_a, 5793.0)
        line = ded.line_ids
        self.assertEqual(line.state, 'pending', 'nothing taken before approval')
        self.assertAlmostEqual(reg.loan_offset, 2377.0)
        self.assertAlmostEqual(reg.net_payable, 0.0)
        self.assertIn(run.display_name, line.settlement_label)
        self.assertIn('2377.00', line.settlement_label)

        self._close(run)
        paid = ded.line_ids.filtered(lambda l: l.state == 'paid')
        left = ded.line_ids.filtered(lambda l: l.state == 'pending')
        self.assertAlmostEqual(paid.amount, 2377.0, msg='approval takes what was shown')
        self.assertEqual(paid.x_recover_from_run_id, run)
        self.assertAlmostEqual(left.amount, 3416.0)
        # Non-stored and read before approval: a browser request reads it
        # fresh.
        left.invalidate_recordset(['settlement_label'])
        self.assertNotIn(run.display_name, left.settlement_label or '')

    def test_02_a_whole_installment_is_named_without_an_amount(self):
        run, reg = self._open_month(2377.0)
        ded = self._penalty(self.emp_a, 1000.0)
        self.assertAlmostEqual(reg.net_payable, 1377.0)
        self.assertIn(run.display_name, ded.line_ids.settlement_label)
        self.assertNotIn('1000.00', ded.line_ids.settlement_label)

    def test_03_settled_elsewhere_drops_out_of_the_estimate(self):
        run, reg = self._open_month(2377.0)
        ded = self._penalty(self.emp_a, 1000.0)
        self.assertAlmostEqual(reg.loan_offset, 1000.0)
        ded.line_ids.sudo().write({'state': 'paid'})
        self.assertAlmostEqual(reg.loan_offset, 0.0)

    def test_04_an_installment_not_yet_due_is_not_shown(self):
        run, reg = self._open_month(2377.0)
        ded = self.env['ksw.deduction'].create({
            'employee_id': self.emp_a.id, 'type_id': self.type_gov_pen.id,
            'amount': 500.0, 'installments': 1,
            'start_month': self.this_month + relativedelta(months=1),
            'reason': 'Next month'})
        ded.action_submit()
        self.assertAlmostEqual(reg.loan_offset, 0.0)
        self.assertFalse(ded.line_ids.settlement_label)

    def test_05_a_personal_loan_is_not_shown(self):
        run, reg = self._open_month(2377.0)
        loan = self.env['ksw.deduction'].sudo().create({
            'employee_id': self.emp_a.id, 'type_id': self.type_loan.id,
            'amount': 1000.0, 'installments': 1,
            'start_month': self.this_month, 'reason': 'Loan'})
        loan._activate_and_generate_lines()
        self.assertAlmostEqual(reg.loan_offset, 0.0)


class TestCommissionCompletesTheDeduction(AutoRecoveryCommon):
    """KSWCO PE00289 (Dec 2026): its only installment was settled from the
    September commission and the deduction stayed Active — 61 such on prod.
    Payslips and manual payments completed; the commission route did not."""

    def test_01_fully_settled_from_commission_is_completed(self):
        self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 1000.0)
        self.assertEqual(ded.line_ids.state, 'paid')
        self.assertEqual(ded.state, 'completed')

    def test_02_partly_settled_stays_active(self):
        self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 3376.0)
        self.assertEqual(ded.state, 'active')

    def test_03_reopening_the_month_makes_it_active_again(self):
        run = self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        ded = self._penalty(self.emp_a, 1000.0)
        self.assertEqual(ded.state, 'completed')
        run.sudo().action_reopen()
        self.assertEqual(ded.line_ids.filtered(
            lambda l: l.state == 'pending').mapped('amount'), [1000.0])
        self.assertEqual(ded.state, 'active')

    def test_04_a_zero_pending_row_does_not_keep_it_active(self):
        # KSWCO LO00066 / LO00068: a 0.00 pending leftover from July.
        ded = self._penalty(self.emp_a, 1000.0)
        self.env['ksw.deduction.line'].with_context(
            _ksw_auto_generating=True, _skip_installment_total_check=True,
        ).sudo().create({
            'deduction_id': ded.id, 'sequence': 9,
            'year': self.this_month.year, 'month': self.this_month.month,
            'amount': 0.0, 'state': 'pending'})
        self._approve(self._commission_entry(self.emp_a, 2456.0).batch_id)
        self.assertEqual(ded.state, 'completed')
        self.assertEqual(ded.line_ids.mapped('state'), ['paid'])
