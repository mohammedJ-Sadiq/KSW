# -*- coding: utf-8 -*-
"""The Payroll Officer tier can do what the value lock says it does.

``payslip_value_lock`` defines the Officer: creates a batch, generates its
payslips and lets the system compute them; never sets a value or a state.
Until Dec 2026 a user holding only that tier could not compute a single
payslip: the worked days read ``hr.version.contract_date_start`` and the
vacation builder the leave and ``hr.version.wage``, all gated above it.
Reads the system needs to compute are the system's (pitfall #5), so they
run under sudo once the caller is known to be allowed to compute.
"""
from datetime import date

from odoo.exceptions import UserError

from .test_prorated_pay_period import _ProratedCommon, _old_layout_paid, BASE


class TestPayrollOfficerTier(_ProratedCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer = cls.env['res.users'].create({
            'name': 'Bare Payroll Officer', 'login': 'bare_payroll_officer',
            'group_ids': [(6, 0, [
                cls.env.ref('base.group_user').id,
                cls.env.ref('om_hr_payroll.group_hr_payroll_user').id])],
        })
        cls.regular = cls._employee('Officer Regular')
        cls.joiner = cls._employee('Officer Joiner', start=date(2026, 7, 10))

    def test_officer_holds_only_the_officer_tier(self):
        self.assertFalse(self.officer.has_group('hr.group_hr_manager'))
        self.assertFalse(self.officer.has_group(
            'om_hr_payroll.group_hr_payroll_manager'))

    def test_officer_generates_and_computes_a_batch(self):
        self._attend(self.regular, date(2026, 7, 1), date(2026, 7, 31))
        self._attend(self.joiner, date(2026, 7, 10), date(2026, 7, 31))
        run = self.env['hr.payslip.run'].with_user(self.officer).create({
            'name': 'Officer July', 'date_start': date(2026, 7, 1),
            'date_end': date(2026, 7, 31)})
        wizard = self.env['hr.payslip.employees'].with_user(
            self.officer).create({'employee_ids': [
                (6, 0, (self.regular | self.joiner).ids)]})
        wizard.with_context(active_id=run.id).compute_sheet()
        regular = run.slip_ids.filtered(lambda s: s.employee_id == self.regular)
        joiner = run.slip_ids.filtered(lambda s: s.employee_id == self.joiner)
        self.assertEqual(self._total(regular, 'NET') and self._total(
            regular, 'BASIC'), 4137.0)
        self.assertEqual(self._wd(joiner, 'OFF_PERIOD').number_of_days, 9)
        self._assert_prorated(joiner, 31, 9, 'joiner')
        # Recompute as the Officer, too (the Compute Sheet button).
        joiner.with_user(self.officer).compute_sheet()
        self._assert_prorated(joiner, 31, 9, 'joiner recomputed')

    def test_officer_recomputes_a_settlement_payslip(self):
        self._attend(self.regular, date(2026, 7, 1), date(2026, 7, 19))
        leave = self._leave_sql(self.regular, date(2026, 7, 20),
                                date(2026, 8, 2))
        slip = self._slip(self.regular, date(2026, 7, 1), date(2026, 7, 31),
                          leave)
        slip.with_user(self.officer).compute_sheet()
        self.assertEqual(self._wd(slip, 'OFF_PERIOD').number_of_days, 12)
        self.assertTrue(self._total(slip, 'VACATION_BAL'))
        self.assertEqual(
            sum(self._total(slip, c) for c in
                ('BASIC', 'Travel', 'Mobile', 'COLLECTION_COMM', 'Other')),
            _old_layout_paid(BASE, 31, 12))

    def test_officer_still_cannot_confirm_or_set_values(self):
        slip = self._slip(self.regular, date(2026, 7, 1), date(2026, 7, 31))
        self._attend(self.regular, date(2026, 7, 1), date(2026, 7, 31))
        slip.with_user(self.officer).compute_sheet()
        with self.assertRaises(UserError):
            slip.with_user(self.officer).action_payslip_done()
        with self.assertRaises(UserError):
            slip.line_ids[:1].with_user(self.officer).write({'amount': 1})
