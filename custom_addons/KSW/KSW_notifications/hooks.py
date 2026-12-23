PARAM = 'KSW_notifications.workshop_in_odoo_user_ids'


def post_init_hook(env):
    """Carry over the one per-app switch that existed before this module:
    KSW_workshop's "Workshop Notifications in Odoo Only", put aside by its
    19.0.13.11.0 pre-migrate."""
    params = env['ir.config_parameter'].sudo()
    stored = params.get_param(PARAM)
    workshop = env.ref('KSW_notifications.type_workshop', raise_if_not_found=False)
    if not stored or not workshop:
        return
    users = env['res.users'].browse([int(uid) for uid in stored.split(',')]).exists()
    env['ksw.notification.preference'].create([
        {'user_id': user.id, 'type_id': workshop.id, 'email': 'off'} for user in users])
    params.set_param(PARAM, False)
