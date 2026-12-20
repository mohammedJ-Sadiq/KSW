"""Close: No Work Needed (Dec 2026).

KSWCO had 117 requests parked in Returned, 107 older than 7 days, 64 of them
returned with a reason that says no work was needed ("تم ..." already done,
"لا يوجد مشكله" no problem, "مكرر" duplicate). Those are closed with that
outcome; any other request returned more than 30 days ago is closed as not
resubmitted; the rest stay with their requester (they close by themselves 14
days after the return). The return date comes from the state tracking."""
import logging
import re

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)

RULES = (
    ('duplicate', re.compile(r'مكرر|duplicate', re.I)),
    ('no_fault', re.compile(r'لا\s*(يوجد|توجد)\s*(اي\s*)?مشكل|no\s+(problem|fault)', re.I)),
    ('already_done', re.compile(r'^\s*تم\b|already\s+done', re.I)),
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Request = env['ksw.workshop.request'].with_context(tracking_disable=True, mail_notrack=True)
    # Withdrawn on KSWCO by the 19.0.13.5.2 hotfix (2026-12-16), before
    # x_close_reason existed: the reason was written in the user's language.
    cr.execute("""UPDATE ksw_workshop_request SET x_close_reason = 'withdrawn'
                   WHERE state = 'rejected' AND x_close_reason IS NULL
                     AND rejection_reason IN ('Withdrawn by the requester', 'سحبه مقدّم الطلب')""")
    _logger.info('Workshop: %s withdrawn requests given their close reason', cr.rowcount)
    returned = Request.search([('state', '=', 'returned')])
    # Return date: the last tracking of the state into Returned, else write_date.
    cr.execute("""
        SELECT m.res_id, max(m.date) FROM mail_tracking_value t
          JOIN mail_message m ON m.id = t.mail_message_id
          JOIN ir_model_fields f ON f.id = t.field_id
         WHERE m.model = 'ksw.workshop.request' AND f.name = 'state' AND m.res_id = ANY(%s)
           AND (t.new_value_char ILIKE 'Returned%%' OR t.new_value_char LIKE 'أعيد%%' OR t.new_value_char LIKE 'مرتجع%%')
         GROUP BY m.res_id""", [returned.ids])
    returned_on = dict(cr.fetchall())
    now = fields.Datetime.now()
    counts = {}
    for request in returned:
        when = returned_on.get(request.id) or request.write_date
        vals = {'x_returned_date': when}
        reason = next((code for code, rx in RULES if rx.search(request.return_reason or '')), False)
        if not reason and when and (now - when).days > 30:
            reason = 'not_resubmitted'
        if reason:
            vals.update(state='rejected', x_close_reason=reason, completion_date=now,
                        rejection_reason=request.return_reason)
            counts[reason] = counts.get(reason, 0) + 1
        request.sudo().write(vals)
    _logger.info('Workshop: %s returned requests; closed: %s; left with the requester: %s',
                 len(returned), counts, len(returned) - sum(counts.values()))
