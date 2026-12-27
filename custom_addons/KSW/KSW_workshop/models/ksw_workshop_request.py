from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.addons.KSW_form_guide import at_field

# Suffix stamped on the bare hr.employee records the legacy history import
# creates for requesters who never had an Odoo account (scripts/import_history.py).
# They exist only to satisfy ksw.workshop.request.employee_id (required) — the
# real submitted name and email live on the request itself in
# x_legacy_requester_name / x_legacy_requester_email, so nothing depends on
# them being visible. They are created archived and the 19.0.7.0.0 migration
# archives the ones already in the database: 83 of them were inflating the
# employee headcount and turning up in every employee picker.
LEGACY_PLACEHOLDER_SUFFIX = ' (Legacy Import - No Odoo Account)'

# Keyword -> request_type. This is now the SEED for the nine
# ksw.workshop.request.type rows (data/request_types.xml) and the input to the
# 19.0.6.0.0 migration — it is no longer the live ruleset. The live keywords
# live on those records, where the workshop manager maintains them; read them
# from there, never from here.
#
# Ordering mattered when a request could only carry one type: the first match
# won, so the most specific/most common work went first. 872 of the 17,079
# descriptions match more than one of these, and every one of those lost the
# rest of its answer. request_type_ids (Many2many) keeps them all, which is
# why the ordering below is now only the display order of the tags.
#
# Patterns are POSIX regex fragments fed to SQL `~*` by the 19.0.6.0.0
# migration, so they must stay valid PostgreSQL regexes. Arabic misspellings
# are deliberate: `زبت` for `زيت` and `chance oil` for `change oil` are how the
# supervisors actually typed them, and together they are hundreds of rows.
#
# Coverage on the KSWCO corpus is ~74%; the remaining ~26% is a long tail of
# one-off free text and is deliberately left NULL ("Unclassified") rather than
# swept into a catch-all, so a report never implies a classification nobody made.
REQUEST_TYPE_KEYWORDS = [
    ('oil_filters', r'زيت|زبت|فلتر|فلاتر|change oil|chance oil|chang oil|oil change'),
    ('tyres', r'اطار|إطار|كفر|بنشر|كاوتش'),
    ('brakes', r'فرامل|بريك|قماشات'),
    ('electrical', r'كهرب|دينامو|بطاري|سلف|مولد'),
    ('bodywork', r'لحام|سمكر|دهان|بوية'),
    ('water_pump', r'موتور|طرمبة|مضخة'),
    ('hoses', r'هوز|خرطوم'),
    ('mechanical', r'كلتش|جير|دبرياج|عفشة|رديتر|مكيف|دنجل'),
    ('inspection', r'فحص دوري|الفحص الدوري|استمارة'),
]


