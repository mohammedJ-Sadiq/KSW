"""Data for the Time Off overview page.

Read as the calling user, so the record rules decide the scope: a manager sees
their team, HR and the GM everyone they already read. Every figure carries the
domain of the records behind it.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.fields import Domain
from odoo.tools.misc import format_date

_AUDIENCE = (
    'hr.group_hr_user', 'hr_holidays.group_hr_holidays_user', 'hr_holidays.group_hr_holidays_responsible',
    'KSW_annual_leave.group_leave_supervisor', 'KSW_annual_leave.group_leave_supervisor_cascading',
    'KSW_annual_leave.group_annual_leave_hr', 'KSW_annual_leave.group_annual_leave_acc',
    'KSW_annual_leave.group_annual_leave_gm',
)
_OPEN = ('manager', 'hr', 'gm', 'acc', 'gm_final', 'file')


class KswLeaveDashboard(models.AbstractModel):
    _name = 'ksw.leave.dashboard'
    _description = 'Time Off Overview'

    @api.model
    def get_leave_data(self):
        user = self.env.user
        if not self.env.su and not any(user.has_group(g) for g in _AUDIENCE):
            raise AccessError(self.env._('The time off overview is for managers, HR, Accounting and the GM.'))
        Leave = self.env['hr.leave']
        today = fields.Date.context_today(self)
        week_end = today + timedelta(days=7)
        month_start = today.replace(day=1)
        approved = [('state', '=', 'validate')]
        away = approved + [('request_date_from', '<=', today), ('request_date_to', '>=', today),
                           ('holiday_status_id.request_unit', '!=', 'hour')]
        on_vacation = [('x_return_state', '=', 'on_vacation'), ('request_date_from', '<=', today),
                       ('request_date_to', '>=', today)]
        # On approved time off today, or away on a vacation the GM signed but HR has not filed yet.
        if 'x_return_state' in Leave._fields:
            away = list(Domain(away) | Domain(on_vacation))
        back = approved + [('request_date_to', '>=', today), ('request_date_to', '<', week_end),
                           ('holiday_status_id.request_unit', '!=', 'hour')]
        returns_due = [('x_return_state', '=', 'on_vacation'), ('request_date_to', '<', today - timedelta(days=2))]
        waiting = [('x_stage', 'in', _OPEN)]
        mine = [('x_is_pending_my_action', '=', True)]
        starts_soon = [('x_stage', 'in', _OPEN), ('request_date_from', '<=', today + timedelta(days=3))]

        # Approved only after the first day, this month (the vacation chain's Step 6 effect).
        late = []
        # x_step_since of an approved request is when it was approved.
        for lv in Leave.search(approved + [('x_step_since', '>=', fields.Datetime.to_string(month_start)),
                                           ('holiday_status_id.request_unit', '!=', 'hour')]):
            if lv.x_step_since and lv.request_date_from and lv.x_step_since.date() > lv.request_date_from:
                late.append(lv.id)

        steps = []
        labels = dict(Leave._fields['x_stage']._description_selection(self.env))
        for stage in _OPEN:
            recs = Leave.search([('x_stage', '=', stage)])
            oldest = max((r.x_step_days for r in recs), default=0)
            steps.append({'key': stage, 'label': labels[stage], 'count': len(recs), 'oldest': oldest,
                          'domain': [('x_stage', '=', stage)]})

        by_department = []
        for dept, cnt in Leave._read_group(away, ['department_id'], ['__count'], order='__count desc', limit=8):
            by_department.append({'name': dept.display_name or self.env._('No department'), 'count': cnt,
                                  'domain': away + [('department_id', '=', dept.id)]})
        by_type = []
        for ltype, cnt in Leave._read_group(away, ['holiday_status_id'], ['__count'], order='__count desc', limit=8):
            by_type.append({'name': ltype.display_name, 'count': cnt,
                            'domain': away + [('holiday_status_id', '=', ltype.id)]})

        # Approved requests per week starting in the last 8 weeks, by kind.
        labels_w, vac, sick, other = [], [], [], []
        start = today - timedelta(days=today.weekday() + 7 * 7)
        for i in range(8):
            a, b = start + timedelta(days=7 * i), start + timedelta(days=7 * (i + 1))
            dom = approved + [('request_date_from', '>=', a), ('request_date_from', '<', b),
                              ('holiday_status_id.request_unit', '!=', 'hour')]
            labels_w.append(format_date(self.env, a, date_format='d MMM'))
            vac.append(Leave.search_count(dom + [('holiday_status_id.is_annual_leave', '=', True)]))
            sick.append(Leave.search_count(dom + [('holiday_status_id.name', 'ilike', 'sick')]))
            other.append(Leave.search_count(dom) - vac[-1] - sick[-1])

        return {
            'today_label': format_date(self.env, today, date_format='EEEE d MMMM y'),
            'tiles': {
                'away': {'count': Leave.search_count(away), 'domain': away},
                'back': {'count': Leave.search_count(back), 'domain': back},
                'waiting': {'count': Leave.search_count(waiting), 'domain': waiting},
                'mine': {'count': Leave.search_count(mine), 'domain': mine},
                'starts_soon': {'count': Leave.search_count(starts_soon), 'domain': starts_soon},
                'returns_due': {'count': Leave.search_count(returns_due), 'domain': returns_due},
                'late': {'count': len(late), 'domain': [('id', 'in', late)]},
            },
            'steps': steps,
            'by_department': by_department,
            'by_type': by_type,
            'trend': {'labels': labels_w, 'vacation': vac, 'sick': sick, 'other': other},
        }
