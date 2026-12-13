"""Data for the Attendances overview page.

Read as the calling user, so the record rules decide the scope: a supervisor
sees their team, HR and the attendance administrators see everyone they
already read. Every figure carries the domain of the records behind it.
"""
from calendar import monthrange
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import format_date

_AUDIENCE = (
    'hr.group_hr_user', 'hr_attendance.group_hr_attendance_officer', 'hr_attendance.group_hr_attendance_user',
    'hr_attendance.group_hr_attendance_manager', 'KSW_attendance_sheet.group_attendance_sheet_supervisor',
    'KSW_attendance_sheet.group_attendance_sheet_manager', 'KSW_base_security.group_hr_attendance_supervisor',
)
_EXCEPTION_KEYS = ('absent', 'missing', 'late_early')


class KswAttendanceDashboard(models.AbstractModel):
    _name = 'ksw.attendance.dashboard'
    _description = 'Attendance Overview'

    @api.model
    def get_attendance_data(self, month_offset=0):
        user = self.env.user
        if not self.env.su and not any(user.has_group(g) for g in _AUDIENCE):
            raise AccessError(self.env._('The attendance overview is for supervisors, HR and the attendance roles.'))
        Att = self.env['hr.attendance']
        Sheet = self.env['ksw.attendance.sheet']
        today = fields.Date.context_today(self)
        start = today.replace(day=1) + relativedelta(months=int(month_offset or 0))
        end = start.replace(day=monthrange(start.year, start.month)[1])
        in_month = [('date', '>=', fields.Date.to_string(start)), ('date', '<=', fields.Date.to_string(end))]
        is_current = start == today.replace(day=1)

        def count(domain):
            return Att.search_count(domain)

        status_domains = {
            'absent': [('x_day_status', '=', 'absent')],
            'missing': [('x_day_status', '=', 'missing')],
            'late_early': [('x_day_status', 'in', ('late', 'early', 'late_early'))],
        }
        tiles = {key: {'count': count(in_month + dom), 'domain': in_month + dom}
                 for key, dom in status_domains.items()}
        minutes = Att._read_group(in_month, [], ['x_net_late_minutes:sum', 'x_net_early_leave_minutes:sum'])[0]
        tiles['minutes'] = {'late': int(minutes[0] or 0), 'early': int(minutes[1] or 0),
                            'domain': in_month + status_domains['late_early']}

        show_money = 'x_deduction_amount' in Att._fields and (self.env.su or user.has_group('hr.group_hr_user'))
        if show_money:
            amount = Att._read_group(in_month, [], ['x_deduction_amount:sum'])[0][0] or 0.0
            tiles['deduction'] = {'amount': amount, 'domain': in_month + [('x_deduction_amount', '>', 0)]}

        # Today (current month only): who punched, out of the fingerprint employees.
        today_tile = None
        if is_current:
            punched_domain = [('date', '=', fields.Date.to_string(today)), ('employee_id.x_is_attendance_sheet', '=', False),
                              ('x_day_status', 'in', ('present', 'late', 'early', 'late_early', 'missing', 'excused'))]
            employees = self.env['hr.employee'].search([('x_is_attendance_sheet', '=', False)]) \
                if 'x_is_attendance_sheet' in self.env['hr.employee']._fields else self.env['hr.employee']
            punched = len(Att._read_group(punched_domain, ['employee_id']))
            today_tile = {'punched': punched, 'of': len(employees), 'domain': punched_domain}

        # Sheets of the month: sent to payroll / still to send, and what closed unsent.
        sheet_month = [('month', '=', str(start.month)), ('year', '=', start.year)]
        sheets_total = Sheet.search_count(sheet_month)
        sheets_done = Sheet.search_count(sheet_month + [('state', '=', 'confirmed')])
        overdue = [s for s in Sheet.search([('state', '=', 'draft')]) if (s.year, int(s.month)) < (today.year, today.month)]
        sheets = {
            'total': sheets_total, 'done': sheets_done, 'domain': sheet_month,
            'todo_domain': sheet_month + [('state', '=', 'draft')],
            'overdue': len(overdue), 'overdue_domain': [('id', 'in', [s.id for s in overdue])],
            'mine': Sheet.search_count([('x_is_pending_my_action', '=', True)]),
        }
        by_manager = []
        for manager, cnt in Sheet._read_group(sheet_month + [('state', '=', 'draft')], ['manager_id'], ['__count'],
                                              order='__count desc', limit=8):
            by_manager.append({'name': manager.name or self.env._('No manager'), 'count': cnt,
                               'domain': sheet_month + [('state', '=', 'draft'), ('manager_id', '=', manager.id)]})

        # Day by day: absences, missing punches, late or early.
        labels, series = [], {k: [] for k in _EXCEPTION_KEYS}
        grouped = {}
        for day, status, cnt in Att._read_group(in_month + [('x_is_exception', '=', True)],
                                                ['date:day', 'x_day_status'], ['__count']):
            key = 'late_early' if status in ('late', 'early', 'late_early') else status
            grouped[(day, key)] = grouped.get((day, key), 0) + cnt
        d = start
        while d <= min(end, today if is_current else end):
            labels.append(str(d.day))
            for k in _EXCEPTION_KEYS:
                series[k].append(grouped.get((d, k), 0))
            d += timedelta(days=1)

        def rows(groupby, limit=8):
            out = []
            for rec, cnt in Att._read_group(in_month + [('x_is_exception', '=', True)], [groupby], ['__count'],
                                            order='__count desc', limit=limit):
                out.append({'name': rec.display_name or self.env._('None'), 'count': cnt,
                            'domain': in_month + [('x_is_exception', '=', True), (groupby, '=', rec.id)]})
            return out

        devices = []
        if self.env.su or user.has_group('hr_attendance.group_hr_attendance_manager') or user.has_group('hr.group_hr_user'):
            now = fields.Datetime.now()
            for dev in self.env['biometric.device.details'].sudo().search([]):
                last = dev.last_download_time
                hours = round((now - last).total_seconds() / 3600, 1) if last else None
                devices.append({'name': dev.name, 'hours': hours,
                                'last': fields.Datetime.context_timestamp(self, last).strftime('%d/%m %H:%M') if last else ''})

        return {
            'month_label': format_date(self.env, start, date_format='MMMM y'),
            'is_current': is_current,
            'tiles': tiles,
            'today': today_tile,
            'sheets': sheets,
            'by_manager': by_manager,
            'trend': {'labels': labels, 'series': series},
            'by_department': rows('department_id'),
            'by_employee': rows('employee_id'),
            'devices': devices,
            'show_money': show_money,
            'currency': {'symbol': self.env.company.currency_id.symbol, 'position': self.env.company.currency_id.position,
                         'digits': self.env.company.currency_id.decimal_places},
        }
