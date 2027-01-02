# -*- coding: utf-8 -*-
"""The Monthly Attendance Report (Dec 2026): each day's planned hours, punches
and deduction, by payroll's rules and against the confirmed payslip; HR prints
anyone, a supervisor their own team, without amounts."""
import base64
import io
from datetime import date, datetime, timedelta
from unittest.mock import patch

from lxml import etree
from openpyxl import load_workbook

from odoo.addons.KSW_attendance_report.models.attendance_screen import STATUSES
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

    # ------------------------------------------------------------------
    # On the screen
    # ------------------------------------------------------------------
    def _lines(self, wizard):
        return self.env['attendance.report.line'].search([('wizard_id', '=', wizard.id)], order='date')

    def _line(self, wizard, day):
        return self._lines(wizard).filtered(lambda line: line.date == day)

    def test_show_lists_a_row_a_day(self):
        att = self._punch(self.workday, 9, 16)
        att.write({'x_late_minutes': 60})
        wizard = self._wizard()
        action = wizard.action_show()
        self.assertEqual(action['res_model'], 'attendance.report.line')
        context = action['context']
        self.assertEqual(context['group_by'], [], 'one employee is the plain month')
        self.assertTrue(context['ksw_ar_single'] and context['ksw_ar_money'] and context['ksw_ar_punches'])
        self.assertFalse(context['create'] or context['edit'] or context['delete'])
        self.assertEqual(len(self._lines(wizard)), self.last.day)
        day = self._line(wizard, self.workday)
        self.assertEqual((day.check_in, day.check_out, day.late), ('09:00', '16:00', 60))
        self.assertEqual(day.attendance_id, att)
        self.assertEqual(day.deduction, att.x_deduction_amount)
        self.assertEqual(day.deduction_basis, '60 min')
        self.assertTrue(day.to_check)
        empty = self._line(wizard, self.workday + timedelta(days=1))
        self.assertEqual((empty.status, empty.day_absent, empty.deduction_basis), ('none', 1, '1 day'))
        self.assertAlmostEqual(empty.deduction, 3000.0 / self.last.day, places=2)
        # Shown again, the run holds the new rows only.
        wizard.action_show()
        self.assertEqual(len(self._lines(wizard)), self.last.day)

    def test_show_groups_the_way_asked(self):
        self._punch(self.workday, 8, 16)
        self._punch(self.workday, 8, 16, employee=self.other)
        both = {'employee_ids': [(6, 0, (self.emp | self.other).ids)]}
        context = self._wizard(**both).action_show()['context']
        self.assertEqual(context['group_by'], ['employee_id'])
        self.assertFalse(context['ksw_ar_single'])
        action = self._wizard(group_by='department', group_by_2='status', list_layout='expanded', **both).action_show()
        self.assertEqual(action['context']['group_by'], ['department_id', 'status'])
        self.assertEqual(action['views'][0][0], self.env.ref(
            'KSW_attendance_report.view_attendance_report_line_list_expanded').id)
        self.assertEqual(self._wizard(list_layout='flat', **both).action_show()['context']['group_by'], [])
        with self.assertRaises(UserError):
            self._wizard(group_by='none', **both).action_show()

    def test_days_to_come_are_not_listed(self):
        today = date.today()
        self.emp.current_version_id.contract_date_start = date(2020, 1, 1)
        wizard = self._wizard(month=str(today.month), year=today.year)
        self._punch(today, 8, 16)
        wizard.action_show()
        self.assertTrue(self._lines(wizard))
        self.assertFalse(self._lines(wizard).filtered(lambda line: line.date > today))

    def test_figures_follow_the_days_shown(self):
        self._punch(self.workday, 9)
        wizard = self._wizard()
        wizard.action_show()
        Line = self.env['attendance.report.line']
        domain = [('wizard_id', '=', wizard.id)]
        summary = Line.ksw_summary(domain)
        figures = {figure['key']: figure for figure in summary['figures']}
        self.assertNotIn('employees', figures, 'one employee: his month in numbers instead')
        self.assertEqual(figures['present']['values'][0]['text'], '1')
        self.assertEqual(figures['payslip']['values'][0]['text'], 'Not confirmed yet')
        self.assertEqual(figures['f_missing']['values'][0]['text'], '1')
        self.assertEqual(figures['f_missing']['note'], '1 to decide')
        self.assertEqual(figures['f_absent']['values'][0]['text'], str(self.last.day - 1))
        self.assertTrue(figures['f_deduction']['values'])
        self.assertEqual({'missing', 'none'}, {shortcut['key'] for shortcut in summary['shortcuts']})
        # Narrowed to the missing punch, there is no absence left to count,
        # and the amounts are still this run's to show.
        narrowed = {figure['key']: figure for figure in Line.ksw_summary(
            domain + [('day_missing', '>', 0)])['figures']}
        self.assertFalse(narrowed['f_absent']['values'])
        self.assertIn('f_deduction', {figure['key'] for figure in Line.ksw_summary(
            domain + [('status', '=', 'holiday')])['figures']})

    def test_every_figure_has_its_filter(self):
        """A figure or a status of the band is a button that turns a search
        filter on: one that is not in the search view does nothing."""
        arch = etree.fromstring(self.env.ref(
            'KSW_attendance_report.view_attendance_report_line_search').arch)
        names = set(arch.xpath('//filter/@name'))
        self._punch(self.workday, 9)
        self._punch(self.workday, 8, 16, employee=self.other)
        self._confirmed_payslip(5000)
        wizard = self._wizard(employee_ids=[(6, 0, (self.emp | self.other).ids)])
        wizard.action_show()
        summary = self.env['attendance.report.line'].ksw_summary([('wizard_id', '=', wizard.id)])
        figures = {figure['key']: figure for figure in summary['figures']}
        self.assertEqual((figures['employees']['values'][0]['text'], figures['f_differs']['note']), ('2', 'employee'))
        self.assertEqual(figures['f_deduction']['note'], '2 employees')
        asked = {figure['filter'] for figure in summary['figures'] if figure['filter']}
        self.assertEqual(asked, {'f_absent', 'f_missing', 'f_late', 'f_early', 'f_deduction', 'f_differs'})
        self.assertFalse(asked - names)
        self.assertFalse({'f_st_%s' % key for key, _label in STATUSES} - names)

    def test_opened_day_names_its_records_and_the_month(self):
        att = self._punch(self.workday, 8, 16)
        due = self._month()['totals']['deduction']
        slip = self._confirmed_payslip(round(due) + 500)
        wizard = self._wizard()
        wizard.action_show()
        day = self._line(wizard, self.workday)
        self.assertEqual(day.payslip_differs, 1)
        peek = day.ksw_peek()
        self.assertEqual(peek['title'], self.emp.name)
        self.assertEqual((peek['open']['res_model'], peek['open']['res_id']), ('hr.attendance', att.id))
        self.assertEqual([doc['kind'] for doc in peek['flow']], ['Attendance Record', 'Payslip'])
        self.assertEqual(peek['flow'][1]['action']['res_id'], slip.id)
        sections = {section['title']: {fact['label']: fact['value'] for fact in section['facts']}
                    for section in peek['sections']}
        self.assertEqual((sections['The Day']['In'], sections['The Day']['Out']), ('08:00', '16:00'))
        self.assertEqual(sections['The Month']['Present'], '1')
        self.assertEqual(sections['The Month']['Absent'], str(self.last.day - 1))
        self.assertIn('differ by', sections['Deduction and Payslip']['Difference'])
        self.assertEqual(sections['Employee']['Employee'], self.emp.name)
        self.assertEqual(len(peek['siblings']), self.last.day - 1, 'the other days to check, one click away')
        summary = self.env['attendance.report.line'].ksw_summary([('wizard_id', '=', wizard.id)])
        payslip = next(figure for figure in summary['figures'] if figure['key'] == 'payslip')
        self.assertEqual((payslip['values'][0]['unit'], payslip['note'], payslip['tone']),
                         (slip.number or slip.name, 'differs', 'warn'))
        self.assertIn('differ by', payslip['title'])

    def test_supervisor_sees_the_team_without_amounts(self):
        self._punch(self.workday, 9, 16).write({'x_late_minutes': 60})
        wizard = self._wizard(self.sup_user)
        action = wizard.action_show()
        self.assertFalse(action['context']['ksw_ar_money'])
        Line = self.env['attendance.report.line'].with_user(self.sup_user)
        domain = [('wizard_id', '=', wizard.id)]
        # The list's own calls, as the supervisor: the rows, and the groups.
        rows = Line.web_search_read(domain, {
            'employee_id': {'fields': {'display_name': {}}}, 'department_id': {'fields': {'display_name': {}}},
            'status': {}, 'late': {}, 'deduction': {}})
        self.assertEqual(rows['length'], self.last.day)
        self.assertFalse(any(row['deduction'] for row in rows['records']))
        self.assertEqual({row['employee_id']['display_name'] for row in rows['records']}, {self.emp.name})
        groups = Line.formatted_read_group(domain, ['employee_id'], ['late:sum', 'day_absent:sum'])
        self.assertEqual((groups[0]['employee_id'][1], groups[0]['late:sum']), (self.emp.name, 60))
        self.assertNotIn('f_deduction', {figure['key'] for figure in Line.ksw_summary(domain)['figures']})
        peek = Line.search(domain + [('date', '=', self.workday)]).ksw_peek()
        self.assertNotIn('Deduction and Payslip', [section['title'] for section in peek['sections']])
        self.assertEqual(wizard.ksw_selection()[1]['value'], self.emp.name)
        with self.assertRaises(AccessError):
            self._wizard(self.sup_user, employee_ids=[(6, 0, self.other.ids)]).action_show()

    def test_the_payslip_figure_says_what_else_it_holds(self):
        """Saturdays paid back and vacation days are in the payslip's figure
        and are no difference: the screen names each with its amount, in the
        reader's language (the paper's Arabic line carried no amount)."""
        Line = self.env['attendance.report.line']
        notes = Line._payslip_notes({
            'off_days': 2, 'saturday_credit': 1133.0, 'elsewhere': 3, 'elsewhere_kind': 'vacation',
            'elsewhere_amount': 600.0})
        self.assertEqual(len(notes), 3)
        self.assertIn('2 more days outside the pay period', notes[0])
        self.assertIn('1,133.00', notes[1])
        self.assertIn('3 vacation days', notes[2])
        self.assertIn('600.00', notes[2])
        self.assertEqual(Line._payslip_notes({'off_days': 0, 'saturday_credit': 0.0, 'elsewhere': 0}), [])
        figure = Line._payslip_figure({'payslips': [{
            'id': 1, 'number': 'SLIP/1', 'taken': 5222.0, 'difference': 246.02, 'unreleased': False,
            'off_days': 0, 'saturday_credit': 1133.0, 'elsewhere': 0}]})
        self.assertTrue(figure['title'].startswith('Saturdays paid back'), figure['title'])
        self.assertIn('differ by', figure['title'])

    def test_a_run_is_its_readers_own(self):
        """The rows hold the amounts HR asked for: nobody else reads them, a
        supervisor who may open the same dialog least of all."""
        officer = new_test_user(
            self.env, 'mr_hr_officer', password='mr_hr_officer_password', groups='base.group_user,hr.group_hr_user')
        self._punch(self.workday, 8, 16)
        wizard = self._wizard(officer)
        wizard.action_show()
        wizard.action_excel()
        Line = self.env['attendance.report.line']
        lines = Line.with_user(officer).search([('wizard_id', '=', wizard.id)])
        self.assertTrue(any(lines.mapped('deduction')))
        as_supervisor = Line.with_user(self.sup_user)
        self.assertFalse(as_supervisor.search([('wizard_id', '=', wizard.id)]))
        with self.assertRaises(AccessError):
            as_supervisor.browse(lines[0].id).read(['deduction'])
        with self.assertRaises(AccessError):
            wizard.with_user(self.sup_user).read(['xlsx_file'])
        with self.assertRaises(AccessError):
            as_supervisor.create({'wizard_id': wizard.id})
