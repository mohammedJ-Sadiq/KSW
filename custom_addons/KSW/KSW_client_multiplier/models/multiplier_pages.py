"""The multiplier pages as worklists (Jan 2027).

* **Client Multipliers** (``ksw.client.multiplier``): what each client's
  multiplier is, where it came from, and which of them is about to change.
* **Multiplier Requests / Multiplier Approvals**
  (``ksw.client.multiplier.request``): what was asked, and who holds it.

Both were Odoo's plain list: ten one-field columns, four of them empty on
almost every row, the client's name twice, and a reference cut to
"MR/2026/00…". They are now on the report kit: the figures above are the
questions of the page and its filters, each row says its status with the
reason under it, and a row opens beside the list with its history. The GM's
decision is the request's own method, run from the opened row with the
server's own check of who may; what needs a written reason (Return, Refuse)
opens the same dialog the request's page opens.
"""
from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import format_date

SUPERVISOR = 'KSW_water_delivery.group_water_dispatcher'
RECENT = 6              # history lines listed in an opened row

#: Where a client's multiplier stands, the first that applies.
MULTIPLIER_STATES = [
    ('stopped', 'Stopped in BAS'),
    ('waiting', 'Change Waiting for GM'),
    ('none', 'No Multiplier'),
    ('scheduled', 'Change Scheduled'),
    ('differs', 'Differs from BAS'),
    ('in_force', 'In Force'),
]


