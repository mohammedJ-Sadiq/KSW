"""Workshop Notifications in Odoo Only moved to KSW_notifications (a choice per
kind of notification). Two things must happen before anything else loads:

* the Preferences view that shows the removed field goes now, not at the end of
  the run, or any other view on res.users.preferences fails to validate;
* who had it on is put aside, since the column is dropped at the end of this
  run and KSW_notifications may be installed in the same run or a later one.
"""
from odoo.tools.sql import column_exists

PARAM = 'KSW_notifications.workshop_in_odoo_user_ids'


def migrate(cr, version):
    if not column_exists(cr, 'res_users', 'x_workshop_notify_in_odoo'):
        return
    cr.execute('SELECT id FROM res_users WHERE x_workshop_notify_in_odoo ORDER BY id')
    ids = ','.join(str(uid) for uid, in cr.fetchall())
    if ids:
        cr.execute("""
            INSERT INTO ir_config_parameter (key, value) VALUES (%s, %s)
            ON CONFLICT (key) DO UPDATE SET value = excluded.value""", (PARAM, ids))
    cr.execute("""
        DELETE FROM ir_ui_view WHERE id IN (
            SELECT res_id FROM ir_model_data WHERE module = 'KSW_workshop'
               AND model = 'ir.ui.view' AND name = 'view_users_form_simple_modif_ksw_workshop_notify')""")
    cr.execute("""
        DELETE FROM ir_model_data WHERE module = 'KSW_workshop' AND model = 'ir.ui.view'
           AND name = 'view_users_form_simple_modif_ksw_workshop_notify'""")
