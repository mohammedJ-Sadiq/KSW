"""Backfill ksw.deduction.x_step_since (UI unification, Dec 2026).

The new column is filled with the upgrade time; a record's real "at this step
since" is the last time its status or approval step changed, which the chatter
tracking holds. Records never tracked keep their last write date.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        WITH last_change AS (
            SELECT m.res_id, max(m.date) AS at
              FROM mail_tracking_value tv
              JOIN mail_message m ON m.id = tv.mail_message_id
              JOIN ir_model_fields f ON f.id = tv.field_id
             WHERE m.model = 'ksw.deduction'
               AND f.model = 'ksw.deduction'
               AND f.name IN ('state', 'approval_state')
             GROUP BY m.res_id)
        UPDATE ksw_deduction d
           SET x_step_since = coalesce(lc.at, d.write_date, d.create_date)
          FROM ksw_deduction d2
          LEFT JOIN last_change lc ON lc.res_id = d2.id
         WHERE d.id = d2.id
    """)
