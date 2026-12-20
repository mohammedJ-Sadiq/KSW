"""Data for the HR Desk overview: what is open and how old, what is late,
where it waits, what arrives and what is resolved, and how employees rate
it. Read as the calling user, so confidential requests count only for the
HR Desk Manager and their handler. Every figure carries its domain.

KPIs (Dec 2026, as ServiceNow HRSD and SAP's Employee Central Service Center
report them): resolved on time, solved first time, reopened, handed over,
approval time, fees; performance per category against its target, a handler
scorecard and how requests arrive. Rates average over the requests they
apply to (ksw.service.ticket.mixin._read_group_select)."""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import format_date

from .hr_desk import TEAM


class KswHrDeskDashboard(models.AbstractModel):
    _name = 'ksw.hr.desk.dashboard'
    _description = 'HR Desk Overview'

    @api.model
    def get_hr_desk_data(self):
        if not self.env.su and not self.env.user.has_group(TEAM):
            raise AccessError(self.env._('The HR Desk overview is for the HR Desk Team.'))
        T = self.env['ksw.hr.ticket']
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        month_start = fields.Datetime.to_datetime(today.replace(day=1))
        open_dom = [('is_closed', '=', False)]

        def count(domain):
            return T.search_count(domain)

        resolved_month = [('state', '=', 'resolved'), ('resolved_date', '>=', month_start)]
        hours = T.search(resolved_month).mapped('resolution_hours')
        hours.sort()
        median_days = round(hours[len(hours) // 2] / 24, 1) if hours else 0
        rated = T.search([('satisfaction', '!=', False), ('resolved_date', '>=', now - timedelta(days=90))])
        great = len(rated.filtered(lambda t: t.satisfaction == 'great'))

        by_category = [{'name': c.display_name, 'count': n, 'domain': open_dom + [('category_id', '=', c.id)]}
                       for c, n in T._read_group(open_dom, ['category_id'], ['__count'], order='__count desc', limit=8)]
        areas = dict(T._fields['category_group']._description_selection(self.env))
        by_area = [{'name': areas.get(g, g), 'count': n, 'domain': open_dom + [('category_group', '=', g)]}
                   for g, n in T._read_group(open_dom, ['category_group'], ['__count'], order='__count desc')]
        by_handler = []
        for u, n in T._read_group(open_dom + [('user_id', '!=', False)], ['user_id'], ['__count'],
                                  order='__count desc', limit=8):
            late = count(open_dom + [('user_id', '=', u.id), ('x_due_date', '<', now)])
            by_handler.append({'name': u.name, 'count': n, 'late': late,
                               'domain': open_dom + [('user_id', '=', u.id)]})
        oldest = [{'name': t.display_name, 'who': t.x_waiting_on or '', 'days': (now - t.create_date).days,
                   'late': t.is_overdue, 'domain': [('id', '=', t.id)]}
                  for t in T.search(open_dom, order='create_date asc', limit=8)]

        solved = [('x_kpi_solved', '=', True), ('resolved_date', '>=', month_start)]
        solved_count = count(solved)

        def avg(domain, measure):
            return T._read_group(domain, [], [measure + ':avg'])[0][0] or 0.0

        def pct(domain):
            return round(count(domain) * 100.0 / solved_count) if solved_count else 0
        reopened = solved + [('x_reopen_count', '>', 0)]
        handed_over = solved + [('x_handover_count', '>', 0)]
        fees = T._read_group(solved, [], ['fee_amount:sum', 'agent_fee:sum'])[0]
        approved = [('approved_date', '>=', month_start)]

        since_90 = now - timedelta(days=90)
        solved_90 = [('x_kpi_solved', '=', True), ('resolved_date', '>=', since_90)]
        categories_kpi = []
        for c, n, days, on_time in T._read_group(solved_90, ['category_id'],
                                                ['__count', 'x_resolution_days:avg', 'x_on_time_pct:avg'],
                                                order='__count desc', limit=10):
            categories_kpi.append({'name': c.display_name, 'count': n, 'days': round(days or 0.0, 1),
                                   'target': c.target_days, 'on_time': round(on_time or 0.0),
                                   'domain': solved_90 + [('category_id', '=', c.id)]})
        handlers_kpi = []
        for u, n, on_time, first, days in T._read_group(
                solved + [('user_id', '!=', False)], ['user_id'],
                ['__count', 'x_on_time_pct:avg', 'x_first_time_pct:avg', 'x_resolution_days:avg'],
                order='__count desc', limit=8):
            handlers_kpi.append({'name': u.name, 'count': n, 'on_time': round(on_time or 0.0),
                                 'first_time': round(first or 0.0), 'days': round(days or 0.0, 1),
                                 'domain': solved + [('user_id', '=', u.id)]})
        channels = dict(T._fields['channel']._description_selection(self.env))
        received_90 = [('create_date', '>=', since_90)]
        by_channel = [{'name': channels.get(ch, ch), 'count': n, 'domain': received_90 + [('channel', '=', ch)]}
                      for ch, n in T._read_group(received_90 + [('channel', '!=', False)], ['channel'], ['__count'],
                                                 order='__count desc')]

        weeks = []
        start = today - timedelta(days=today.weekday() + 7 * 7)
        for i in range(8):
            a = fields.Datetime.to_datetime(start + timedelta(days=7 * i))
            b = a + timedelta(days=7)
            weeks.append({'label': format_date(self.env, a.date(), date_format='d MMM'),
                          'received': count([('create_date', '>=', a), ('create_date', '<', b)]),
                          'resolved': count([('resolved_date', '>=', a), ('resolved_date', '<', b)])})
        return {
            'open': {'count': count(open_dom), 'domain': open_dom},
            'to_assign': {'count': count([('state', '=', 'new')]), 'domain': [('state', '=', 'new')]},
            'overdue': {'count': count(open_dom + [('x_due_date', '<', now)]),
                        'domain': open_dom + [('x_due_date', '<', now)]},
            'waiting': {'count': count([('state', '=', 'waiting')]), 'domain': [('state', '=', 'waiting')]},
            'approval': {'count': count([('state', '=', 'approval')]), 'domain': [('state', '=', 'approval')]},
            'handed': {'count': count([('state', '=', 'handed')]),
                       'external': count([('state', '=', 'handed'), ('fulfilment', '=', 'external')]),
                       'domain': [('state', '=', 'handed')]},
            'by_area': by_area,
            'resolved': {'count': len(hours), 'median_days': median_days, 'domain': resolved_month},
            'rating': {'count': len(rated), 'great_pct': round(great / len(rated) * 100) if rated else 0,
                       'domain': [('id', 'in', rated.ids)]},
            'by_category': by_category,
            'kpi': {'solved': solved_count, 'domain': solved,
                    'on_time_pct': round(avg(solved, 'x_on_time_pct')) if solved_count else None,
                    'first_time_pct': round(avg(solved, 'x_first_time_pct')) if solved_count else None,
                    'reopen_pct': pct(reopened), 'reopened_domain': reopened,
                    'handover_pct': pct(handed_over), 'handed_domain': handed_over,
                    'approval_hours': round(avg(approved, 'x_approval_hours'), 1), 'approved': count(approved),
                    'fees': round((fees[0] or 0.0) + (fees[1] or 0.0)), 'gov_fees': round(fees[0] or 0.0),
                    'currency': self.env.company.currency_id.symbol or ''},
            'categories_kpi': categories_kpi,
            'handlers_kpi': handlers_kpi,
            'by_channel': by_channel,
            'by_handler': by_handler,
            'oldest': oldest,
            'weeks': weeks,
        }