class KswWorkshopRequest(models.Model):
    _name = 'ksw.workshop.request'
    _description = 'Workshop Service Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'create_date desc'

    # Fields whose write access is restricted beyond what the ACL alone
    # expresses. See write() below — kept as a single source of truth so
    # both the guard and any future audit of "who can touch what" read
    # from the same place.
    _IMMUTABLE_FIELDS = {'employee_id'}
    _STATE_FIELDS = {'state', 'rejection_reason', 'return_reason', 'completion_date',
                     'x_close_reason', 'x_returned_date'}
    _INTERNAL_NOTE_FIELDS = {'note', 'note_to_requester'}
    _REPORT_FIELDS = {
        'entry_datetime', 'exit_datetime', 'odometer_reading', 'x_odometer_restarted', 'tire_pressure',
        'tire_bolts', 'work_statement', 'repairs_parts', 'technician_id',
        'parts_cost', 'labor_cost', 'part_line_ids', 'labor_line_ids',
    }
    _REQUESTER_FIELDS = {
        'client_id', 'vehicle_type', 'vehicle_id', 'driver_id', 'description',
        'x_cash_customer_name', 'x_cash_vehicle_number', 'x_cash_tank_number',
        'x_cash_plate_number', 'x_cash_driver_name', 'x_cash_brand', 'x_cash_model', 'x_cash_year',
    }
    _MANAGER_ONLY_FIELDS = {'is_cash_customer'}
    # Which workshop does the job. Derived at creation; only a workshop manager
    # sends it elsewhere (and the record rules let him do so only from a
    # workshop of his own).
    _ROUTING_FIELDS = {'workshop_id'}
    # Tags are the workshop's own classification, not the requester's — they
    # are derived from his words, and corrected by the people who did the work.
    _CLASSIFICATION_FIELDS = {'request_type_ids'}

    name = fields.Char(default='New', copy=False, readonly=True, tracking=True)

    employee_id = fields.Many2one(
        'hr.employee', string='Requested By', required=True,
        default=lambda self: self.env.user.employee_id, readonly=True,
    )
    # Kept although it is no longer on the form: it is stored, and the
    # "Department" group-by in the search view measures on it. The other three
    # employee mirrors (work email, mobile, job title) were form-only and went
    # with the Requester section.
    department_id = fields.Many2one(related='employee_id.department_id', store=True, readonly=True)
    # Set when a Requester Assistant raises the request: the requester whose
    # trucks it is for. Written by create()/write() only, never by the client
    # (see _apply_on_behalf); the requester reads the request through it.
    x_on_behalf_of_id = fields.Many2one(
        'res.users', string='On Behalf Of', readonly=True, copy=False, index=True,
        help='The workshop requester this request was raised for by his assistant.')
    # A Manager Assistant follows every request of his managers' departments
    # (Dec 2026, user's decision): read-only, through
    # rule_ksw_workshop_request_assistant and the Department Requests menu.
    # Same reach as that rule, from _ksw_assistant_team_domain.
    x_in_assisted_team = fields.Boolean(
        string="My Managers' Department", compute='_compute_in_assisted_team',
        search='_search_in_assisted_team')
    # A snapshot set by create() from the department of the supervisor whose
    # truck it is (_workshop_for_requester), not a compute: a supervisor who
    # moves department later must not move his old repairs to another
    # workshop. Not required at the column level only because rows predating
    # the 19.0.13.0.0 migration had none; create() always fills it.
    workshop_id = fields.Many2one(
        'ksw.workshop', string='Workshop', tracking=True, index=True,
        ondelete='restrict', copy=False,
        default=lambda self: self._default_workshop_id(),
        help="The workshop doing the job: the home workshop of the requester's "
             "department. Only an administrator can send it to another workshop.")

    # The four original values keep their keys; the rest were added once the
    # 17k imported descriptions showed what the workshop actually does — tyres
    # and brakes alone are ~2,150 requests that used to collapse into
    # "Mechanical". See REQUEST_TYPE_KEYWORDS below for how history was
    # classified.
    request_type = fields.Selection([
        ('oil_filters', 'Oil & Filters'),
        ('tyres', 'Tyres'),
        ('brakes', 'Brakes'),
        ('electrical', 'Electrical'),
        ('bodywork', 'Bodywork / Welding'),
        ('water_pump', 'Water Pump / Motor'),
        ('hoses', 'Hoses'),
        ('mechanical', 'Mechanical'),
        ('inspection', 'Periodic Inspection'),
    ], string='Request Type (legacy)', tracking=True)

    # What the request is about, as tags. Replaces the Selection above, which
    # is kept only as the provenance record of what each imported row was
    # classified as in Aug 2026 — it is on no view and nothing writes it.
    #
    # Nobody picks these: the requester types a description and the tags are
    # derived from it (_derive_request_types below). Asking a driver to place
    # his own fault in one of nine buckets is asking the wrong person, which
    # is why the field used to be wrong so often.
    request_type_ids = fields.Many2many(
        'ksw.workshop.request.type',
        'ksw_workshop_request_type_rel', 'request_id', 'type_id',
        string='Request Type', tracking=True)
    x_request_type_derived = fields.Boolean(
        string='Type Derived from Description', readonly=True, copy=False, default=True,
        help="True while the tags are the ones the keywords produced. Editing them by "
             "hand clears it, and from then on they are left alone — a correction must "
             "never be undone by the next edit to the description.")

    is_cash_customer = fields.Boolean(string='Cash Customer', tracking=True, copy=False)
    # Not compute_sudo: inside a sudo compute env.su is true for everybody, so
    # the env.su exemption below handed the checkbox to every requester.
    x_can_toggle_cash_customer = fields.Boolean(
        compute='_compute_x_can_toggle_cash_customer',
    )
    # The workshop comes from the requester's department; only an
    # administrator sends a request to another one (user, 2026-11-30).
    x_can_move_workshop = fields.Boolean(compute='_compute_x_can_move_workshop')

    # A client is a res.partner carrying the customer role — Odoo's native
    # marker, the same one KSW_commissions and the BAS customer importer
    # already use. Without this domain the picker offered every contact in
    # the database, employees included. KSW's own fleet stays a valid client:
    # KSW_fleet stamps customer_rank=1 on env.company.partner_id.
    #
    # The customer role alone stopped being enough once the BAS sync landed:
    # 819 partners carry it and one of them owns a vehicle. So the picker is
    # narrowed a second time, to the clients the workshop manager registered
    # under Configuration -> Clients (ksw.workshop.client — a role assignment,
    # not a flag on the party). ksw.fleet.vehicle.client_id carries the exact
    # same domain, applied from this module; a test asserts they stay equal,
    # because a client pickable here whose vehicles are not pickable there
    # would be a dead end on this very form.
    client_id = fields.Many2one(
        'res.partner', string='Client', tracking=True,
        domain="[('customer_rank', '>', 0), ('x_workshop_client_ids.active', '=', True)]",
        default=lambda self: self.env.company.partner_id,
    )
    vehicle_type = fields.Selection([
        # The truck head, T###. Called "Trailer" (تريلا) because that is what
        # the workshop and the supervisors call it (a "Tractor Unit" label was
        # tried on 2026-10-14 and got mixed up with the tedder within hours).
        ('trailer', 'Trailer (تريلا)'),
        ('isuzu', 'Isuzu'),
        # The tanker semi-trailer the head pulls, carrying the 32 m³ tank:
        # «تيدر 68», the name BAS and the workshop both use.
        ('tank', 'Tedder (تيدر)'),
        ('other', 'Other'),
    ], string='Vehicle Type', tracking=True)
    # Note: the default-context for this field's quick-create dialog
    # (default_client_id/default_vehicle_type) is set on the view's <field>
    # tag, not here — a field-level context= kwarg is expected to be a
    # static dict, not a dynamic per-record expression like domain= is;
    # passing a dynamic string here reaches web_read() as a raw string and
    # crashes with "with_context() argument after ** must be a mapping,
    # not str" the moment this field is touched during an onchange.
    vehicle_id = fields.Many2one(
        'ksw.fleet.vehicle', string='Vehicle', tracking=True,
        compute='_compute_vehicle_id', store=True, readonly=False,
        domain="[('client_id', '=', client_id), ('vehicle_type', '=', vehicle_type), "
               "('x_no_workshop', '=', False), "
               "'|', ('state', '=', 'confirmed'), ('id', '=', vehicle_id)]",
    )
    driver_id = fields.Many2one('hr.employee', string='Driver', tracking=True)
    # The vehicle's custodian (HR-12) is its driver: filled in and locked
    # (user, 2026-11-30). A tedder has no custodian of its own: its driver is
    # the custodian of the trailer it is coupled to (user, 2026-12-24). Only a
    # vehicle neither names anybody for keeps the picker.
    x_driver_from_custody = fields.Boolean(compute='_compute_driver_from_custody')
    # Says where a locked driver comes from, and what to do when it is wrong.
    x_driver_coupling_note = fields.Char(compute='_compute_driver_from_custody')

    # --- Cash Customer (walk-in): free-text mirror of the structured
    # client/vehicle fields above, for one-off work with no client/vehicle
    # record. Same shape as x_legacy_requester_name/email below. ---
    x_cash_customer_name = fields.Char(string='Customer Name (Cash)')
    x_cash_vehicle_number = fields.Char(string='Vehicle Number (Cash)')
    x_cash_tank_number = fields.Char(string='Tank Number (Cash)')
    x_cash_plate_number = fields.Char(string='Plate Number (Cash)')
    x_cash_driver_name = fields.Char(string='Driver Name (Cash)')
    x_cash_brand = fields.Char(string='Brand (Cash)')
    x_cash_model = fields.Char(string='Model (Cash)')
    x_cash_year = fields.Integer(string='Year (Cash)', aggregator=None)

    description = fields.Text(required=True, tracking=True)

    state = fields.Selection([
        ('new', 'New'),
        ('returned', 'Returned to Requester'),
        ('in_progress', 'In Progress'),
        ('completed', 'Completed'),
        # Dec 2026: "Close: No Work Needed" (duplicate, already done, no fault,
        # withdrawn, not resubmitted). Before Oct 2026 this was Reject; the
        # value is kept so every report already counts it as closed.
        ('rejected', 'Closed: No Work Needed'),
    ], default='new', tracking=True, copy=False, required=True)

    note = fields.Text(string='Internal Note')
    # Home ▸ Waiting for you (Dec 2026): the workshop manager triages new
    # requests and completes the ones in progress, at his own workshops; a
    # requester has a returned request to fix or withdraw. KSW_vehicle_custody
    # narrows it for its vehicle receipts.
    x_is_pending_my_action = fields.Boolean(compute='_compute_is_pending_my_action',
                                            search='_search_is_pending_my_action', string='Waiting for Me')
    note_to_requester = fields.Text(string='Note to Requester')
    rejection_reason = fields.Text(string='Why Closed')
    x_close_reason = fields.Selection([
        ('duplicate', 'Duplicate request'),
        ('already_done', 'Work already done'),
        ('no_fault', 'No fault found'),
        ('withdrawn', 'Withdrawn by the requester'),
        ('not_resubmitted', 'Not resubmitted in time'),
        ('other', 'Other'),
    ], string='Closed Because', copy=False, readonly=True)
    x_returned_date = fields.Datetime(string='Returned On', copy=False, readonly=True)
    x_duplicate_note = fields.Char(
        compute='_compute_duplicate_note', string='Same Vehicle',
        help="An open request for this vehicle.")
    x_completion_missing = fields.Char(
        compute='_compute_completion_missing', string='Still to Record',
        help='What the repair report must hold before the request can be completed.')
    return_reason = fields.Text(string='Return Reason', copy=False)
    completion_date = fields.Datetime(readonly=True, copy=False)
    # store=True so it can be used as a pivot/graph measure — an unstored
    # compute cannot be grouped, sorted or measured. Same reason as
    # helpdesk.ticket.resolution_hours.
    # avg, not the default sum: a group header adding up days in the workshop
    # across 40 jobs is a number nobody can use.
    duration_days = fields.Integer(compute='_compute_duration_days', store=True, aggregator='avg')

    # --- Repair report (workshop technician / manager only) ---
    entry_datetime = fields.Datetime(string='Entry Date/Time')
    exit_datetime = fields.Datetime(string='Exit Date/Time')
    # max: on a vehicle's group header the highest reading is its latest one.
    odometer_reading = fields.Integer(string='Odometer Reading', aggregator='max')
    # A six-digit odometer starts again from 0 after 999,999 (KSWCO WS20218,
    # T128: 964,833 in Sep 2024, 201,565 in Dec 2026). The workshop says so
    # here; Complete then accepts a reading below the last visit's.
    x_odometer_restarted = fields.Boolean(
        string='Odometer Restarted', tracking=True,
        help='The odometer passed 999,999 and started again from 0 since the last visit.')
    x_odometer_below_last = fields.Boolean(compute='_compute_odometer_below_last')
    tire_pressure = fields.Char(string='Tire Pressure')
    tire_bolts = fields.Char(string='Tire Bolts')
    work_statement = fields.Text(string='Statement of Required Work')
    repairs_parts = fields.Text(string='Repairs & Spare Parts')
    technician_id = fields.Many2one('hr.employee', string='Technician')
    x_legacy_technician_name = fields.Char(
        string='Technician Name (as recorded)', readonly=True, copy=False,
        help="The technician name written on the legacy sheet. Those names are bare "
             "first names that match no single hr.employee, so they could not become "
             "technician_id — this keeps them rather than losing them.")
    # The people the old sheet's name stands for («جلال وجاهدول» is two), set
    # once by the 19.0.13.5.0 migration (_ksw_link_legacy_technicians). Plain,
    # not computed: nothing in Odoo can change what the sheet said.
    # active_test off: most are archived technicians who left before Odoo.
    x_legacy_technician_ids = fields.Many2many(
        'ksw.workshop.technician', 'ksw_workshop_request_legacy_technician_rel',
        'request_id', 'technician_id', string='Technicians (old sheet)',
        readonly=True, copy=False, context={'active_test': False})
    # The technician reporting axis (Dec 2026). The repair report names who
    # did each job on its labor lines; technician_label read only the unused
    # technician_id and the legacy name, so every 2026 job was "None" in By
    # Technician. A request with two technicians counts once for each.
    technician_ids = fields.Many2many(
        'ksw.workshop.technician', 'ksw_workshop_request_technician_rel',
        'request_id', 'technician_id', string='Technicians',
        compute='_compute_technician_ids', store=True, context={'active_test': False},
        help="Who did the work: the technicians on the repair's labor lines, or for "
             "a request from the old sheet the people its technician name stands for.")
    technician_label = fields.Char(
        string='Technician (report)', compute='_compute_technician_label', store=True,
        help="The technicians as one line of text, for lists and printed reports.")
    # --- Spare parts issued (pass-through inventory) ---
    part_line_ids = fields.One2many(
        'ksw.workshop.part.line', 'request_id', string='Spare Parts Used')
    part_lines_cost = fields.Float(
        string='Spare Parts (Listed)', compute='_compute_part_lines_cost', store=True,
        help="Sum of the spare parts listed on this repair.")
    # Deliberately keeps its column and all 17,079 imported values — only its
    # label narrowed. Splitting the total this way (rather than turning
    # parts_cost itself into the computed total) is what makes this change
    # migration-free.
    parts_cost = fields.Float(
        string='Other Parts Cost',
        help="Free-typed figure for uncatalogued or one-off items that were not "
             "listed above. This is where the legacy history's parts costs live.")
    labor_cost = fields.Float(string='Labor / Service Fee')
    # --- Labor / service performed ---
    # What was done and who did it, itemised the way spare parts are. The fee
    # itself stays the single figure above: the workshop itemises the work,
    # not a price per task.
    labor_line_ids = fields.One2many(
        'ksw.workshop.labor.line', 'request_id', string='Labor / Service Performed')
    total_cost = fields.Float(
        string='Total Cost', compute='_compute_total_cost', store=True,
        help="Listed spare parts, plus other parts, plus labor. Note the legacy "
             "history barely carries costs (878 rows have a parts cost, 4 have a "
             "labor cost), so this is only meaningful for requests recorded in Odoo.")

    # --- History import bookkeeping ---
    x_legacy_uid = fields.Char(string='Legacy UID', readonly=True, copy=False)
    x_imported = fields.Boolean(default=False, readonly=True, copy=False)
    x_legacy_requester_name = fields.Char(
        string='Requester Name (as submitted)', readonly=True, copy=False,
        help="The name typed into the legacy form, kept for reference even when "
             "employee_id had to fall back to a placeholder (no matching Odoo account).")
    x_legacy_requester_email = fields.Char(
        string='Requester Email (as submitted)', readonly=True, copy=False,
        help="The email address the legacy form was submitted from, kept for "
             "reference regardless of whether it matched an Odoo user.")

    # --- "This year" history panel (see _compute_history) ---
    x_vehicle_history_ids = fields.Many2many(
        'ksw.workshop.request', string='Same Vehicle (This Year)', compute='_compute_history')
    x_driver_history_ids = fields.Many2many(
        'ksw.workshop.request', string='Same Driver (This Year)', compute='_compute_history')
    x_vehicle_history_count = fields.Integer(
        string='Visits This Year', compute='_compute_history')
    x_driver_history_count = fields.Integer(
        string='Driver Jobs This Year', compute='_compute_history')
    x_vehicle_history_cost = fields.Float(
        string='Spent on This Vehicle', compute='_compute_history')
    # Jobs counted above but left out of the lists because this user may not
    # open them (another workshop's, or for a technician one not his).
    x_vehicle_history_hidden = fields.Integer(compute='_compute_history')
    x_driver_history_hidden = fields.Integer(compute='_compute_history')

    # What was done and what was fitted, as one line each, for the report
    # lists. Unstored display columns: the list is paginated, and searching
    # goes through the underlying fields (see the search view).
    x_work_summary = fields.Char(string='Work Done', compute='_compute_report_summaries')
    x_parts_summary = fields.Char(string='Spare Parts', compute='_compute_report_summaries')

    # ------------------------------------------------------------------
    # Repairs by Type: only the chosen types as groups
    # ------------------------------------------------------------------
    def _keep_chosen_type_groups(self, groupby, rows):
        """Drop the groups of types the report was not narrowed to.

        The domain already keeps only repairs carrying a chosen type, but
        grouping by a many2many opens a group for every type such a repair
        carries — a report on Brakes listed 20 other types as well.
        """
        chosen = set(self.env.context.get('ksw_workshop_type_group_ids') or ())
        if not chosen or 'request_type_ids' not in groupby:
            return rows
        index = list(groupby).index('request_type_ids')
        return [row for row in rows if row[index].id in chosen]

    @api.model
    def _read_group(self, domain, groupby=(), aggregates=(), having=(), offset=0, limit=None, order=None):
        rows = super()._read_group(domain, groupby, aggregates, having, offset, limit, order)
        return self._keep_chosen_type_groups(groupby, rows)

    @api.model
    def _read_grouping_sets(self, domain, grouping_sets, aggregates=(), order=None):
        results = super()._read_grouping_sets(domain, grouping_sets, aggregates, order)
        return [self._keep_chosen_type_groups(groupby, rows)
                for groupby, rows in zip(grouping_sets, results)]

    @api.depends('labor_line_ids.description', 'work_statement',
                 'part_line_ids.description', 'part_line_ids.quantity', 'repairs_parts')
    def _compute_report_summaries(self):
        """Itemised lines when there are any, else the legacy free text.

        Most of the history predates itemised parts and labor: what was done
        and fitted is written in work_statement / repairs_parts.
        """
        for request in self:
            work = request.labor_line_ids.mapped('description')
            request.x_work_summary = ' · '.join(work) if work else (request.work_statement or False)
            parts = [
                '%s × %g' % (line.description or line.part_id.display_name or '', line.quantity)
                for line in request.part_line_ids
            ]
            request.x_parts_summary = ' · '.join(parts) if parts else (request.repairs_parts or False)

    @api.depends('labor_line_ids.technician_id', 'x_legacy_technician_ids')
    def _compute_technician_ids(self):
        for request in self:
            request.technician_ids = (
                request.labor_line_ids.technician_id or request.x_legacy_technician_ids)

    @api.depends('technician_ids.name', 'technician_id', 'technician_id.name',
                 'x_legacy_technician_name')
    def _compute_technician_label(self):
        for request in self:
            technicians = request.technician_ids.sorted(lambda t: (t.is_external, t.name or ''))
            request.technician_label = (
                ', '.join(n for n in technicians.mapped('name') if n)
                or request.technician_id.name or request.x_legacy_technician_name or False
            )

    @api.depends('part_line_ids.subtotal')
    def _compute_part_lines_cost(self):
        for request in self:
            request.part_lines_cost = sum(request.part_line_ids.mapped('subtotal'))

    @api.depends('parts_cost', 'part_lines_cost', 'labor_cost')
    def _compute_total_cost(self):
        for request in self:
            request.total_cost = (
                (request.parts_cost or 0.0)
                + (request.part_lines_cost or 0.0)
                + (request.labor_cost or 0.0)
            )

    @api.depends('completion_date', 'create_date')
    def _compute_duration_days(self):
        for request in self:
            if request.completion_date and request.create_date:
                request.duration_days = (request.completion_date - request.create_date).days
            else:
                request.duration_days = 0

    # How many past jobs the panel will show inline. The busiest vehicles in
    # the imported history run to a few hundred visits a year, and the point of
    # the panel is insight while triaging, not an archive — the "Workshop
    # Visits" stat button on the vehicle form is the uncapped route.
    _HISTORY_LIMIT = 100

    @api.depends_context('uid')
    @api.depends('vehicle_id', 'driver_id', 'client_id', 'create_date')
    def _compute_history(self):
        """Past jobs on this vehicle, and for this driver under this client, this year.

        The workshop's equivalent of the Time Off form's "<employee>'s summary
        (2026)" panel. The counts and cost are computed with sudo() so they are
        complete: a partial history that looks complete is worse than none.

        The lists hold only the jobs this user may open. The client reads every
        listed row as the user, so one row outside his record rules fails the
        whole form: since workshops are scoped (Nov 2026) the Tabuk manager
        picking a tedder with Nabiya visits could not raise a request (KSWCO
        2026-12-01, WS18510). What was left out is counted in *_hidden, so the
        panel says the list is partial. Per user, hence depends_context('uid').
        """
        today = fields.Date.context_today(self)
        Request = self.sudo()
        for request in self:
            # A brand-new form has a NewId, which no domain can express. This
            # guard is the only reason the panel does not crash on the one
            # screen it exists for.
            this_id = request.id if isinstance(request.id, int) else 0
            reference = request.create_date.date() if request.create_date else today
            year_start = reference.replace(month=1, day=1)
            year_end = reference.replace(month=12, day=31)
            common = [
                ('id', '!=', this_id),
                ('state', '!=', 'rejected'),
                ('create_date', '>=', fields.Datetime.to_datetime(year_start)),
                ('create_date', '<=', fields.Datetime.to_datetime(year_end).replace(
                    hour=23, minute=59, second=59)),
            ]

            vehicle_history = Request.browse()
            if request.vehicle_id:
                # A vehicle belongs to exactly one client, so "under this
                # client" is already implied here.
                vehicle_history = Request.search(
                    common + [('vehicle_id', '=', request.vehicle_id.id)],
                    order='create_date desc', limit=self._HISTORY_LIMIT,
                )

            driver_history = Request.browse()
            if request.driver_id and request.client_id:
                # The driver half does need the client stated: a driver can
                # move between clients, and mixing them would misread as one
                # relationship's history.
                driver_history = Request.search(
                    common + [
                        ('driver_id', '=', request.driver_id.id),
                        ('client_id', '=', request.client_id.id),
                    ],
                    order='create_date desc', limit=self._HISTORY_LIMIT,
                )

            visible_vehicle = vehicle_history.with_env(self.env)._filtered_access('read')
            visible_driver = driver_history.with_env(self.env)._filtered_access('read')
            request.x_vehicle_history_ids = visible_vehicle
            request.x_driver_history_ids = visible_driver
            request.x_vehicle_history_hidden = len(vehicle_history) - len(visible_vehicle)
            request.x_driver_history_hidden = len(driver_history) - len(visible_driver)
            request.x_vehicle_history_count = len(vehicle_history)
            request.x_driver_history_count = len(driver_history)
            request.x_vehicle_history_cost = sum(vehicle_history.mapped('total_cost'))

    @api.depends_context('uid')
    def _compute_x_can_toggle_cash_customer(self):
        can_toggle = self.env.su or self.env.user.has_group('KSW_workshop.group_workshop_manager')
        for request in self:
            request.x_can_toggle_cash_customer = can_toggle

    @api.depends_context('uid')
    def _compute_x_can_move_workshop(self):
        can_move = self._can_move_workshop()
        for request in self:
            request.x_can_move_workshop = can_move

    @api.model
    def _can_move_workshop(self):
        return self.env.su or self.env.user.has_group('base.group_system')

    @api.depends('client_id', 'vehicle_type')
    def _compute_vehicle_id(self):
        for request in self:
            if request.vehicle_id and (
                request.vehicle_id.client_id != request.client_id
                or (request.vehicle_type and request.vehicle_id.vehicle_type != request.vehicle_type)
            ):
                request.vehicle_id = False

    @api.depends('vehicle_id', 'is_cash_customer')
    def _compute_driver_from_custody(self):
        for request in self:
            vehicle = request.vehicle_id
            locked = bool(not request.is_cash_customer and request._custody_driver(vehicle))
            request.x_driver_from_custody = locked
            source = request._custody_vehicle(vehicle)
            request.x_driver_coupling_note = _(
                'Driver of %(h)s, the trailer pulling this tedder. If another trailer pulls it now, '
                'have it coupled to that trailer first.', h=source.name,
            ) if locked and source != vehicle else False

    @api.model
    def _custody_vehicle(self, vehicle):
        """The vehicle whose custodian brings this one in: itself, or the
        trailer pulling it for a tedder, which is never in anyone's custody.
        Empty for a tedder on no trailer."""
        vehicle = vehicle.sudo()
        if vehicle.vehicle_type == 'tank' and not vehicle.x_custodian_id:
            return vehicle.x_head_id
        return vehicle

    @api.model
    def _custody_driver(self, vehicle):
        return self._custody_vehicle(vehicle).x_custodian_id

    @api.onchange('vehicle_id')
    def _onchange_vehicle_id(self):
        follows = self._driver_follows_vehicle()
        for request in self:
            custodian = self._custody_driver(request.vehicle_id)
            if custodian:
                request.driver_id = custodian
            elif follows and request.vehicle_id.driver_id:
                request.driver_id = request.vehicle_id.driver_id

    @api.model
    def _workshop_driver_ids(self):
        """None = anyone; otherwise the employee ids the current user may name
        as a request's driver: his reporting line, himself included. An
        assistant gets his requesters' lines. No employee is an empty list,
        never the whole company."""
        user = self.env.user
        if self.env.su or user._ksw_workshop_whole_fleet():
            return None
        managers = self.env['res.users'].browse(user._ksw_workshop_assisted_manager_ids())
        if managers:
            allowed = set()
            for manager in managers:
                scope = self.with_user(manager)._workshop_driver_ids()
                if scope is None:
                    return None
                allowed |= scope
            return allowed
        employee = user.sudo().employee_id
        if not employee:
            return set()
        Employee = self.env['hr.employee'].sudo().with_context(ksw_workshop_driver_picker=False)
        return set(Employee.search([('id', 'child_of', employee.id)]).ids)

    def _driver_from_vehicle(self, vehicle):
        """The driver picking this vehicle fills in, when the fill-in is on.
        The tanker bridge adds the BAS driver."""
        return vehicle.sudo().driver_id

    @api.model
    def _check_driver_allowed(self, driver_id, vehicle_id):
        if self.env.su or not driver_id:
            return
        allowed = self._workshop_driver_ids()
        if allowed is None or driver_id in allowed:
            return
        # The fill-in may name a driver from another team: the truck's own.
        vehicle = self.env['ksw.fleet.vehicle'].browse(vehicle_id)
        if driver_id in self._custody_driver(vehicle).ids:
            return
        if vehicle_id and self._driver_follows_vehicle() \
                and driver_id in self._driver_from_vehicle(vehicle).ids:
            return
        raise UserError(_(
            '%s is not in your team. You can name as driver only yourself and '
            'the employees who report to you.',
            self.env['hr.employee'].sudo().browse(driver_id).name))

    @api.model
    def _driver_follows_vehicle(self):
        """Does picking a vehicle fill in its driver? Switched off (Oct 2026):
        the vehicle's recorded driver is not reliably who brings it in, so
        the requester names the driver himself. The fill-in code is kept for
        when the fleet's drivers are trusted; turn it back on with the system
        parameter KSW_workshop.driver_follows_vehicle = 1."""
        return self.env['ir.config_parameter'].sudo().get_param(
            'KSW_workshop.driver_follows_vehicle', '0') == '1'

    @api.onchange('is_cash_customer')
    def _onchange_is_cash_customer(self):
        for request in self:
            if request.is_cash_customer:
                request.client_id = False
                request.vehicle_type = False
                request.vehicle_id = False
            else:
                request.x_cash_customer_name = False
                request.x_cash_vehicle_number = False
                request.x_cash_tank_number = False
                request.x_cash_plate_number = False
                request.x_cash_driver_name = False
                request.x_cash_brand = False
                request.x_cash_model = False
                request.x_cash_year = False

    @api.constrains('is_cash_customer', 'client_id', 'vehicle_type', 'vehicle_id',
                     'driver_id')
    def _check_vehicle_and_cash_customer(self):
        for request in self:
            if request.is_cash_customer:
                # Every Cash Customer detail is optional, by decision
                # (2026-09-14): a walk-in is written down with whatever the
                # person at the counter actually has, and the description —
                # required for every request — is the part that always exists.
                continue
            if not request.client_id or not request.vehicle_id:
                raise at_field(ValidationError(_(
                    'Client and Vehicle are required unless this is a Cash Customer request.'
                )), request, 'client_id')
            # Vehicle Type and Driver are required of anyone submitting a
            # normal request, but NOT retro-applied to the 17,079 imported
            # rows: the Google Sheet never had a driver column (exactly one of
            # them carries a driver), so enforcing it here would make the whole
            # legacy history uneditable the moment a manager corrected a
            # vehicle on it.
            if not request.x_imported and not (request.vehicle_type and request.driver_id):
                raise at_field(ValidationError(_(
                    'Vehicle Type and Driver are required unless this is a Cash '
                    'Customer request.'
                )), request, 'vehicle_type')
            if request.vehicle_id.client_id != request.client_id:
                raise ValidationError(_(
                    'The selected vehicle does not belong to %s.', request.client_id.display_name
                ))
            if request.vehicle_type and request.vehicle_id.vehicle_type != request.vehicle_type:
                raise ValidationError(_(
                    'The selected vehicle is not a %s.',
                    dict(request._fields['vehicle_type'].selection).get(request.vehicle_type),
                ))

    # ------------------------------------------------------------------
    # Printed work order (report/ksw_workshop_request_print.xml)
    # ------------------------------------------------------------------
    # The groups of the form's Repair Report page: the paper shows what the
    # screen shows, so a requester's print carries no costs or parts.
    _PRINT_REPAIR_REPORT_GROUPS = (
        'KSW_workshop.group_workshop_technician',
        'KSW_workshop.group_workshop_reviewer',
        'KSW_workshop.group_workshop_manager',
    )

    @api.model
    def _ksw_print_shows_repair_report(self):
        user = self.env.user
        return any(user.has_group(xmlid) for xmlid in self._PRINT_REPAIR_REPORT_GROUPS)

    def _ksw_print_header(self):
        """Everything the paper names about who asked, the vehicle and the
        driver, read with sudo: the user may open the request, but a requester
        cannot read every employee or vehicle field it points at (an employee
        number is HR-gated), and a report raises on the first one it touches."""
        self.ensure_one()
        request = self.sudo()
        vehicle = request.vehicle_id
        driver = request.driver_id
        type_labels = dict(self._fields['vehicle_type']._description_selection(self.env))
        info = {
            'requester': (request.employee_id.name or request.x_legacy_requester_name or '').strip(),
            'on_behalf': request.x_on_behalf_of_id.name or '',
            'department': request.department_id.name or '',
        }
        if request.is_cash_customer:
            info.update({
                'client': request.x_cash_customer_name or '',
                'vehicle': request.x_cash_vehicle_number or '',
                'vehicle_type': type_labels.get(request.vehicle_type) or '',
                'plate': request.x_cash_plate_number or '',
                'plate_en': '', 'vin': '', 'colour': '',
                'tank': request.x_cash_tank_number or '',
                'make': ' '.join(filter(None, [
                    request.x_cash_brand, request.x_cash_model,
                    str(request.x_cash_year) if request.x_cash_year else ''])),
                'driver': (request.x_cash_driver_name or '').strip(),
                'driver_no': '',
            })
            return info
        info.update({
            'client': request.client_id.name or '',
            'vehicle': vehicle.name or '',
            'vehicle_type': type_labels.get(vehicle.vehicle_type or request.vehicle_type) or '',
            'plate': vehicle.plate_number or '',
            'plate_en': vehicle.x_plate_en or '',
            'vin': vehicle.x_vin or '',
            'colour': vehicle.x_color or '',
            'tank': vehicle.tank_number or '',
            'make': ' '.join(filter(None, [
                vehicle.brand, vehicle.model, str(vehicle.year) if vehicle.year else ''])),
            'driver': (driver.name or '').strip(),
            # KSW_payroll's field, which this module does not depend on.
            'driver_no': (driver['x_employee_no'] or '') if driver and 'x_employee_no' in driver._fields else '',
        })
        return info

    def _ksw_print_technicians(self):
        """Who did the work, for the technician's signature block: the people
        on the labor lines, External Service Location last, else the name
        carried over from the legacy sheet."""
        self.ensure_one()
        technicians = self.sudo().labor_line_ids.technician_id.sorted(lambda t: (t.is_external, t.name or ''))
        names = technicians.mapped('name')
        if not names and self.sudo().x_legacy_technician_name:
            names = [self.sudo().x_legacy_technician_name]
        return ', '.join(n for n in names if n)

    # ------------------------------------------------------------------
    # Reviewer: read-only views
    # ------------------------------------------------------------------
    @api.model
    def _is_workshop_reviewer_only(self):
        """A Reviewer who holds no role that writes requests.

        A reviewer who is also a requester keeps his normal views: he still
        raises and edits his own requests, and anyone else's is refused by
        write() and the record rules anyway.
        """
        user = self.env.user
        return user.has_group('KSW_workshop.group_workshop_reviewer') and not any(
            user.has_group(xmlid) for xmlid in (
                'KSW_workshop.group_workshop_manager',
                'KSW_workshop.group_workshop_technician',
                'KSW_workshop.group_workshop_requester',
                'KSW_workshop.group_workshop_requester_assistant',
            ))

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return key + (self._is_workshop_reviewer_only(),)

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        # Without this the repair report reads as editable on an In Progress
        # request and the reviewer only learns otherwise when Save fails.
        if view_type in ('form', 'list', 'kanban') and self._is_workshop_reviewer_only():
            for attr in ('create', 'edit', 'delete'):
                arch.set(attr, '0')
        return arch, view

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    @api.model
    def _ksw_assistant_team_domain(self, user=None):
        """Requests of the departments the managers `user` assists head:
        raised by one of those managers, on his behalf, or by anyone in those
        departments. Mirrors rule_ksw_workshop_request_assistant."""
        user = user or self.env.user
        managers = user._ksw_assisted_manager_ids()
        if not managers:
            return [('id', '=', False)]
        return ['|', '|', ('employee_id.user_id', 'in', managers),
                ('x_on_behalf_of_id', 'in', managers),
                ('employee_id.department_id', 'in', user._ksw_assisted_department_ids())]

    @api.depends_context('uid')
    def _compute_in_assisted_team(self):
        mine = set(self.sudo().search(self._ksw_assistant_team_domain()).ids) if self.ids else set()
        for request in self:
            request.x_in_assisted_team = request.id in mine

    def _search_in_assisted_team(self, operator, value):
        # Odoo 19 hands a boolean condition over as in/not in (gotcha #24).
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        ids = self.sudo().search(self._ksw_assistant_team_domain()).ids
        return [('id', 'in' if wanted else 'not in', ids)]

    @api.model_create_multi
    def create(self, vals_list):
        is_manager = self.env.su or self.env.user.has_group('KSW_workshop.group_workshop_manager')
        RequestType = self.env['ksw.workshop.request.type']
        for vals in vals_list:
            if not is_manager:
                vals['employee_id'] = self.env.user.employee_id.id
                vals['is_cash_customer'] = False
            elif not vals.get('employee_id'):
                # Requested By is readonly on the form, so the client never
                # sends it and its default only lands inside super().create(),
                # after the workshop is routed below. Unresolved, a Tabuk
                # manager's request routed as "no department" to Nabiya
                # (KSWCO WS19901-19903, 2026-12-01).
                vals['employee_id'] = self.env.context.get('default_employee_id') \
                    or self.env.user.employee_id.id
            if not vals.get('x_imported'):
                self._check_vehicle_serviced(vals.get('vehicle_id'))
            if not vals.get('x_imported') and not vals.get('is_cash_customer'):
                custodian = self._custody_driver(
                    self.env['ksw.fleet.vehicle'].browse(vals.get('vehicle_id')))
                if custodian:
                    vals['driver_id'] = custodian.id
                self._check_driver_allowed(vals.get('driver_id'), vals.get('vehicle_id'))
            if not vals.get('name') or vals['name'] == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('ksw.workshop.request') or 'New'
            # Tags come from the words the requester wrote. An explicit list
            # (an import, a manager creating on someone's behalf) is left
            # alone and marked as chosen, so it is never re-derived away.
            if vals.get('request_type_ids'):
                vals['x_request_type_derived'] = False
            else:
                derived = RequestType._match_description(vals.get('description'))
                vals['request_type_ids'] = [fields.Command.set(derived.ids)]
                vals['x_request_type_derived'] = True
        assistant_managers = self._assistant_managers_or_raise()
        for vals in vals_list:
            if not self.env.su:
                vals.pop('x_on_behalf_of_id', None)
            if assistant_managers:
                vals['x_on_behalf_of_id'] = self._pick_on_behalf(
                    assistant_managers, vals.get('vehicle_id')).id
        for vals in vals_list:
            if not self._can_move_workshop() or not vals.get('workshop_id'):
                vals['workshop_id'] = self._workshop_for_requester(
                    self.env['res.users'].browse(vals.get('x_on_behalf_of_id')),
                    self.env['hr.employee'].browse(vals.get('employee_id'))).id
        requests = super().create(vals_list)
        for request in requests:
            request._notify_workshop_managers()
        return requests

    @api.model
    def _check_vehicle_serviced(self, vehicle_id):
        """A vehicle the administrator took out of the workshop gets no
        request, from any route (a person, a receipt, a GM checkup): those
        routes skip the workshop for it, this only stops what slipped past.
        History brought in by the importer is still recorded."""
        vehicle = self.env['ksw.fleet.vehicle'].sudo().browse(vehicle_id or [])
        if vehicle.x_no_workshop:
            raise UserError(_('%s is not serviced by the workshop: no workshop request is raised for it.',
                              vehicle.name))

    @api.model
    def _workshop_for_requester(self, on_behalf_of, employee):
        """The home workshop of the supervisor whose truck it is: the
        department of the requester an assistant raised it for, otherwise of
        the requester himself. No department, or none with a home workshop up
        its tree: the main workshop."""
        department = on_behalf_of.sudo().employee_id.department_id if on_behalf_of \
            else employee.sudo().department_id
        return self.env['ksw.workshop']._for_department(department)

    @api.model
    def _default_workshop_id(self):
        # What create() will choose, so the form shows it before saving. An
        # assistant's request is his own manager's unless the truck says
        # otherwise; create() settles it.
        user = self.env.user
        assisted = self.env['res.users'].browse(user._ksw_workshop_assisted_manager_ids()[:1])
        return self._workshop_for_requester(assisted, user.employee_id).id

    @api.model
    def _assistant_managers_or_raise(self):
        """The requesters the current user raises requests for, as assistant.

        Empty for everyone who raises his own (requesters, the workshop,
        sudo). An assistant who assists nobody cannot raise anything: the
        role alone is inert, and saying so beats an empty vehicle list.
        """
        user = self.env.user
        if self.env.su or not user.has_group('KSW_workshop.group_workshop_requester_assistant') \
                or user.has_group('KSW_workshop.group_workshop_requester') \
                or user.has_group('KSW_workshop.group_workshop_manager'):
            return self.env['res.users']
        managers = self.env['res.users'].browse(user._ksw_workshop_assisted_manager_ids())
        if not managers:
            raise UserError(_(
                'You raise workshop requests for your manager, but your manager is not '
                'a workshop requester and nobody else is named on your user. Ask an '
                'administrator to set this up.'))
        return managers

    @api.model
    def _pick_on_behalf(self, managers, vehicle_id):
        """Which of the assisted requesters a request is for. Without vehicle
        scopes (KSW_workshop_tanker) there is nothing to tell them apart by,
        so it is the assistant's own manager, who comes first."""
        return managers[:1]

    def _check_report_edit_rights(self):
        """May the caller edit this request's repair report right now?

        Single source of truth: called from write() below — kept as its own
        method so it stays the one place this rule is expressed.
        """
        if self.env.su:
            return
        user = self.env.user
        if not (user.has_group('KSW_workshop.group_workshop_manager')
                or user.has_group('KSW_workshop.group_workshop_technician')):
            raise UserError(_('Only the workshop manager or a technician can edit the repair report.'))
        # sudo() for the state read only: once a request leaves in_progress
        # and this caller isn't its assigned technician, the technician
        # record rule hides the row entirely, and a plain (non-sudo) read
        # of .state would raise Odoo's generic ir.rule "not found" error
        # instead of this method's clean UserError.
        for request in self.sudo():
            if request.state != 'in_progress':
                raise UserError(_('The repair report can only be edited while the request is In Progress.'))

    def write(self, vals):
        # Set only by _apply_derived_types() below, so the tagger's own write
        # is not mistaken for a person choosing the tags by hand.
        deriving = self.env.context.get('ksw_deriving_request_types')
        if not self.env.su and not deriving:
            user = self.env.user
            is_manager = user.has_group('KSW_workshop.group_workshop_manager')
            touched = set(vals.keys())

            if touched & self._IMMUTABLE_FIELDS:
                raise UserError(_('The requester of a workshop request cannot be changed.'))

            if touched & (self._STATE_FIELDS | self._INTERNAL_NOTE_FIELDS) and not is_manager:
                raise UserError(_('Only the workshop manager can do this.'))

            if touched & self._ROUTING_FIELDS and not self._can_move_workshop() \
                    and self.filtered(lambda r: r.workshop_id.id != vals.get('workshop_id')):
                raise UserError(_('Only an administrator can send a request to another workshop.'))

            if touched & self._MANAGER_ONLY_FIELDS:
                if not is_manager:
                    raise UserError(_('Only the workshop manager can toggle Cash Customer.'))
                for request in self:
                    if request.state != 'new':
                        raise UserError(_('Cash Customer can only be changed while the request is New.'))

            if touched & self._REPORT_FIELDS:
                self._check_report_edit_rights()

            if touched & self._REQUESTER_FIELDS and not is_manager:
                for request in self:
                    if request.employee_id.user_id != user or request.state not in ('new', 'returned'):
                        raise UserError(_(
                            'You can only edit your own request while it is New or '
                            'Returned to you.'))

            if touched & self._CLASSIFICATION_FIELDS and not (
                is_manager or user.has_group('KSW_workshop.group_workshop_technician')
            ):
                raise UserError(_(
                    'The request type is set from the description. Only the workshop '
                    'can change it.'
                ))

        # Never from the client. When an assistant moves his request to
        # another truck, it may now be for another of his requesters.
        if not self.env.su:
            vals = {k: v for k, v in vals.items() if k != 'x_on_behalf_of_id'}
        if 'vehicle_id' in vals:
            self._check_vehicle_serviced(vals['vehicle_id'])
            assistant_managers = self._assistant_managers_or_raise()
            if assistant_managers:
                vals['x_on_behalf_of_id'] = self._pick_on_behalf(
                    assistant_managers, vals['vehicle_id']).id

        # A person choosing the tags ends the derivation, permanently: a
        # correction must not be undone by the next edit to the description.
        if 'request_type_ids' in vals and not deriving:
            vals = dict(vals, x_request_type_derived=False)

        if not self.env.su and 'vehicle_id' in vals:
            custodian = self._custody_driver(self.env['ksw.fleet.vehicle'].browse(vals['vehicle_id']))
            if custodian and not vals.get('is_cash_customer'):
                vals = dict(vals, driver_id=custodian.id)
        elif not self.env.su and 'driver_id' in vals:
            for request in self.filtered(lambda r: not r.is_cash_customer):
                custodian = self._custody_driver(request.vehicle_id)
                if custodian and vals['driver_id'] != custodian.id:
                    source = self._custody_vehicle(request.vehicle_id)
                    if source != request.vehicle_id:
                        raise UserError(_(
                            '%(t)s is coupled to %(h)s, so its driver is %(e)s. If another trailer '
                            'pulls it now, have it coupled to that trailer first.',
                            t=request.vehicle_id.sudo().display_name, h=source.name, e=custodian.name))
                    raise UserError(_(
                        'The driver of %(v)s is its custodian, %(e)s. A different driver '
                        'needs a handover form (HR-12) first.',
                        v=request.vehicle_id.sudo().display_name, e=custodian.name))

        if vals.get('driver_id') and not self.env.su:
            for request in self.filtered(lambda r: r.driver_id.id != vals['driver_id']):
                request._check_driver_allowed(
                    vals['driver_id'], vals.get('vehicle_id', request.vehicle_id.id))

        res = super().write(vals)

        # Still New and still untouched by a person: the tags follow the words.
        if 'description' in vals and 'request_type_ids' not in vals:
            stale = self.filtered(
                lambda request: request.x_request_type_derived
                and request.state in ('new', 'returned'))
            stale._apply_derived_types()
        return res

    def _apply_derived_types(self):
        """Re-run the keyword rules over each request's own description.

        sudo() because the rules are configuration and the requester editing
        his own description is not the one being asked to classify it; the
        context flag is what tells write() above that this is the tagger, not
        a person.
        """
        RequestType = self.env['ksw.workshop.request.type']
        for request in self:
            derived = RequestType._match_description(request.description)
            if derived != request.request_type_ids:
                request.sudo().with_context(ksw_deriving_request_types=True).write({
                    'request_type_ids': [fields.Command.set(derived.ids)],
                })

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------
    @api.model
    def _pending_domain(self):
        user = self.env.user
        returned = Domain([('state', '=', 'returned'), ('employee_id.user_id', '=', user.id)])
        if not user.has_group('KSW_workshop.group_workshop_manager'):
            return returned
        return returned | Domain([('workshop_id', 'in', user._ksw_workshop_scope_ids()),
                                  ('state', 'in', ('new', 'in_progress'))])

    @api.depends_context('uid')
    def _compute_is_pending_my_action(self):
        mine = set(self.search(self._pending_domain()).ids) if self.ids else set()
        for request in self:
            request.x_is_pending_my_action = request.id in mine

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if wanted else ~domain


    # ------------------------------------------------------------------
    # Completion: what the repair report must hold (Dec 2026)
    # ------------------------------------------------------------------
    # KSWCO, 90 days to 15 Dec: of 1,327 completed repairs 33% had no labour
    # line, 43% no technician, 76% no odometer; one manager completed 907 of
    # 913. SAP PM completes an order after its confirmations and a counter
    # reading; here Complete checks the same minimum.

    def _ksw_completion_exempt(self):
        """Requests completed without a repair report (KSW_vehicle_custody:
        vehicle receipts)."""
        self.ensure_one()
        return bool(self.x_imported)

    def _ksw_own_vehicle(self):
        self.ensure_one()
        return bool(self.vehicle_id) and not self.is_cash_customer \
            and self.vehicle_id.sudo().client_id == self.env.company.partner_id

    def _ksw_needs_odometer(self):
        """A tedder (the tank trailer) has no odometer: only our own powered
        vehicles must give a reading."""
        self.ensure_one()
        return self._ksw_own_vehicle() and self.vehicle_id.sudo().vehicle_type != 'tank'

    def _ksw_last_odometer(self):
        """The reading of this vehicle's last completed visit, and its name."""
        self.ensure_one()
        if not self.vehicle_id:
            return 0, False
        last = self.sudo().search([
            ('vehicle_id', '=', self.vehicle_id.id), ('state', '=', 'completed'),
            ('odometer_reading', '>', 0), ('id', '!=', self.id if isinstance(self.id, int) else 0),
        ], order='completion_date desc, id desc', limit=1)
        return last.odometer_reading, last.name

    def _ksw_completion_problems(self):
        self.ensure_one()
        if self._ksw_completion_exempt():
            return []
        problems = []
        if not self.labor_line_ids.filtered('technician_id'):
            problems.append(_('what was done: a labour line naming the technician (or External Service Location)'))
        if self._ksw_needs_odometer():
            if not self.odometer_reading:
                problems.append(_('the odometer reading'))
            else:
                last, last_name = self._ksw_last_odometer()
                if last and self.odometer_reading < last and not (
                        self.x_odometer_restarted and last <= self._ODOMETER_MAX):
                    problems.append(_('an odometer reading not below %(last)s, the reading of %(name)s '
                                      '(tick Odometer Restarted if it passed 999,999)',
                                      last=last, name=last_name))
        return problems

    _ODOMETER_MAX = 999999

    @api.depends('state', 'odometer_reading', 'vehicle_id', 'is_cash_customer')
    def _compute_odometer_below_last(self):
        for request in self:
            below = False
            if request.state == 'in_progress' and request.odometer_reading and request._ksw_needs_odometer():
                last = request._ksw_last_odometer()[0]
                below = bool(last) and request.odometer_reading < last <= self._ODOMETER_MAX
            request.x_odometer_below_last = below

    # ------------------------------------------------------------------
    # Same vehicle again (Dec 2026): 858 KSWCO requests in 90 days came
    # within 14 days of another for the same vehicle, part of them the same
    # job raised twice. The requester sees it and decides; nothing blocks.
    # Open requests only: the advice is to add to that request, and nothing
    # can be added to a completed one. Those of the last 7 days were included
    # until 2026-12-23, so a manager recording past visits was told each one
    # he had just completed was open (WS20280, WS20283, WS20294); they caught
    # no more duplicates than requests with no warning. Past jobs are in the
    # History tab.
    # ------------------------------------------------------------------
    def _ksw_same_vehicle_requests(self):
        self.ensure_one()
        if not self.vehicle_id or self.is_cash_customer:
            return self.browse()
        this_id = self.id if isinstance(self.id, int) else (self._origin.id or 0)
        return self.sudo().search([
            ('vehicle_id', '=', self.vehicle_id.id), ('id', '!=', this_id),
            ('state', 'in', ('new', 'returned', 'in_progress')),
        ], order='create_date desc', limit=3)

    @api.depends('vehicle_id', 'state', 'is_cash_customer')
    def _compute_duplicate_note(self):
        labels = dict(self._fields['state']._description_selection(self.env))
        for request in self:
            others = request._ksw_same_vehicle_requests() if request.state in ('new', 'returned') else []
            request.x_duplicate_note = ', '.join(
                '%s (%s, %s)' % (o.name, labels[o.state], fields.Date.to_string(o.create_date.date()))
                for o in others) or False

    @api.onchange('vehicle_id')
    def _onchange_vehicle_same_requests(self):
        others = self._ksw_same_vehicle_requests() if self.vehicle_id and self.state in ('new', False) else []
        if others:
            labels = dict(self._fields['state']._description_selection(self.env))
            return {'warning': {
                'title': _('This vehicle already has a request'),
                'message': _('%(list)s. If it is the same job, add to that request instead of raising a new one.',
                             list=', '.join('%s (%s)' % (o.name, labels[o.state]) for o in others)),
            }}

    @api.depends('state', 'labor_line_ids.technician_id', 'odometer_reading', 'x_odometer_restarted',
                 'vehicle_id', 'is_cash_customer')
    def _compute_completion_missing(self):
        for request in self:
            problems = request._ksw_completion_problems() if request.state == 'in_progress' else []
            request.x_completion_missing = '; '.join(problems) or False

    # ------------------------------------------------------------------
    # Close: No Work Needed (Dec 2026)
    # ------------------------------------------------------------------
    # Return to Requester was being used to close requests that needed no
    # work ("already done", "no problem", "duplicate"): 64 of the 117 parked
    # Returned on KSWCO. Closing is the manager's outcome; Return stays for
    # "information missing", and the requester can withdraw.

    def action_open_close_wizard(self):
        self._check_manager()
        self.ensure_one()
        if self.state not in ('new', 'returned', 'in_progress'):
            raise UserError(_('Only an open request can be closed.'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Close: No Work Needed'),
            'res_model': 'ksw.workshop.close.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_request_id': self.id},
        }

    def action_close_no_work(self, reason, note=False):
        self._check_manager()
        if reason not in dict(self._fields['x_close_reason'].selection) or reason in ('withdrawn', 'not_resubmitted'):
            raise UserError(_('Choose why no work is needed.'))
        if reason == 'other' and not (note or '').strip():
            raise UserError(_('Please say why no work is needed.'))
        self._ksw_close(reason, note)

    def action_withdraw(self):
        """The requester takes back a request the workshop returned."""
        user = self.env.user
        for request in self:
            if request.state != 'returned':
                raise UserError(_('Only a returned request can be withdrawn.'))
            if not self.env.su and request.employee_id.user_id != user \
                    and not user.has_group('KSW_workshop.group_workshop_manager'):
                raise UserError(_('Only the requester can withdraw this request.'))
        # sudo(): state is a manager field in write(); authorised just above.
        self.sudo()._ksw_close('withdrawn', False, notify=False)

    def _ksw_close(self, reason, note, notify=True):
        for request in self:
            if request.state not in ('new', 'returned', 'in_progress'):
                raise UserError(_('Only an open request can be closed.'))
        self.write({'state': 'rejected', 'x_close_reason': reason,
                    'rejection_reason': (note or '').strip() or False,
                    'completion_date': fields.Datetime.now()})
        if notify:
            labels = dict(self._fields['x_close_reason']._description_selection(self.env))
            for request in self:
                request._notify_requester(
                    _('Your workshop request was closed: no work is needed (%s).', labels[reason]),
                    reason=request.rejection_reason)

    @api.model
    def _cron_close_stale_returned(self, days=14):
        """A returned request nobody resubmitted closes by itself."""
        limit = fields.Datetime.subtract(fields.Datetime.now(), days=days)
        stale = self.sudo().search([('state', '=', 'returned'), ('x_returned_date', '<', limit)])
        for request in stale:
            request._ksw_close('not_resubmitted', _('Returned on %s and not resubmitted within %s days.',
                                                    request.x_returned_date.date(), days), notify=False)
        return len(stale)

    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group('KSW_workshop.group_workshop_manager'):
            raise UserError(_('Only the workshop manager can do this.'))

    def action_start(self):
        self._check_manager()
        for request in self:
            if request.state != 'new':
                raise UserError(_('Only new requests can be started.'))
        self.write({'state': 'in_progress'})

    def action_open_return_wizard(self):
        self._check_manager()
        self.ensure_one()
        if self.state != 'new':
            raise UserError(_('Only new requests can be returned to the requester.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Return to Requester'),
            'res_model': 'ksw.workshop.return.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_request_id': self.id},
        }

    def action_return(self, reason):
        """Send a New request back to its requester to correct and resubmit.

        Replaces Reject (Oct 2026): the workshop manager may no longer close a
        request on his own; the requester decides what happens to it next.
        """
        self._check_manager()
        if not (reason or '').strip():
            raise UserError(_('Please give the reason for returning the request.'))
        for request in self:
            if request.state != 'new':
                raise UserError(_('Only new requests can be returned to the requester.'))
        self.write({'state': 'returned', 'return_reason': reason.strip(),
                    'x_returned_date': fields.Datetime.now()})
        for request in self:
            request._notify_requester(
                _('Your workshop request was returned to you. Please correct it and resubmit.'),
                reason=request.return_reason)

    def action_resubmit(self):
        user = self.env.user
        is_manager = self.env.su or user.has_group('KSW_workshop.group_workshop_manager')
        for request in self:
            if request.state != 'returned':
                raise UserError(_('Only returned requests can be resubmitted.'))
            if not is_manager and request.employee_id.user_id != user:
                raise UserError(_('Only the requester can resubmit this request.'))
        # sudo(): state is a manager field in write(); the requester was
        # authorised just above.
        self.sudo().write({'state': 'new'})
        for request in self:
            request._notify_workshop_managers(resubmitted=True)

    def action_complete(self):
        self._check_manager()
        now = fields.Datetime.now()
        for request in self:
            if request.state != 'in_progress':
                raise UserError(_('Only in-progress requests can be completed.'))
            missing = request._ksw_completion_problems()
            if missing and not self.env.su:
                # To the first of them: the labour lines, then the odometer.
                field = 'odometer_reading' if request.labor_line_ids.filtered('technician_id') else 'labor_line_ids'
                raise at_field(UserError(_('%(name)s cannot be completed yet. Record first:\n- %(missing)s',
                                           name=request.name, missing='\n- '.join(missing))), request, field)
            if not request.exit_datetime:
                request.exit_datetime = now
        self.write({'state': 'completed', 'completion_date': now})
        for request in self:
            request._notify_requester(_('Your workshop request has been completed.'))

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------
    def _notify_workshop_managers(self, resubmitted=False):
        group = self.env.ref('KSW_workshop.group_workshop_manager', raise_if_not_found=False)
        # admin and OdooBot hold the group for system access, not as workshop
        # people: admin's address is the shared info@ mailbox, so every new
        # request used to land there.
        technical = self.env['res.users']
        for xmlid in ('base.user_admin', 'base.user_root'):
            technical |= self.env.ref(xmlid, raise_if_not_found=False) or self.env['res.users']
        users = (group.user_ids - technical) if group else self.env['res.users']
        # Only the managers of the workshop doing the job: the Tabuk manager is
        # not told about Nabiya's requests.
        users = users.filtered(lambda u: self.workshop_id.id in u._ksw_workshop_scope_ids())
        partner_ids = users.mapped('partner_id').ids
        if not partner_ids:
            return
        client_text = self.x_cash_customer_name if self.is_cash_customer else self.client_id.display_name
        vehicle_text = self.x_cash_vehicle_number if self.is_cash_customer else self.vehicle_id.display_name
        body = Markup(
            '<b>%(title)s</b><br/>'
            '<b>Requested by:</b> %(requester)s<br/>'
            '<b>Client:</b> %(client)s<br/>'
            '<b>Vehicle:</b> %(vehicle)s<br/>'
            '<b>Description:</b> %(description)s'
        ) % {
            'title': (_('Workshop request %s resubmitted', self.name) if resubmitted
                      else _('New workshop request %s', self.name)),
            'requester': self.employee_id.name,
            'client': client_text or '',
            'vehicle': vehicle_text or '',
            'description': self.description,
        }
        self.sudo().message_post(body=body, partner_ids=partner_ids, subtype_xmlid='mail.mt_comment')

    def _notify_requester(self, instruction, reason=None):
        self.ensure_one()
        partner = self.employee_id.user_id.partner_id
        if not partner:
            return
        body = Markup('<b>%(instruction)s</b>') % {'instruction': instruction}
        if reason:
            body += Markup('<br/><b>%(label)s</b> %(reason)s') % {
                'label': _('Reason:'), 'reason': reason}
        if self.note_to_requester:
            body += Markup('<br/>%(note)s') % {'note': self.note_to_requester}
        self.sudo().message_post(body=body, partner_ids=[partner.id], subtype_xmlid='mail.mt_comment')

    # ------------------------------------------------------------------
    # Outcome sentence (KSW Mobile Blueprint, Dec 2026): the phone's waiting
    # row, My requests and the push print it. Base hook: KSW_mobile_ui.
    # ------------------------------------------------------------------
    def _ksw_has_outcome(self):
        return True

    def _ksw_outcome(self):
        """"T087 — Isuzu NPR · Brakes, Service · 1,450.00"."""
        self.ensure_one()
        vehicle = self.x_cash_vehicle_number if self.is_cash_customer else self.vehicle_id.display_name
        cost = '{:,.2f}'.format(self.total_cost) if self.total_cost else ''
        return ' · '.join(p for p in (vehicle, ', '.join(self.request_type_ids.mapped('name')), cost) if p)
