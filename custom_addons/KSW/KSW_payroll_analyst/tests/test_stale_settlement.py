# -*- coding: utf-8 -*-
"""A paid settlement whose attendance arrived afterwards is flagged.

KSWCO SLIP/15852 (MISHAL, Nov 2026): computed at 15:09, 17 days of punches
created at 15:22, so the settlement counted them absent. Since the return
month starts at the return date, nothing else pays those days: the analyst
says so, and a revision of the settlement pays them.
"""
from datetime import date

from odoo.addons.KSW_payroll.tests.test_prorated_pay_period import (
    BASE, _ProratedCommon)


class TestStaleSettlement(_ProratedCommon):

    def _settlement(self, emp):
        leave = self._leave_sql(emp, date(2026, 7, 20), date(2026, 8, 2))
        slip = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31), leave)
        slip.compute_sheet()
        return slip

    def _settlement_findings(self, slip):
        return [f for f in self.env['ksw.payroll.analyst']._analyze_slips(slip)
                if f['key'].endswith(':settlement')]

    def _done(self, slip):
        slip.sudo().with_context(ksw_payslip_system=True).write(
            {'state': 'done'})

    def test_attendance_after_the_settlement_is_flagged(self):
        emp = self._employee('Late Punches')
        slip = self._settlement(emp)          # no punches yet: 19 absent
        self.assertEqual(self._wd(slip, 'ATT_ABS').number_of_days, 19)
        self._done(slip)
        self.assertFalse(self._settlement_findings(slip))
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 19))
        found = self._settlement_findings(slip)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['check_code'], 'stale_attendance')
        self.assertAlmostEqual(found[0]['amount'], 19 * BASE / 31, delta=1)

    def test_a_complete_settlement_paid_before_the_change_is_not_flagged(self):
        """Old layout: ATT_ABS held the 12 vacation days, no OFF_PERIOD."""
        emp = self._employee('Old Layout Settlement')
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 19))
        slip = self._settlement(emp)
        off = self._wd(slip, 'OFF_PERIOD')
        system = {'ksw_payslip_system': True}
        WD = self.env['hr.payslip.worked_days'].sudo().with_context(**system)
        WD.create({'payslip_id': slip.id, 'name': 'Absent Days',
                   'code': 'ATT_ABS', 'number_of_days': 12,
                   'number_of_hours': 96, 'amount': round(BASE / 31 * 12),
                   'version_id': slip.version_id.id})
        off.with_context(**system).unlink()
        self._done(slip)
        self.assertFalse(self._settlement_findings(slip))

    def test_days_already_paid_by_the_old_monthly_payslip_are_not_flagged(self):
        """KSWCO SAEED / MISHAL, Nov 2026: the monthly payslip of the same
        month, built before the change, read from day 1 and paid the days
        the settlement missed. A revision would pay them twice."""
        emp = self._employee('Paid By Old Monthly')
        slip = self._settlement(emp)
        self._done(slip)
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 19))
        monthly = self._slip(emp, date(2026, 7, 1), date(2026, 7, 31))
        monthly.compute_sheet()
        self.assertFalse(self._wd(monthly, 'OFF_PERIOD'))
        self._done(monthly)
        self.assertFalse(self._settlement_findings(slip))

    def test_a_corrected_settlement_is_not_flagged(self):
        emp = self._employee('Already Revised')
        slip = self._settlement(emp)
        self._done(slip)
        self._attend(emp, date(2026, 7, 1), date(2026, 7, 19))
        revision = self.env['hr.payslip'].browse(
            slip.sudo().action_issue_revision()['res_id'])
        revision.sudo().compute_sheet()
        self._done(revision)
        self.assertFalse(self._settlement_findings(slip))
