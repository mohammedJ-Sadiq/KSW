from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        info = super().session_info()
        if self.env.user._is_internal():
            info['ksw_unread_notifications'] = self.env['res.users'].ksw_notification_count()
            info['ksw_system_update'] = self.env['ksw.system.update']._get_state()
        return info
