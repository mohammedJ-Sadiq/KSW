"""Every water client and where it stands on location (Dec 2026).

Client Locations listed requests only, each supervisor his own team's. Nobody
could see which clients were still unlocated, and an approved location that
turned out wrong had no way back: a located client refuses every new pin
(`_water_receive_pin`, "already has a location"). This screen lists every
client the drivers can be sent to (the priced ones), and a supervisor, or his
assistant who holds the Supervisor role, resets a wrong location so it can be
pinned and approved again.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

SUPERVISOR = 'KSW_water_delivery.group_water_dispatcher'
MAP_URL = 'https://www.google.com/maps/search/?api=1&query=%.7f,%.7f'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    x_is_water_client = fields.Boolean(
        string='Water Client', compute='_compute_is_water_client',
        search='_search_is_water_client')
    x_water_location_state = fields.Selection(
        [('missing', 'Not Located'), ('reset', 'Reset, to Pin Again'),
         ('pending', 'Waiting for Approval'), ('located', 'Located')],
        string='Location', compute='_compute_water_location_state',
        search='_search_water_location_state')
    x_water_map_url = fields.Char(string='Map', compute='_compute_water_location_state')
    # The trail, in words, from the location requests (the client's location
    # history): "Approved on ... by ..." or "Reset on ... by ...: why".
    x_water_location_last_change = fields.Char(
        string='Last Change', compute='_compute_water_location_state')
    x_water_branch_names = fields.Char(
        string='Branch', compute='_compute_water_branch_names',
        search='_search_water_branch_names')

    @api.model
    def _water_client_ids(self):
        return self.env['ksw.water.pricing']._rated_partner_ids()

    def _compute_is_water_client(self):
        ids = set(self._water_client_ids())
        for partner in self:
            partner.x_is_water_client = partner.id in ids

    def _search_is_water_client(self, operator, value):
        # Odoo 19 hands a boolean condition over as in/not in (gotcha #24).
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        return Domain('id', 'in' if wanted else 'not in', self._water_client_ids())

    @api.model
    def _water_pending_partner_ids(self):
        return self.env['ksw.water.location.request'].sudo().search(
            [('state', '=', 'pending')]).partner_id.ids

    @api.model
    def _water_reset_partner_ids(self):
        return self.env['ksw.water.location.request'].sudo().search(
            [('state', '=', 'reset')]).partner_id.ids

    def _water_last_change_text(self, request):
        """One line for the client's latest decided location request."""
        def day(value):
            return fields.Date.to_string(fields.Datetime.context_timestamp(self, value)) if value else ''
        if request.state == 'reset':
            text = _('Reset on %(date)s by %(user)s', date=day(request.reset_on),
                     user=request.reset_by.name or '-')
            return '%s: %s' % (text, request.reset_reason) if request.reset_reason else text
        return _('Approved on %(date)s by %(user)s', date=day(request.reviewed_on),
                 user=request.reviewed_by.name or '-')

    @api.depends('partner_latitude', 'partner_longitude')
    def _compute_water_location_state(self):
        pending = set(self._water_pending_partner_ids())
        decided = self.env['ksw.water.location.request'].sudo().search(
            [('partner_id', 'in', self.ids), ('state', 'in', ('approved', 'reset'))])
        for partner in self:
            located = bool(partner.partner_latitude or partner.partner_longitude)
            mine = decided.filtered(lambda r: r.partner_id == partner).sorted(
                lambda r: (r.reset_on or r.reviewed_on or r.received_at or fields.Datetime.now(), r.id),
                reverse=True)[:1]
            partner.x_water_location_state = (
                'located' if located else 'pending' if partner.id in pending
                else 'reset' if mine.state == 'reset' else 'missing')
            partner.x_water_map_url = MAP_URL % (
                partner.partner_latitude, partner.partner_longitude) if located else False
            partner.x_water_location_last_change = \
                partner._water_last_change_text(mine) if mine else False

    def _search_water_location_state(self, operator, value):
        if operator not in ('in', 'not in'):
            return NotImplemented
        # Comparisons, not != 0: a negative condition also matches NULL.
        located = Domain.OR([Domain(field, op, 0.0)
                             for field in ('partner_latitude', 'partner_longitude')
                             for op in ('>', '<')])
        pending_ids = self._water_pending_partner_ids()
        reset_ids = self._water_reset_partner_ids()
        open_ = ~located & ~Domain('id', 'in', pending_ids)
        by_state = {'located': located,
                    'pending': ~located & Domain('id', 'in', pending_ids),
                    'reset': open_ & Domain('id', 'in', reset_ids),
                    'missing': open_ & ~Domain('id', 'in', reset_ids)}
        domain = Domain.OR([by_state[v] for v in value if v in by_state])
        return domain if operator == 'in' else ~domain

    @api.model
    def _water_branch_names_by_code(self):
        return {w.x_branch_code: w.name for w in self.env['stock.warehouse'].sudo().search(
            [('x_branch_code', '!=', False)])}

    def _compute_water_branch_names(self):
        # Names, never CODE2 numbers; read under sudo, since a supervisor may
        # have no Inventory rights.
        names = self._water_branch_names_by_code()
        rows = self.env['ksw.water.client.branch'].sudo().search([('partner_id', 'in', self.ids)])
        for partner in self:
            codes = rows.filtered(lambda r: r.partner_id == partner).mapped('branch_code')
            partner.x_water_branch_names = ', '.join(sorted(names.get(c, c) for c in set(codes))) or False

    def _search_water_branch_names(self, operator, value):
        if operator not in ('ilike', 'not ilike', '=', '!=', 'in', 'not in'):
            return NotImplemented
        positive = operator in ('ilike', '=', 'in')
        texts = value if isinstance(value, (list, tuple, set)) else [value]
        codes = [code for code, name in self._water_branch_names_by_code().items()
                 if any(str(t).lower() in (name or '').lower() or str(t) == code for t in texts)]
        ids = self.env['ksw.water.client.branch'].sudo().search(
            [('branch_code', 'in', codes)]).partner_id.ids
        return Domain('id', 'in' if positive else 'not in', ids)

    _ADDRESS_FIELDS = ('street', 'zip', 'city', 'state_id', 'country_id')

    def write(self, vals):
        """An approved client location survives an address write.

        base_geolocalize zeroes the coordinates on ANY write naming an address
        field, changed or not, and the BAS partner import writes street and
        country on every client: on KSWCO it wiped client 12973's approved
        pin on 9 Dec 2026, silently. A supervisor-approved site is not derived
        from the address text; only Reset Location clears it.
        """
        if any(f in vals for f in self._ADDRESS_FIELDS) and not (
                'partner_latitude' in vals and 'partner_longitude' in vals):
            approved = set(self.env['ksw.water.location.request'].sudo().search(
                [('partner_id', 'in', self.ids), ('state', '=', 'approved')]).partner_id.ids)
            kept = self.filtered(lambda p: p.id in approved and (p.partner_latitude or p.partner_longitude))
            for partner in kept:
                super(ResPartner, partner).write(dict(
                    vals, partner_latitude=partner.partner_latitude,
                    partner_longitude=partner.partner_longitude))
            rest = self - kept
            return super(ResPartner, rest).write(vals) if rest else True
        return super().write(vals)

    def action_water_reset_location(self):
        """Ask why, then reset (the reason is the one thing the trail cannot
        work out by itself)."""
        self._water_check_can_reset()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reset Location'),
            'res_model': 'ksw.water.location.reset.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_partner_ids': [(6, 0, self.ids)]},
        }

    def _water_check_can_reset(self):
        if not self.env.su and not self.env.user.has_group(SUPERVISOR):
            raise UserError(_('Only a supervisor can reset a client location.'))
        water = set(self._water_client_ids())
        for partner in self.sudo():
            if partner.id not in water:
                raise UserError(_('%s is not a water client.', partner.display_name))
            if not (partner.partner_latitude or partner.partner_longitude):
                raise UserError(_('%s has no location to reset.', partner.display_name))

    def _water_reset_location(self, reason):
        """Clear a client's approved location so it is pinned again.

        Until a new pin is approved the client has no location, and on a
        branch that enforces the rule no note can be issued for him: that is
        the point (a wrong centre holds every note at the gate or lets one
        through from anywhere), and the confirmation says so.

        The approved request that set the location becomes Reset, stamped with
        who, when and why: the requests are the client's location history, and
        a client "approved on" a date with no location must explain itself.
        A location that came without a request gets one, Set Without a Request,
        so the trail never has a hole.
        """
        self._water_check_can_reset()
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_('Write why the location is reset.'))
        Request = self.env['ksw.water.location.request'].sudo()
        now = fields.Datetime.now()
        stamp = {'state': 'reset', 'reset_by': self.env.user.id, 'reset_on': now,
                 'reset_reason': reason}
        for partner in self.sudo():
            old = (partner.partner_latitude, partner.partner_longitude)
            request = Request.search([('partner_id', '=', partner.id), ('state', '=', 'approved')],
                                     order='reviewed_on desc, id desc', limit=1)
            if request:
                request.write(stamp)
            else:
                Request.create(dict(stamp, **{
                    'uuid': 'office-reset-%s-%s' % (partner.id, int(now.timestamp())),
                    'source': 'office', 'partner_id': partner.id,
                    'user_id': self.env.user.id, 'employee_id': self.env.user.employee_id.id,
                    'latitude': old[0], 'longitude': old[1],
                    'phone_latitude': old[0], 'phone_longitude': old[1],
                    'received_at': partner.date_localization or now,
                }))
            partner.write({'partner_latitude': 0.0, 'partner_longitude': 0.0,
                           'date_localization': False})
            partner.message_post(
                body=Markup('📍 %(text)s <a href="%(map)s">%(lat).6f, %(lon).6f</a><br/>%(why)s') % {
                    'text': _('Location reset by %(user)s, to be pinned again. It was:',
                              user=self.env.user.name),
                    'map': MAP_URL % old, 'lat': old[0], 'lon': old[1],
                    'why': _('Reason: %(reason)s', reason=reason)},
                subtype_xmlid='mail.mt_note')
        return True
