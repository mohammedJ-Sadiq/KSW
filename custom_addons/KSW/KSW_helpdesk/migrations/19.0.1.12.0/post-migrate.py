"""KPIs and the asset uplift (Dec 2026).

* First response and resolution in working hours for tickets answered or
  solved before they were measured, from the stamps they already carry.
* The new stored KPI fields (solved, solved first time, on time, satisfied,
  requester's department) are computed by the ORM for every row when their
  columns are added; nothing to do here. Counters start at 0: earlier
  reassignments and reopenings were never counted.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Ticket = env['helpdesk.ticket'].with_context(active_test=False)
    for t in Ticket.search([('x_first_response_date', '!=', False), ('x_response_work_hours', '=', 0)]):
        t._step_write({'x_response_work_hours': t._ksw_work_hours(t.x_first_response_date)})
    for t in Ticket.search([('x_kpi_solved', '=', True), ('close_date', '!=', False),
                            ('x_resolution_work_hours', '=', 0)]):
        t._step_write({'x_resolution_work_hours': max(t._ksw_work_hours(t.close_date) - (t.x_paused_hours or 0.0), 0.0)})
