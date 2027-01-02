"""Water Delivery ▸ Fleet Management: the tankers as a worklist (Jan 2027).

The page was Odoo's plain editable list: nine single-field columns, fifteen
rows to a screen and the fleet in the order of its numbers, so it opened on
the tankers nobody drives ("1 Other", "210 Isuzu"...), three columns were
empty on nearly every row (plate, clients, cost centre) and nothing said which
tanker cannot deliver, or why. A driver's clients were drawn as tags stacked in
a narrow column.

What a supervisor comes here for is one question per tanker: **can it deliver,
and if not, what is missing**. So:

* ``x_water_state`` says it, stored (the list opens on what needs him, a
  figure above the list counts each answer and is the filter for it);
* the row says the rest in two lines a column (tanker, driver, branch, trip
  volume, the driver's clients, the last delivery);
* a click on a row opens the tanker beside the list (``ksw_peek``): what is
  missing and who fixes it, the driver, the clients one by one, the last
  deliveries, and the ways out (Set Up, Change a Driver, Deliveries, the
  vehicle's own page).

Nothing here decides anything new: what may be changed from this page, and by
whom, is still ``ksw.fleet.vehicle.write`` and ``_water_check_team``.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.tools import formatLang

from .ksw_fleet_vehicle import DISPATCHER_GROUP
from .ksw_water_dispatch import DRIVER_GROUP

BILLING_GROUP = 'KSW_water_delivery.group_water_billing'
SETUP_FORM = 'KSW_water_delivery.view_water_tanker_setup_form'
NOTE_FORM = 'KSW_water_delivery.view_water_delivery_note_form'

# Alphabetical order of the keys is the order of the list (Odoo orders a
# selection by its stored value): what needs the supervisor, then what works,
# then what stands.
WATER_STATES = [
    ('gap_branch', 'No Branch'),
    ('gap_double', 'Two Tankers'),
    ('gap_login', 'No App Login'),
    ('ready', 'Ready'),
    ('standing', 'No Driver'),
    ('tedder', 'Tedder'),
    ('vehicle', 'Other Vehicle'),
]
GAPS = ('gap_branch', 'gap_double', 'gap_login')
NOT_TANKERS = ('tedder', 'vehicle')   # listed, never counted as tankers
CLIENTS_SHOWN = 40   # a driver's clients listed in the opened row
RECENT = 5           # the last deliveries listed there


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    # Only so that a tanker's status follows its driver's OTHER tankers: the
    # app stops a driver who is on two ("Ask your supervisor to leave only
    # the one being driven today", `_water_assigned_vehicle`).
    x_water_vehicle_ids = fields.One2many(
        'ksw.fleet.vehicle', 'driver_id', string='Vehicles Driven',
        groups='hr.group_hr_user')


class KswFleetVehicle(models.Model):
    _name = 'ksw.fleet.vehicle'
    _inherit = ['ksw.fleet.vehicle', 'ksw.report.line.mixin']

    # Can this tanker deliver, and if not, the one thing in the way. Stored:
    # the list is ordered and counted by it. Every input is a stored field,
    # so it cannot go stale (a driver's role is his user's `group_ids`).
    x_water_state = fields.Selection(
        WATER_STATES, string='Delivery Status', compute='_compute_water_state',
        store=True, index=True,
        help='Ready: the tanker has a driver who can use the driver app, and a '
             'branch. Otherwise the one thing that stops it.')

    # What the row says under its first lines. Not stored: they follow the
    # dispatches of the day and the reader's language.
    x_wt_driver = fields.Char(string='Driver or None', compute='_compute_water_row')
    x_wt_driver_note = fields.Char(string='Driver Remarks', compute='_compute_water_row')
    x_wt_clients = fields.Char(string="Driver's Own Clients", compute='_compute_water_row')
    x_wt_clients_note = fields.Char(string='Clients Remarks', compute='_compute_water_row')
    x_wt_clients_tone = fields.Char(string='Clients Tone', compute='_compute_water_row')
    x_wt_last = fields.Char(string='Last Delivery', compute='_compute_water_row')
    x_wt_last_note = fields.Char(string='Deliveries Today', compute='_compute_water_row')
    x_wt_can_set_up = fields.Boolean(string='Can Set Up', compute='_compute_water_row')

    # ------------------------------------------------------------------
    # The status
    # ------------------------------------------------------------------
    @api.depends('vehicle_type', 'driver_id', 'driver_id.user_id', 'driver_id.user_id.active',
                 'driver_id.user_id.group_ids',
                 'driver_id.x_water_vehicle_ids.state', 'driver_id.x_water_vehicle_ids.active',
                 'x_picking_type_id', 'x_tanker_group_ids', 'x_tanker_group_ids.active')
    def _compute_water_state(self):
        for vehicle in self:
            driver = vehicle.driver_id
            if vehicle.vehicle_type == 'tank':
                # A tedder is pulled, never driven: nothing to set up here.
                state = 'tedder'
            elif vehicle.vehicle_type == 'other' and not vehicle.x_tanker_group_ids.filtered('active'):
                # A car or a pickup no supervisor keeps is not a tanker: the
                # page lists it (an administrator sees every own vehicle) and
                # asks nothing of it. Its driver needs no driver app.
                state = 'vehicle'
            elif not driver:
                state = 'standing'
            elif not driver.user_id.active or not driver.user_id.has_group(DRIVER_GROUP):
                # No login, a closed one, or one without the Driver role.
                state = 'gap_login'
            elif len(driver.x_water_vehicle_ids.filtered(lambda v: v.state == 'confirmed')) > 1:
                state = 'gap_double'
            elif not vehicle.x_picking_type_id:
                state = 'gap_branch'
            else:
                state = 'ready'
            vehicle.x_water_state = state

    # ------------------------------------------------------------------
    # The row
    # ------------------------------------------------------------------
    @api.model
    def _water_may_set_up(self):
        """May this user change a tanker from the page at all (its own
        tankers and team are `_water_check_team`'s to say)."""
        user = self.env.user
        return bool(self.env.su or user.has_group('base.group_system')
                    or user.has_group(DISPATCHER_GROUP) or user.has_group(BILLING_GROUP))

    def _water_notes(self):
        """The delivery notes these tankers delivered. A note is the delivery:
        the driver issues it at the client from his app, with or without a
        dispatch behind it, so deliveries are counted here and never on the
        dispatches (most notes have none)."""
        return Domain([
            ('x_is_water_delivery', '=', True), ('state', '=', 'done'),
            ('x_vehicle_id', 'in', self._origin.ids)])

    def _water_work(self):
        """What these tankers carry and delivered: ``(in hand, delivered
        today, last delivery)``, each ``{vehicle id: value}``. In hand is what
        a desk sent and the driver has not delivered yet (dispatches); the
        deliveries are the notes."""
        Dispatch = self.env['ksw.water.dispatch'].sudo()
        Note = self.env['stock.picking'].sudo()
        ids = self._origin.ids
        if not ids:
            return {}, {}, {}
        in_hand = {vehicle.id: count for vehicle, count in Dispatch._read_group(
            [('vehicle_id', 'in', ids), ('state', '=', 'dispatched')],
            ['vehicle_id'], ['__count'])}
        delivered = self._water_notes()
        start = Dispatch._desk_day_start()
        # The day before, by the indexed delivery date, only narrows the read
        # to two days of notes: the moment decides.
        today = {vehicle.id: count for vehicle, count in Note._read_group(
            delivered & Domain('x_delivery_date', '>=', start.date() - timedelta(days=1))
            & Domain('date_done', '>=', start),
            ['x_vehicle_id'], ['__count'])}
        last = {vehicle.id: when for vehicle, when in Note._read_group(
            delivered, ['x_vehicle_id'], ['date_done:max'])}
        return in_hand, today, last

    def _water_unpriced(self, clients, priced=None):
        """Those of `clients` the driver app will not offer: no fixed price of
        their own (`_water_client_scope` keeps priced clients only). `priced`
        when the caller already holds the priced clients' ids."""
        if not clients:
            return clients
        if priced is None:
            priced = self.env['ksw.water.pricing']._rated_partner_ids()
        return clients - clients.browse(priced)

    @api.depends_context('uid', 'lang')
    @api.depends('driver_id', 'driver_id.x_water_client_ids', 'x_water_state', 'x_picking_type_id')
    def _compute_water_row(self):
        may = self._water_may_set_up()
        in_hand, today, last = self._water_work()
        has_number = 'x_employee_no' in self.env['hr.employee']._fields
        # Asked once, and only when a driver on the page has a list of his own.
        priced = None
        if self.sudo().driver_id.x_water_client_ids:
            priced = self.env['ksw.water.pricing']._rated_partner_ids()
        for vehicle in self:
            row = vehicle.sudo()
            driver, state = row.driver_id, row.x_water_state
            key = vehicle._origin.id

            notes = []
            if state == 'gap_login':
                notes.append(_('No login for the driver app') if not driver.user_id.active
                             else _('His login has no Driver role'))
            elif state == 'gap_double':
                others = (driver.x_water_vehicle_ids - row._origin).filtered(
                    lambda v: v.state == 'confirmed')
                # Two names say it; the opened tanker lists them all.
                names = others.mapped('name')
                shown = ', '.join(names[:2]) + (' +%s' % (len(names) - 2) if len(names) > 2 else '')
                notes.append(_('Also on %s', shown))
            if driver and has_number and driver.x_employee_no:
                notes.append(_('No. %s', driver.x_employee_no))
            if in_hand.get(key):
                notes.append(_('%s in hand', in_hand[key]))
            vehicle.x_wt_driver = driver.name or (
                '' if state in NOT_TANKERS else _('No driver'))
            vehicle.x_wt_driver_note = row._wt_line(notes)

            clients = driver.x_water_client_ids
            unpriced = row._water_unpriced(clients, priced)
            if not driver or state == 'vehicle':
                main, note, tone = '', '', ''
            elif not clients:
                # Nearly every row: said in a word, quietly. The opened row
                # says it in full ("every client of Qairawan").
                main, note, tone = _('All'), '', 'quiet'
            else:
                main = _('1 client') if len(clients) == 1 else _('%s clients', len(clients))
                names = ', '.join(clients[:6].mapped('name'))
                note = row._wt_line([
                    _('%s without a price', len(unpriced)) if unpriced else '', names])
                tone = 'warn' if unpriced else ''
            vehicle.x_wt_clients = main
            vehicle.x_wt_clients_note = note
            vehicle.x_wt_clients_tone = tone

            done = today.get(key)
            if done:
                vehicle.x_wt_last = _('Today')
                vehicle.x_wt_last_note = _('1 delivery') if done == 1 else _('%s deliveries', done)
            else:
                vehicle.x_wt_last = row._day(last.get(key))
                vehicle.x_wt_last_note = ''
            vehicle.x_wt_can_set_up = may and state != 'tedder' and vehicle.x_in_my_tanker_groups

    @api.model
    def _wt_line(self, parts):
        """Parts of one line, each in its own direction (an Arabic name beside
        a figure otherwise draws the figure on the wrong side)."""
        return ' · '.join('\u2068%s\u2069' % part for part in parts if part)

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        """How many of the tankers shown can deliver, and what stops the
        others. Each figure is a filter of the search view."""
        counts = {state: count for state, count in self._read_group(
            Domain(domain or []), ['x_water_state'], ['__count'])}
        integer = lambda value: formatLang(self.env, value, digits=0)  # noqa: E731
        one = lambda count: [{'text': integer(count)}] if count else []  # noqa: E731
        labels = dict(self._fields['x_water_state']._description_selection(self.env))
        tedders, others = counts.get('tedder', 0), counts.get('vehicle', 0)
        driven = sum(counts.values()) - tedders - others
        gaps = sum(counts.get(state, 0) for state in GAPS)
        return {'figures': [
            self._figure(
                'all', _('Tankers'), one(driven),
                note=self._wt_line([
                    '' if not tedders else _('and 1 tedder') if tedders == 1
                    else _('and %s tedders', integer(tedders)),
                    '' if not others else _('1 other vehicle') if others == 1
                    else _('%s other vehicles', integer(others))])),
            self._figure(
                'ready', _('Ready'), one(counts.get('ready', 0)),
                note=_('can deliver') if counts.get('ready') else '', search='ready',
                title=_('A driver who can use the driver app, and a branch')),
            self._figure(
                'gaps', _('To Set Up'), one(gaps),
                note=self._wt_line(
                    '%s %s' % (labels[state], integer(counts[state]))
                    for state in GAPS if counts.get(state)),
                title=_('A driver is on it, and something stops him from delivering'),
                search='to_set_up', tone='warn'),
            self._figure(
                'standing', _('No Driver'), one(counts.get('standing', 0)),
                note=_('nobody drives them') if counts.get('standing') else '',
                title=_('A driver is handed a vehicle in Vehicle Custody (Change a Driver)'),
                search='no_driver'),
        ], 'shortcuts': []}

    # ------------------------------------------------------------------
    # A tanker opened beside the list
    # ------------------------------------------------------------------
    def _water_missing(self):
        """What stops this tanker, and who does what about it:
        ``[(what, what to do)]``."""
        self.ensure_one()
        row = self.sudo()
        driver, state = row.driver_id, row.x_water_state
        found = []
        if state == 'vehicle':
            return found
        if state == 'standing':
            found.append((_('No driver'), _(
                'Nobody drives it. A driver is handed the vehicle in Vehicle Custody '
                '(Change a Driver).')))
        if driver and not driver.user_id.active:
            found.append((_('No app login'), _(
                '%s has no login, so he cannot open the driver app and no desk can '
                'send him a dispatch. Ask IT for his login.', driver.name)))
        elif driver and not driver.user_id.has_group(DRIVER_GROUP):
            found.append((_('No app login'), _(
                'The login of %s has no Driver role in Water Delivery, so no desk '
                'can send him a dispatch. Ask IT to give it.', driver.name)))
        others = (driver.x_water_vehicle_ids - row).filtered(lambda v: v.state == 'confirmed')
        if driver and others:
            found.append((_('Two tankers'), _(
                '%(driver)s is also on %(tankers)s. The driver app stops a driver '
                'who is on two tankers: leave him the one he drives (Vehicle '
                'Custody, Change a Driver).',
                driver=driver.name, tankers=', '.join(others.mapped('name')))))
        if driver and state != 'tedder' and not row.x_picking_type_id:
            fallback = self.env['stock.picking']._water_picking_type_for(row)
            found.append((_('No branch'), _(
                'Its delivery notes are numbered under %s until a branch is '
                'chosen, and only that desk can dispatch it.',
                fallback.display_name) if fallback else _(
                    'Choose the branch whose delivery notes it writes.')))
        return found

    def ksw_peek(self):
        self.ensure_one()
        row = self.sudo()
        driver, state = row.driver_id, row.x_water_state
        Dispatch = self.env['ksw.water.dispatch'].sudo()
        fact = self._fact
        number = lambda value: formatLang(self.env, value, dp='Product Unit')  # noqa: E731

        in_hand, today, last = self._water_work()
        custody = row.x_custody_ids.filtered(
            lambda line: line.employee_id == driver and not line.date_to)[:1]
        login = ''
        if driver and state != 'vehicle':
            login = (_('No login') if not driver.user_id.active
                     else _('Login without the Driver role')
                     if not driver.user_id.has_group(DRIVER_GROUP) else _('Has a login'))
        sections = [{'title': _('What Is Missing'), 'facts': [
            fact(what, todo) for what, todo in self._water_missing()]}]
        if state == 'vehicle':
            sections.append({'title': _('Not a Tanker'), 'facts': [fact(_('Why'), _(
                'A vehicle of the type Other that is in no tanker group: nothing is '
                'asked of it here. To deliver water with it, add it to a tanker '
                'group (Employees, Configuration, Tanker Groups).'))]})
        sections.append({'title': _('Driver'), 'facts': [
            fact(_('Name'), driver.name, 'driver_id', driver or False),
            fact(_('Employee No.'),
                 driver.x_employee_no if driver and 'x_employee_no' in driver._fields else ''),
            fact(_('Phone'), driver.mobile_phone or driver.work_phone),
            fact(_('Driver App'), login),
            fact(_('Holds the Vehicle Since'), self._day(custody.date_from)),
            fact(_('In Hand Now'), '' if not in_hand.get(self.id) else _('1 dispatch')
                 if in_hand[self.id] == 1 else _('%s dispatches', in_hand[self.id])),
            fact(_('Delivered Today'), str(today[self.id]) if today.get(self.id) else ''),
        ]})
        coupled = row.x_tedder_ids if 'x_tedder_ids' in row._fields else row.browse()
        head = row.x_head_id if 'x_head_id' in row._fields else row.browse()
        sections.append({'title': _('Tanker'), 'facts': [
            fact(_('Type'), self._selection_label(row, 'vehicle_type')),
            fact(_('Plate'), row.plate_number),
            fact(_('Branch'), row.x_picking_type_id.display_name,
                 'x_picking_type_id', row.x_picking_type_id or False),
            fact(_('Trip Volume'),
                 '%s m³' % number(row.x_capacity_m3) if row.x_capacity_m3 else ''),
            fact(_('Pulls'), ', '.join(coupled.mapped('name'))),
            fact(_('Pulled By'), head.name),
            fact(_('Cost Centre'), row.x_analytic_account_id.display_name),
            fact(_('Tanker Groups'), ', '.join(row.x_tanker_group_ids.mapped('name'))),
            fact(_('Last Delivery'), Dispatch._desk_when(last.get(self.id))),
        ]})
        sections = [dict(section, facts=[f for f in section['facts'] if f['value']])
                    for section in sections]

        lists = []
        if driver:
            clients = driver.x_water_client_ids
            unpriced = row._water_unpriced(clients)
            branch = row.x_picking_type_id.display_name
            lists.append({
                'key': 'clients',
                'title': _("The Driver's Own Clients"),
                'lines': [{
                    'key': 'client-%s' % client.id,
                    'name': client.name,
                    'value': '',
                    'note': _('No price: the driver app does not offer it')
                    if client in unpriced else '',
                    'tone': 'warn',
                } for client in clients[:CLIENTS_SHOWN]],
                'more': _('And %s more', len(clients) - CLIENTS_SHOWN)
                if len(clients) > CLIENTS_SHOWN else '',
                'empty': _('No list of his own: he delivers to every client of %s.', branch)
                if branch else _('No list of his own: he delivers to every client of his branch.'),
            })
        Note = self.env['stock.picking']
        recent = Note.sudo().search(
            self._water_notes(), order='date_done desc, id desc', limit=RECENT + 1)
        if recent:
            lists.append({
                'key': 'deliveries',
                'title': _('Last Deliveries'),
                'lines': [{
                    'key': 'note-%s' % note.id,
                    'name': note.name,
                    # A supervisor reads the notes of his own drivers: another
                    # driver's note on this tanker stays a number.
                    'action': self._open_action(note.sudo(False), NOTE_FORM),
                    'value': ('%s %s' % (
                        number(note.x_load_qty), note.move_ids[:1].product_uom.name or '')).strip(),
                    'note': self._wt_line([
                        Dispatch._desk_when(note.date_done), note.partner_id.name]),
                } for note in recent[:RECENT]],
                'more': _('All deliveries of this tanker')
                if len(recent) > RECENT and Note.has_access('read') else '',
                'more_entry': {'method': 'action_water_deliveries'},
            })

        actions = []
        if self.x_wt_can_set_up:
            actions.append({'key': 'set_up', 'label': _('Set Up'),
                            'method': 'action_water_set_up', 'primary': True})
        if self._water_driver_change_offered():
            actions.append({'key': 'change_driver', 'label': _('Change a Driver'),
                            'method': 'action_water_change_driver'})
        page = self._open_action(self)
        if page:
            actions.append({'key': 'vehicle', 'label': _('Vehicle Page'), 'action': page})

        tone = 'ok' if state == 'ready' else 'warn' if state in GAPS else ''
        others = (driver.x_water_vehicle_ids - row).filtered(lambda v: v.state == 'confirmed')
        return {
            'id': self.id,
            'kind': self._selection_label(row, 'vehicle_type'),
            'chip': {'text': self._selection_label(row, 'x_water_state'), 'tone': tone},
            'title': row.name or '',
            'date': self._wt_line([
                driver.name or ('' if state in NOT_TANKERS else _('No driver')),
                row.x_picking_type_id.display_name]),
            'open': False,
            'actions': actions,
            'flow': [],
            'sections': [section for section in sections if section['facts']],
            'lists': lists,
            'siblings_title': _('Also With This Driver'),
            'siblings': [{
                'id': other.id,
                'item': other.name,
                'kind': self._selection_label(other, 'vehicle_type'),
                'quantity': '',
            } for other in others],
        }

    # ------------------------------------------------------------------
    # Where the opened tanker leads
    # ------------------------------------------------------------------
    def action_water_set_up(self):
        """The three things dispatch keeps on a tanker, in one dialog: its
        branch, its trip volume and its driver's clients."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Set Up %s', self.display_name),
            'res_model': self._name,
            'res_id': self.id,
            'views': [(self.env.ref(SETUP_FORM).id, 'form')],
            'target': 'new',
            # As on the list: the write is one of this page's (team and group
            # checks, and the driver refused).
            'context': {'ksw_water_tanker_assign': True},
        }

    def action_water_deliveries(self):
        """Every delivery note of this tanker, on the notes' own list."""
        self.ensure_one()
        ref = self.env.ref
        return {
            'type': 'ir.actions.act_window',
            'name': _('Deliveries of %s', self.display_name),
            'res_model': 'stock.picking',
            'views': [(ref('KSW_water_delivery.view_water_delivery_note_list').id, 'list'),
                      (ref(NOTE_FORM).id, 'form')],
            'search_view_id': [ref('KSW_water_delivery.view_water_delivery_note_search').id, 'search'],
            'domain': [('x_is_water_delivery', '=', True), ('x_vehicle_id', '=', self.id)],
            'context': {'create': False},
            'target': 'current',
        }

    def _water_driver_change_offered(self):
        """Vehicle Custody's own entry, for whoever it would let choose this
        vehicle. Water Delivery does not depend on that app: without it the
        button is simply not there."""
        self.ensure_one()
        if 'ksw.vehicle.driver.change.wizard' not in self.env:
            return False
        Wizard = self.env['ksw.vehicle.driver.change.wizard']
        if not Wizard.has_access('create'):
            return False
        return self in Wizard.new({}).allowed_vehicle_ids._origin

    def action_water_change_driver(self):
        """Who drives a vehicle is decided in Vehicle Custody; from here, the
        way there with this vehicle already chosen."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'KSW_vehicle_custody.action_ksw_vehicle_driver_change_wizard')
        action['context'] = {'default_vehicle_id': self.id}
        return action
