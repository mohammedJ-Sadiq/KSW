import re
from datetime import datetime as dt, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.fields import Domain

# One word for the day: English, Arabic, tone on the paper, and where the
# month's totals count it. The first ten are the statuses of
# KSW_attendance_leave; the others are days it has no row for, or days the
# attendance sheet knows more about.
DAY_STATUS = {
    'present':    ('Present', 'حاضر', 'pos', 'present'),
    'late':       ('Late', 'متأخر', 'warn', 'present'),
    'early':      ('Left early', 'خروج مبكر', 'warn', 'present'),
    'late_early': ('Late, left early', 'تأخير وخروج مبكر', 'warn', 'present'),
    'excused':    ('Late/early excused', 'بعذر', 'pos', 'present'),
    'missing':    ('Missing punch', 'بصمة ناقصة', 'neg', 'present'),
    'absent':     ('Absent', 'غائب', 'neg', 'absent'),
    'covered':    ('On time off', 'إجازة', '', 'leave'),
    'rest':       ('Rest day', 'راحة', 'kd-muted', 'rest'),
    'holiday':    ('Public holiday', 'عطلة رسمية', 'kd-muted', 'rest'),
    'unpaid':     ('Unpaid time off', 'إجازة غير مدفوعة', 'neg', 'leave'),
    # Two rest days nobody is paid for, and not the same thing: the first is
    # deducted as an absence, the second lies outside the pay period.
    'rest_lost':  ('Rest day, deducted', 'راحة مخصومة', 'neg', 'absent'),
    'rest_unpaid': ('Rest day, not paid', 'راحة غير مدفوعة', 'neg', 'rest'),
    'settled':    ('Paid with the vacation', 'صُرف مع الإجازة', 'kd-muted', 'leave'),
    'none':       ('No record', 'لا يوجد سجل', 'neg', 'absent'),
    'outside':    ('Not employed', 'خارج مدة العقد', 'kd-muted', ''),
    'coming':     ('', '', 'kd-muted', ''),
}
PUNCHED = ('present', 'late', 'early', 'late_early', 'excused', 'missing')
FULL_DAY = ('absent', 'unpaid', 'rest_lost', 'none')
DAY_AR = ('الاثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة', 'السبت', 'الأحد')


