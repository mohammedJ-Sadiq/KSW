"""Push on arrival (KSW Mobile Blueprint, Dec 2026).

Most chains already message the person whose step it is, and Odoo pushes
every such message to their phone. A few "Waiting for you" lists have no such
message (water deliveries to review, dispatches to send, TAMM updates, scanned
documents, government exports, purchase requests): their sources carry
`x_push_arrivals`, and every 10 minutes each person with a phone registered for
push gets one notification per new item on those lists. The first pass for a
person and a list only records what is already there, so nobody is flooded.
"""
import json
import logging

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

PUSH_PER_LIST = 5


class KswHomeInboxSource(models.Model):
    _inherit = 'ksw.home.inbox.source'

    x_push_arrivals = fields.Boolean(
        string='Push New Items',
        help='Send a phone notification when a new item reaches this list. For lists '
             'whose app does not already message the person whose step it is.')


class KswPushSeen(models.Model):
    _name = 'ksw.push.seen'
    _description = 'Waiting Items Already Pushed'

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    source_id = fields.Many2one('ksw.home.inbox.source', required=True, ondelete='cascade')
    seen_ids = fields.Text(default='[]')

    _user_source_unique = models.Constraint(
        'unique(user_id, source_id)', 'One record per person and list.')

    def _compute_display_name(self):
        for seen in self:
            seen.display_name = '%s · %s' % (seen.user_id.name or '', seen.source_id.name or '')

    @api.model
    def _cron_push_arrivals(self):
        sources = self.env['ksw.home.inbox.source'].sudo().search([('x_push_arrivals', '=', True)])
        if not sources:
            return
        devices = self.env['mail.push.device'].sudo().search([])
        users = devices.partner_id.user_ids.filtered(lambda u: u.active and not u.share)
        for user in users:
            for source in sources.with_user(user)._visible_to_user():
                try:
                    self._push_arrivals_for(user, source)
                except Exception:  # noqa: BLE001 - one list must not stop the others
                    _logger.warning('Push arrivals: %s for %s failed', source.name, user.login, exc_info=True)

    def _push_arrivals_for(self, user, source):
        Model = self.env.get(source.model_name)
        if Model is None:
            return
        Model = Model.with_user(user)
        if not Model.has_access('read'):
            return
        domain = safe_eval(source.domain, source.with_user(user)._eval_context())
        current = set(Model.search(domain, limit=500).ids)
        seen = self.sudo().search([('user_id', '=', user.id), ('source_id', '=', source.id)])
        if not seen:
            self.sudo().create({'user_id': user.id, 'source_id': source.id,
                                'seen_ids': json.dumps(sorted(current))})
            return
        new_ids = sorted(current - set(json.loads(seen.seen_ids or '[]')))
        for record in Model.sudo().browse(new_ids[-PUSH_PER_LIST:]):
            if not hasattr(record, 'message_notify'):
                break
            label = record._ksw_outcome() if record._ksw_has_outcome() else record.display_name
            record.message_notify(
                partner_ids=user.partner_id.ids,
                subject=source.with_user(user).name,
                body=Markup('%s<br/>%s') % (label, _('Waiting for you.')),
            )
        seen.seen_ids = json.dumps(sorted(current))
