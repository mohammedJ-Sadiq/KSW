import base64
import io
from datetime import date, timedelta

import xlsxwriter

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.misc import format_date
from odoo.addons.KSW_form_guide import at_field


# A page each in one print: 120 took 30 seconds on KSWCO, 180 broke wkhtmltopdf.
MAX_PAGES = 100


class AttendanceReportWizard(models.TransientModel):
    """Monthly Attendance Report: each day's planned hours, punches, minutes
    and deduction, on the screen, on paper to sign or in Excel.

    On the screen, a row a day grouped by employee (models/attendance_screen.py).
    On paper, one page an employee, the way a time statement prints in SAP or
    a time detail in UKG, or one line an employee. All three read the same
    month, built in models/attendance_month.py.
    """
    _name = 'attendance.report.wizard'
    _inherit = ['ksw.report.wizard.mixin']
    _description = 'Monthly Attendance Report Wizard'
    # A report can stay open on someone's screen for a working day.
    _transient_max_hours = 12.0

    scope = fields.Selection([
        ('employee', 'Employees'),
        ('department', 'Department'),
        ('all', 'Everyone'),
    ], string='For', default='employee', required=True)
    employee_ids = fields.Many2many('hr.employee', string='Employees', context={'active_test': False})
    department_id = fields.Many2one('hr.department', string='Department')
    layout = fields.Selection([
        ('days', 'Day by day, one page each'),
        ('summary', 'Summary, one line each'),
    ], string='On Paper', default='days', required=True)
    only_issues = fields.Boolean(
        string='Only with a deduction or a day to check',
        help='Leaves out the employees whose month has no deduction, no absence, no missing punch '
             'and nothing late or early.')
    show_amounts = fields.Boolean(
        string='Show amounts', default=True,
        help="Untick to hand the paper to someone who should not see the employee's pay.")
    is_hr = fields.Boolean(compute='_compute_is_hr')
    month = fields.Selection([
        ('1', 'January'), ('2', 'February'), ('3', 'March'),
        ('4', 'April'), ('5', 'May'), ('6', 'June'),
        ('7', 'July'), ('8', 'August'), ('9', 'September'),
        ('10', 'October'), ('11', 'November'), ('12', 'December'),
    ], string='Month', required=True, default=lambda self: str(self._last_month().month))
    year = fields.Integer(string='Year', required=True, default=lambda self: self._last_month().year)
    xlsx_file = fields.Binary(readonly=True, attachment=False)
    xlsx_name = fields.Char(readonly=True)

    @api.model
    def _last_month(self):
        """The last finished month: the one there is something to check in."""
        return fields.Date.context_today(self).replace(day=1) - timedelta(days=1)

    @api.onchange('scope')
    def _onchange_scope(self):
        if self.scope == 'all':
            self.layout = 'summary'

    @api.depends_context('uid')
    def _compute_is_hr(self):
        self.is_hr = self._is_hr()

    # ------------------------------------------------------------------
    # Who may print whom
    # ------------------------------------------------------------------
    # Choosing employees asks for read access on hr.employee, which a
    # supervisor has not. The dialog is theirs (its own access is checked);
    # whom they may print is _check_reader's to say.
    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        return super(AttendanceReportWizard, self.sudo()).create(vals_list).with_env(self.env)

    def write(self, vals):
        self.check_access('write')
        return super(AttendanceReportWizard, self.sudo()).write(vals)

    def _is_hr(self):
        return self.env.su or self.env.user.has_group('hr.group_hr_user')

    def _check_reader(self, employees):
        """HR prints anyone; a supervisor their own team (the sheets they manage)."""
        if self._is_hr():
            return
        team = self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('parent_id.user_id', '=', self.env.uid)])
        if employees - team:
            raise AccessError(_('You can print the attendance of your own team only.'))

    def _period(self):
        first = date(self.year, int(self.month), 1)
        return first, (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)

    def _employees(self):
        self.ensure_one()
        if self.scope == 'employee':
            if not self.employee_ids:
                raise at_field(UserError(_('Choose the employees.')), self, 'employee_ids')
            return self.sudo().employee_ids.sorted('name')
        if self.scope == 'department' and not self.department_id:
            raise at_field(UserError(_('Choose the department.')), self, 'department_id')
        domain = [('department_id', 'child_of', self.department_id.id)] if self.scope == 'department' \
            else [('company_id', 'in', self.env.companies.ids)]
        return self._month_staff(domain, *self._period())

    # ------------------------------------------------------------------
    # Report data (called from the QWeb template)
    # ------------------------------------------------------------------
    def get_report_data(self):
        self.ensure_one()
        first, last = self._period()
        employees = self._employees()
        self._check_reader(employees)
        show_money = self._is_hr() and self.show_amounts
        records = self._month_records(employees, first, last)
        months = [self._employee_month(employee, first, last, show_money, records) for employee in employees]
        unrecorded = self.env['hr.employee'].browse()
        if self.scope != 'employee':
            unrecorded = employees.browse([m['employee'].id for m in months if not m['has_record']])
            months = [m for m in months if m['has_record']]
        if self.only_issues:
            months = [m for m in months if any(
                m['totals'][k] for k in ('absent', 'missing', 'late', 'early', 'full_days', 'minutes_amount'))]
        if not months:
            raise UserError(_('There is no attendance to print for this selection.'))
        months.sort(key=lambda m: (m['employee'].department_id.complete_name or '', m['employee'].name or ''))
        return {
            'layout': self.layout, 'scope': self.scope, 'show_money': show_money,
            'department': self.department_id if self.scope == 'department' else self.env['hr.department'],
            'month_en': format_date(self.env(context={'lang': 'en_US'}), first, date_format='MMMM y'),
            'month_ar': format_date(self.env(context={'lang': 'ar_001'}), first, date_format='MMMM y'),
            'months': months, 'unrecorded': unrecorded,
        }

    def _file_name(self):
        self.ensure_one()
        first = self._period()[0]
        if self.scope == 'employee':
            employees = self._employees()
            who = employees.name if len(employees) == 1 else _('%(count)s employees', count=len(employees))
        else:
            who = self.department_id.name if self.scope == 'department' else _('Everyone')
        return '%s - %s - %s' % (_('Attendance'), who, format_date(self.env, first, date_format='MMMM y'))

    # ------------------------------------------------------------------
    # Outputs
    # ------------------------------------------------------------------
    def action_print(self):
        self.ensure_one()
        pages = len(self.get_report_data()['months'])
        if self.layout == 'days' and pages > MAX_PAGES:
            raise UserError(_(
                '%(pages)s employees are too many to print a page each (%(limit)s at most). Choose a smaller '
                'department, only the employees with a deduction or a day to check, the summary, or Excel: '
                'it has every day of everyone.', pages=pages, limit=MAX_PAGES))
        return self.env.ref('KSW_attendance_report.action_report_monthly_attendance').report_action(self)

    def action_excel(self):
        """The same figures as the paper: a row a day, and a row an employee."""
        self.ensure_one()
        self.write({'xlsx_file': base64.b64encode(self._workbook(self.get_report_data())),
                    'xlsx_name': '%s.xlsx' % self._file_name()})
        return {
            'type': 'ir.actions.act_url', 'target': 'self',
            'url': '/web/content/%s/%s/xlsx_file/%s?download=true' % (self._name, self.id, self.xlsx_name),
        }

    def _workbook(self, data):
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {'in_memory': True})
        styles = {name: book.add_format(spec) for name, spec in {
            'head': {'bold': True, 'bg_color': '#124081', 'font_color': '#FFFFFF', 'text_wrap': True, 'valign': 'top'},
            'date': {'num_format': 'dd/mm/yyyy'}, 'money': {'num_format': '#,##0.00'},
            'hours': {'num_format': '[h]:mm'}, 'text': {}}.items()}
        money = data['show_money']

        def sheet(name, columns, rows):
            page = book.add_worksheet(name)
            if self._reads_arabic():
                page.right_to_left()
            for index, (title, width, style, _value) in enumerate(columns):
                page.write(0, index, title, styles['head'])
                page.set_column(index, index, width, styles[style])
            for line, row in enumerate(rows, start=1):
                for index, (_title, _width, style, value) in enumerate(columns):
                    cell = value(row)
                    if cell is None or cell is False or cell == '':
                        continue
                    if style == 'date':
                        page.write_datetime(line, index, fields.Datetime.to_datetime(cell), styles['date'])
                    elif isinstance(cell, (int, float)):
                        page.write_number(line, index, cell, styles[style])
                    else:
                        page.write_string(line, index, str(cell), styles[style])
            page.freeze_panes(1, 2)
            page.autofilter(0, 0, max(1, len(rows)), len(columns) - 1)

        who = [
            (_('Employee No.'), 12, 'text', lambda r: r[0]['employee'].x_employee_no),
            (_('Employee'), 32, 'text', lambda r: r[0]['employee'].name),
            (_('Department'), 24, 'text', lambda r: r[0]['employee'].department_id.name),
        ]
        sheet(_('Days'), who + [
            (_('Date'), 12, 'date', lambda r: r[1]['day']),
            (_('Day'), 12, 'text', lambda r: format_date(self.env, r[1]['day'], date_format='EEEE')),
            (_('Status'), 22, 'text', lambda r: r[1]['label']),
            (_('Planned'), 15, 'text', lambda r: r[1]['planned']),
            (_('In'), 8, 'text', lambda r: r[1]['in']),
            (_('Out'), 9, 'text', lambda r: r[1]['out']),
            (_('Worked'), 9, 'hours', lambda r: r[1]['worked'] / 24.0),
            (_('Late (min)'), 9, 'text', lambda r: r[1]['late']),
            (_('Early (min)'), 9, 'text', lambda r: r[1]['early']),
        ] + ([(_('Deduction'), 12, 'money', lambda r: r[1]['deduction'])] if money else []) + [
            (_('Note'), 30, 'text', lambda r: r[1]['note']),
        ], [(m, day) for m in data['months'] for day in m['days']])

        recorded = {'sheet': _('Attendance sheet'), 'device': _('Fingerprint')}

        def total(key):
            return lambda r: r[0]['totals'][key]
        sheet(_('Summary'), who + [
            (_('Recorded by'), 16, 'text', lambda r: recorded[r[0]['source']]),
            (_('Present'), 9, 'text', total('present')),
            (_('Absent'), 9, 'text', total('absent')),
            (_('Time off'), 9, 'text', total('leave')),
            (_('Rest days'), 9, 'text', total('rest')),
            (_('Missing punch'), 9, 'text', total('missing')),
            (_('Late (min)'), 9, 'text', total('late')),
            (_('Early (min)'), 9, 'text', total('early')),
            (_('Worked'), 10, 'hours', lambda r: r[0]['totals']['worked'] / 24.0),
        ] + ([
            (_("A day's pay"), 11, 'money', lambda r: r[0]['daily']),
            (_('Deduction'), 12, 'money', total('deduction')),
            (_('Payslip'), 26, 'text', lambda r: ', '.join(p['number'] for p in r[0]['payslips'])),
            (_('Taken by the payslip, without vacation days'), 18, 'money',
             lambda r: r[0]['payslips'][0].get('due', r[0]['payslips'][0]['taken'])
             if len(r[0]['payslips']) == 1 else ''),
            (_('Difference'), 12, 'money', lambda r: sum(p['difference'] for p in r[0]['payslips'])),
        ] if money else []), [(m,) for m in data['months']])
        book.close()
        return output.getvalue()


class KswAttendanceSheet(models.Model):
    _inherit = 'ksw.attendance.sheet'

    def action_print_month(self):
        """The Monthly Attendance Report of this sheet's employee and month."""
        self.ensure_one()
        return self.env['attendance.report.wizard'].create({
            'scope': 'employee', 'employee_ids': [(6, 0, self.employee_id.ids)],
            'month': self.month, 'year': self.year}).action_print()
