"""A deduction taken from a commission month the vacation then pays.

KSWCO PE00260 / leave 5256 (Oct 2026): a 113 government penalty was taken
out of the approved, not-Paid August commission at activation. The vacation
then paid August in full, and confirming it unwound the register line, so
the 113 went back to payroll. The vacation papers showed the whole
commission and no deduction at all.

The installment follows the month: the vacation payslip that pays the month
carries the installment too, and confirming it collects it there.
"""
from datetime import date

from .test_commission_auto_recovery import AutoRecoveryCommon


class _RecoveredDeductionCommon(AutoRecoveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.version_a = cls.emp_a.current_version_id
        cls.version_a.sudo().write({
            'date_version': date(2025, 1, 1),
            'contract_date_start': date(2025, 1, 1),
            'struct_id': cls.env.ref('om_hr_payroll.structure_base').id,
        })
        cls.unpaid_type = cls.env['hr.leave.type'].create({
            'name': 'Recovered Deduction Unpaid Leave',
            'requires_allocation': False,
            'leave_validation_type': 'no_validation',
            'request_unit': 'day',
            'is_unpaid_leave': True,
        })

    def _vacation_payslip(self):
        leave = self.env['hr.leave'].with_context(
            tracking_disable=True, mail_create_nosubscribe=True,
        ).create({
            'employee_id': self.emp_a.id,
            'holiday_status_id': self.unpaid_type.id,
            'request_date_from': date(2029, 4, 1),
            'request_date_to': date(2029, 4, 20),
        })
        payslip = self.env['hr.payslip'].create({
            'employee_id': self.emp_a.id,
            'date_from': date(2029, 4, 1),
            'date_to': date(2029, 4, 30),
            'version_id': self.version_a.id,
            'struct_id': self.version_a.struct_id.id,
            'x_leave_id': leave.id,
        })
        self.env['hr.payslip.input'].create(
            self.env['hr.leave']._build_vacation_input_lines(
                leave, self.emp_a, payslip))
        payslip.compute_sheet()
        return leave, payslip

    def _held_installment(self):
        run = self._approve(self._commission_entry(self.emp_a, 1300.0).batch_id)
        ded = self._penalty(self.emp_a, 113.0)
        line = ded.line_ids
        self.assertEqual(line.state, 'paid')
        self.assertEqual(line.x_paid_via_pay_run_line_id.run_id, run)
        return run, line


class TestVacationTakesRecoveredDeduction(_RecoveredDeductionCommon):

    def test_vacation_payslip_shows_the_installment(self):
        _run, line = self._held_installment()
        leave, payslip = self._vacation_payslip()
        codes = payslip.input_line_ids.mapped('code')
        self.assertIn('KSW_DED_%d' % line.id, codes,
                      'the vacation pays the month, so it carries the '
                      'installment the month was paying')
        rows, _from_slip = leave._ksw_report_deduction_rows()
        self.assertEqual([r['amount'] for r in rows], [113.0])

    def test_confirming_collects_it_on_the_payslip(self):
        run, line = self._held_installment()
        _leave, payslip = self._vacation_payslip()
        payslip.write({'state': 'done'})

        self.assertEqual(line.state, 'paid')
        self.assertEqual(line.payslip_id, payslip)
        self.assertFalse(line.x_paid_via_pay_run_line_id)
        self.assertFalse(line.x_recover_from_run_id)
        self.assertFalse(self._register_line(run, self.emp_a),
                         'the vacation took the whole month off the register')

    def test_cancelling_gives_it_back_once(self):
        _run, line = self._held_installment()
        _leave, payslip = self._vacation_payslip()
        payslip.write({'state': 'done'})
        payslip.write({'state': 'cancel'})
        self.assertFalse(line.payslip_id)
        self.assertTrue(line.state == 'pending'
                        or line.x_paid_via_pay_run_line_id,
                        'still owed, by payroll or the restored month')

    def test_without_a_vacation_the_month_keeps_it(self):
        run, line = self._held_installment()
        self.assertAlmostEqual(self._register_line(run, self.emp_a).loan_offset,
                               113.0)
        self.assertEqual(line.x_paid_via_pay_run_line_id,
                         self._register_line(run, self.emp_a))


class TestPartlyCoveredInstallment(_RecoveredDeductionCommon):
    """The settlement cannot cover all of an installment the month settled.

    KSWCO leave 5449 / PE00067 (Dec 2026): November had taken 2,775 and was
    not transferred yet. Accounting added 658 of other deductions, so the
    settlement covered 2,280 of it. A Paid installment cannot be split, and
    the GM got "Installment Oct 2026 ... is 'Paid' and cannot be modified".
    """

    def _short_payslip(self, short):
        """A settlement that leaves ``short`` of what is owed uncollected."""
        leave, payslip = self._vacation_payslip()
        spare = payslip.get_salary_line_total('NET')
        self.env['hr.payslip.input'].create({
            'payslip_id': payslip.id, 'version_id': self.version_a.id,
            'name': 'Other Deductions', 'code': 'OTHER_DEDUCTIONS',
            'amount': spare + short})
        payslip.compute_sheet()
        self.assertAlmostEqual(payslip.x_ksw_ded_carried, short, places=2)
        return leave, payslip

    def test_part_covered_is_split(self):
        run, line = self._held_installment()
        ded = line.deduction_id
        self.assertEqual(ded.state, 'completed')
        _leave, payslip = self._short_payslip(50.0)
        payslip.write({'state': 'done'})

        self.assertEqual((line.state, line.payslip_id), ('paid', payslip))
        self.assertAlmostEqual(line.amount, 63.0)
        self.assertFalse(line.x_paid_via_pay_run_line_id)
        left = ded.line_ids - line
        self.assertEqual(left.state, 'pending')
        self.assertAlmostEqual(left.amount, 50.0)
        self.assertFalse(left.x_awaiting_commission)
        self.assertEqual(ded.state, 'active',
                         'or nothing would ever collect the rest')
        self.assertFalse(self._register_line(run, self.emp_a))
        self.assertTrue(ded.message_ids.filtered(
            lambda m: run.display_name in (m.body or '')
            and '63.00' in (m.body or '')),
            'The note still names the month that had settled it.')

    def test_nothing_covered_stays_owed(self):
        run, line = self._held_installment()
        _leave, payslip = self._short_payslip(113.0)
        payslip.write({'state': 'done'})

        ded = line.deduction_id
        self.assertEqual(ded.line_ids, line, 'not split')
        self.assertEqual(line.state, 'pending')
        self.assertAlmostEqual(line.amount, 113.0)
        self.assertFalse(line.payslip_id)
        self.assertFalse(line.x_paid_via_pay_run_line_id)
        self.assertFalse(line.x_settlement_date)
        self.assertEqual(ded.state, 'active')
        self.assertFalse(self._register_line(run, self.emp_a))

    def test_the_kswco_case(self):
        """Commission smaller than the debt: one installment is part Paid
        by the month, part pending, and the settlement falls short."""
        run = self._approve(self._commission_entry(self.emp_a, 2775.0).batch_id)
        ded = self._penalty(self.emp_a, 3690.0)
        self.assertEqual(
            sorted((l.state, l.amount) for l in ded.line_ids),
            [('paid', 2775.0), ('pending', 915.0)])
        _leave, payslip = self._short_payslip(495.0)
        payslip.write({'state': 'done'})

        paid = ded.line_ids.filtered(lambda l: l.state == 'paid')
        self.assertEqual(paid.payslip_id, payslip)
        self.assertAlmostEqual(sum(paid.mapped('amount')), 3195.0)
        self.assertAlmostEqual(
            sum((ded.line_ids - paid).mapped('amount')), 495.0)
        self.assertFalse(ded.line_ids.x_paid_via_pay_run_line_id)
        self.assertFalse(self._register_line(run, self.emp_a))

    def test_cancelling_a_split_restores_the_debt(self):
        _run, line = self._held_installment()
        ded = line.deduction_id
        _leave, payslip = self._short_payslip(50.0)
        payslip.write({'state': 'done'})
        payslip.write({'state': 'cancel'})
        self.assertFalse(ded.line_ids.payslip_id)
        self.assertAlmostEqual(sum(ded.line_ids.mapped('amount')), 113.0)

    def test_a_transferred_installment_stays_locked(self):
        """Really paid: the settlement neither carries nor reopens it."""
        run, line = self._held_installment()
        run.sudo().write({'state': 'paid'})
        _leave, payslip = self._vacation_payslip()
        self.assertNotIn('KSW_DED_%d' % line.id,
                         payslip.input_line_ids.mapped('code'))
        payslip.write({'state': 'done'})
        self.assertEqual(line.state, 'paid')
        self.assertTrue(line.x_paid_via_pay_run_line_id)
        self.assertFalse(line.payslip_id)
