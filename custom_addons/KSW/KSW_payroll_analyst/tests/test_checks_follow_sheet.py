"""A "sheet not confirmed" warning goes when the sheet is sent (batch 280)."""
from freezegun import freeze_time

from odoo.tests import tagged

from odoo.addons.KSW_payroll.tests.test_paid_in_advance import PaidInAdvanceCommon


@tagged('post_install', '-at_install')
class TestChecksFollowSheet(PaidInAdvanceCommon):

    def _codes(self, run, slip):
        return set(run.x_finding_ids.filtered(lambda f: f.slip_id == slip).mapped('check_code'))

    def test_the_warning_goes_with_its_cause(self):
        sheet = self._sheet(confirm=False)
        run = self._run(False)
        slip = self._slip(self.clerk, run)
        other = self._slip(self.puncher, run)
        run._ksw_run_analysis()
        checked, kept = run.x_analysis_date, run.x_finding_ids.filtered(lambda f: f.slip_id == other)
        self.assertIn('sheet_unconfirmed', self._codes(run, slip))
        with freeze_time('2026-08-26 09:00:00'):
            sheet.with_user(self.sup_user).action_supervisor_confirm()
        self.assertFalse({'sheet_unconfirmed', 'zero_net', 'stale_attendance'} & self._codes(run, slip))
        self.assertEqual(run.x_analysis_date, checked, 'only Check Payroll checks the batch')
        self.assertEqual(run.x_finding_ids.filtered(lambda f: f.slip_id == other), kept, 'the others are left')
        sheet.action_reset_to_draft()
        self.assertIn('sheet_unconfirmed', self._codes(run, slip), 'and comes back when it is withdrawn')

    def test_a_batch_never_checked_stays_unchecked(self):
        sheet = self._sheet(confirm=False)
        run = self._run(False)
        self._slip(self.clerk, run)
        sheet.action_supervisor_confirm()
        self.assertFalse(run.x_finding_ids)
        self.assertFalse(run.x_analysis_date)
