from odoo import _, api, models


class KswEagleApi(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    @api.model
    def _sync_all(self):
        result = super()._sync_all()
        linked = self.env['ksw.fleet.vehicle'].sudo()._eagle_auto_link()
        if linked:
            result['message'] = '%s. %s' % (result['message'], _('%s vehicle(s) linked to their tracker', linked))
            self._set_param('last_sync_message', result['message'])
        return result
