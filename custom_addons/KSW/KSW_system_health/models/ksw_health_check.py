from datetime import timedelta

from odoo import _, api, fields, models


class KswHealthCheck(models.Model):
    _name = 'ksw.health.check'
    _description = 'System Health Check'
    _inherit = ['mail.thread']
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True, copy=False,
                       help='The job uses it to report that it succeeded.')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    max_age_hours = fields.Integer(
        string='Warn After (Hours)', default=26, required=True, tracking=True,
        help='The longest time without a success before the people below are told.')
    owner_ids = fields.Many2many(
        'res.users', 'ksw_health_check_owner_rel', 'check_id', 'user_id', string='Tell',
        domain=[('share', '=', False)], help='Empty: the Settings administrators.')
    # Written by the job itself, straight in the database: no compute may be
    # stored on them.
    last_success = fields.Datetime(readonly=True, copy=False)
    last_note = fields.Char(readonly=True, copy=False)
    alerted_on = fields.Datetime(readonly=True, copy=False)
    what_to_do = fields.Text(translate=True)
    state = fields.Selection(
        [('waiting', 'Not reporting yet'), ('ok', 'Good'), ('late', 'Stopped')], compute='_compute_state')
    hours_since = fields.Integer(compute='_compute_state', string='Hours Since')
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action', search='_search_is_pending_my_action')

    _code_unique = models.Constraint('UNIQUE(code)', 'Each check has its own code.')

    @api.depends('last_success', 'max_age_hours')
    def _compute_state(self):
        now = fields.Datetime.now()
        for rec in self:
            age = now - rec.last_success if rec.last_success else None
            rec.hours_since = int(age.total_seconds() // 3600) if age else 0
            rec.state = 'waiting' if age is None else (
                'late' if age > timedelta(hours=rec.max_age_hours) else 'ok')

    def _ksw_owners(self):
        self.ensure_one()
        return self.sudo().owner_ids.filtered('active') or self.env.ref('base.group_system').sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share)

    @api.model
    def _ksw_pending_ids(self):
        user = self.env.user
        return self.sudo().search([]).filtered(lambda c: c.state == 'late' and user in c._ksw_owners()).ids

    @api.depends_context('uid')
    @api.depends('last_success', 'max_age_hours', 'owner_ids')
    def _compute_is_pending_my_action(self):
        pending = set(self._ksw_pending_ids())
        for rec in self:
            rec.x_is_pending_my_action = rec.id in pending

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        return [('id', 'in' if positive else 'not in', self._ksw_pending_ids())]

    @api.model
    def _cron_check(self):
        """Tell the owners once when a job stops, and once when it is back."""
        self.env.invalidate_all()
        for rec in self.sudo().search([]):
            partners = rec._ksw_owners().partner_id.ids
            if rec.state == 'late' and not rec.alerted_on:
                rec.alerted_on = fields.Datetime.now()
                rec.message_post(
                    body=_('%(name)s has not succeeded for %(hours)s hours. %(todo)s', name=rec.name,
                           hours=rec.hours_since, todo=rec.what_to_do or ''),
                    subject=_('Stopped: %s', rec.name), partner_ids=partners, subtype_xmlid='mail.mt_comment')
            elif rec.state == 'ok' and rec.alerted_on:
                rec.alerted_on = False
                rec.message_post(body=_('%s is working again.', rec.name), partner_ids=partners,
                                 subtype_xmlid='mail.mt_comment')
