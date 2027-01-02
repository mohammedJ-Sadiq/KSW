import importlib.util
import os
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo.tests import tagged

from .test_eos_leave import EosCase


@tagged('post_install', '-at_install')
class TestEosLastWorkingDay(EosCase):
    """The date of an EOS request is the last day worked, and it is paid
    (KSWCO leave 5268: last working day 31 Dec 2026, paid to the 30th)."""

    def _eos(self, day):
        return self.env['hr.leave'].sudo().create({
            'employee_id': self.employee.id, 'holiday_status_id': self.eos_leave_type.id,
            'request_date_from': day, 'request_date_to': day, 'x_eos_termination_reason': '85'})

    def _punch(self, first, last, absent=()):
        day = first
        while day <= last:
            start = datetime(day.year, day.month, day.day, 5)
            away = day in absent
            self.env['hr.attendance'].sudo().create({
                'employee_id': self.employee.id, 'check_in': start, 'x_is_absent': away,
                'check_out': start if away else start + timedelta(hours=8)})
            day += timedelta(days=1)

    def _slip(self, leave, first, last):
        slip = self.env['hr.payslip'].sudo().create({
            'employee_id': self.employee.id, 'name': 'EOS', 'date_from': first, 'date_to': last,
            'struct_id': self.structure.id, 'version_id': self.version.id, 'x_leave_id': leave.id,
            'x_is_vacation_preview': True})
        slip.compute_sheet()
        return slip

    def _article_84(self, days):
        # One day is 16 SAR at this wage, so an amount tells the days apart.
        return self.env['hr.leave']._eos_calc(days, 6000.0)[1]

    def _days(self, slip, code):
        return sum(slip.worked_days_line_ids.filtered(lambda w: w.code == code).mapped('number_of_days'))

    def test_last_working_day_is_paid(self):
        self._punch(date(2026, 12, 1), date(2026, 12, 31))
        leave = self._eos(date(2026, 12, 31))
        slip = self._slip(leave, date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(self._days(slip, 'WORK100'), 31)
        self.assertEqual(self._days(slip, 'OFF_PERIOD'), 0)

    def test_days_after_it_are_not_paid(self):
        self._punch(date(2026, 12, 1), date(2026, 12, 12))
        leave = self._eos(date(2026, 12, 10))
        slip = self._slip(leave, date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(self._days(slip, 'WORK100'), 10)
        self.assertEqual(self._days(slip, 'OFF_PERIOD'), 21)

    def test_absent_on_it_is_deducted(self):
        last = date(2026, 12, 10)
        self._punch(date(2026, 12, 1), last, absent=(last,))
        leave = self._eos(last)
        leave.write({'state': 'validate'})
        leave._auto_link_absence_attendance()
        slip = self._slip(leave, date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(self._days(slip, 'WORK100'), 9)
        self.assertEqual(self._days(slip, 'ATT_ABS'), 1)

    def test_service_includes_it_and_departure_is_it(self):
        leave = self._eos(date(2026, 12, 31))
        served = (date(2026, 12, 31) - date(2020, 1, 1)).days + 1
        self.assertAlmostEqual(leave.x_eos_termination_amount, self._article_84(served), delta=0.02)
        self.assertAlmostEqual(leave.x_eos_adjusted_termination_amount, self._article_84(served), delta=0.02)
        self.assertEqual(leave._balance_panel_as_of(leave), date(2027, 1, 1))
        self._advance_to(leave, 'pending_employee_signature')
        self.assertEqual(self.employee.departure_date, date(2026, 12, 31))

    def test_attendance_sheet_keeps_it_attended(self):
        self.employee.sudo().x_is_attendance_sheet = True
        Sheet = self.env['ksw.attendance.sheet'].sudo()
        key = {'employee_id': self.employee.id, 'month': '12', 'year': 2026}
        sheet = Sheet.search([(f, '=', v) for f, v in key.items()]) or Sheet.create(key)
        last = date(2026, 12, 30)
        line = sheet.line_ids.filtered(lambda l: l.date == last)
        if not line:
            line = self.env['ksw.attendance.sheet.line'].sudo().create({
                'sheet_id': sheet.id, 'date': last, 'is_attended': True})
        line.with_context(ksw_system_write=True).write({'is_attended': True})
        leave = self._eos(last)
        leave.write({'state': 'validate'})
        leave._mark_attendance_sheet_leave_absent()
        self.assertTrue(line.is_attended)
        self.assertNotIn(leave, sheet._approved_leaves())

    def test_requests_already_approved_keep_their_figures(self):
        done, live = self._eos(date(2026, 11, 20)), self._eos(date(2026, 12, 31))
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_leave SET state='validate', x_annual_approval_state='approved' WHERE id=%s",
                            [done.id])
        path = os.path.join(os.path.dirname(__file__), '..', 'migrations', '19.0.1.5.0', 'post-migrate.py')
        spec = importlib.util.spec_from_file_location('eos_last_day_migration', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '19.0.1.4.2')
        self.env.invalidate_all()
        self.assertTrue(done.x_eos_old_date_meaning)
        self.assertEqual(done._ksw_first_day_away(), date(2026, 11, 20))
        self.assertAlmostEqual(done.x_eos_termination_amount,
                               self._article_84((date(2026, 11, 20) - date(2020, 1, 1)).days), delta=0.02)
        self.assertFalse(live.x_eos_old_date_meaning)
        self.assertEqual(live._ksw_first_day_away(), date(2027, 1, 1))
        done.sudo().write({'x_annual_approval_state': 'pending_hr'})
        self.assertFalse(done.x_eos_old_date_meaning, 'reopened: decided again under the new meaning')

    @freeze_time('2027-01-03 08:00:00')
    def test_approved_after_the_month_end_still_pays_that_month(self):
        """A settlement he came back from in the same month did not pay the
        rest of it: the EOS payslip must land on December, not January."""
        unpaid = self.env['hr.leave.type'].sudo().search([('is_unpaid_leave', '=', True)], limit=1)
        away = self.env['hr.leave'].sudo().create({
            'employee_id': self.employee.id, 'holiday_status_id': unpaid.id,
            'request_date_from': date(2026, 12, 14), 'request_date_to': date(2026, 12, 14)})
        settled = self.env['hr.payslip'].sudo().create({
            'employee_id': self.employee.id, 'name': 'Settlement', 'number': 'SETTLED/1', 'struct_id': self.structure.id,
            'version_id': self.version.id, 'x_leave_id': away.id,
            'date_from': date(2026, 12, 1), 'date_to': date(2026, 12, 31)})
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_payslip SET state='done' WHERE id=%s", [settled.id])
        self.env.cr.execute("UPDATE hr_leave SET state='validate', x_return_state='hr_confirmed', "
                            "x_return_date='2026-12-15' WHERE id=%s", [away.id])
        self.env.invalidate_all()
        self._punch(date(2026, 12, 1), date(2026, 12, 31), absent=(date(2026, 12, 14),))
        leave = self._eos(date(2026, 12, 31))
        leave._create_eos_payslip(preview=True)
        slip = self.env['hr.payslip'].sudo().search([('x_leave_id', '=', leave.id)])
        self.assertEqual(slip.date_from, date(2026, 12, 1))
        # Still away at the month end: the settlement did settle it.
        self.env.cr.execute("UPDATE hr_leave SET x_return_date='2027-01-02' WHERE id=%s", [away.id])
        self.env.invalidate_all()
        self.assertFalse(settled._ksw_back_before_month_end())

    def test_printed_form_names_the_day_and_no_return(self):
        Report = self.env['ir.actions.report'].sudo()
        leave = self._eos(date(2026, 12, 31))
        html = Report._render_qweb_html('KSW_annual_leave.report_leave_request', leave.ids)[0].decode()
        self.assertIn('Last working day', html)
        self.assertIn('آخر يوم عمل', html)
        self.assertNotIn('back at work', html.lower())
        leave.sudo().write({'x_eos_old_date_meaning': True})
        html = Report._render_qweb_html('KSW_annual_leave.report_leave_request', leave.ids)[0].decode()
        self.assertIn('Termination date', html)
        self.assertNotIn('Last working day', html)
