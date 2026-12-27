"""IT reports (Dec 2026): the questions, then an interactive list.

Tickets: the service desk KPIs ServiceNow, Freshservice and HDI report, on
every group header: first response and resolution in working hours, on time,
solved first time, reopened, satisfied. Assets: the register, custody history
and repairs, grouped as asked, with counts, values and repair cost.
"""
from datetime import timedelta

from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.addons.KSW_form_guide import at_field

AGENT = 'KSW_helpdesk.group_helpdesk_agent'


class HelpdeskTicketReportWizard(models.TransientModel):
    _name = 'helpdesk.ticket.report.wizard'
    _inherit = ['ksw.service.report.mixin']
    _description = 'IT Ticket Report'

    ticket_type = fields.Selection([('incident', 'Incident'), ('request', 'Service Request')], string='Ticket Type')
    category_ids = fields.Many2many('helpdesk.ticket.category', string='Request Types',
                                    help='Empty: every request type.')
    user_ids = fields.Many2many('res.users', string='Agents', help='Empty: everyone, unassigned included.',
                                domain=lambda self: [('all_group_ids', 'in', self.env.ref(AGENT).id),
                                                     ('share', '=', False)])
    priority = fields.Selection([('0', 'Low'), ('1', 'Medium'), ('2', 'High'), ('3', 'Urgent')])
    department_id = fields.Many2one('hr.department', string="Requester's Department")

    def _report_model(self):
        return 'helpdesk.ticket'

    def _report_title(self):
        return _('IT Tickets')

    def _report_solved_date_field(self):
        return 'close_date'

    def _report_extra_groupings(self):
        return [('category', _('Request Type'), 'category_id'), ('agent', _('Agent'), 'user_id'),
                ('type', _('Ticket Type'), 'ticket_type'), ('priority', _('Priority'), 'priority'),
                ('state', _('Status'), 'state'), ('department', _("Requester's Department"), 'x_requester_department_id'),
                ('channel', _('Received Through'), 'channel'), ('asset', _('Asset'), 'asset_id')]

    def _report_filter_domain(self):
        domain = Domain.TRUE
        if self.ticket_type:
            domain &= Domain('ticket_type', '=', self.ticket_type)
        if self.category_ids:
            domain &= Domain('category_id', 'in', self.category_ids.ids)
        if self.user_ids:
            domain &= Domain('user_id', 'in', self.user_ids.ids)
        if self.priority:
            domain &= Domain('priority', '=', self.priority)
        if self.department_id:
            domain &= Domain('x_requester_department_id', 'child_of', self.department_id.id)
        return domain

    def _report_views(self):
        return ('KSW_helpdesk.helpdesk_ticket_view_list_report', 'KSW_helpdesk.helpdesk_ticket_view_list_report_expanded',
                'KSW_helpdesk.helpdesk_ticket_view_pivot_report', 'KSW_helpdesk.helpdesk_ticket_view_graph_report')


