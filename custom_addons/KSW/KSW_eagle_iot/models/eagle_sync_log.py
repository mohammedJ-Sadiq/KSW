from odoo import api, fields, models

KEEP_LOGS = 500


class KswEagleSyncLog(models.Model):
    """One row per Eagle sync: when it ran, what it brought, what failed.

    The integration monitor every ERP connector keeps. It replaces two
    ir.config_parameter keys that every 30-minute sync rewrote: each write to
    that model clears the registry caches of every worker.
    """
    _name = 'ksw.eagle.sync.log'
    _description = 'Eagle-IoT Sync Log'
    _order = 'id desc'
    _rec_name = 'started_on'

    started_on = fields.Datetime('Started', required=True, default=fields.Datetime.now, readonly=True)
    duration_s = fields.Float('Duration (s)', digits=(16, 1), readonly=True)
    kind = fields.Selection([('sync', 'Master data sync'), ('days', 'Daily records')],
                            required=True, default='sync', readonly=True)
    message = fields.Char('Result', readonly=True)
    failed = fields.Boolean(readonly=True, help='At least one step failed; the message names it.')

    @api.model
    def _record(self, kind, started_on, duration_s, message, failed):
        log = self.sudo().create({'kind': kind, 'started_on': started_on, 'duration_s': duration_s,
                                  'message': message, 'failed': failed})
        old = self.sudo().search([('kind', '=', kind)], offset=KEEP_LOGS)
        old.unlink()
        return log

    @api.model
    def _last(self, kind='sync'):
        return self.sudo().search([('kind', '=', kind)], limit=1)
