import pytz
from calendar import monthrange
from datetime import datetime as dt, date, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.misc import format_date

# The day statuses of KSW_attendance_leave grouped the way the report counts
# them. A missing punch is shown as its own exception (Dec 2026).
_PRESENT = ('present', 'late', 'early', 'late_early', 'excused', 'missing')
_STATUS_AR = {
    'present': 'حاضر', 'late': 'متأخر', 'early': 'خروج مبكر', 'late_early': 'متأخر وخروج مبكر',
    'missing': 'بصمة ناقصة', 'absent': 'غائب', 'covered': 'إجازة', 'excused': 'تأخير/خروج مبكر بعذر',
    'rest': 'راحة مدفوعة', 'holiday': 'عطلة رسمية', 'none': 'لا يوجد سجل', 'leave': 'إجازة',
}


class AttendanceReportWizard(models.TransientModel):
    """Monthly Attendance Report (Dec 2026 revision, on the KSW print kit).

    One employee's month the way a timecard prints in SAP or Oracle: the day,
    one status, the punches, the minutes that cost money, the deduction, and
    what covers the day; a summary; the statement the employee signs. A
    second scope prints a department's month as one summary table.
    """
    _name = 'attendance.report.wizard'
    _description = 'Monthly Attendance Report Wizard'

    scope = fields.Selection([
        ('employee', 'One employee'),
        ('department', 'A department (summary)'),
    ], string='Print', default='employee', required=True)
    employee_id = fields.Many2one('hr.employee', string='Employee')
    department_id = fields.Many2one('hr.department', string='Department')
    month = fields.Selection([
        ('1', 'January'), ('2', 'February'), ('3', 'March'),
        ('4', 'April'), ('5', 'May'), ('6', 'June'),
        ('7', 'July'), ('8', 'August'), ('9', 'September'),
        ('10', 'October'), ('11', 'November'), ('12', 'December'),
    ], string='Month', required=True,
       default=lambda self: str(fields.Date.context_today(self).month))
    year = fields.Integer(
        string='Year', required=True,
        default=lambda self: fields.Date.context_today(self).year,
    )

    def action_print(self):
        self.ensure_one()
        if self.scope == 'employee' and not self.employee_id:
            raise UserError(_('Choose the employee.'))
        if self.scope == 'department' and not self.department_id:
            raise UserError(_('Choose the department.'))
        self._check_reader()
        return self.env.ref(
            'KSW_attendance_report.action_report_monthly_attendance'
        ).report_action(self)

    # ------------------------------------------------------------------
    # Who may print whom
    # ------------------------------------------------------------------
    def _is_hr(self):
        return self.env.su or self.env.user.has_group('hr.group_hr_user')

    def _check_reader(self):
        """HR prints anyone; a supervisor their own team (the sheets they manage)."""
        if self._is_hr():
            return
        employees = self._employees()
        team = self.env['hr.employee'].sudo().search([('parent_id.user_id', '=', self.env.uid)])
        if employees - team:
            raise AccessError(_('You can print the attendance of your own team only.'))

    def _employees(self):
        self.ensure_one()
        if self.scope == 'department':
            return self.env['hr.employee'].sudo().search(
                [('department_id', 'child_of', self.department_id.id)], order='name')
        return self.employee_id.sudo()

    # ------------------------------------------------------------------
    # Report data (called from the QWeb template)
    # ------------------------------------------------------------------
    def get_report_data(self):
        self.ensure_one()
        self._check_reader()
        month, year = int(self.month), self.year
        first = date(year, month, 1)
        month_en = format_date(self.env(context={'lang': 'en_US'}), first, date_format='MMMM y')
        month_ar = format_date(self.env(context={'lang': 'ar_001'}), first, date_format='MMMM y')
        employees = self._employees()
        show_money = self._is_hr()
        sheets = [self._employee_month(emp, year, month, show_money) for emp in employees]
        return {
            'scope': self.scope,
            'company': self.env.company,
            'month_en': month_en, 'month_ar': month_ar,
            'department': self.department_id,
            'sheets': sheets,
            'show_money': show_money,
            'printed_by': self.env.user.name,
            'printed_on': fields.Date.context_today(self),
        }

    def _employee_month(self, employee, year, month, show_money):
        num_days = monthrange(year, month)[1]
        date_from, date_to = date(year, month, 1), date(year, month, num_days)
        emp_tz = self._get_employee_tz(employee)
        today = fields.Date.context_today(self)
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', '=', employee.id), ('state', '=', 'validate'),
            ('date_from', '<=', dt.combine(date_to, dt.max.time())),
            ('date_to', '>=', dt.combine(date_from, dt.min.time()))])
        sheet = self._sheet(employee, year, month)
        source = 'sheet' if sheet else 'device'
        by_date = {}
        if not sheet:
            atts = self.env['hr.attendance'].sudo().search([
                ('employee_id', '=', employee.id),
                ('check_in', '>=', dt.combine(date_from, dt.min.time()) - timedelta(days=1)),
                ('check_in', '<', dt.combine(date_to + timedelta(days=1), dt.min.time()))], order='check_in')
            for att in atts:
                day = att.check_in.date() if att.x_is_absent else \
                    pytz.utc.localize(att.check_in).astimezone(emp_tz).date()
                if date_from <= day <= date_to:
                    by_date.setdefault(day, []).append(att)
        lines = {l.date: l for l in sheet.line_ids} if sheet else {}
        has_money = show_money and 'x_deduction_amount' in self.env['hr.attendance']._fields
        status_en = dict(self.env['hr.attendance']._fields['x_day_status']._description_selection(
            self.env(context={'lang': 'en_US'})))
        status_en.update({'none': 'No record', 'leave': 'Time off'})
        days, t = [], dict.fromkeys(
            ('present', 'absent', 'leave', 'rest', 'holiday', 'missing', 'late', 'early', 'worked', 'deduction'), 0)
        for n in range(1, num_days + 1):
            d = date(year, month, n)
            leave_name = self._get_leave_name(leaves, d)
            row = {'date': d.strftime('%d/%m'), 'day': d.strftime('%a'), 'status': '', 'tone': '',
                   'in': '', 'out': '', 'worked': 0.0, 'late': 0, 'early': 0, 'deduction': 0.0, 'note': ''}
            if sheet:
                line = lines.get(d)
                if not line:
                    key = 'none' if d <= today else ''
                elif 'x_leave_id' in line._fields and line.x_leave_id:
                    key = 'leave'
                    row['note'] = line.x_leave_id.holiday_status_id.name or ''
                elif not line.is_workday:
                    key = 'rest'
                elif d > today:
                    key = ''
                else:
                    key = 'present' if line.is_attended else 'absent'
            else:
                recs = by_date.get(d, [])
                main = next((a for a in recs if a.x_day_status in ('absent', 'missing', 'late', 'early', 'late_early')),
                            recs[0] if recs else None)
                if main is None:
                    key = 'leave' if leave_name else ('none' if d <= today else '')
                else:
                    key = main.x_day_status
                    if key in _PRESENT:
                        ci, co = self._format_times(recs[0], emp_tz)[0], self._format_times(recs[-1], emp_tz)[1]
                        row['in'], row['out'] = ci, ('' if key == 'missing' or co == ci else co)
                    row['worked'] = sum(a.x_net_worked_hours or 0.0 for a in recs if a.x_day_status in _PRESENT)
                    row['late'] = int(sum(a.x_net_late_minutes or 0 for a in recs))
                    row['early'] = int(sum(a.x_net_early_leave_minutes or 0 for a in recs))
                    if has_money:
                        row['deduction'] = sum(a.x_deduction_amount or 0.0 for a in recs)
                    if key == 'holiday':
                        row['note'] = main.x_public_holiday_id.name or ''
                    elif key in ('covered', 'excused'):
                        row['note'] = leave_name or _('Time off')
                    elif key == 'missing':
                        row['note'] = _('One punch only')
            row['status'] = ('%s · %s' % (status_en.get(key, ''), _STATUS_AR.get(key, ''))) if key else '—'
            row['tone'] = ('pos' if key in ('present', 'excused') else
                           'neg' if key in ('absent', 'missing') else
                           'warn' if key in ('late', 'early', 'late_early') else
                           'kd-muted' if key in ('rest', 'holiday', 'none', '') else '')
            if key in _PRESENT:
                t['present'] += 1
            if key == 'absent':
                t['absent'] += 1
            if key in ('covered', 'leave'):
                t['leave'] += 1
            if key == 'rest':
                t['rest'] += 1
            if key == 'holiday':
                t['holiday'] += 1
            if key == 'missing':
                t['missing'] += 1
            t['late'] += row['late']
            t['early'] += row['early']
            t['worked'] += row['worked']
            t['deduction'] += row['deduction']
            days.append(row)
        return {
            'employee': employee, 'source': source, 'sheet': sheet, 'days': days, 'totals': t,
            'has_money': has_money,
            'schedule': employee.resource_calendar_id.name or '',
        }

    def _sheet(self, employee, year, month):
        if not getattr(employee, 'x_is_attendance_sheet', False):
            return None
        return self.env['ksw.attendance.sheet'].sudo().search([
            ('employee_id', '=', employee.id), ('month', '=', str(month)), ('year', '=', year)], limit=1) or None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _get_employee_tz(self, employee):
        tz_name = (
            employee.resource_calendar_id.tz
            or employee.tz
            or employee.company_id.resource_calendar_id.tz
            or 'UTC'
        )
        return pytz.timezone(tz_name)

    def _format_times(self, att, emp_tz):
        ci_str = co_str = ''
        if att.check_in:
            ci_str = pytz.utc.localize(att.check_in).astimezone(emp_tz).strftime('%H:%M')
        if att.check_out:
            co_str = pytz.utc.localize(att.check_out).astimezone(emp_tz).strftime('%H:%M')
        return ci_str, co_str

    def _get_leave_name(self, leaves, check_date):
        check_start = dt.combine(check_date, dt.min.time())
        check_end = dt.combine(check_date, dt.max.time())
        for leave in leaves:
            if leave.date_from <= check_end and leave.date_to >= check_start:
                return leave.holiday_status_id.name or _('Time off')
        return ''


class KswAttendanceSheet(models.Model):
    _inherit = 'ksw.attendance.sheet'

    def action_print_month(self):
        """The Monthly Attendance Report of this sheet's employee and month."""
        self.ensure_one()
        wiz = self.env['attendance.report.wizard'].create({
            'scope': 'employee', 'employee_id': self.employee_id.id, 'month': self.month, 'year': self.year})
        return wiz.action_print()
