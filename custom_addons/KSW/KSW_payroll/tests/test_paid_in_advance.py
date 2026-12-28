"""Salaries paid before the month ends (year end, Dec 2026).

August 2026 stands for the month: paid from Wednesday the 26th, Friday is the
28th. 6,200 a month over 31 days makes one day 200.
"""
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user as _new_test_user, tagged

FIRST, LAST, ADVANCE = date(2026, 8, 1), date(2026, 8, 31), date(2026, 8, 26)
RATE = 200


def new_test_user(env, **kwargs):
    return _new_test_user(env, password='advance-review-1', **kwargs)   # 10 characters at least


class PaidInAdvanceCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, mail_create_nosubscribe=True))
        group = cls.env['resource.calendar.group'].create({'name': 'Advance Group'})
        for day in ('0', '1', '2', '3', '5', '6'):   # Friday off
            cls.env['resource.calendar.group.line'].create({
                'name': 'Work %s' % day, 'calendar_group_id': group.id, 'dayofweek': day,
                'day_period': 'full_day', 'hour_from': 8.0, 'hour_to': 16.0})
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Advance Calendar', 'tz': 'Asia/Riyadh', 'calendar_group_ids': [(4, group.id)]})
        cls.sup_user = new_test_user(
            cls.env, login='adv_supervisor',
            groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor')
        cls.supervisor = cls.env['hr.employee'].create({'name': 'Advance Supervisor', 'user_id': cls.sup_user.id})
        cls.other_user = new_test_user(
            cls.env, login='adv_other_supervisor',
            groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor')
        cls.env['hr.employee'].create({'name': 'Other Supervisor', 'user_id': cls.other_user.id})
        cls.hr_user = new_test_user(cls.env, login='adv_hr',
                                    groups='base.group_user,KSW_annual_leave.group_annual_leave_hr')
        cls.pay_user = new_test_user(cls.env, login='adv_payroll',
                                     groups='base.group_user,hr.group_hr_manager,om_hr_payroll.group_hr_payroll_manager')
        cls.puncher = cls._employee('Advance Fingerprint')
        cls.clerk = cls._employee('Advance Sheet', x_is_attendance_sheet=True)
        cls.bank = cls.env['res.partner.bank'].create({
            'acc_number': 'ADV-WPS', 'partner_id': cls.env.company.partner_id.id, 'x_file_type': 'wps'})
        (cls.puncher | cls.clerk).write({'x_salary_bank_account_id': cls.bank.id})
        cls.annual = cls.env['hr.leave.type'].search([('is_annual_leave', '=', True)], limit=1)
        cls.unpaid = cls.env['hr.leave.type'].create({
            'name': 'Advance Unpaid', 'requires_allocation': False, 'leave_validation_type': 'no_validation',
            'request_unit': 'day', 'is_unpaid_leave': True})
        cls.marriage = cls.env['hr.leave.type'].create({
            'name': 'Advance Marriage', 'requires_allocation': False, 'leave_validation_type': 'no_validation',
            'request_unit': 'day'})

    @classmethod
    def _employee(cls, name, **vals):
        employee = cls.env['hr.employee'].create(dict({
            'name': name, 'resource_calendar_id': cls.calendar.id, 'tz': 'Asia/Riyadh',
            'parent_id': cls.supervisor.id}, **vals))
        employee.current_version_id.write({
            'date_version': date(2025, 1, 1), 'contract_date_start': date(2025, 1, 1),
            'resource_calendar_id': cls.calendar.id, 'wage': 6200.0, 'da': 0.0, 'hra': 0.0,
            'travel_allowance': 0.0, 'mobile_allowance': 0.0, 'other_allowance': 0.0,
            'struct_id': cls.env.ref('om_hr_payroll.structure_base').id})
        employee._compute_current_version_id()
        return employee

    # -- fixtures ------------------------------------------------------
    def _punch(self, employee, day, late=0, absent=False):
        vals = {'employee_id': employee.id, 'check_in': datetime(day.year, day.month, day.day, 5, 0),
                'check_out': datetime(day.year, day.month, day.day, 13, 0)}
        if absent:
            vals['x_is_absent'] = True
        att = self.env['hr.attendance'].create(vals)
        att.write({'x_late_minutes': late, 'x_early_leave_minutes': 0.0})
        att.flush_recordset()
        return att

    def _work_until(self, employee, last):
        day = FIRST
        while day <= last:
            self._punch(employee, day)
            day += timedelta(days=1)

    def _sheet(self, employee=None, confirm=True):
        sheet = self.env['ksw.attendance.sheet'].create({
            'employee_id': (employee or self.clerk).id, 'month': '8', 'year': 2026})
        if confirm:
            sheet.action_supervisor_confirm()
        return sheet

    def _run(self, advance=ADVANCE, first=FIRST, last=LAST):
        return self.env['hr.payslip.run'].create({
            'name': 'Advance %s' % first, 'date_start': first, 'date_end': last, 'x_advance_from': advance})

    def _slip(self, employee, run, **vals):
        slip = self.env['hr.payslip'].create(dict({
            'employee_id': employee.id, 'name': 'Advance slip', 'date_from': run.date_start, 'date_to': run.date_end,
            'struct_id': self.env.ref('om_hr_payroll.structure_base').id,
            'version_id': employee.current_version_id.id, 'payslip_run_id': run.id}, **vals))
        slip.compute_sheet()
        return slip

    def _pay(self, employee, advance=ADVANCE):
        run = self._run(advance)
        slip = self._slip(employee, run)
        slip.action_payslip_done()
        return slip, run.x_advance_review_ids

    def _wd(self, slip):
        return {w.code: w for w in slip.worked_days_line_ids}

    def _leave(self, employee, leave_type, first, last, state='validate'):
        leave = self.env['hr.leave'].with_context(leave_skip_date_check=True).create({
            'employee_id': employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': first, 'request_date_to': last})
        leave.with_context(leave_skip_state_check=True).write({'state': state})
        return leave

    def _net(self, slip):
        return slip._ksw_net_amount()


@tagged('post_install', '-at_install')
class TestPaidInAdvance(PaidInAdvanceCommon):

    # ------------------------------------------------------------------
    # What is paid
    # ------------------------------------------------------------------
    def test_days_left_are_paid_as_worked(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        plain = self._slip(self.puncher, self._run(advance=False))
        self.assertEqual(self._wd(plain)['ATT_DED'].amount, 6 * RATE, 'today: days not there yet are absences')
        slip = self._slip(self.puncher, self._run())
        wd = self._wd(slip)
        self.assertNotIn('ATT_DED', wd)
        self.assertEqual(wd['WORK100'].number_of_days, 31)
        self.assertEqual(wd['ADV_DAYS'].number_of_days, 6)
        self.assertEqual(wd['ADV_DAYS'].amount, 0)
        self.assertEqual(slip.x_advance_dates, ['2026-08-%d' % d for d in range(26, 32)])
        self.assertEqual(self._net(slip), 6200)

    def test_posting_day_is_paid_whatever_it_shows_so_far(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        self._punch(self.puncher, ADVANCE, late=120)
        self.assertEqual(self._net(self._slip(self.puncher, self._run())), 6200)

    def test_absences_before_the_date_are_still_deducted(self):
        self._work_until(self.puncher, date(2026, 8, 23))
        self._punch(self.puncher, date(2026, 8, 24), absent=True)
        self._punch(self.puncher, date(2026, 8, 25))
        self.assertEqual(self._net(self._slip(self.puncher, self._run())), 6000)

    def test_days_already_known_unpaid_are_not_paid(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        leave = self._leave(self.puncher, self.unpaid, date(2026, 8, 30), date(2026, 8, 31))
        with self.assertRaises(ValidationError):   # away and not back: not in the batch at all
            self._slip(self.puncher, self._run())
        leave.x_return_state = 'not_applicable'
        slip = self._slip(self.puncher, self._run())
        self.assertEqual(self._wd(slip)['ADV_DAYS'].number_of_days, 4)
        self.assertEqual(self._net(slip), 5800)

    def test_approved_paid_leave_stays_paid(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        self._leave(self.puncher, self.marriage, date(2026, 8, 30), date(2026, 8, 31))
        self.assertEqual(self._net(self._slip(self.puncher, self._run())), 6200)

    def test_rest_day_just_before_hangs_on_the_day_after(self):
        """Paid from Saturday 29: Friday 28 has no row yet (Thursday absent)."""
        self._work_until(self.puncher, date(2026, 8, 26))
        self._punch(self.puncher, date(2026, 8, 27), absent=True)
        slip = self._slip(self.puncher, self._run(advance=date(2026, 8, 29)))
        self.assertEqual(slip.x_advance_dates[0], '2026-08-28')
        self.assertEqual(self._net(slip), 6000, 'Thursday only')

    def test_sheet_staff_need_their_sheet_sent(self):
        sheet = self._sheet(confirm=False)
        run = self._run()
        self.assertEqual(self._net(self._slip(self.clerk, run)), 0, 'not sent: zero attendance, paid early or not')
        sheet.action_supervisor_confirm()
        slip = self._slip(self.clerk, self._run())
        self.assertEqual(self._net(slip), 6200)
        self.assertEqual(len(slip.x_advance_dates), 6)

    def test_absence_marked_ahead_on_the_sheet_is_not_paid(self):
        sheet = self._sheet(confirm=False)
        sheet.line_ids.filtered(lambda l: l.date == LAST).write({'is_attended': False})
        sheet.action_supervisor_confirm()
        slip = self._slip(self.clerk, self._run())
        self.assertEqual(self._net(slip), 6000)
        self.assertNotIn('2026-08-31', slip.x_advance_dates)

    def test_the_date_must_be_inside_the_period(self):
        for wrong in (FIRST, date(2026, 9, 1)):
            with self.assertRaises(ValidationError):
                self._run(advance=wrong)

    def test_changing_the_date_rebuilds_and_locks_with_the_bank(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        run = self._run(advance=False)
        slip = self._slip(self.puncher, run)
        self.assertEqual(self._net(slip), 5000)
        run.x_advance_from = ADVANCE
        self.assertEqual(self._net(slip), 6200)
        run.x_advance_from = date(2026, 8, 27)
        self.assertEqual(self._net(slip), 6000)
        self.assertTrue(run.x_advance_can_edit)
        run._ksw_stamp_bank_export(slip)
        run.invalidate_recordset()
        self.assertFalse(run.x_advance_can_edit)
        with self.assertRaises(UserError):
            run.x_advance_from = ADVANCE

    # ------------------------------------------------------------------
    # What stays open
    # ------------------------------------------------------------------
    def test_only_the_days_paid_ahead_stay_open(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        _slip, review = self._pay(self.puncher)
        before = self.env['hr.attendance'].search([
            ('employee_id', '=', self.puncher.id), ('check_in', '>=', datetime(2026, 8, 25))], limit=1)
        after = self._punch(self.puncher, date(2026, 8, 27))
        self.assertIn('paid', before._ksw_locked_reason())
        self.assertEqual(after._ksw_locked_reason(), '')
        review.action_settle()
        self.assertIn('paid', after._ksw_locked_reason(), 'settled: closed like the rest')

    def test_a_normal_month_opens_no_review(self):
        self._work_until(self.puncher, LAST)
        _slip, review = self._pay(self.puncher, advance=False)
        self.assertFalse(review)

    # ------------------------------------------------------------------
    # What really happened
    # ------------------------------------------------------------------
    def test_fingerprint_days_fill_themselves(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        slip, review = self._pay(self.puncher)
        self._punch(self.puncher, date(2026, 8, 26), late=120)          # 2 of 8 hours: 50
        self._punch(self.puncher, date(2026, 8, 27), absent=True)       # 200
        for day in (28, 29, 30):
            self._punch(self.puncher, date(2026, 8, day))
        line = review.line_ids                                           # 31: nothing recorded, 200
        self.assertEqual(line.state, 'ready')
        self.assertEqual({d.date.day: (d.status, d.amount) for d in line.day_ids}, {
            26: ('late', 50), 27: ('absent', 200), 28: ('worked', 0), 29: ('worked', 0), 30: ('worked', 0),
            31: ('absent', 200)})
        self.assertEqual(line.amount, 450)
        # The same figure the payslip's own rules give for these days.
        engine = self.env['hr.payslip'].get_worked_day_lines(slip.version_id, ADVANCE, LAST)
        self.assertEqual(next(w['amount'] for w in engine if w['code'] == 'ATT_DED'), 450)
        self.assertEqual(review.stage, 'hr')
        self.assertEqual((review.difference_count, review.total_amount), (1, 450))

    def test_time_off_approved_afterwards_excuses_the_day(self):
        self._work_until(self.puncher, date(2026, 8, 30))
        _slip, review = self._pay(self.puncher)
        self.assertEqual(review.line_ids.amount, 200)
        self._leave(self.puncher, self.marriage, LAST, LAST)
        review.line_ids.day_ids.invalidate_recordset()
        review.line_ids.invalidate_recordset()
        self.assertEqual(review.line_ids.amount, 0)

    def test_settled_figures_do_not_move(self):
        self._work_until(self.puncher, date(2026, 8, 30))
        _slip, review = self._pay(self.puncher)
        review.with_user(self.hr_user).action_settle()
        self.assertEqual(review.state, 'done')
        self.assertEqual(review.settled_by_id, self.hr_user)
        self._punch(self.puncher, LAST)
        self.env.invalidate_all()
        self.assertEqual(review.line_ids.amount, 200)
        with self.assertRaises(UserError):
            review.action_settle()

    # ------------------------------------------------------------------
    # The supervisor's step
    # ------------------------------------------------------------------
    def _sheet_review(self):
        sheet = self._sheet()
        slip, review = self._pay(self.clerk)
        return sheet, slip, review, review.line_ids

    def test_supervisor_marks_absences_on_the_sheet_itself(self):
        sheet, _slip, review, line = self._sheet_review()
        self.assertEqual((line.state, line.manager_id, review.stage), ('to_confirm', self.supervisor, 'supervisors'))
        mine = line.with_user(self.sup_user)
        self.assertTrue(mine.x_is_pending_my_action)
        self.assertEqual(mine.search([('x_is_pending_my_action', '=', True)]), mine)
        self.assertFalse(review.with_user(self.hr_user).x_is_pending_my_action, 'not HR\'s turn yet')
        mine.absent_day_ids = line.day_ids.filtered(lambda d: d.date == date(2026, 8, 30))
        day = sheet.line_ids.filtered(lambda l: l.date == date(2026, 8, 30))
        self.assertFalse(day.is_attended)
        self.assertEqual(sheet.state, 'confirmed', 'a paid month is not sent back')
        self.assertEqual(line.amount, 200)
        mine.absent_day_ids = False
        self.assertTrue(day.is_attended)
        self.assertEqual(line.amount, 0)
        mine.action_confirm()
        self.assertEqual((line.state, line.confirmed_by_id), ('ready', self.sup_user))
        self.assertFalse(mine.x_is_pending_my_action)
        self.assertTrue(review.with_user(self.hr_user).x_is_pending_my_action)
        self.assertEqual(review.with_user(self.hr_user).search([('x_is_pending_my_action', '=', True)]) & review, review)

    def test_absent_both_sides_loses_the_rest_day_too(self):
        _sheet, _slip, _review, line = self._sheet_review()
        line.with_user(self.sup_user).absent_day_ids = line.day_ids.filtered(lambda d: d.date.day in (27, 29))
        self.assertEqual(line.amount, 3 * RATE, 'Thursday, Saturday and the Friday between them')

    def test_nobody_else_answers_for_the_team(self):
        _sheet, _slip, review, line = self._sheet_review()
        with self.assertRaises(AccessError):
            line.with_user(self.other_user).read(['state'])
        with self.assertRaises(UserError):
            line.with_user(self.hr_user).action_confirm()
        with self.assertRaises(UserError):
            review.with_user(self.hr_user).action_settle()
        with self.assertRaises(AccessError):
            review.with_user(self.sup_user).read(['name'])
        with self.assertRaises(UserError):
            line.with_user(self.sup_user).write({'state': 'ready'})
        for secret in ('amount', 'daily_rate', 'slip_id'):
            with self.assertRaises(AccessError):
                line.with_user(self.sup_user).read([secret])

    def test_nobody_confirms_his_own_days(self):
        self.clerk.user_id = self.sup_user
        self.supervisor.user_id = False
        self.clerk.parent_id = self.clerk
        _sheet, _slip, _review, line = self._sheet_review()
        self.assertIn('your own', line._confirm_denial(self.sup_user))

    def test_someone_with_no_one_above_confirms_his_own_days_when_allowed(self):
        self.clerk.parent_id = self.clerk
        self.clerk.user_id = own = new_test_user(
            self.env, login='adv_own', groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor')
        keeper = new_test_user(self.env, login='adv_keeper',
                               groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_manager')
        _sheet, _slip, _review, line = self._sheet_review()
        with freeze_time('2026-09-01 09:00:00'):
            self.assertIn('your own', line._confirm_denial(own))
            self.assertTrue(line.with_user(keeper).x_is_pending_my_action)
            self.clerk.x_confirms_own_sheet = True
            self.env.invalidate_all()
            mine = line.with_user(own)
            self.assertEqual(mine.search([('x_is_pending_my_action', '=', True)]), mine)
            self.assertFalse(line.with_user(keeper).x_is_pending_my_action, 'one home per decision')
            mine.action_confirm()
        self.assertEqual((line.state, line.confirmed_by_id), ('ready', own))

    def test_hr_sends_the_days_back(self):
        _sheet, _slip, review, line = self._sheet_review()
        line.with_user(self.sup_user).action_confirm()
        line.with_user(self.hr_user).action_reopen()
        self.assertEqual((line.state, review.stage), ('to_confirm', 'supervisors'))

    def test_days_not_over_cannot_be_confirmed_or_settled(self):
        _sheet, _slip, review, line = self._sheet_review()
        review.date_to = line.date_to = date.today() + timedelta(days=2)
        self.assertEqual(review.stage, 'waiting')
        self.assertFalse(line.with_user(self.sup_user).x_is_pending_my_action)
        with self.assertRaises(UserError):
            line.with_user(self.sup_user).action_confirm()
        with self.assertRaises(UserError):
            review.with_user(self.hr_user).action_settle()

    def test_the_supervisors_are_told_once(self):
        _sheet, _slip, review, line = self._sheet_review()
        self.assertEqual(review._cron_open_reviews(), 1)
        told = self.env['mail.message'].search([('model', '=', line._name), ('res_id', '=', line.id)])
        self.assertIn(self.sup_user.partner_id, told.partner_ids)
        self.assertEqual(review._cron_open_reviews(), 0)

    # ------------------------------------------------------------------
    # The next month waits
    # ------------------------------------------------------------------
    def test_next_month_waits_for_the_review(self):
        self._work_until(self.puncher, LAST)
        _slip, review = self._pay(self.puncher)
        run = self._run(advance=False, first=date(2026, 9, 1), last=date(2026, 9, 30))
        self._slip(self.puncher, run)
        wizard = self.env['ksw.bank.file.export.wizard'].create({
            'payslip_run_id': run.id, 'export_mode': 'specific_txt', 'bank_account_id': self.bank.id})
        with self.assertRaisesRegex(UserError, 'not settled'):
            wizard.action_export()
        self.assertEqual(run.x_run_step, 'check')
        review.action_settle()
        run._ksw_check_advance_settled()

    # ------------------------------------------------------------------
    # A vacation approved after the month was paid
    # ------------------------------------------------------------------
    def _settlement(self, employee, first, last, leave_type=None):
        leave = self._leave(employee, leave_type or self.unpaid, first, last, state='confirm')
        slip = self.env['hr.payslip'].create({
            'employee_id': employee.id, 'name': 'Settlement', 'date_from': FIRST, 'date_to': LAST,
            'struct_id': self.env.ref('om_hr_payroll.structure_base').id,
            'version_id': employee.current_version_id.id, 'x_leave_id': leave.id})
        slip.compute_sheet()
        return leave, slip

    def test_a_vacation_after_the_early_run_does_not_pay_the_month_again(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        paid, review = self._pay(self.puncher)
        _leave, slip = self._settlement(self.puncher, date(2026, 8, 30), date(2026, 9, 10))
        self.assertEqual(slip.x_month_paid_slip_id, paid)
        lines = {l.code: l.total for l in slip.line_ids}
        self.assertFalse(lines.get('BASIC'), 'August is already paid')
        self.assertEqual(lines['PRIOR_NET'], -2 * RATE, '30 and 31 August were paid as worked')
        slip.sudo().action_payslip_done()
        day = {d.date.day: d.status for d in review.line_ids.day_ids}
        self.assertEqual((day[30], day[31]), ('taken', 'taken'), 'not charged again by the review')

    def test_a_vacation_starting_next_month_neither(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        paid, _review = self._pay(self.puncher)
        _leave, slip = self._settlement(self.puncher, date(2026, 9, 1), date(2026, 9, 10))
        self.assertEqual(slip.x_month_paid_slip_id, paid)
        self.assertEqual(self._net(slip), 0)

    def test_the_bank_file_counts_as_paid(self):
        """Sent to the bank, not confirmed yet: confirming it later works."""
        self._work_until(self.puncher, date(2026, 8, 25))
        run = self._run()
        regular = self._slip(self.puncher, run)
        run._ksw_stamp_bank_export(regular)
        leave, slip = self._settlement(self.puncher, date(2026, 8, 30), date(2026, 9, 10))
        self.assertEqual(slip.x_month_paid_slip_id, regular)
        slip.sudo().action_payslip_done()
        leave.write({'x_return_state': 'on_vacation'})
        self.assertFalse(run._ksw_superseded_slip_reasons(regular))
        regular.with_user(self.pay_user).action_payslip_done()
        self.assertEqual(regular.state, 'done')

    def test_without_an_earlier_payslip_the_settlement_is_unchanged(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        _leave, slip = self._settlement(self.puncher, date(2026, 8, 26), date(2026, 9, 10))
        self.assertFalse(slip.x_month_paid_slip_id)
        self.assertEqual({l.code: l.total for l in slip.line_ids}['BASIC'], 5000)

    # ------------------------------------------------------------------
    # The pay run page
    # ------------------------------------------------------------------
    def test_the_run_names_what_to_fix_before_paying(self):
        self._sheet(confirm=False)
        run = self._run()
        unsent = run._ksw_advance_unsent()
        self.assertIn(self.clerk, unsent.employee_id)
        self.assertEqual(run.x_advance_unsent_sheets, len(unsent))
        run.with_user(self.pay_user).action_advance_remind_supervisors()
        told = self.env['mail.message'].search([('partner_ids', 'in', self.sup_user.partner_id.ids)], limit=1)
        self.assertIn('due by Wednesday 26 August', told.subject)
        run.x_sheets_due = date(2026, 8, 27)
        self.assertEqual(run._ksw_sheets_due(), date(2026, 8, 27))
        with self.assertRaises(ValidationError):
            run.x_sheets_due = date(2026, 9, 1)

    def _reminders(self):
        return self.env['mail.message'].search_count([('partner_ids', 'in', self.sup_user.partner_id.ids)])

    def test_the_reminder_follows_the_due_day_not_the_month_end(self):
        self._sheet(confirm=False)
        run = self._run()
        run.x_sheets_due = date(2026, 8, 27)
        Sheet = self.env['ksw.attendance.sheet']
        sent = {}
        for day in (24, 25, 26, 27, 31):
            before = self._reminders()
            with freeze_time('2026-08-%d 06:00:00' % day):
                Sheet._cron_month_end_confirmation_reminder()
            sent[day] = self._reminders() - before
        self.assertEqual(sent, {24: 0, 25: 1, 26: 0, 27: 1, 31: 0})
        run.x_advance_from = False
        with freeze_time('2026-08-31 06:00:00'):
            Sheet._cron_month_end_confirmation_reminder()
        self.assertEqual(self._reminders() - before, 1, 'a normal month keeps its last-day reminder')

    def test_nobody_is_asked_for_a_sheet_they_cannot_send(self):
        away = self._employee('Advance Away', x_is_attendance_sheet=True)
        for employee in (self.clerk, away):
            self._sheet(employee, confirm=False)
        self._leave(away, self.unpaid, date(2026, 8, 20), date(2026, 9, 5)).x_return_state = 'on_vacation'
        run = self._run()
        self.assertNotIn(away, run._ksw_advance_unsent().employee_id)
        self.clerk.user_id = self.sup_user    # the supervisor's own sheet
        before = self._reminders()   # the leave request itself told the supervisor
        self.assertIn('Sheet Manager', run._ksw_remind_sheets_due()[1])
        self.assertEqual(self._reminders(), before)

    def test_the_wizard_generates_days_paid_ahead(self):
        self._work_until(self.puncher, date(2026, 8, 25))
        run = self._run()
        self.env['hr.payslip.employees'].with_context(active_id=run.id).create({
            'employee_ids': [(6, 0, self.puncher.ids)]}).compute_sheet()
        self.assertEqual(self._net(run.slip_ids), 6200)
        self.assertEqual(self._wd(run.slip_ids)['ADV_DAYS'].number_of_days, 6)