class KswClientMultiplier(models.Model):
    _name = 'ksw.client.multiplier'
    _inherit = ['ksw.client.multiplier', 'ksw.water.page.mixin']

    x_cm_state = fields.Selection(
        MULTIPLIER_STATES, string='Where It Stands', compute='_compute_multiplier_row')
    x_cm_state_note = fields.Char(string='Status Remarks', compute='_compute_multiplier_row')
    x_cm_client_note = fields.Char(string='Account in Words', compute='_compute_multiplier_row')
    x_cm_since = fields.Char(string='In Force Since, in Words', compute='_compute_multiplier_row')
    # "A change waits for the GM", searchable whoever asks: the requests of
    # other people are not the reader's to read, the fact that one waits is.
    x_cm_change_waiting = fields.Boolean(
        string='Change Waiting for GM', compute='_compute_multiplier_row',
        search='_search_change_waiting')

    @api.model
    def _multiplier_stage(self, stopped, waiting, value, scheduled, differs):
        """One rule for the row, the opened row and the tests."""
        if stopped:
            return 'stopped'
        if waiting:
            return 'waiting'
        if not value:
            return 'none'
        if scheduled:
            return 'scheduled'
        if differs:
            return 'differs'
        return 'in_force'

    def _cm_day(self, day):
        return format_date(self.env, day, date_format='d MMM y') if day else ''

    def _cm_value(self, value):
        return self._number(value, digits=2)

    def _cm_waiting_requests(self):
        """{client id: the request that waits for the GM}."""
        pending = self.env['ksw.client.multiplier.request'].sudo().search(
            [('client_id', 'in', self.ids), ('state', '=', 'pending')])
        return {request.client_id.id: request for request in pending}

    @api.depends_context('lang')
    @api.depends('current_multiplier', 'current_since', 'next_multiplier', 'next_date',
                 'differs_from_bas', 'bas_factor', 'customer_id', 'partner_id', 'name',
                 'rate_ids.source', 'request_ids.state')
    def _compute_multiplier_row(self):
        today = fields.Date.context_today(self)
        waiting = self._cm_waiting_requests()
        for client in self:
            row = client.sudo()
            request = waiting.get(client.id)
            stage = self._multiplier_stage(
                row.is_stopped, request, row.current_multiplier, row.next_date,
                row.differs_from_bas)
            current = row._rate_on(today) if row.rate_ids else row.rate_ids
            if stage == 'waiting':
                note = self._wp_line([
                    _('%(value)s from %(day)s', value=self._cm_value(request.new_multiplier),
                      day=self._cm_day(request.effective_date)),
                    request.name])
            elif stage == 'none':
                note = _('no value recorded: ask for one')
            elif stage == 'scheduled':
                note = _('%(value)s from %(day)s', value=self._cm_value(row.next_multiplier),
                         day=self._cm_day(row.next_date))
            elif stage == 'differs':
                note = _('BAS says %s', self._cm_value(row.bas_factor))
            elif stage == 'in_force':
                note = self._cm_source(current)
            else:
                note = False
            contact = row.partner_id.name if row.partner_id and (
                row.partner_id.name or '').strip() != (row.name or '').strip() else ''
            client.x_cm_state = stage
            client.x_cm_state_note = note or False
            client.x_cm_client_note = self._wp_line(
                [row.bas_code or _('not in BAS'), contact])
            client.x_cm_since = _('since %s', self._cm_day(current.date_from)) \
                if current and current.date_from else False
            client.x_cm_change_waiting = bool(request)

    def _cm_source(self, rate):
        """Where a value came from, in a few words."""
        if not rate:
            return ''
        if rate.source == 'request' and rate.request_id:
            return _('approved request %s', rate.request_id.name)
        return self._selection_label(rate, 'source')

    def _search_change_waiting(self, operator, value):
        # Odoo 19 hands '=' as 'in' with an OrderedSet (gotcha #24).
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        clients = self.env['ksw.client.multiplier.request'].sudo().search(
            [('state', '=', 'pending')]).client_id
        return [('id', 'in' if positive else 'not in', clients.ids)]

    # ------------------------------------------------------------------
    # The band
    # ------------------------------------------------------------------
    #: The figures that are filters, each with the domain its filter of the
    #: search view carries (the test compares the two).
    _CM_FACTS = {
        'standard': [('current_multiplier', '=', 1)],
        'weighted': [('current_multiplier', 'not in', (0, 1))],
        'no_value': [('current_multiplier', '=', 0)],
        'waiting': [('x_cm_change_waiting', '=', True)],
        'scheduled': [('next_date', '!=', False)],
        'differs': [('differs_from_bas', '=', True)],
    }

    @api.model
    def ksw_summary(self, domain):
        domain = Domain(domain or [])
        count = lambda key: self.search_count(domain & Domain(self._CM_FACTS[key]))  # noqa: E731
        total = self.search_count(domain)
        figures = [
            self._figure('clients', _('Clients'), self._wp_count(total)),
            self._figure('standard', _('At 1.00'), self._wp_count(count('standard')),
                         note=_('a trip counts once'), search='standard'),
            self._figure('weighted', _('Weighted'), self._wp_count(count('weighted')),
                         note=_('other than 1.00'), search='weighted'),
            self._figure('no_value', _('No Multiplier'), self._wp_count(count('no_value')),
                         note=_('ask for one'), search='no_value', tone='bad', optional=True),
            self._figure('waiting', _('Change Waiting for GM'), self._wp_count(count('waiting')),
                         search='waiting', tone='warn', optional=True),
            self._figure('scheduled', _('Change Scheduled'), self._wp_count(count('scheduled')),
                         search='scheduled', optional=True),
            self._figure('differs', _('Differs from BAS'), self._wp_count(count('differs')),
                         search='differs', tone='warn', optional=True),
        ]
        return {'figures': figures, 'shortcuts': []}

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        today = fields.Date.context_today(self)
        current = row._rate_on(today) if row.rate_ids else row.rate_ids
        request = self._cm_waiting_requests().get(self.id)
        tone = {'stopped': 'muted', 'waiting': 'warn', 'none': 'bad', 'scheduled': 'info',
                'differs': 'warn', 'in_force': 'ok'}.get(self.x_cm_state, '')
        fact = self._fact
        Request = self.env['ksw.client.multiplier.request']
        readable = Request.search([('client_id', '=', self.id)]) if Request.has_access('read') \
            else Request
        facts = [
            fact(_('In Force'), self._cm_value(row.current_multiplier)
                 if row.current_multiplier else _('No value recorded')),
            fact(_('Since'), self._cm_day(current.date_from) if current else ''),
            fact(_('Came From'), self._cm_source(current)),
            fact(_('Next'), _('%(value)s from %(day)s', value=self._cm_value(row.next_multiplier),
                              day=self._cm_day(row.next_date)) if row.next_date else ''),
            fact(_('Waiting for GM'), _(
                '%(value)s from %(day)s (%(ref)s)', value=self._cm_value(request.new_multiplier),
                day=self._cm_day(request.effective_date), ref=request.name) if request else ''),
        ]
        bas = [
            fact(_('Account Code'), row.bas_code or _('Not in BAS: the customer was created in Odoo')),
            fact(_('BAS Says'), self._cm_value(row.bas_factor) if row.bas_checked_on else ''),
            fact(_('Compared On'), self._wp_moment(row.bas_checked_on)),
            fact(_('Contact'), row.partner_id.name),
        ]
        history = [{
            'key': 'rate-%s' % rate.id,
            'name': self._cm_value(rate.multiplier),
            'action': self._open_action(rate.request_id) if rate.request_id in readable else False,
            'value': '',
            'note': self._wp_line([
                _('from %s', self._cm_day(rate.date_from)) if rate.date_from else _('from the start'),
                self._cm_source(rate)]),
            'tone': 'ok' if rate == current else '',
        } for rate in row.rate_ids.sorted(
            lambda r: (r.date_from or fields.Date.to_date('1900-01-01'), r.id), reverse=True)]
        asked = [{
            'key': 'request-%s' % req.id,
            'name': req.x_mr_ref,
            'action': self._open_action(req),
            'value': self._cm_value(req.new_multiplier),
            'note': self._wp_line([self._selection_label(req, 'state'),
                                   self._cm_day(req.request_date), req.requested_by_id.name]),
            'tone': {'pending': 'warn', 'returned': 'warn', 'refused': 'bad'}.get(req.state, ''),
        } for req in readable]
        actions = []
        if self.env.su or self.env.user.has_group(SUPERVISOR):
            actions.append({
                'key': 'change', 'method': 'action_request_change', 'primary': not request,
                'label': _('Open Pending Request') if request else _('Request Change')})
        return {
            'id': self.id,
            'kind': _('Client Multiplier'),
            'chip': {'text': self._selection_label(self, 'x_cm_state'), 'tone': tone},
            'title': row.name or '',
            'date': self.x_cm_client_note or '',
            'open': self._open_action(self),
            'actions': actions,
            'flow': [],
            'sections': self._wp_sections([
                {'title': _('Multiplier'), 'facts': facts},
                {'title': _('In BAS'), 'facts': bas}]),
            'lists': [
                {'key': 'history', 'title': _('History'), 'lines': history[:RECENT],
                 'more': max(len(history) - RECENT, 0),
                 'empty': _('No value was ever recorded for this client.')},
                {'key': 'requests', 'title': _('Requests'), 'lines': asked[:RECENT],
                 'more': max(len(asked) - RECENT, 0),
                 'empty': _('No change was ever asked for.')},
            ],
            'siblings': [],
        }


