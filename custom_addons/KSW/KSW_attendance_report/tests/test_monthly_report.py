# -*- coding: utf-8 -*-
"""The Monthly Attendance Report (Dec 2026): each day's planned hours, punches
and deduction, by payroll's rules and against the confirmed payslip; HR prints
anyone, a supervisor their own team, without amounts."""
import base64
import io
from datetime import date, datetime, timedelta
from unittest.mock import patch

from openpyxl import load_workbook

from odoo.addons.KSW_attendance_report.wizard import attendance_report_wizard
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestMonthlyReport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendar = cls.env['resource.calendar'].create({'name': 'MR 8 to 16', 'tz': 'Asia/Riyadh'})
        cls.sup_user = new_test_user(
            cls.env, 'mr_sup', password='mr_sup_password', groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor')
        cls.sup = cls._employee('MR Supervisor', user_id=cls.sup_user.id)
        cls.emp = cls._employee('MR Employee', parent_id=cls.sup.id)
        cls.other = cls._employee('MR Other')
        # Last month: over, so that a day with no record is an absence.
        cls.last = date.today().replace(day=1) - timedelta(days=1)
        cls.first = cls.last.replace(day=1)
        cls.workday = next(cls.first + timedelta(days=n) for n in range(7, 14)
                           if (cls.first + timedelta(days=n)).weekday() == 0)

    @classmethod
    def _employee(cls, name, **vals):
        return cls.env['hr.employee'].create(dict({
            'name': name, 'resource_calendar_id': cls.calendar.id, 'tz': 'Asia/Riyadh', 'wage': 3000,
            'date_version': date(2020, 1, 1), 'contract_date_start': date(2020, 1, 1)}, **vals))

    def _punch(self, day, start, end=None, employee=None, **vals):
        """Punches in Riyadh time (UTC+3)."""
        begin = datetime.combine(day, datetime.min.time()) + timedelta(hours=start - 3)
        finish = datetime.combine(day, datetime.min.time()) + timedelta(hours=(end or start) - 3)
        return self.env['hr.attendance'].create(dict({
            'employee_id': (employee or self.emp).id, 'check_in': begin, 'check_out': finish}, **vals))

    def _wizard(self, user=None, **vals):
        Wizard = self.env['attendance.report.wizard']
        return (Wizard.with_user(user) if user else Wizard).create(dict({
            'scope': 'employee', 'employee_ids': [(6, 0, self.emp.ids)],
            'month': str(self.first.month), 'year': self.first.year}, **vals))

    def _month(self, **vals):
        return self._wizard(**vals).get_report_data()['months'][0]

    def _day(self, month, day):
        return next(row for row in month['days'] if row['day'] == day)

    # ------------------------------------------------------------------
    # The days
    # ------------------------------------------------------------------
    def test_punches_and_late_minutes(self):
        att = self._punch(self.workday, 9, 16)
        att.write({'x_late_minutes': 60})
        row = self._day(self._month(), self.workday)
        self.assertEqual((row['in'], row['out'], row['late']), ('09:00', '16:00', 60))
        self.assertEqual(row['deduction'], att.x_deduction_amount)
        self.assertTrue(row['deduction'])

    def test_night_shift_out_is_marked_next_day(self):
        self._punch(self.workday, 19, 27.5)
        row = self._day(self._month(), self.workday)
        self.assertEqual((row['in'], row['out']), ('19:00', '03:30+1'))

    def test_missing_punch_is_held_not_deducted(self):
        self._punch(self.workday, 9)
        month = self._month()
        row = self._day(month, self.workday)
        self.assertEqual((row['key'], row['in'], row['out'], row['deduction']), ('missing', '09:00', '', 0))
        self.assertEqual(month['totals']['undecided'], 1)

    def test_day_without_a_record_costs_a_day(self):
        """KSWCO 1309, Nov 2026: four Fridays with no row were printed at no
        cost while the payslip took them."""
        self._punch(self.workday, 8, 16)
        month = self._month()
        row = self._day(month, self.workday + timedelta(days=1))
        self.assertEqual(row['key'], 'none')
        self.assertAlmostEqual(row['deduction'], 3000.0 / self.last.day, places=2)
        self.assertEqual(month['totals']['full_days'], self.last.day - 1)

    def test_days_before_the_contract_cost_nothing(self):
        self.emp.current_version_id.contract_date_start = self.workday
        self._punch(self.workday, 8, 16)
        row = self._day(self._month(), self.first)
        self.assertEqual((row['key'], row['deduction']), ('outside', 0.0))

    def test_absence_only_structure_is_not_charged_for_lateness(self):
        self.emp.current_version_id.struct_id = self.env['hr.payroll.structure'].create({
            'name': 'MR Executives', 'code': 'MR_EXEC', 'x_absence_only_deduction': True})
        self._punch(self.workday, 9, 16).write({'x_late_minutes': 60})
        row = self._day(self._month(), self.workday)
        self.assertEqual((row['late'], row['deduction']), (60, 0.0))

    def test_sheet_absence_costs_a_day(self):
        self.emp.x_is_attendance_sheet = True
        sheet = self.env['ksw.attendance.sheet'].create({
            'employee_id': self.emp.id, 'month': str(self.first.month), 'year': self.first.year})
        if not sheet.line_ids:
            sheet.action_generate_lines()
        line = sheet.line_ids.filtered(lambda l: l.date == self.workday)
        line.is_attended = False
        month = self._month()
        row = self._day(month, self.workday)
        self.assertEqual(month['source'], 'sheet')
        self.assertIn(row['key'], ('absent', 'rest_lost'))
        self.assertAlmostEqual(row['deduction'], 3000.0 / self.last.day, places=2)

    # ------------------------------------------------------------------
    # Against the payslip
    # ------------------------------------------------------------------
    def _confirmed_payslip(self, attded):
        slip = self.env['hr.payslip'].create({
            'employee_id': self.emp.id, 'version_id': self.emp.current_version_id.id, 'name': 'MR slip',
            'struct_id': self.env['hr.payroll.structure'].search([('x_absence_only_deduction', '=', False)], limit=1).id,
            'date_from': self.first, 'date_to': self.last})
        rule = self.env['hr.salary.rule'].search([('code', '=', 'ATTDED')], limit=1)
        slip.line_ids.unlink()
        self.env['hr.payslip.line'].create({
            'slip_id': slip.id, 'salary_rule_id': rule.id, 'employee_id': self.emp.id,
            'version_id': self.emp.current_version_id.id, 'name': rule.name, 'code': 'ATTDED',
            'category_id': rule.category_id.id, 'amount': -attded, 'quantity': 1, 'rate': 100})
        slip.flush_recordset()
        self.env.cr.execute("UPDATE hr_payslip SET state = 'done' WHERE id = %s", [slip.id])
        slip.invalidate_recordset()
        return slip

    def test_payslip_that_agrees(self):
        self._punch(self.workday, 8, 16)
        due = self._month()['totals']['deduction']
        self._confirmed_payslip(round(due))
        figure, = self._month()['payslips']
        self.assertEqual((round(figure['due']), figure['difference']), (round(due), 0.0))

    def test_rest_day_no_payslip_pays_says_so(self):
        """Between the end of a vacation and the return (KSWCO, Dec 2026)."""
        begin = datetime.combine(self.workday, datetime.min.time()) + timedelta(hours=5)
        rest = self.env['hr.attendance'].create({
            'employee_id': self.emp.id, 'check_in': begin, 'check_out': begin + timedelta(hours=8),
            'x_is_weekend': True, 'x_weekend_granted': True})
        self.assertEqual(self._day(self._month(), self.workday)['key'], 'rest')
        with patch.object(type(rest), '_ksw_unpaid_rest_days', lambda rows: rows):
            rest._compute_day_status()
            self.env.flush_all()
        month = self._month()
        row = self._day(month, self.workday)
        self.assertEqual(row['key'], 'rest_unpaid')
        self.assertIn('not paid', row['status'])
        self.assertFalse(row['deduction'], 'left out of the pay period, not an absence')
        self.assertEqual(month['totals']['rest'], 1)

    def test_payslip_that_differs(self):
        self._punch(self.workday, 8, 16)
        due = self._month()['totals']['deduction']
        self._confirmed_payslip(round(due) + 500)
        figure, = self._month()['payslips']
        self.assertAlmostEqual(figure['difference'], 500, delta=1)

    # ------------------------------------------------------------------
    # Whom, and who prints
    # ------------------------------------------------------------------
    def test_department_keeps_a_leaver_who_worked_and_names_the_unrecorded(self):
        department = self.env['hr.department'].create({'name': 'MR Dept'})
        (self.emp | self.other).department_id = department
        self._punch(self.workday, 8, 16)
        self.emp.active = False
        data = self._wizard(scope='department', department_id=department.id, layout='summary').get_report_data()
        self.assertEqual([m['employee'] for m in data['months']], [self.emp])
        self.assertEqual(data['unrecorded'], self.other)

    def test_only_with_something_to_check(self):
        department = self.env['hr.department'].create({'name': 'MR Dept'})
        self.emp.department_id = department
        self.emp.current_version_id.write({'contract_date_start': self.last})
        self._punch(self.last, 8, 16)
        vals = {'scope': 'department', 'department_id': department.id}
        self.assertTrue(self._wizard(**vals).get_report_data()['months'])
        with self.assertRaises(UserError):
            self._wizard(only_issues=True, **vals).get_report_data()

    def test_supervisor_prints_their_team_without_amounts(self):
        self._punch(self.workday, 8, 16)
        data = self._wizard(self.sup_user).get_report_data()
        self.assertFalse(data['show_money'])
        self.assertFalse(data['months'][0]['totals']['deduction'])
        self.assertFalse(data['months'][0]['payslips'])
        with self.assertRaises(AccessError):
            self._wizard(self.sup_user, employee_ids=[(6, 0, self.other.ids)]).get_report_data()
        wizard = self._wizard(self.sup_user)
        wizard.write({'employee_ids': [(6, 0, self.other.ids)]})
        with self.assertRaises(AccessError):
            wizard.action_print()

    def test_nobody_else_opens_the_dialog(self):
        user = new_test_user(self.env, 'mr_nobody', password='mr_nobody_password', groups='base.group_user')
        with self.assertRaises(AccessError):
            self._wizard(user)

    def test_supervisor_prints_the_month_from_the_sheet(self):
        self.emp.x_is_attendance_sheet = True
        sheet = self.env['ksw.attendance.sheet'].create({
            'employee_id': self.emp.id, 'month': str(self.first.month), 'year': self.first.year})
        self.assertEqual(sheet.with_user(self.sup_user).action_print_month()['type'], 'ir.actions.report')

    def test_too_many_pages_are_refused(self):
        self._punch(self.workday, 8, 16)
        with patch.object(attendance_report_wizard, 'MAX_PAGES', 0):
            with self.assertRaises(UserError):
                self._wizard().action_print()
            self.assertTrue(self._wizard(layout='summary').action_print())

    def test_amounts_can_be_left_off(self):
        self._punch(self.workday, 8, 16)
        self.assertFalse(self._wizard(show_amounts=False).get_report_data()['show_money'])

    # ------------------------------------------------------------------
    # The outputs
    # ------------------------------------------------------------------
    def _html(self, wizard):
        return self.env['ir.actions.report']._render_qweb_html(
            'KSW_attendance_report.action_report_monthly_attendance', wizard.ids)[0].decode()

    def test_papers_render(self):
        self._punch(self.workday, 9)
        days = self._html(self._wizard())
        self.assertIn('Missing punch', days)
        self.assertIn(self.emp.name, days)
        self.assertIn('Not confirmed yet', days)
        self.assertIn(self.emp.name, self._html(self._wizard(layout='summary')))
        self.assertNotIn('On the payslip', self._html(self._wizard(show_amounts=False)))

    def test_excel_has_a_row_a_day(self):
        self._punch(self.workday, 9, 16)
        wizard = self._wizard()
        self.assertIn('/xlsx_file/', wizard.action_excel()['url'])
        book = load_workbook(io.BytesIO(base64.b64decode(wizard.xlsx_file)))
        days, summary = book.worksheets
        self.assertEqual(days.max_row, 1 + self.last.day)
        self.assertEqual(summary.max_row, 2)
        rows = {row[3].value.date(): row for row in days.iter_rows(min_row=2)}
        self.assertEqual(rows[self.workday][7].value, '09:00')
