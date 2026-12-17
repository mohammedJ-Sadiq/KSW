"""HR Desk report (Dec 2026): the questions, then an interactive list.

The HR service delivery KPIs ServiceNow HRSD and SAP's Employee Central
Service Center report, on every group header: requests, resolution in days,
resolved on time, solved first time (no reassignment, hand-over or reopen),
handed over, approval time, satisfied, government and agent fees.
"""
from odoo import _, fields, models
from odoo.fields import Domain

TEAM = 'KSW_hr_helpdesk.group_hr_desk_team'


class KswHrTicketReportWizard(models.TransientModel):
    _name = 'ksw.hr.ticket.report.wizard'
    _inherit = ['ksw.service.report.mixin']
    _description = 'HR Request Report'

    category_ids = fields.Many2many('ksw.hr.desk.category', string='Categories', help='Empty: every category.')
    area = fields.Selection(lambda self: self.env['ksw.hr.desk.category']._fields['group'].selection,
                            string='Area')
    user_ids = fields.Many2many('res.users', string='Handlers', help='Empty: everyone, unassigned included.',
                                domain=lambda self: [('all_group_ids', 'in', self.env.ref(TEAM).id),
                                                     ('share', '=', False)])
    department_id = fields.Many2one('hr.department', string="Requester's Department")

    def _report_model(self):
        return 'ksw.hr.ticket'

    def _report_title(self):
        return _('HR Requests')

    def _report_solved_date_field(self):
        return 'resolved_date'

    def _report_extra_groupings(self):
        return [('category', _('Category'), 'category_id'), ('area', _('Area'), 'category_group'),
                ('handler', _('Handler'), 'user_id'), ('state', _('Status'), 'state'),
                ('department', _("Requester's Department"), 'x_requester_department_id'),
                ('channel', _('Received Through'), 'channel'), ('fulfilment', _('Carried Out By'), 'fulfilment'),
                ('priority', _('Priority'), 'priority')]

    def _report_filter_domain(self):
        domain = Domain.TRUE
        if self.category_ids:
            domain &= Domain('category_id', 'in', self.category_ids.ids)
        if self.area:
            domain &= Domain('category_group', '=', self.area)
        if self.user_ids:
            domain &= Domain('user_id', 'in', self.user_ids.ids)
        if self.department_id:
            domain &= Domain('x_requester_department_id', 'child_of', self.department_id.id)
        return domain

    def _report_views(self):
        return ('KSW_hr_helpdesk.hr_ticket_view_list_report', 'KSW_hr_helpdesk.hr_ticket_view_list_report_expanded',
                'KSW_hr_helpdesk.hr_ticket_view_pivot_report', 'KSW_hr_helpdesk.hr_ticket_view_graph_report')
