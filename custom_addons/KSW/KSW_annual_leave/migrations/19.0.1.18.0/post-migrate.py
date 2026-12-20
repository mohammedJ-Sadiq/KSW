"""Days at step (Dec 2026 UI revision): fill x_step_since from the request's
own history, the last time its state or chain step changed."""


def migrate(cr, version):
    cr.execute("""
        UPDATE hr_leave l SET x_step_since = sub.moved
        FROM (
            SELECT m.res_id, max(m.date) AS moved
            FROM mail_message m
            JOIN mail_tracking_value tv ON tv.mail_message_id = m.id
            JOIN ir_model_fields f ON f.id = tv.field_id
            WHERE m.model = 'hr.leave' AND f.model = 'hr.leave'
              AND f.name IN ('state', 'x_annual_approval_state')
            GROUP BY m.res_id
        ) sub
        WHERE sub.res_id = l.id AND l.x_step_since IS NULL
    """)
    cr.execute("UPDATE hr_leave SET x_step_since = COALESCE(write_date, create_date) WHERE x_step_since IS NULL")
