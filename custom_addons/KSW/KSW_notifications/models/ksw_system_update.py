import json
import time
from datetime import timedelta

from odoo import api, fields, models

PARAM = 'KSW_notifications.system_update'
# "Until 18:53" is an estimate. The banner outlives it by this much, so a slightly
# late update keeps it and a deploy that died without finishing cannot leave it up.
GRACE_MINUTES = 10


class KswSystemUpdate(models.AbstractModel):
    """The "system is being updated" banner: a state with an end, not a message.

    A bus message stays queued for 24 hours and is delivered to whoever opens
    Odoo next, so announcing updates as messages showed a user every update of
    the day at once. Here the page reads the current state when it loads and
    ignores anything on the bus older than that; the bus only tells the pages
    already open that the state changed.

    Called by the deploy script (odoo shell), never from a screen.
    """
    _name = 'ksw.system.update'
    _description = 'System Update Notice'

    @api.model
    def _start(self, minutes):
        until = fields.Datetime.now() + timedelta(minutes=minutes)
        return self._set_state({
            'until': fields.Datetime.to_string(until),
            'expires': fields.Datetime.to_string(until + timedelta(minutes=GRACE_MINUTES)),
        })

    @api.model
    def _finish(self):
        return self._set_state({'until': False, 'expires': False})

    @api.model
    def _set_state(self, values):
        state = {'at': time.time(), **values}
        self.env['ir.config_parameter'].sudo().set_param(PARAM, json.dumps(state))
        # Every internal user listens to this group's channel: one row for all.
        self.env.ref('base.group_user').sudo()._bus_send('ksw_system_update', state)
        return state

    @api.model
    def _get_state(self):
        # Not get_param(): it is cached per process, and the deploy script writes
        # from a shell, which does not tell the running server to forget it.
        stored = self.env['ir.config_parameter'].sudo().search([('key', '=', PARAM)]).value
        return json.loads(stored) if stored else {'at': 0, 'until': False, 'expires': False}
