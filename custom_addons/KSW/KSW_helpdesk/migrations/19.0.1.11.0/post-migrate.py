"""IT uplift (Dec 2026): stages become one fixed workflow.

* stage → state: New (In Progress if someone took it), In Progress, On Hold
  with its reason ("supplier" is now "vendor"), Closed.
* impact and urgency are set so the computed priority equals the one each
  ticket already had (nothing is re-prioritised by the upgrade).
* Tickets from before the uplift never recorded when IT first answered: the
  ones taken or closed count as answered at creation, so the new response
  target does not report them late. Open tickets already past their due time
  are stamped late without a notification.
* The service levels count the working hours most employees work (the
  company calendar has none); due times are planned in them.
* The starting catalogue gets its descriptions, icons and approvals. (The HR
  Desk's IT card is pointed at the IT catalogue in end-migrate: the HR Desk
  loads after this module, pitfall #45.)
"""
from odoo import SUPERUSER_ID, api

REVERSE_PRIORITY = {'3': ('many', 'high'), '2': ('team', 'high'), '1': ('single', 'high'), '0': ('single', 'low')}


def migrate(cr, version):
    cr.execute("SELECT column_name FROM information_schema.columns "
               "WHERE table_name = 'helpdesk_ticket' AND column_name = 'stage_id'")
    if cr.fetchone():
        cr.execute("""
            UPDATE helpdesk_ticket t SET state = CASE d.name
                WHEN 'stage_closed' THEN 'closed'
                WHEN 'stage_on_hold' THEN 'hold'
                WHEN 'stage_in_progress' THEN 'progress'
                ELSE CASE WHEN t.user_id IS NOT NULL THEN 'progress' ELSE 'new' END END
              FROM ir_model_data d
             WHERE d.model = 'helpdesk.ticket.stage' AND d.module = 'KSW_helpdesk' AND d.res_id = t.stage_id
        """)
        cr.execute("UPDATE helpdesk_ticket t SET state = 'closed' FROM helpdesk_ticket_stage s "
                   "WHERE s.id = t.stage_id AND s.is_closed AND t.state NOT IN ('closed')")
    cr.execute("UPDATE helpdesk_ticket SET x_hold_reason = 'vendor' WHERE x_hold_reason = 'supplier'")
    cr.execute("UPDATE helpdesk_ticket SET x_hold_reason = 'other' WHERE state = 'hold' AND x_hold_reason IS NULL")
    cr.execute("UPDATE helpdesk_ticket SET x_hold_reason = NULL WHERE state <> 'hold'")
    cr.execute("UPDATE helpdesk_ticket SET is_closed = state IN ('resolved', 'closed', 'cancelled', 'refused')")
    for prio, (impact, urgency) in REVERSE_PRIORITY.items():
        cr.execute("UPDATE helpdesk_ticket SET impact = %s, urgency = %s WHERE priority = %s", (impact, urgency, prio))
    cr.execute("UPDATE helpdesk_ticket SET raised_by_id = create_uid WHERE raised_by_id IS NULL")
    cr.execute("""UPDATE helpdesk_ticket SET x_first_response_date = create_date
                   WHERE x_first_response_date IS NULL AND (user_id IS NOT NULL OR is_closed)""")

    env = api.Environment(cr, SUPERUSER_ID, {})
    Ticket = env['helpdesk.ticket'].with_context(active_test=False)
    tickets = Ticket.search([])
    for t in tickets:
        employee_user = t.employee_id.user_id
        t.with_context(ksw_it_step=True).sudo()._step_write({
            'x_reply_user_id': employee_user.id or False,
            'channel': 'self' if employee_user and employee_user == t.raised_by_id else 'team',
        })
    env['helpdesk.sla.target']._ksw_seed_calendar()
    env.add_to_compute(Ticket._fields['x_response_due'], tickets)
    env.add_to_compute(Ticket._fields['x_due_date'], tickets)
    tickets.flush_recordset()
    late = Ticket.search([('is_overdue', '=', True)])
    late._step_write({'x_resolution_breached': True})
    env['helpdesk.ticket.category']._ksw_seed_catalogue()
