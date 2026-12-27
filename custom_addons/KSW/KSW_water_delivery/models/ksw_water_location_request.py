from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field

DISPATCHER_GROUP = 'KSW_water_delivery.group_water_dispatcher'
ASSISTANT_GROUP = 'KSW_base_security.group_manager_assistant'


class KswWaterLocationRequest(models.Model):
    """A driver saying "this is where the client is", waiting for the office.

    Under the enforce rule a client with no location cannot receive a note at
    all, so the location is the gate -- and a gate a driver could open by
    himself is not one. The pin he sends from the site is therefore a request:
    a dispatcher looks at it on the map, corrects it if he must, and only the
    approved figure reaches the client. From then on every note for that
    client is checked against it.
    """
    _name = 'ksw.water.location.request'
    _description = 'Client Location Request'
    _inherit = ['mail.thread']
    _order = 'state_sequence, received_at desc, id desc'

    uuid = fields.Char(required=True, readonly=True, copy=False, index=True)
    partner_id = fields.Many2one(
        'res.partner', string='Client', required=True, readonly=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Sent by', readonly=True)
    # A driver's pin holds him at the gate until approved; a surveyor's pin
    # holds nobody (Dec 2026), so it is announced once a day, not one by one.
    source = fields.Selection(
        [('driver', 'Driver at the Site'), ('survey', 'Location Survey'),
         ('office', 'Set Without a Request')],
        default='driver', required=True, readonly=True, index=True)
    digest_sent = fields.Boolean(readonly=True, copy=False)
    user_id = fields.Many2one('res.users', string='Sent by (user)', readonly=True)

    # What the phone recorded, kept as sent. The two below are what will be
    # approved -- a dispatcher may move the pin onto the gate before approving,
    # and the original reading must survive that edit.
    phone_latitude = fields.Float(digits=(10, 7), readonly=True)
    phone_longitude = fields.Float(digits=(10, 7), readonly=True)
    latitude = fields.Float(digits=(10, 7), required=True, tracking=True)
    longitude = fields.Float(digits=(10, 7), required=True, tracking=True)
    accuracy_m = fields.Float(string='Accuracy (m)', readonly=True)
    captured_at = fields.Datetime(readonly=True, help="The phone's clock at the client.")
    received_at = fields.Datetime(readonly=True, default=fields.Datetime.now)
    map_url = fields.Char(string='Map', compute='_compute_map_url')

    # Reset (Dec 2026): the approved location was cleared from the client to be
    # pinned again. The request keeps who approved it and gains who reset it,
    # when and why, so a client that was "approved on" a date and now has no
    # location explains itself.
    state = fields.Selection(
        [('pending', 'Waiting for Approval'),
         ('approved', 'Approved'),
         ('rejected', 'Rejected'),
         ('reset', 'Reset')],
        default='pending', required=True, readonly=True, tracking=True, index=True)
    state_sequence = fields.Integer(compute='_compute_state_sequence', store=True)
    reviewed_by = fields.Many2one('res.users', readonly=True)
    reviewed_on = fields.Datetime(readonly=True)
    reject_reason = fields.Char(tracking=True)
    reset_by = fields.Many2one('res.users', readonly=True, copy=False)
    reset_on = fields.Datetime(readonly=True, copy=False)
    reset_reason = fields.Char(readonly=True, copy=False)

    _uuid_unique = models.Constraint('UNIQUE(uuid)', 'This location was already received.')

    @api.depends('state')
    def _compute_state_sequence(self):
        order = {'pending': 0, 'approved': 1, 'rejected': 2, 'reset': 3}
        for request in self:
            request.state_sequence = order.get(request.state, 9)

    @api.depends('latitude', 'longitude')
    def _compute_map_url(self):
        for request in self:
            request.map_url = (
                'https://www.google.com/maps/search/?api=1&query=%.7f,%.7f'
                % (request.latitude, request.longitude)
                if request.latitude or request.longitude else False)

    def _compute_display_name(self):
        for request in self:
            request.display_name = request.partner_id.display_name or _('Location')

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        # The driver is usually standing at the gate: nothing can be issued
        # for this client until somebody approves, so tell that somebody.
        for request in requests.filtered(
                lambda r: r.state == 'pending' and r.source == 'driver'):
            request._notify_supervisor_pending()
        return requests

    @api.model
    def _cron_survey_digest(self):
        """One notification per reviewer for the survey pins received since the
        last run. A surveyor sends dozens a day; one each would bury the
        supervisor, and nobody is waiting at a gate for these."""
        new = self.sudo().search([
            ('source', '=', 'survey'), ('state', '=', 'pending'),
            ('digest_sent', '=', False),
        ], order='received_at, id')
        by_reviewer = {}
        for request in new:
            reviewers = request._water_reviewers()
            for user in reviewers:
                by_reviewer[user] = by_reviewer.get(user, self.browse()) | request
            if not reviewers:
                request._note_nobody_notified()
        for user, requests in by_reviewer.items():
            requests._notify_survey_digest(user)
        new.write({'digest_sent': True})

    def _notify_survey_digest(self, user):
        first = self[:1].sudo().with_context(
            lang=user.lang or 'en_US', tz=user.tz or 'Asia/Riyadh')
        t = first.env._
        rows = Markup('').join(
            Markup('<li><a href="%(map)s">%(client)s</a> (±%(acc)d m, %(by)s)</li>') % {
                'map': r.map_url or '', 'client': r.partner_id.display_name,
                'acc': int(r.accuracy_m),
                'by': r.employee_id.name or r.user_id.name or '',
            } for r in self.sudo())
        first._notify_reviewer(
            user,
            t('%(count)d client location(s) waiting for your approval', count=len(self)),
            Markup('<p>%(intro)s</p><ul>%(rows)s</ul>') % {
                'intro': t('%(count)d client location(s) from the location survey are '
                           'waiting for your approval:', count=len(self)),
                'rows': rows})

    def _ksw_notification_action(self, message):
        """The bell (KSW_notifications) opens a survey's list, not the one pin
        its notification hangs on."""
        self.ensure_one()
        if self.source != 'survey' or self.state != 'pending':
            return False
        action = self.env['ir.actions.actions']._for_xml_id(
            'KSW_water_delivery.action_water_location_requests')
        return dict(action, domain=[('x_is_pending_my_action', '=', True)], context={})

    # ------------------------------------------------------------------
    # Telling who reviews it
    # ------------------------------------------------------------------
    def _water_reviewers(self):
        """The users who may approve this pin: the nearest Supervisor and the
        Supervisors who are Manager Assistants to him (Dec 2026), whoever is
        free first. The same rule as Waiting for Me (`_water_is_my_review`):
        never the sender himself."""
        self.ensure_one()
        supervisor = self._water_review_supervisor()
        group = self.env.ref(ASSISTANT_GROUP, raise_if_not_found=False)
        if not supervisor or not group:
            return supervisor
        assistants = self.env['res.users'].sudo().search([('all_group_ids', 'in', group.ids)])
        return supervisor | assistants.filtered(lambda user: self._water_is_my_review(user))

    def _note_nobody_notified(self):
        self.sudo().message_post(
            body=_("No supervisor was found in the sender's reporting line, "
                   'so nobody was notified.'),
            subtype_xmlid='mail.mt_note')

    def _notify_reviewer(self, user, subject, body):
        """Through Odoo's notifications, never a raw email (Dec 2026: 46 in
        three days to a supervisor whose assistant approved them all, and no
        setting could stop them): each person's choice for "Client locations
        to approve" decides between Odoo, the daily summary and email. Not
        written in the driver's name, who has not messaged anybody."""
        if (user.lang or '').startswith('ar'):
            body = Markup('<div dir="rtl">%s</div>') % body
        self.sudo().message_notify(
            partner_ids=user.partner_id.ids, subject=subject, body=body,
            author_id=self.env.ref('base.partner_root').id)

    def _notify_supervisor_pending(self):
        """Tell the supervisor and his assistants that a client location waits
        for them, each in his own language. A chatter note on the request
        records who was told, or that nobody could be."""
        self.ensure_one()
        reviewers = self._water_reviewers()
        if not reviewers:
            self._note_nobody_notified()
            return
        for user in reviewers:
            request = self.sudo().with_context(
                lang=user.lang or 'en_US', tz=user.tz or 'Asia/Riyadh')
            t = request.env._
            client = request.partner_id.display_name
            sent_on = fields.Datetime.context_timestamp(
                request, request.received_at or fields.Datetime.now())
            body = Markup('<p>%(intro)s</p>') % {
                'intro': Markup(t(
                    '%(driver)s sent the location of <b>%(client)s</b> and it is '
                    'waiting for your approval. No delivery note can be issued for '
                    'this client until it is approved.')) % {
                        'driver': request.employee_id.name or request.user_id.name or '',
                        'client': client},
            }
            body += Markup(
                '<p><b>%(sent_label)s</b> %(sent)s<br/>'
                '<b>%(acc_label)s</b> ±%(acc)d m<br/>'
                '<a href="%(map)s">%(map_label)s</a></p>'
            ) % {
                'sent_label': t('Sent on:'), 'sent': sent_on.strftime('%Y-%m-%d %H:%M'),
                'acc_label': t('Accuracy:'), 'acc': int(request.accuracy_m),
                'map': request.map_url or '', 'map_label': t('View on the map'),
            }
            request._notify_reviewer(
                user, t('Client location waiting for your approval: %(client)s', client=client), body)
        self.sudo().message_post(
            body=_('Notified: %s.', ', '.join(reviewers.mapped('name'))),
            subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------
    # Review
    # ------------------------------------------------------------------
    def _check_reviewer(self):
        if self.env.su:
            return
        user = self.env.user
        if not user.has_group(DISPATCHER_GROUP):
            raise UserError(_('Only a supervisor can approve or reject a client location.'))
        # A dispatcher is also a driver (the group implies it), so he could
        # otherwise pin a client and wave his own pin through. The approval is
        # only worth something if it is somebody else's.
        if not user.has_group('base.group_system') and self.filtered(
                lambda r: r.user_id == user):
            raise UserError(_(
                'You sent this location yourself, so another supervisor has to '
                'approve it.'))
        # Only the sender's supervisor or his assistant (Dec 2026), not every
        # supervisor the record rule lets read it.
        self._water_check_my_review()

    def action_approve(self):
        self._check_reviewer()
        for request in self:
            if request.state != 'pending':
                raise UserError(_('Only a location waiting for approval can be approved.'))
            if not (request.latitude or request.longitude) or not (
                    -90.0 <= request.latitude <= 90.0
                    and -180.0 <= request.longitude <= 180.0):
                raise UserError(_('The location is not a valid position.'))
            partner = request.partner_id.sudo()
            partner.write({
                'partner_latitude': request.latitude,
                'partner_longitude': request.longitude,
                'date_localization': fields.Date.context_today(request),
            })
            request.write({
                'state': 'approved',
                'reviewed_by': self.env.user.id,
                'reviewed_on': fields.Datetime.now(),
            })
            # The client has one location; the other readings for it are
            # answered rather than left waiting forever.
            others = self.search([
                ('partner_id', '=', partner.id), ('state', '=', 'pending'),
                ('id', '!=', request.id),
            ])
            others.write({
                'state': 'rejected',
                'reviewed_by': self.env.user.id,
                'reviewed_on': fields.Datetime.now(),
                'reject_reason': _('Another location was approved for this client.'),
            })
            moved = (abs(request.latitude - request.phone_latitude) > 1e-7
                     or abs(request.longitude - request.phone_longitude) > 1e-7)
            partner.message_post(
                body=Markup(
                    '📍 Location approved by %(reviewer)s: %(lat).6f, %(lon).6f<br/>'
                    'Sent from the site by %(driver)s (±%(accuracy)d m)%(moved)s'
                ) % {
                    'reviewer': self.env.user.name,
                    'lat': request.latitude, 'lon': request.longitude,
                    'driver': request.employee_id.name or request.user_id.name or '',
                    'accuracy': int(request.accuracy_m),
                    'moved': _(', adjusted before approval') if moved else '',
                },
                subtype_xmlid='mail.mt_note',
            )
        return True

    def action_reject(self):
        self._check_reviewer()
        for request in self:
            if request.state != 'pending':
                raise UserError(_('Only a location waiting for approval can be rejected.'))
            if not request.reject_reason:
                raise at_field(
                    UserError(_('Write the reason for rejecting it first, so the driver knows.')),
                    request, 'reject_reason')
            request.write({
                'state': 'rejected',
                'reviewed_by': self.env.user.id,
                'reviewed_on': fields.Datetime.now(),
            })
        return True

    # ------------------------------------------------------------------
    # From the phone
    # ------------------------------------------------------------------
    @api.model
    def _pending_partner_ids(self, partner_ids):
        return set(self.sudo().search([
            ('partner_id', 'in', list(partner_ids)), ('state', '=', 'pending'),
        ]).partner_id.ids)
