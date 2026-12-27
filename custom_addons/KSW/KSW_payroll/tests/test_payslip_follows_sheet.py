"""The draft payslip follows the attendance sheet (KSWCO batch 280, Dec 2026).

22 payslips were built 20 minutes before their sheets were sent. They went on
reading the month as absent, NET 0 or -390, and Recompute All changed nothing.
"""
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_paid_in_advance import ADVANCE, FIRST, LAST, RATE, PaidInAdvanceCommon


@tagged('post_install', '-at_install')
class TestPayslipFollowsSheet(PaidInAdvanceCommon):

    def _built_too_early(self, advance=False):
        """A payslip built while its sheet is still with the supervisor."""
        sheet = self._sheet(confirm=False)
        run = self._run(advance)
        slip = self._slip(self.clerk, run)
        self.assertEqual(self._net(slip), 0)
        self.assertEqual(self._wd(slip)['ATT_ABS'].number_of_days, 31)
        return sheet, run, slip

    def _send(self, sheets, bulk=False):
        """The supervisor's own button: he acts on the current month only."""
        sheets = sheets.with_user(self.sup_user)
        with freeze_time('2026-08-26 09:00:00'):
            return sheets.action_confirm_my_team() if bulk else sheets.action_supervisor_confirm()

    def _absent(self, sheet, days=2):
        sheet.line_ids.filtered('is_workday').sorted('date')[:days].write({'is_attended': False})

    def test_sending_the_sheet_updates_the_draft_payslip(self):
        sheet, run, slip = self._built_too_early()
        self._absent(sheet)
        self._send(sheet)
        self.assertEqual(self._net(slip), 6200 - 2 * RATE)
        self.assertEqual(self._wd(slip)['ATT_ABS'].number_of_days, 2)
        totals = self.env['ksw.payslip.run.bank.total'].search([('run_id', '=', run.id)])
        self.assertEqual(sum(totals.mapped('total_net')), 5800, 'the batch totals follow')

    def test_days_paid_in_advance_are_kept(self):
        sheet, _run, slip = self._built_too_early(advance=ADVANCE)
        self.assertFalse(slip.x_advance_dates)
        sheet.action_supervisor_confirm()
        self.assertEqual(self._net(slip), 6200)
        self.assertEqual(len(slip.x_advance_dates), 6)

    def test_a_whole_team_at_once(self):
        other = self._employee('Advance Sheet Two', x_is_attendance_sheet=True)
        sheets = self._sheet(confirm=False) | self._sheet(other, confirm=False)
        run = self._run(False)
        slips = self._slip(self.clerk, run) | self._slip(other, run)
        self._send(sheets, bulk=True)
        self.assertEqual([self._net(s) for s in slips], [6200, 6200])

    def test_withdrawing_the_sheet_takes_the_pay_back(self):
        sheet, _run, slip = self._built_too_early()
        sheet.action_supervisor_confirm()
        self.assertEqual(self._net(slip), 6200)
        sheet.action_reset_to_draft()
        self.assertEqual(self._net(slip), 0, 'an unsent sheet pays nothing')

    def test_a_sheet_reopened_by_the_system_too(self):
        sheet, _run, slip = self._built_too_early()
        sheet.action_supervisor_confirm()
        sheet._reopen_for_change('Time off approved')
        self.assertEqual(sheet.state, 'draft')
        self.assertEqual(self._net(slip), 0)

    def test_the_sheet_shows_no_salary(self):
        sheet, _run, slip = self._built_too_early()
        before = sheet.message_ids
        self._send(sheet)
        said = ' '.join((sheet.message_ids - before).mapped('body'))
        self.assertIn(slip.number or slip.name, said)
        self.assertNotIn('6,200', said)
        self.assertIn('6,200', ' '.join(slip.message_ids.mapped('body')), 'payroll sees the amount')

    def test_a_payslip_with_the_bank_is_left_alone(self):
        sheet, _run, slip = self._built_too_early()
        slip.x_bank_exported_date = fields.Datetime.now()
        before = sheet.message_ids
        sheet.action_supervisor_confirm()
        self.assertEqual(self._net(slip), 0)
        self.assertEqual(self._wd(slip)['ATT_ABS'].number_of_days, 31)
        self.assertIn('already sent to the bank', ' '.join((sheet.message_ids - before).mapped('body')))

    def test_a_paid_payslip_is_never_read_again(self):
        sheet, _run, slip = self._built_too_early()
        slip.action_payslip_done()
        sheet.action_supervisor_confirm()
        slip._ksw_recompute_from_attendance()
        self.assertEqual(self._wd(slip)['ATT_ABS'].number_of_days, 31)

    def test_payroll_trouble_never_stops_the_supervisor(self):
        sheet, _run, slip = self._built_too_early()

        def broken(records, *args, **kwargs):
            raise UserError('Salary rule is broken')

        with patch.object(type(slip), 'get_worked_day_lines', broken):
            self._send(sheet)
        self.assertEqual(sheet.state, 'confirmed')
        self.assertEqual(self._wd(slip)['ATT_ABS'].number_of_days, 31, 'left exactly as it was')
        self.assertIn('Salary rule is broken', ' '.join(slip.message_ids.mapped('body')))
        self.assertNotIn('Salary rule is broken', ' '.join(sheet.message_ids.mapped('body')))

    def test_recompute_all_reads_the_attendance_again(self):
        """Fingerprint staff have no sheet to send: Recompute All is their way."""
        run = self._run(False)
        slip = self._slip(self.puncher, run)
        self.assertEqual(self._net(slip), 0, 'no punch yet')
        self._work_until(self.puncher, LAST)
        slip.compute_sheet()
        self.assertEqual(self._net(slip), 0, 'a plain compute keeps the worked days')
        run.with_user(self.pay_user).action_recompute_all()
        self.assertEqual(self._net(slip), 6200)

    def test_recompute_all_leaves_the_bank_alone(self):
        run = self._run(False)
        slip = self._slip(self.puncher, run)
        slip.x_bank_exported_date = fields.Datetime.now()
        self._work_until(self.puncher, FIRST + timedelta(days=9))
        run.with_user(self.pay_user).action_recompute_all()
        self.assertEqual(self._net(slip), 0)
