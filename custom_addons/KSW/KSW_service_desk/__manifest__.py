{
    'name': 'KSW Service Desk Engine',
    'version': '19.0.1.1.2',
    'author': 'Mohammed Albadr',
    'category': 'Services/Helpdesk',
    'summary': 'What every KSW ticket desk shares: due times, Waiting for Me, the caller card',
    'description': """
The behaviour the IT Helpdesk and the HR Desk share, written once so the two
desks keep the same standard (UI unification audit, Dec 2026: two copies of
the same rules drift apart).

* Due time in working days or hours from the company calendar, calendar time
  when the calendar has no hours
* Days open, overdue (operator-safe search)
* Waiting for Me from one _pending_domain() per desk
* The requester card read with sudo, so desk staff who are not HR users see it
* Who may raise a ticket for whom: yourself and your direct reports
* Files added before the first save re-attached to the ticket
* KPIs (Dec 2026): reassigned / reopened / handed over counts, solved first
  time, approval time; rates averaged over the records they apply to
* The report prompt: period, records, grouping, then an interactive list

No models of its own, no screens: each desk keeps its own ticket model,
security and workflow.
""",
    'depends': ['KSW_form_guide', 'hr', 'mail', 'resource'],
    'data': [],
    'installable': True,
    'license': 'LGPL-3',
}
