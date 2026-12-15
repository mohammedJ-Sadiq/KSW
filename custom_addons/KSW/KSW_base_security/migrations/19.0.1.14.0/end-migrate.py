"""Settings revision (Dec 2026): the password length, and the Home ▸ Waiting
for you source for privileged access grants another Settings administrator
acknowledges. KSW_backend_theme's home_inbox_sources.xml is noupdate, so an
existing database never loads the new record; create it here under the same
xml id."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Passwords of at least 10 characters (auth_password_policy installs at 8).
    # Once, here: a length an administrator chooses later is theirs.
    params = env['ir.config_parameter'].sudo()
    if int(params.get_param('auth_password_policy.minlength') or 0) < 10:
        params.set_param('auth_password_policy.minlength', 10)
    _seed(env)
    if 'ksw.home.inbox.source' not in env or env.ref('KSW_backend_theme.inbox_access_grants',
                                                     raise_if_not_found=False):
        return
    source = env['ksw.home.inbox.source'].create({
        'name': 'Access grants to acknowledge', 'sequence': 32,
        'model_name': 'ksw.user.group.log', 'domain': "[('x_is_pending_my_action', '=', True)]",
        'icon': 'fa-user-secret'})
    source.update_field_translations('name', {'ar_001': 'صلاحيات ممنوحة بانتظار الإقرار'})
    env['ir.model.data'].create({'module': 'KSW_backend_theme', 'name': 'inbox_access_grants',
                                 'model': 'ksw.home.inbox.source', 'res_id': source.id, 'noupdate': True})


def _seed(env):
    from odoo.addons.KSW_base_security.models.ksw_access_role import seed_access_roles
    seed_access_roles(env)
