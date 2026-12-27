"""A desk report: the questions first, then the list (Dec 2026).

As SAP's selection screen before an ALV list, and as the workshop reports:
the wizard asks which period (or all history), on which date, which records,
how to group, collapsed or expanded or flat; Show turns the answers into the
domain and group-bys of an interactive list whose rows open the ticket, with
the KPI averages on every group header and pivot and graph on the same
action. Nothing is stored; every run reads with the caller's own rights.

A desk report wizard inherits this and provides:

* ``_report_model()``, ``_report_title()``
* ``_report_solved_date_field()``: the date a record was solved
* ``_report_extra_groupings()``: [(key, label, group-by spec)]
* ``_report_filter_domain()``: its own filters (category, handler...)
* ``_report_views()``: (collapsed list, expanded list, pivot, graph) xml ids
"""
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.addons.KSW_form_guide import at_field

DATE_GROUPS = ('day', 'week', 'month', 'quarter', 'year')


class KswServiceReportMixin(models.AbstractModel):
    _name = 'ksw.service.report.mixin'
    _description = 'Service Desk Report'

    period_mode = fields.Selection([('period', 'A period'), ('all', 'All history')], string='Records',
                                   required=True, default='period')
    date_from = fields.Date(string='From', default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(string='To', default=fields.Date.context_today)
    date_basis = fields.Selection([('received', 'Received'), ('solved', 'Solved')], string='Period Applies To',
                                  required=True, default='received',
                                  help='Received: what arrived in the period. Solved: what was solved in it, '
                                       'whenever it arrived.')
    scope = fields.Selection([('all', 'All'), ('open', 'Open only'), ('solved', 'Solved only')], string='Which',
                             required=True, default='all')
    layout = fields.Selection([
        ('collapsed', 'Grouped, collapsed (totals per group)'),
        ('expanded', 'Grouped, expanded (every record under its group)'),
        ('flat', 'All records, no grouping'),
    ], string='Show', required=True, default='collapsed')
    group_by = fields.Selection(selection='_report_grouping_selection', string='Group By', required=True,
                                default='month')
    group_by_2 = fields.Selection(selection='_report_grouping_selection', string='Then By', required=True,
                                  default='none')

    # ------------------------------------------------------------------ what each desk provides
    def _report_model(self):
        raise NotImplementedError

    def _report_title(self):
        return _('Report')

    def _report_solved_date_field(self):
        raise NotImplementedError

    def _report_extra_groupings(self):
        return []

    def _report_filter_domain(self):
        return Domain.TRUE

    def _report_views(self):
        raise NotImplementedError

    # ------------------------------------------------------------------ groupings
    def _report_groupings(self):
        date_labels = {'day': _('Day'), 'week': _('Week'), 'month': _('Month'), 'quarter': _('Quarter'),
                       'year': _('Year')}
        return [('none', _('Nothing'), False)] + \
            [(key, date_labels[key], key) for key in DATE_GROUPS] + self._report_extra_groupings()

    @api.model
    def _report_grouping_selection(self):
        return [(key, label) for key, label, _spec in self._report_groupings()]

    def _report_date_field(self):
        return 'create_date' if self.date_basis == 'received' else self._report_solved_date_field()

    def _report_group_by(self):
        if self.layout == 'flat':
            return []
        specs = {key: spec for key, _label, spec in self._report_groupings()}
        result = []
        for key in (self.group_by, self.group_by_2):
            spec = specs.get(key)
            if not spec:
                continue
            if key in DATE_GROUPS:
                spec = '%s:%s' % (self._report_date_field(), key)
            if spec not in result:
                result.append(spec)
        return result

    # ------------------------------------------------------------------ the domain
    def _utc(self, day):
        tz = pytz.timezone(self.env.user.tz or 'Asia/Riyadh')
        return tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None)

    def _report_domain(self):
        self.ensure_one()
        domain = Domain.TRUE
        if self.period_mode == 'period':
            if not self.date_from or not self.date_to:
                raise at_field(UserError(_('Give the period: from and to.')), self, 'date_from')
            if self.date_from > self.date_to:
                raise UserError(_('The period starts after it ends.'))
            field = self._report_date_field()
            domain &= Domain(field, '>=', self._utc(self.date_from)) & \
                Domain(field, '<', self._utc(self.date_to + timedelta(days=1)))
        elif self.date_basis == 'solved':
            domain &= Domain(self._report_solved_date_field(), '!=', False)
        if self.scope == 'open':
            domain &= Domain('is_closed', '=', False)
        elif self.scope == 'solved':
            domain &= Domain('x_kpi_solved', '=', True)
        return domain & self._report_filter_domain()

    # ------------------------------------------------------------------ show
    def action_show(self):
        self.ensure_one()
        group_by = self._report_group_by()
        collapsed, expanded, pivot, graph = self._report_views()
        list_view = expanded if self.layout == 'expanded' else collapsed
        return {
            'type': 'ir.actions.act_window',
            'name': self._report_title(),
            'res_model': self._report_model(),
            'views': [(self.env.ref(list_view).id, 'list'), (self.env.ref(pivot).id, 'pivot'),
                      (self.env.ref(graph).id, 'graph'), (False, 'form')],
            'domain': list(self._report_domain()),
            'context': {'group_by': group_by, 'pivot_row_groupby': group_by or ['create_date:month'],
                        'graph_groupbys': group_by[:1] or ['create_date:month'], 'create': False},
            'target': 'current',
        }
