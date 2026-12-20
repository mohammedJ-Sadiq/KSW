from odoo import _, api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    eagle_auth_mode = fields.Selection([
        ('api_key', 'API key (machine to machine)'),
        ('login', 'User login (e-mail and password)'),
    ], string='Eagle Connection', config_parameter='KSW_eagle_iot.auth_mode', default='api_key')
    eagle_api_key = fields.Char('Eagle API Key', config_parameter='KSW_eagle_iot.api_key')
    eagle_api_url = fields.Char('Eagle API URL', config_parameter='KSW_eagle_iot.api_url',
                                default='https://api.eagle-iot.com')
    eagle_email = fields.Char('Eagle Login E-mail', config_parameter='KSW_eagle_iot.email')
    eagle_password = fields.Char('Eagle Password', config_parameter='KSW_eagle_iot.password')
    eagle_short_name = fields.Char('Eagle Tenant Short Name', config_parameter='KSW_eagle_iot.short_name')
    eagle_last_sync = fields.Datetime('Last Sync', compute='_compute_eagle_last_sync')
    eagle_last_sync_message = fields.Char('Last Sync Result', compute='_compute_eagle_last_sync')

    def _compute_eagle_last_sync(self):
        Api = self.env['ksw.eagle.api']
        for rec in self:
            rec.eagle_last_sync = Api._param('last_sync') or False
            rec.eagle_last_sync_message = Api._param('last_sync_message') or ''

    def set_values(self):
        Api = self.env['ksw.eagle.api']
        before = {k: Api._param(k) for k in ('api_url', 'email', 'password', 'short_name', 'api_key', 'auth_mode')}
        super().set_values()
        after = {k: Api._param(k) for k in before}
        if before != after:
            # New credentials: never reuse a token issued for the old ones.
            Api._set_param('token', '')
            Api._set_param('token_expiry', '0')
            # The menus shown depend on the connection (ir_ui_menu.py).
            self.env.registry.clear_cache()

    def action_eagle_test_connection(self):
        self.execute()
        Api = self.env['ksw.eagle.api']
        Api._check_manager()
        if Api._key_mode():
            reply = Api._get('/external/asset/read', page=1, size=1)
            total, enabled = reply.get('totalRecords'), reply.get('totalRecords')
        else:
            Api._get_token(force=True)
            stats = Api._get('/assets/read/stats')
            total, enabled = stats.get('totalRecords'), stats.get('totalEnabled')
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Connected to Eagle-IoT'),
                'message': _('%(total)s assets on the account, %(enabled)s enabled.',
                             total=total, enabled=enabled),
                'type': 'success',
            },
        }

    def action_eagle_sync_now(self):
        self.execute()
        return self.env['ksw.eagle.api'].action_sync_all()
