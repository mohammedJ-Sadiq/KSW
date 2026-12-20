from odoo import _, api, models


class KswEagleApi(models.AbstractModel):
    _inherit = 'ksw.eagle.api'

    @api.model
    def _sync_all(self):
        result = super()._sync_all()
        if result.get('skipped'):
            return result   # the sync that holds the lock links its own vehicles
        linked = self.env['ksw.fleet.vehicle'].sudo()._eagle_auto_link()
        if linked:
            result['message'] = '%s. %s' % (result['message'], _('%s vehicle(s) linked to their tracker', linked))
            result['log'].message = result['message']
        return result
