"""The Monthly Attendance Report on the screen (the report kit, KSW_report_kit).

Show turns the month the paper prints into rows, one a day, and opens them as
Odoo's own list: grouped by employee, each group's heading saying what the
month holds (absent days, missing punches, a payslip that differs), the
figures of what is shown above the list, and a day opened beside it with the
record behind it, the time off that answers for it and the payslip of the
month.

The rows are a snapshot of one run (``attendance.report.line``): they go away
with it, and nothing else reads them. They hold pay figures when HR asked for
amounts, so each reader sees their own runs only (security/attendance_report_rules.xml).

A missing punch is decided on the attendance record itself (Home, "Waiting
for you"): the opened day leads there, it does not decide.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import formatLang
from odoo.tools.misc import format_date
from odoo.addons.KSW_form_guide import at_field

from .attendance_month import DAY_STATUS, FULL_DAY

#: What the days on the screen can be grouped by, and the list's own word for it.
_GROUPINGS = [
    ('none', 'Nothing'),
    ('employee', 'Employee'),
    ('department', 'Department'),
    ('status', 'Status'),
    ('day', 'Day'),
    ('week', 'Week'),
    ('source', 'Recorded By'),
]
_GROUP_SPECS = {
    'employee': 'employee_id',
    'department': 'department_id',
    'status': 'status',
    'day': 'date:day',
    'week': 'date:week',
    'source': 'source',
}
#: The paper's tones (DAY_STATUS) as the screen's chips.
_TONES = {'pos': 'ok', 'warn': 'warn', 'neg': 'bad', 'kd-muted': 'muted', '': 'info'}
#: The day's status, in the paper's own words. A day still to come has none.
STATUSES = [(key, spec[0]) for key, spec in DAY_STATUS.items() if spec[0]]
SOURCES = [('sheet', 'Attendance sheet'), ('device', 'Fingerprint')]


class AttendanceReportWizard(models.TransientModel):
    _inherit = 'attendance.report.wizard'

    # One employee is always the plain month, whatever is chosen here: a
    # group of one is no grouping.
    list_layout = fields.Selection([
        ('collapsed', 'Grouped, collapsed (totals per group)'),
        ('expanded', 'Grouped, expanded (every day under its group)'),
        ('flat', 'All days, no grouping'),
    ], string='On Screen', default='collapsed', required=True)
    group_by = fields.Selection(_GROUPINGS, string='Group By', required=True, default='employee')
    group_by_2 = fields.Selection(_GROUPINGS, string='Then By', required=True, default='none')
    line_ids = fields.One2many('attendance.report.line', 'wizard_id')
    # What each employee's month comes to, {employee id: {...}}, as the run
    # found it: the opened day shows it.
    month_facts = fields.Json()
    screen_money = fields.Boolean()

    @api.onchange('scope')
    def _onchange_scope(self):
        super()._onchange_scope()
        if self.scope == 'all':
            self.group_by, self.group_by_2 = 'department', 'employee'
        else:
            self.group_by, self.group_by_2 = 'employee', 'none'

    # ------------------------------------------------------------------
    # Show
    # ------------------------------------------------------------------
    def action_show(self):
        """The month as a list: a row a day, grouped the way asked."""
        self.ensure_one()
        if self.list_layout != 'flat' and self.group_by == 'none':
            raise at_field(UserError(_(
                'Choose what to group by, or show all days without grouping.')), self, 'group_by')
        data = self.get_report_data()
        vals_list, facts = self._line_vals(data)
        # Written for the reader, who holds no right to create rows: whom
        # they may read was _check_reader's to say (in get_report_data).
        own = self.sudo()
        own.line_ids.unlink()
        self.env['attendance.report.line'].sudo().create(vals_list)
        own.write({'month_facts': facts, 'screen_money': data['show_money']})

        single = len(data['months']) == 1
        group_by = []
        if self.list_layout != 'flat':
            for key in (self.group_by, self.group_by_2):
                spec = _GROUP_SPECS.get(key)
                if spec and spec not in group_by and not (single and key == 'employee'):
                    group_by.append(spec)
        list_view = self.env.ref('KSW_attendance_report.view_attendance_report_line_list%s' % (
            '_expanded' if self.list_layout == 'expanded' else ''))
        punched = any(vals['check_in'] or vals['late'] or vals['early'] for vals in vals_list)
        return self._report_open({
            'type': 'ir.actions.act_window',
            'name': _('Monthly Attendance'),
            'res_model': 'attendance.report.line',
            'views': [(list_view.id, 'list'), (False, 'pivot'), (False, 'graph')],
            'search_view_id': [self.env.ref(
                'KSW_attendance_report.view_attendance_report_line_search').id, 'search'],
            'domain': [('wizard_id', '=', self.id)],
            # Which columns this run has anything to say in: no amounts for a
            # supervisor, no punches for people recorded on a sheet, no
            # employee column for one employee.
            'context': {
                'group_by': group_by,
                'ksw_ar_money': data['show_money'],
                'ksw_ar_punches': punched,
                'ksw_ar_single': single,
            },
            'target': 'current',
        })

    def ksw_selection(self):
        """The selection in words, above the list."""
        self.ensure_one()
        if self.scope == 'employee':
            who = self._report_names(_('Nobody'), self.sudo().employee_ids)
        elif self.scope == 'department':
            who = self.department_id.display_name
        else:
            who = _('Everyone')
        month = format_date(self.env, self._period()[0], date_format='MMMM y')
        chips = [{'label': _('Month'), 'value': month}, {'label': _('For'), 'value': who}]
        if self.only_issues and self.scope != 'employee':
            chips.append({'label': _('Only'), 'value': _('With a deduction or a day to check')})
        if self._is_hr() and not self.show_amounts:
            chips.append({'label': _('Amounts'), 'value': _('Not shown')})
        return chips

    def _line_vals(self, data):
        """(a row a day, what each employee's month comes to) for the screen,
        from the same month the paper prints. Days still to come are left
        out: they have nothing to say yet."""
        self.ensure_one()
        money = data['show_money']
        vals_list, facts = [], {}
        for month in data['months']:
            employee, totals, slips = month['employee'], month['totals'], month['payslips']
            daily = month['daily'] if money else 0.0
            common = {
                'wizard_id': self.id,
                'employee_id': employee.id,
                'employee_name': employee.name,
                'employee_no': employee.x_employee_no or False,
                'department_id': employee.department_id.id,
                'source': month['source'],
                'schedule': month['schedule'] or False,
                'sheet_id': month['sheet'].id,
                'payslip_differs': int(any(slip['difference'] for slip in slips)),
            }
            for row in month['days']:
                key = row['key']
                if key == 'coming':
                    continue
                bucket = DAY_STATUS[key][3]
                full_day = key in FULL_DAY
                # What the amount is for. A short Saturday's is in the note.
                basis = False
                if row['deduction'] and not full_day:
                    basis = _('%s min', row['late'] + row['early'])
                elif row['deduction'] and abs(row['deduction'] - daily) < 0.005:
                    basis = _('1 day')
                vals_list.append(dict(
                    common,
                    date=row['day'],
                    status=key,
                    tone=_TONES.get(row['tone'], ''),
                    note=row['note'] or False,
                    planned=row['planned'] or False,
                    check_in=row['in'] or False,
                    check_out=row['out'] or False,
                    worked=row['worked'],
                    late=row['late'],
                    early=row['early'],
                    deduction=row['deduction'],
                    deduction_basis=basis,
                    day_present=int(bucket == 'present'),
                    day_absent=int(bucket == 'absent'),
                    day_leave=int(bucket == 'leave'),
                    day_rest=int(bucket == 'rest'),
                    day_missing=int(key == 'missing'),
                    day_undecided=int(bool(row.get('undecided'))),
                    day_unpaid=int(key == 'unpaid'),
                    to_check=bool(full_day or key == 'missing' or row['late'] or row['early']
                                  or row['deduction']),
                    attendance_id=row.get('attendance_id') or False,
                    leave_id=row.get('leave_id') or False,
                ))
            facts[str(employee.id)] = {
                'totals': {name: totals[name] for name in (
                    'present', 'absent', 'leave', 'rest', 'missing', 'undecided', 'late', 'early',
                    'worked', 'deduction', 'full_days', 'full_amount', 'minutes', 'minutes_amount')},
                'daily': daily,
                'absence_only': month['absence_only'],
                'sheet_state': month['sheet'].state or False,
                'payslips': [{
                    'id': slip['id'], 'number': slip['number'], 'taken': slip['taken'],
                    'due': slip.get('due', slip['taken']), 'difference': slip['difference'],
                    'unreleased': slip['unreleased'],
                    # What the payslip's figure holds besides this month's
                    # attendance, in figures: worded when read, in the
                    # reader's language.
                    'off_days': slip['off_days'], 'saturday_credit': slip['saturday_credit'],
                    'elsewhere': slip['elsewhere'], 'elsewhere_amount': slip['elsewhere_amount'],
                    'elsewhere_kind': slip['elsewhere_kind'],
                } for slip in slips],
            }
        return vals_list, facts


class AttendanceReportLine(models.TransientModel):
    """One day of one employee, as one run of the report found it."""
    _name = 'attendance.report.line'
    _inherit = ['ksw.report.line.mixin']
    _description = 'Monthly Attendance Report Day'
    _rec_name = 'employee_name'
    # By the name kept on the row: ordering through the employee would read
    # hr.employee, which a supervisor may not.
    _order = 'employee_name, date, id'
    # A report can stay open on someone's screen for a working day.
    _transient_max_hours = 12.0

    wizard_id = fields.Many2one(
        'attendance.report.wizard', required=True, ondelete='cascade', index=True)

    employee_id = fields.Many2one('hr.employee', string='Employee', readonly=True)
    employee_name = fields.Char(string='Employee Name', readonly=True)
    employee_no = fields.Char(string='Employee No.', readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    source = fields.Selection(SOURCES, string='Recorded By', readonly=True)
    schedule = fields.Char(string='Schedule', readonly=True)

    date = fields.Date(string='Day', readonly=True)
    status = fields.Selection(STATUSES, string='Status', readonly=True)
    tone = fields.Char(readonly=True)
    note = fields.Char(string='Note', readonly=True,
                       help='What covers the day, or why it is counted the way it is.')
    planned = fields.Char(string='Planned', readonly=True)
    check_in = fields.Char(string='In', readonly=True)
    check_out = fields.Char(string='Out', readonly=True,
                            help='+1: the shift ended on the next day.')
    worked = fields.Float(string='Worked', readonly=True, aggregator='sum')
    late = fields.Integer(string='Late (min)', readonly=True, aggregator='sum')
    early = fields.Integer(string='Early (min)', readonly=True, aggregator='sum')
    deduction = fields.Float(
        string='Deduction', readonly=True, aggregator='sum', digits=(16, 2),
        help="What the day costs by the payslip's rules: a day's pay for a day not "
             'answered for, the minutes late or early otherwise.')
    deduction_basis = fields.Char(string='Deducted For', readonly=True)

    # A 1 on the days that count: a group adds them up (its heading, the
    # pivot), and the opened day reads the month from them.
    day_present = fields.Integer(string='Present Days', readonly=True, aggregator='sum')
    day_absent = fields.Integer(
        string='Absent Days', readonly=True, aggregator='sum',
        help='Absent, no record at all, or a rest day lost with the absence around it.')
    day_leave = fields.Integer(string='Time Off Days', readonly=True, aggregator='sum')
    day_rest = fields.Integer(string='Rest Days', readonly=True, aggregator='sum')
    day_missing = fields.Integer(string='Missing Punches', readonly=True, aggregator='sum')
    day_undecided = fields.Integer(string='Punches to Decide', readonly=True, aggregator='sum')
    day_unpaid = fields.Integer(string='Unpaid Time Off Days', readonly=True, aggregator='sum')
    to_check = fields.Boolean(
        string='To Check', readonly=True,
        help='A day with a deduction, an absence, a missing punch or minutes late or early.')
    # The same on every day of the employee: the confirmed payslip took
    # another amount for attendance than this month comes to.
    payslip_differs = fields.Integer(string='Payslip Differs', readonly=True, aggregator='max')

    # The records behind the day. Never columns: the opened day reads them,
    # and names each as a link only for whoever may open it.
    attendance_id = fields.Many2one('hr.attendance', string='Attendance Record', readonly=True)
    leave_id = fields.Many2one('hr.leave', string='Time Off', readonly=True)
    sheet_id = fields.Many2one('ksw.attendance.sheet', string='Attendance Sheet', readonly=True)

    # ------------------------------------------------------------------
    # Values as text
    # ------------------------------------------------------------------
    def _money(self, amount):
        return formatLang(self.env, amount or 0.0, currency_obj=self.env.company.currency_id)

    @api.model
    def _hours(self, hours):
        minutes = round((hours or 0.0) * 60)
        return '%d:%02d' % divmod(minutes, 60) if minutes else ''

    @api.model
    def _minutes(self, minutes):
        return _('%s min', self._number(minutes, digits=0)) if minutes else ''

    def _punches(self):
        """09:12 – 16:00, or the one punch there is."""
        return ' – '.join(filter(None, (self.check_in, self.check_out)))

    def _weekday(self):
        return format_date(self.env, self.date, date_format='EEEE') if self.date else ''

    def _month_facts(self):
        """What this employee's month comes to, as the run found it."""
        facts = self.wizard_id.sudo().month_facts or {}
        return facts.get(str(self.employee_id.id)) or {}

    # ------------------------------------------------------------------
    # The records behind a day
    # ------------------------------------------------------------------
    def _day_record(self):
        """What the day was read from: the fingerprint record, or the
        supervisor's sheet of the month. None for a day nobody recorded."""
        self.ensure_one()
        return self.attendance_id.sudo() or self.sheet_id.sudo()

    def action_open_day(self):
        """The page of the record behind the day: where a missing punch is
        decided, an absence answered, a sheet corrected."""
        self.ensure_one()
        record = self._day_record()
        form = 'KSW_attendance_leave.hr_attendance_view_form_daily' if self.attendance_id else False
        return self._open_action(record, form)

    def _flow_docs(self, facts):
        """The day's record, the time off that answers for it, and the
        payslips of the month. A link for whoever may open each."""
        self.ensure_one()
        status = self._selection_label(self, 'status')
        attendance, sheet, leave = self.attendance_id.sudo(), self.sheet_id.sudo(), self.leave_id.sudo()
        if attendance:
            day = self._flow_doc(attendance, _('Attendance Record'), date=self.date, status=status,
                                 current=True)
            day['name'] = self._punches() or status
        elif sheet:
            day = self._flow_doc(sheet, _('Attendance Sheet'), date=self.date,
                                 status=self._selection_label(sheet, 'state'), current=True)
        else:
            day = {'key': 'row,%s' % self.id, 'kind': _('Attendance Day'), 'name': status,
                   'date': self._day(self.date), 'status': '', 'current': True, 'action': False}
        docs = [day]
        if leave:
            doc = self._flow_doc(leave, _('Time Off'), date=leave.request_date_from,
                                 status=self._selection_label(leave, 'state'))
            doc['name'] = self.env['attendance.report.wizard']._leave_label(leave) or doc['name']
            docs.append(doc)
        slips = self.env['hr.payslip'].sudo().browse(
            [slip['id'] for slip in facts.get('payslips', [])]).exists()
        for slip in slips:
            doc = self._flow_doc(slip, _('Payslip'), date=slip.date_to,
                                 status=self._selection_label(slip, 'state'))
            doc['name'] = slip.number or doc['name']
            docs.append(doc)
        return docs

    # ------------------------------------------------------------------
    # The day opened beside the list
    # ------------------------------------------------------------------
    def _peek_sections(self):
        self.ensure_one()
        facts = self._month_facts()
        totals = facts.get('totals') or {}
        money = self.wizard_id.sudo().screen_money
        count = lambda name: totals.get(name) and self._number(totals[name], digits=0)  # noqa: E731

        cost = ''
        if money and self.deduction:
            cost = self._money(self.deduction)
            if self.deduction_basis:
                cost = '%s (%s)' % (cost, self.deduction_basis)
        day = [
            self._fact(_('Planned'), self.planned),
            self._fact(_('In'), self.check_in),
            self._fact(_('Out'), self.check_out),
            self._fact(_('Worked'), self._hours(self.worked)),
            self._fact(_('Late'), self._minutes(self.late)),
            self._fact(_('Left Early'), self._minutes(self.early)),
            self._fact(_('Deduction'), cost),
            self._fact(_('Note'), self.note),
        ]
        missing = count('missing')
        if missing and totals.get('undecided'):
            missing = _('%(count)s, %(open)s to decide', count=missing, open=count('undecided'))
        month = [
            self._fact(_('Present'), count('present')),
            self._fact(_('Absent'), count('absent')),
            self._fact(_('Time Off'), count('leave')),
            self._fact(_('Rest Days'), count('rest')),
            self._fact(_('Missing Punch'), missing),
            self._fact(_('Late'), self._minutes(totals.get('late'))),
            self._fact(_('Left Early'), self._minutes(totals.get('early'))),
            self._fact(_('Worked'), self._hours(totals.get('worked'))),
        ]
        employee = [
            self._fact(_('Employee'), self.employee_name, 'employee_id', self.employee_id),
            self._fact(_('Employee No.'), self.employee_no),
            self._fact(_('Department'), self.department_id.sudo().display_name,
                       'department_id', self.department_id),
            self._fact(_('Schedule'), self.schedule),
            self._fact(_('Recorded By'), self._selection_label(self, 'source')),
        ]
        sections = [
            {'title': _('The Day'), 'facts': day},
            {'title': _('The Month'), 'facts': month},
        ]
        if money:
            sections.append({'title': _('Deduction and Payslip'), 'facts': self._payslip_facts(facts)})
        sections.append({'title': _('Employee'), 'facts': employee})
        return sections

    def _payslip_facts(self, facts):
        """How the month's deduction is worked out, and what the confirmed
        payslip took: the figure has to explain itself."""
        totals = facts.get('totals') or {}
        full = ''
        if totals.get('full_days'):
            full = '%s = %s' % (
                self._number(totals['full_days'], digits=0), self._money(totals.get('full_amount')))
        minutes = ''
        if facts.get('absence_only') and totals.get('late', 0) + totals.get('early', 0):
            minutes = _('Not deducted')
        elif totals.get('minutes_amount'):
            minutes = '%s = %s' % (
                self._minutes(totals.get('minutes')), self._money(totals['minutes_amount']))
        rows = [
            self._fact(_("A Day's Pay"), facts.get('daily') and self._money(facts['daily'])),
            self._fact(_('Full Days'), full),
            self._fact(_('Late and Early'), minutes),
            self._fact(_('Deduction'), self._money(totals.get('deduction'))),
        ]
        slips = facts.get('payslips') or []
        if not slips:
            rows.append(self._fact(_('On the Payslip'), _('Not confirmed yet')))
        for slip in slips:
            taken = '%s · %s' % (self._money(slip['taken']), slip['number'])
            rows.append(self._fact(_('On the Payslip'), ', '.join([taken] + self._payslip_notes(slip))))
            if slip['difference'] and slip['unreleased']:
                rows.append(self._fact(_('Difference'), _(
                    'The sheet is not confirmed, so the payslip counted no attendance.')))
            elif slip['difference']:
                rows.append(self._fact(_('Difference'), _(
                    'The payslip and this record differ by %s: HR to review.',
                    self._money(abs(slip['difference'])))))
        return rows

    def _peek_chip(self):
        if not self.status:
            return False
        return {'text': self._selection_label(self, 'status'), 'tone': self.tone or 'muted'}

    def _day_text(self):
        """Fri 6 Nov, for a list of days of one month."""
        return format_date(self.env, self.date, date_format='EEE d MMM') if self.date else ''

    def ksw_peek(self):
        """Everything the side panel shows for one day."""
        self.ensure_one()
        facts = self._month_facts()
        money = self.wizard_id.sudo().screen_money
        others = self.search([
            ('wizard_id', '=', self.wizard_id.id), ('employee_id', '=', self.employee_id.id),
            ('to_check', '=', True), ('id', '!=', self.id)], order='date', limit=31)
        return {
            'id': self.id,
            'title': self.employee_name,
            'kind': self._weekday(),
            'chip': self._peek_chip(),
            'date': self._day(self.date),
            'open': self.action_open_day(),
            'flow': self._flow_docs(facts),
            'sections': self._peek_filled(),
            'siblings_title': _('Other Days to Check'),
            'siblings': [{
                'id': row.id,
                'item': row._day_text(),
                'kind': row._selection_label(row, 'status'),
                'quantity': (money and row.deduction and row._money(row.deduction))
                or row._minutes(row.late + row.early),
            } for row in others],
        }

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def _days_figure(self, search, label, days, note='', tone='warn'):
        """A figure that is a question: how many of the days shown are
        this. A click on it turns the search filter ``search`` on."""
        values = [{'text': self._number(days, digits=0)}] if days else []
        return self._figure(search, label, values, note=note if days else '', search=search, tone=tone)

    @api.model
    def _minutes_figure(self, search, label, minutes, days):
        values = [{'text': self._number(minutes, digits=0), 'unit': _('min')}] if minutes else []
        note = _('on %s days', self._number(days, digits=0)) if minutes else ''
        return self._figure(search, label, values, note=note, search=search)

    @api.model
    def _people(self, count):
        if count == 1:
            return _('1 employee')
        return _('%s employees', self._number(count, digits=0))

    def _payslip_notes(self, slip):
        """What the payslip's attendance figure holds besides the days this
        record counts: none of it is a difference."""
        notes = []
        if slip.get('off_days'):
            notes.append(_('%s more days outside the pay period', self._number(slip['off_days'], digits=0)))
        if slip.get('saturday_credit'):
            notes.append(_('Saturdays paid back: %s', self._money(slip['saturday_credit'])))
        if slip.get('elsewhere'):
            wording = {
                'vacation': _('includes %(days)s vacation days: %(amount)s'),
                'outside': _('includes %(days)s days outside the contract: %(amount)s'),
                'both': _('includes %(days)s days of vacation or outside the contract: %(amount)s'),
            }[slip['elsewhere_kind']]
            notes.append(wording % {
                'days': self._number(slip['elsewhere'], digits=0), 'amount': self._money(slip['elsewhere_amount'])})
        return notes

    def _payslip_figure_of_month(self):
        self.ensure_one()
        return self._payslip_figure(self._month_facts())

    def _payslip_figure(self, facts):
        """One employee's month against the payslip: what the confirmed
        payslip took for attendance, and whether that is another amount."""
        slips = facts.get('payslips') or []
        if not slips:
            return self._figure('payslip', _('On the Payslip'), [{'text': _('Not confirmed yet')}])
        values = [{'text': self._money(slip['taken']), 'unit': slip['number']} for slip in slips]
        differ = [slip for slip in slips if slip['difference']]
        if not differ:
            return self._figure('payslip', _('On the Payslip'), values)
        if differ[0]['unreleased']:
            why = _('The sheet is not confirmed, so the payslip counted no attendance.')
        else:
            why = _('The payslip and this record differ by %s: HR to review.',
                    self._money(abs(differ[0]['difference'])))
        # The payslip's figure next to the month's deduction: what else it
        # holds comes first, or the two amounts look further apart than they are.
        title = ' '.join(['%s.' % note for note in self._payslip_notes(differ[0])] + [why])
        return self._figure('payslip', _('On the Payslip'), values, note=_('differs'), title=title,
                            tone='warn')

    @api.model
    def _run_of(self, domain):
        """The run the list is showing, read from its own domain: it is
        still known when a search leaves no day to read it from."""
        for leaf in domain or []:
            if isinstance(leaf, (list, tuple)) and len(leaf) == 3 and tuple(leaf[:2]) == ('wizard_id', '='):
                return self.env['attendance.report.wizard'].search([('id', '=', leaf[2])])
        return self.search(Domain(domain or []), limit=1).wizard_id

    @api.model
    def ksw_summary(self, domain):
        """The figures of the days the list currently shows. Those that are a
        question (who was absent, which punch is missing) narrow the list to
        it; the statuses underneath lead from one kind of day to the next."""
        run = self._run_of(domain)
        domain = Domain(domain or [])
        integer = lambda value: self._number(value, digits=0)  # noqa: E731
        [(days, employees, present, absent, missing, undecided, late, early, deduction)] = self._read_group(
            domain, [], ['__count', 'employee_id:count_distinct', 'day_present:sum', 'day_absent:sum',
                         'day_missing:sum', 'day_undecided:sum', 'late:sum', 'early:sum', 'deduction:sum'])
        late_days = self.search_count(domain & Domain('late', '>', 0)) if late else 0
        early_days = self.search_count(domain & Domain('early', '>', 0)) if early else 0
        # One employee: the month in numbers, as the paper heads his page.
        single = employees == 1
        if single:
            first = self._figure('present', _('Present'), [{'text': integer(present)}] if present else [],
                                 note=_('days') if present else '')
        else:
            first = self._figure('employees', _('Employees'), [{'text': integer(employees)}],
                                 note=_('%s days', integer(days)))
        figures = [
            first,
            self._days_figure('f_absent', _('Absent'), absent, note=_('days'), tone='bad'),
            self._days_figure('f_missing', _('Missing Punch'), missing,
                              note=_('%s to decide', integer(undecided)) if undecided else ''),
            self._minutes_figure('f_late', _('Late'), late, late_days),
            self._minutes_figure('f_early', _('Left Early'), early, early_days),
        ]
        if run.sudo().screen_money:
            [(charged,)] = self._read_group(
                domain & Domain('deduction', '>', 0), [], ['employee_id:count_distinct'])
            figures.append(self._figure(
                'f_deduction', _('Deduction'), [{'text': self._money(deduction)}] if deduction else [],
                note=self._people(charged) if deduction and not single else '', search='f_deduction'))
            if single:
                figures.append(self.search(domain, limit=1)._payslip_figure_of_month())
            else:
                [(differ,)] = self._read_group(
                    domain & Domain('payslip_differs', '>', 0), [], ['employee_id:count_distinct'])
                who = _('employee') if differ == 1 else _('employees')
                figures.append(self._figure(
                    'f_differs', _('Differ from the Payslip'), [{'text': integer(differ)}] if differ else [],
                    note=who if differ else '', search='f_differs', tone='warn', optional=True))
        labels = dict(self._fields['status']._description_selection(self.env))
        statuses = sorted(
            ((status, count) for status, count in self._read_group(domain, ['status'], ['__count'])
             if status), key=lambda pair: -pair[1])
        return {
            'figures': figures,
            'shortcuts': [
                {'key': status, 'label': labels.get(status, ''), 'count': integer(count),
                 'filter': 'f_st_%s' % status}
                for status, count in statuses],
        }