class KswClientMultiplierRequest(models.Model):
    _name = 'ksw.client.multiplier.request'
    _inherit = ['ksw.client.multiplier.request', 'ksw.water.page.mixin']

    x_mr_ref = fields.Char(string='Request', compute='_compute_request_row')
    x_mr_when = fields.Char(string='Asked On', compute='_compute_request_row')
    x_mr_client = fields.Char(string='Client Name', compute='_compute_request_row')
    x_mr_client_note = fields.Char(string='Account in Words', compute='_compute_request_row')
    x_mr_before = fields.Char(string='Multiplier Before, in Words', compute='_compute_request_row')
    x_mr_asker_note = fields.Char(string="Requester's Department", compute='_compute_request_row')
    x_mr_state_note = fields.Char(string='Status Remarks', compute='_compute_request_row')

    def _mr_day(self, day):
        return format_date(self.env, day, date_format='d MMM y') if day else ''

    def _mr_value(self, value):
        return self._number(value, digits=2)

    def _mr_before(self):
        """The value the change starts from: stamped once sent, the client's
        own while it is still a draft."""
        self.ensure_one()
        row = self.sudo()
        return row.current_multiplier if row.state == 'draft' else row.old_multiplier

    @api.depends_context('lang')
    @api.depends('name', 'state', 'request_date', 'client_id', 'old_multiplier', 'new_multiplier',
                 'department_id', 'gm_employee_id', 'gm_user_id', 'approved_by_id', 'approved_on',
                 'refuse_reason', 'return_reason')
    def _compute_request_row(self):
        today = fields.Date.context_today(self)
        for request in self:
            row = request.sudo()
            sent = row.name and row.name != '/'
            if row.state == 'draft':
                note = _('not sent yet')
            elif row.state == 'pending':
                days = (today - row.request_date).days if row.request_date else 0
                note = self._wp_line([
                    _('with %s', row.gm_user_id.name or row.gm_employee_id.name)
                    if row.gm_employee_id or row.gm_user_id else _('no GM is set'),
                    _('%s days', days) if days > 1 else ''])
            elif row.state == 'returned':
                note = row.return_reason
            elif row.state == 'refused':
                note = row.refuse_reason
            elif row.state == 'approved':
                note = _('by %s', row.approved_by_id.name) if row.approved_by_id else False
            else:
                note = False
            request.x_mr_ref = row.name if sent else _('Draft')
            request.x_mr_when = self._mr_day(row.request_date) or False
            # The name alone: the picker's "[code] name" says the code twice here.
            request.x_mr_client = row.client_id.name or False
            request.x_mr_client_note = row.client_id.bas_code or _('not in BAS')
            request.x_mr_before = _('was %s', self._mr_value(request._mr_before()))
            request.x_mr_asker_note = row.department_id.name or False
            request.x_mr_state_note = (note or '').strip() or False

    @api.depends('name', 'client_id')
    def _compute_display_name(self):
        """A draft has no reference yet: it is known by its client."""
        for request in self:
            row = request.sudo()
            if row.name and row.name != '/':
                request.display_name = row.name
            else:
                request.display_name = self._wp_line([_('Draft'), row.client_id.name])

    # ------------------------------------------------------------------
    # The band
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        domain = Domain(domain or [])
        count = lambda extra: self.search_count(domain & Domain(extra))  # noqa: E731
        mine = count([('x_is_pending_my_action', '=', True)])
        waiting = count([('state', '=', 'pending')])
        returned = count([('state', '=', 'returned')])
        month = fields.Date.context_today(self).replace(day=1)
        approved = count([('state', '=', 'approved'), ('approved_on', '>=', month)])
        figures = [
            self._figure('mine', _('Waiting for Me'), self._wp_count(mine),
                         note=_('yours to decide or correct') if mine else '',
                         search='to_decide', tone='warn'),
            self._figure('pending', _('Waiting for GM'), self._wp_count(waiting),
                         search='pending', optional=True),
            self._figure('returned', _('Returned to Requester'), self._wp_count(returned),
                         note=_('to correct and send again') if returned else '',
                         search='returned', tone='warn', optional=True),
            self._figure('approved', _('Approved This Month'), self._wp_count(approved),
                         search='approved_month'),
        ]
        return {'figures': figures, 'shortcuts': []}

    # ------------------------------------------------------------------
    # The opened row
    # ------------------------------------------------------------------
    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        tone = {'draft': 'muted', 'pending': 'warn', 'returned': 'warn', 'approved': 'ok',
                'refused': 'bad', 'cancel': 'muted'}.get(row.state, '')
        fact = self._fact
        before = self._mr_value(self._mr_before())
        new = self._mr_value(row.new_multiplier)
        day = self._mr_day(row.effective_date)
        change = [
            fact(_('Client'), row.client_id.name, 'client_id', row.client_id),
            fact(_('Account Code'), row.client_id.bas_code or _('Not in BAS')),
            fact(_('Multiplier Before'), before),
            fact(_('New Multiplier'), new),
            fact(_('Effective From'), day),
            fact(_('What It Changes'), _(
                'Deliveries to this client from %(day)s count %(new)s; earlier ones keep %(old)s.',
                day=day, new=new, old=before) if row.state not in ('refused', 'cancel') else ''),
            fact(_('Why'), row.reason),
        ]
        asked = [
            fact(_('Requested By'), row.requested_by_id.name),
            fact(_('On'), self._mr_day(row.request_date)),
            fact(_('Department'), row.department_id.name),
        ]
        decision = [
            fact(_('Approver (GM)'), row.gm_employee_id.name),
            fact(_('Decided By'), row.approved_by_id.name),
            fact(_('On'), self._wp_moment(row.approved_on)),
            fact(_('Why Returned'), row.return_reason if row.state == 'returned' else ''),
            fact(_('Why Refused'), row.refuse_reason if row.state == 'refused' else ''),
        ]
        actions = []
        if self.can_approve:
            actions += [
                {'key': 'approve', 'label': _('Approve'), 'method': 'action_approve',
                 'primary': True, 'confirm': _(
                     '%(client)s goes to %(new)s from %(day)s. Deliveries before that keep %(old)s.',
                     client=row.client_id.name, new=new, day=day, old=before)},
                {'key': 'return', 'label': _('Return to Requester'),
                 'method': 'action_return_open'},
                {'key': 'refuse', 'label': _('Refuse'), 'method': 'action_refuse_open'},
            ]
        mine_to_send = row.state in ('draft', 'returned') and row.requested_by_id == self.env.user \
            and self.env.user.has_group(SUPERVISOR)
        if mine_to_send:
            actions.append({
                'key': 'send', 'method': 'action_submit', 'primary': True,
                'label': _('Send Again to GM') if row.state == 'returned' else _('Send to GM')})
        if self.can_review:
            actions.append({'key': 'review', 'label': _('Review Decision'),
                            'method': 'action_review_open'})
        return {
            'id': self.id,
            'kind': _('Multiplier Request'),
            'chip': {'text': self._selection_label(row, 'state'), 'tone': tone},
            'title': row.client_id.name or '',
            'date': self._wp_line([self.x_mr_ref, row.requested_by_id.name,
                                   self._mr_day(row.request_date)]),
            'open': self._open_action(self),
            'actions': actions,
            'flow': [],
            'sections': self._wp_sections([
                {'title': _('The Change'), 'facts': change},
                {'title': _('Asked'), 'facts': asked},
                {'title': _('Decision'), 'facts': decision}]),
            'lists': [],
            'siblings': [],
        }