def hhmm(hour):
    minutes = round((hour or 0.0) * 60)
    return '%02d:%02d' % (minutes // 60 % 24, minutes % 60)


class AttendanceReportWizard(models.TransientModel):
    """One employee's month, day by day, in the money payroll would take.

    Every rule here is payroll's own (KSW_payroll ``hr.payslip``), so that the
    paper the employee signs and the payslip say the same thing:

    * a day with no record at all is an absence, unless a paid leave, the
      vacation payslip or the contract dates answer for it (it was printed as
      "No record" at no cost: KSWCO 1309, Nov 2026, 1,820 against 2,100);
    * an absence-only pay structure is never charged for lateness;
    * an absent short Saturday loses only its scheduled hours;
    * an attendance-sheet day marked absent costs a day's pay.
    """
    _inherit = 'attendance.report.wizard'

    # ------------------------------------------------------------------
    # What the month is read from
    # ------------------------------------------------------------------
    @api.model
    def _month_records(self, employees, first, last):
        """Everything the month is read from, one query a table: {name: {employee
        id: records}}. An hourly or attendance-issue request excuses minutes,
        never the day, so only whole-day time off is read as such."""
        def by_employee(records):
            return {employee.id: group for employee, group in records.grouped('employee_id').items()}

        slips = self.env['hr.payslip'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', '=', 'done'),
            ('date_from', '<=', last), ('date_to', '>=', first)], order='id')
        taken = {}
        for line in self.env['hr.payslip.line'].sudo().search_fetch(
                [('slip_id', 'in', slips.ids), ('code', '=', 'ATTDED')], ['slip_id', 'amount', 'quantity', 'rate']):
            taken[line.slip_id.id] = taken.get(line.slip_id.id, 0.0) - line.total
        return {
            'sheets': by_employee(self.env['ksw.attendance.sheet'].sudo().search([
                ('employee_id', 'in', employees.filtered('x_is_attendance_sheet').ids),
                ('month', '=', str(first.month)), ('year', '=', first.year)])),
            'attendances': by_employee(self.env['hr.attendance'].sudo().search([
                ('employee_id', 'in', employees.ids),
                ('check_in', '>=', dt.combine(first, dt.min.time()) - timedelta(days=1)),
                ('check_in', '<', dt.combine(last, dt.min.time()) + timedelta(days=2))], order='check_in')),
            'leaves': by_employee(self.env['hr.leave'].sudo().search([
                ('employee_id', 'in', employees.ids), ('state', '=', 'validate'),
                ('request_unit_hours', '=', False),
                ('holiday_status_id.is_attendance_issue', '!=', True),
                ('request_date_from', '<=', last), ('request_date_to', '>=', first)])),
            'payslips': by_employee(slips),
            'taken': taken,
            'schedules': {},
        }

    @api.model
    def _days_of(self, records, first, last, span):
        """{day: records} of the month, *span* giving a record's first and last day."""
        by_day = {}
        for record in records:
            day, end = span(record)
            day = max(first, day)
            while day <= min(last, end):
                by_day.setdefault(day, []).append(record)
                day += timedelta(days=1)
        return by_day

    @api.model
    def _planned(self, employee, calendar, day, schedules):
        """The scheduled hours of the day. They depend on the calendar and the
        date only, so one print reads each once (*schedules* is its memory)."""
        key = (calendar.id, day)
        if key not in schedules:
            schedules[key] = self.env['ksw.attendance.sheet'].sudo()._get_work_schedule(
                employee, day, preloaded_group_lines=calendar.calendar_group_ids.line_ids)
        return schedules[key]

    @staticmethod
    def _local(moment, tz):
        return pytz.utc.localize(moment).astimezone(tz)

    @api.model
    def _reads_arabic(self):
        return (self.env.lang or '').startswith('ar')

    @api.model
    def _leave_label(self, leave):
        """KSWCO types are named "Sick Leave (إجازة مرضية)": the note keeps the
        reader's half, so that the day stays on one line."""
        name = leave.holiday_status_id.name or ''
        both = re.match(r'(.+?)\s*\(([^)]*[\u0600-\u06FF][^)]*)\)\s*$', name)
        return both.group(2 if self._reads_arabic() else 1) if both else name

    @api.model
    def _settled_rest_days(self, lines):
        """Unpaid rest days of the sheet lying between days a vacation settled:
        the vacation answers for them too, though only its workdays carry the
        mark."""
        def settled(line):
            return bool(line.x_settled_leave_id or (
                line.x_leave_id and line.x_leave_id.holiday_status_id.is_annual_leave))
        ordered = [lines[day] for day in sorted(lines)]
        found, before = set(), None
        for index, line in enumerate(ordered):
            if line.is_workday:
                before = line
            elif not line.is_attended:
                after = next((l for l in ordered[index + 1:] if l.is_workday), None)
                around = [l for l in (before, after) if l]
                if around and all(settled(l) for l in around):
                    found.add(line.date)
        return found

    # ------------------------------------------------------------------
    # The month
    # ------------------------------------------------------------------
    @api.model
    def _employee_month(self, employee, first, last, show_money, records=None):
        employee = employee.sudo()
        records = records or self._month_records(employee, first, last)
        Sheet = self.env['ksw.attendance.sheet'].sudo()
        Payslip = self.env['hr.payslip'].sudo()
        today = fields.Date.context_today(self)
        tz = Sheet._get_employee_tz(employee)
        calendar = Sheet._get_employee_calendar(employee)

        def punch_day(att):
            # A punch by the employee's own clock, an absence marker (00:00
            # UTC) by its date.
            day = (att.check_in if att.x_is_absent else self._local(att.check_in, tz)).date()
            return day, day

        sheet = records['sheets'].get(employee.id, Sheet)[:1]
        lines = {line.date: line for line in sheet.line_ids}
        settled_rest = self._settled_rest_days(lines)
        attendances = {} if sheet else self._days_of(
            records['attendances'].get(employee.id, ()), first, last, punch_day)
        leaves = {day: found[-1] for day, found in self._days_of(
            records['leaves'].get(employee.id, ()), first, last,
            lambda leave: (leave.request_date_from, leave.request_date_to)).items()}
        slips = records['payslips'].get(employee.id, Payslip)
        # A revision restates the whole month: the last one replaces the rest.
        slips = slips.filtered('x_is_revision')[-1:] or slips
        has_record = bool(sheet or attendances)

        version = employee.current_version_id
        structure = slips[-1:].struct_id or version.struct_id
        absence_only = bool(structure.x_absence_only_deduction)
        daily = Payslip.new({'version_id': version.id, 'date_from': first}).x_daily_wage
        outside = Payslip._dates_outside_contract(employee, first, last)
        paid_leave = set() if sheet else Payslip._paid_leave_dates(employee, first, last)
        short_saturdays, extension_hours = (set(), 0.0) if sheet or absence_only else \
            Payslip._saturday_weekend_extension(employee, calendar, first, last)
        # Until Dec 2026 a 40-hour schedule's Saturday was deducted and paid
        # back on the same payslip: nothing was lost, so nothing is shown.
        saturday_credit = sum(slips.worked_days_line_ids.filtered(
            lambda w: w.code == 'SAT_OT').mapped('amount'))

        days = []
        totals = dict.fromkeys(('present', 'absent', 'leave', 'rest', 'missing', 'undecided', 'late', 'early',
                                'worked', 'full_days', 'full_amount', 'minutes', 'minutes_amount',
                                'deduction', 'vacation_days', 'outside_days'), 0)
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            planned = self._planned(employee, calendar, day, records['schedules'])
            row = {'day': day, 'planned': '', 'in': '', 'out': '', 'worked': 0.0, 'late': 0, 'early': 0,
                   'deduction': 0.0, 'note': ''}
            if planned:
                row['planned'] = '%s – %s' % (hhmm(planned['hour_from']), hhmm(planned['hour_to']))
            leave = leaves.get(day)
            if sheet:
                key = self._sheet_day(row, day, lines.get(day), leave, today, outside)
                if key == 'rest_lost' and day in settled_rest:
                    key = 'settled'
            elif attendances.get(day):
                key = self._device_day(row, attendances[day], leave, tz, absence_only)
            elif day in outside:
                key = 'outside'
            elif leave:
                key = 'covered' if day in paid_leave or leave.holiday_status_id.is_annual_leave else 'unpaid'
                row['note'] = self._leave_label(leave)
            elif day >= today:
                key = 'coming'
            elif saturday_credit and day.weekday() == 5 and not planned:
                key = 'rest'
            else:
                key = 'none'
                row['note'] = _('Counted as absent')

            # What the screen opens from the day (the paper has no use for them).
            row.setdefault('leave_id', leave.id if leave else False)
            row.setdefault('attendance_id', False)

            if key in FULL_DAY:
                row['deduction'] = daily
                if day in short_saturdays:
                    row['deduction'] = max(0.0, daily - daily / 8.0 * extension_hours)
                    row['note'] = row['note'] or _('Scheduled hours only')
                totals['full_days'] += 1
                totals['full_amount'] += row['deduction']
            elif row['deduction']:
                totals['minutes'] += row['late'] + row['early']
                totals['minutes_amount'] += row['deduction']
            if not show_money:
                row['deduction'] = 0.0
            label, arabic, row['tone'], bucket = DAY_STATUS[key]
            row.update(key=key, label=arabic if self._reads_arabic() else label, status=' · '.join(filter(None, (label, arabic))) or '—',
                       date=day.strftime('%d/%m'), day_name='%s · %s' % (day.strftime('%a'), DAY_AR[day.weekday()]))
            if bucket:
                totals[bucket] += 1
            totals['missing'] += key == 'missing'
            # Days the payslip leaves out for another reason than attendance.
            if key == 'outside':
                totals['outside_days'] += 1
            elif key in ('settled', 'rest_unpaid') or (leave and leave.holiday_status_id.is_annual_leave):
                totals['vacation_days'] += 1
            for column in ('late', 'early', 'worked', 'deduction'):
                totals[column] += row[column]
            totals['undecided'] += bool(row.setdefault('undecided', False))
            days.append(row)

        return {
            'employee': employee, 'sheet': sheet, 'source': 'sheet' if sheet else 'device',
            'has_record': has_record, 'days': days, 'totals': totals, 'has_money': show_money,
            'daily': daily, 'schedule': calendar.name or '', 'absence_only': absence_only,
            'payslips': self._payslip_figures(
                slips, records['taken'], totals, daily, saturday_credit, sheet, last < today) if show_money else [],
        }

    @api.model
    def _sheet_day(self, row, day, line, leave, today, outside):
        """A day of the supervisor's monthly sheet: attended or not, no punches."""
        if not line:
            return 'outside' if day in outside else 'coming'
        if line.is_attended:
            if leave:
                row['note'] = self._leave_label(leave)
                return 'covered'
            return 'coming' if day > today else 'present' if line.is_workday else 'rest'
        # The vacation's own days, its Fridays included; then the other days of
        # the month it settled (a vacation marks the whole sheet month absent).
        locked = line.x_leave_id or leave
        row['leave_id'] = locked.id if locked else False
        if locked and not locked.holiday_status_id.is_annual_leave:
            row['note'] = self._leave_label(locked)
            return 'unpaid'
        if leave or locked:
            row['note'] = self._leave_label(leave or locked)
            return 'covered'
        if line.x_settled_leave_id:
            return 'settled'
        return 'absent' if line.is_workday else 'rest_lost'

    @api.model
    def _device_day(self, row, atts, leave, tz, absence_only):
        """A day read from the fingerprint device."""
        main = next((a for a in atts if a.x_is_exception), atts[0])
        key = main.x_day_status
        linked = main.x_leave_ids.filtered(lambda l: l.state == 'validate')[:1] or leave
        row.update(attendance_id=main.id, leave_id=linked.id if linked else False)
        if key in PUNCHED:
            start, end = self._local(atts[0].check_in, tz), atts[-1].check_out
            row['in'] = start.strftime('%H:%M')
            if end and end != atts[-1].check_in:
                end = self._local(end, tz)
                # A night shift ends on the next day.
                row['out'] = end.strftime('%H:%M') + ('+1' if end.date() > start.date() else '')
        punched = [a for a in atts if a.x_day_status in PUNCHED]
        row['worked'] = sum(a.x_net_worked_hours or 0.0 for a in punched)
        row['late'] = round(sum(a.x_net_late_minutes or 0.0 for a in punched))
        row['early'] = round(sum(a.x_net_early_leave_minutes or 0.0 for a in punched))
        excused = round(sum((a.x_late_minutes or 0.0) + (a.x_early_leave_minutes or 0.0)
                            for a in punched)) - row['late'] - row['early']
        if key == 'absent':
            unpaid = main.x_leave_ids.filtered(lambda l: l.state == 'validate')[:1] or leave
            if unpaid:
                row['note'] = self._leave_label(unpaid)
                return 'unpaid'
            return key
        if absence_only:
            row['note'] = _('Lateness not deducted') if row['late'] or row['early'] else ''
        else:
            row['deduction'] = sum(a.x_deduction_amount or 0.0 for a in punched)
        if key == 'holiday':
            row['note'] = main.x_public_holiday_id.name or ''
        elif key == 'covered':
            row['note'] = self._leave_label(main.x_leave_ids[:1] or leave) if (main.x_leave_ids or leave) else ''
        elif key == 'excused' or (key == 'missing' and excused):
            row['note'] = _('%(minutes)s min excused', minutes=excused)
        elif key == 'missing' and absence_only:
            row['note'] = _('One punch only')
        elif key == 'missing':
            row['undecided'] = not main.x_missing_decision
            row['note'] = {'deduct': _('One punch, deducted'), 'lapsed': _('One punch, paid')}.get(
                main.x_missing_decision, _('One punch, to be decided'))
        return key

    @api.model
    def _payslip_figures(self, slips, taken, totals, daily, saturday_credit, sheet, month_over):
        """What each confirmed payslip of the month left unpaid for attendance;
        with a single payslip and the month over, whether this record says the
        same.

        A payslip also leaves out the vacation days, which the vacation balance
        pays, and the days outside the contract: as absences before Dec 2026,
        as days not in the pay period since. They are not a difference. Two
        payslips in one month (the vacation's, then the return's) each leave
        out the other's days: both are shown and nothing is judged.
        """
        figures = []
        for slip in slips:
            off_days = sum(slip.worked_days_line_ids.filtered(
                lambda w: w.code == 'OFF_PERIOD').mapped('number_of_days'))
            figures.append({
                'id': slip.id, 'number': slip.number or slip.name or '', 'taken': taken.get(slip.id, 0.0),
                'off_amount': off_days * daily, 'difference': 0.0, 'unreleased': False,
                # The same in figures, for the screen to word in the reader's language.
                'off_days': off_days, 'saturday_credit': 0.0, 'elsewhere': 0, 'elsewhere_amount': 0.0,
                'elsewhere_kind': '',
                # What the figure holds besides attendance: (English, Arabic).
                'notes': [('%d more days outside the pay period' % off_days,
                           '%d يوم خارج فترة الراتب' % off_days)] if off_days else []})
        if len(figures) != 1 or not month_over:
            return figures
        figure = figures[0]
        record = totals['full_amount'] + totals['minutes_amount']
        due = figure['taken'] + figure['off_amount'] - saturday_credit
        elsewhere = min(totals['vacation_days'] + totals['outside_days'],
                        max(0, round((due - record) / daily))) if daily else 0
        figure['due'] = round(due - elsewhere * daily)
        if saturday_credit:
            figure['saturday_credit'] = saturday_credit
            figure['notes'].append(('Saturdays paid back: {:,.2f}'.format(saturday_credit),
                                    'أيام السبت المعادة'))
        if elsewhere and not figure['off_amount']:
            figure.update(
                elsewhere=elsewhere, elsewhere_amount=elsewhere * daily,
                elsewhere_kind='vacation' if not totals['outside_days'] else
                'outside' if not totals['vacation_days'] else 'both')
            english, arabic = ('vacation days', 'أيام إجازة') if not totals['outside_days'] else \
                ('days outside the contract', 'أيام خارج مدة العقد') if not totals['vacation_days'] else \
                ('days of vacation or outside the contract', 'أيام إجازة أو خارج العقد')
            figure['notes'].append(('includes {} {}: {:,.2f}'.format(elsewhere, english, elsewhere * daily),
                                    'يشمل %s' % arabic))
        # Payroll rounds each day to the riyal: a few riyals are no difference.
        gap = figure['due'] - record
        if abs(gap) > max(5.0, 1.0 + 0.5 * (totals['full_days'] + elsewhere)):
            figure['difference'] = gap
            # Payroll pays nothing on a sheet nobody confirmed.
            figure['unreleased'] = bool(sheet) and sheet.state != 'confirmed'
        return figures

    # ------------------------------------------------------------------
    # Everyone the month concerns
    # ------------------------------------------------------------------
    @api.model
    def _month_staff(self, domain, first, last):
        """Active employees, and those who left since but worked in the month."""
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        worked = self.env['hr.attendance'].sudo()._search([('date', '>=', first), ('date', '<=', last)])
        return Employee.search(Domain(domain) & (
            Domain('active', '=', True) | Domain('attendance_ids', 'in', worked)), order='name')