class ItAssetReportWizard(models.TransientModel):
    """The register (what we have, where, with whom), custody history (who
    held what, when) and repairs (what broke, how long, what it cost)."""
    _name = 'it.asset.report.wizard'
    _description = 'IT Asset Report'

    report = fields.Selection([('register', 'Asset Register'), ('custody', 'Custody History'),
                               ('repairs', 'Repairs')], required=True, default='register')
    period_mode = fields.Selection([('period', 'A period'), ('all', 'All history')], string='Records',
                                   required=True, default='all')
    date_from = fields.Date(string='From', default=lambda self: fields.Date.context_today(self).replace(month=1, day=1))
    date_to = fields.Date(string='To', default=fields.Date.context_today)
    category_ids = fields.Many2many('it.asset.category', string='Categories', help='Empty: every category.')
    department_id = fields.Many2one('hr.department', string='Department')
    include_ended = fields.Boolean(string='Include Retired and Lost')
    layout = fields.Selection([
        ('collapsed', 'Grouped (totals per group, open a group to see its records)'),
        ('flat', 'All records, no grouping'),
    ], string='Show', required=True, default='collapsed')
    group_by = fields.Selection([
        ('none', 'Nothing'), ('category', 'Category'), ('state', 'Status'), ('department', 'Department'),
        ('employee', 'Employee'), ('vendor', 'Vendor'), ('asset', 'Asset'), ('year', 'Year'), ('month', 'Month'),
    ], string='Group By', required=True, default='category')
    group_by_2 = fields.Selection(selection=lambda self: self._fields['group_by'].selection, string='Then By',
                                  required=True, default='none')

    _MODELS = {'register': 'it.asset', 'custody': 'it.asset.assignment', 'repairs': 'it.asset.maintenance'}
    _DATES = {'register': 'purchase_date', 'custody': 'date_assigned', 'repairs': 'date_start'}
    _SPECS = {
        'register': {'category': 'category_id', 'state': 'state', 'department': 'department_id',
                     'employee': 'employee_id', 'vendor': 'supplier_id'},
        'custody': {'category': 'category_id', 'state': 'state', 'department': 'x_department_id',
                    'employee': 'employee_id', 'asset': 'asset_id'},
        'repairs': {'category': 'category_id', 'state': 'state', 'employee': 'employee_id',
                    'vendor': 'vendor_id', 'asset': 'asset_id'},
    }
    _VIEWS = {
        'register': ('KSW_helpdesk.it_asset_view_list_report', 'KSW_helpdesk.it_asset_view_pivot',
                     'KSW_helpdesk.it_asset_view_graph'),
        'custody': ('KSW_helpdesk.it_asset_assignment_view_list_report', 'KSW_helpdesk.it_asset_assignment_view_pivot',
                    'KSW_helpdesk.it_asset_assignment_view_graph'),
        'repairs': ('KSW_helpdesk.it_asset_maintenance_view_list', 'KSW_helpdesk.it_asset_maintenance_view_pivot',
                    'KSW_helpdesk.it_asset_maintenance_view_graph'),
    }

    def _group_by(self):
        if self.layout == 'flat':
            return []
        specs = self._SPECS[self.report]
        result = []
        for key in (self.group_by, self.group_by_2):
            if key in ('year', 'month'):
                spec = '%s:%s' % (self._DATES[self.report], key)
            else:
                spec = specs.get(key)
            if spec and spec not in result:
                result.append(spec)
        return result

    def _domain(self):
        domain = Domain.TRUE
        date_field = self._DATES[self.report]
        if self.period_mode == 'period':
            if not self.date_from or not self.date_to or self.date_from > self.date_to:
                raise at_field(UserError(_('Give a period that starts before it ends.')), self, 'date_from')
            domain &= Domain(date_field, '>=', self.date_from) & Domain(date_field, '<', self.date_to + timedelta(days=1))
        prefix = '' if self.report == 'register' else 'asset_id.'
        if self.category_ids:
            domain &= Domain(prefix + 'category_id', 'in', self.category_ids.ids)
        if self.department_id:
            dept_field = {'register': 'department_id', 'custody': 'x_department_id',
                          'repairs': 'employee_id.department_id'}[self.report]
            domain &= Domain(dept_field, 'child_of', self.department_id.id)
        if self.report == 'register' and not self.include_ended:
            domain &= Domain('state', 'not in', ('retired', 'lost'))
        return domain

    def action_show(self):
        self.ensure_one()
        group_by = self._group_by()
        list_view, pivot, graph = self._VIEWS[self.report]
        context = {'group_by': group_by, 'create': False}
        if self.report == 'register' and self.include_ended:
            context['active_test'] = False
        title = dict(self._fields['report']._description_selection(self.env))[self.report]
        return {
            'type': 'ir.actions.act_window', 'name': title, 'res_model': self._MODELS[self.report],
            'views': [(self.env.ref(list_view).id, 'list'), (self.env.ref(pivot).id, 'pivot'),
                      (self.env.ref(graph).id, 'graph'), (False, 'form')],
            'domain': list(self._domain()), 'context': context, 'target': 'current',
        }
