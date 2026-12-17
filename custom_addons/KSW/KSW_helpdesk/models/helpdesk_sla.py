"""Service levels: a response target and a resolution target per ticket type
and priority (IT uplift, Dec 2026). As Jira's "Time to first response" and
"Time to resolution", ServiceNow's response and resolution SLAs, and Odoo's
SLA policies: counted in the service level's working hours (ServiceNow's SLA
schedule, Freshservice's business hours), public holidays excluded, around the
clock when it has none; paused while the ticket waits on the requester, a
vendor, a part or a known issue."""
from datetime import timedelta

from odoo import api, fields, models


class HelpdeskSlaTarget(models.Model):
    _name = 'helpdesk.sla.target'
    _description = 'IT Service Level'
    _order = 'ticket_type, priority desc'

    ticket_type = fields.Selection([('incident', 'Incident'), ('request', 'Service Request')], required=True)
    priority = fields.Selection([('0', 'Low'), ('1', 'Medium'), ('2', 'High'), ('3', 'Urgent')], required=True)
    calendar_id = fields.Many2one(
        'resource.calendar', string='Working Hours',
        help='The hours the clock runs; public holidays of this schedule do not count. Empty: around the clock.')
    response_hours = fields.Float(string='First Response (Hours)', required=True,
                                  help='From receipt (or approval) to the first answer from IT.')
    resolution_hours = fields.Float(string='Resolution (Hours)', required=True,
                                    help='From receipt (or approval) to resolved, waiting time not counted.')

    _type_priority_uniq = models.Constraint('unique(ticket_type, priority)',
                                            'One service level per ticket type and priority.')

    @api.depends('ticket_type', 'priority')
    def _compute_display_name(self):
        types = dict(self._fields['ticket_type']._description_selection(self.env))
        prios = dict(self._fields['priority']._description_selection(self.env))
        for sla in self:
            sla.display_name = '%s · %s' % (types.get(sla.ticket_type, ''), prios.get(sla.priority, ''))

    @api.model
    def _targets(self, ticket_type, priority):
        """(response hours, resolution hours, schedule) for a ticket."""
        sla = self.sudo().search([('ticket_type', '=', ticket_type), ('priority', '=', priority)], limit=1)
        if not sla:
            return 8.0, 40.0, self._ksw_default_calendar()
        return sla.response_hours, sla.resolution_hours, sla.calendar_id

    @api.model
    def _ksw_default_calendar(self):
        """The schedule most active employees work: the company's own calendar
        has no hours on KSW databases (KSW_working_schedule plans the shifts)."""
        self.env.cr.execute("""
            SELECT v.resource_calendar_id FROM hr_employee e
              JOIN hr_version v ON v.id = e.current_version_id
              JOIN resource_calendar_attendance a ON a.calendar_id = v.resource_calendar_id
             WHERE e.active GROUP BY v.resource_calendar_id ORDER BY count(DISTINCT e.id) DESC LIMIT 1""")
        row = self.env.cr.fetchone()
        return self.env['resource.calendar'].browse(row[0]) if row else self.env['resource.calendar']

    @api.model
    def _ksw_seed_calendar(self):
        """Give the service levels without working hours the usual schedule."""
        calendar = self._ksw_default_calendar()
        if calendar:
            self.sudo().search([('calendar_id', '=', False)]).write({'calendar_id': calendar.id})
        return True

    @api.model
    def _ksw_plan(self, start, hours, calendar):
        if calendar:
            due = calendar.plan_hours(hours, start, compute_leaves=True)
            if due:
                return due.replace(tzinfo=None)
        return start + timedelta(hours=hours)

    @api.model
    def _ksw_hours_between(self, start, end, calendar):
        if not calendar:
            return (end - start).total_seconds() / 3600.0
        return calendar.get_work_hours_count(start, end, compute_leaves=True)
