"""The days paid before they happened, settled against the real attendance.

One document per pay run, opened by the system when its payslips are
confirmed (``payslip_advance``):

    days not over yet  →  supervisors confirm  →  HR settles  →  settled

* Fingerprint staff need no one: the devices, the absence job and approved
  time off already say what happened.
* Attendance-sheet staff have no punches, so their supervisor says it. He
  confirms these days only, and marking a day absent here writes it on the
  employee's own attendance sheet: one record of the truth.
* HR settles once for everybody. Each difference becomes one deduction due on
  the next payslip (KSW_deduction), which carries forward what that payslip
  cannot cover and is collected in full by a vacation or end of service.

Every figure is live until HR settles, and frozen from then on.
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import format_date

from .hr_attendance import DAILY_MINUTES
from .hr_payslip import DAILY_HOURS

HR_GROUPS = ('om_hr_payroll.group_hr_payroll_user', 'KSW_annual_leave.group_annual_leave_hr')
# Model-level groups: a supervisor works on the lines, and one day's pay says
# the salary. No view element he can open refers to these fields.
AMOUNT_GROUPS = ','.join(HR_GROUPS)
SHEET_MANAGER_GROUP = 'KSW_attendance_sheet.group_attendance_sheet_manager'

DAY_STATUS = [
    ('waiting', 'Not Over Yet'),
    ('worked', 'Worked'),
    ('rest', 'Rest Day'),
    ('leave', 'Paid Time Off'),
    ('missing', 'Missing Punch'),
    ('late', 'Late or Left Early'),
    ('absent', 'Absent'),
    ('away', 'On Unpaid Leave or Vacation'),
    ('out', 'Outside the Contract'),
    ('taken', 'Taken Back on the Settlement'),
]
CHARGED = ('late', 'absent', 'away', 'out')


def _is_hr(user):
    return any(user.has_group(g) for g in HR_GROUPS)


def _pending_search(model, operator, value):
    if operator in ('in', 'not in'):
        positive = (operator == 'in') == any(value)
    elif operator in ('=', '!='):
        positive = (operator == '=') == bool(value)
    else:
        return NotImplemented
    domain = model._pending_domain()
    return domain if positive else ~domain


class KswAdvanceReview(models.Model):
    _name = 'ksw.advance.review'
    _description = 'Review of Days Paid in Advance'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_from desc, id desc'

    name = fields.Char(required=True, readonly=True)
    run_id = fields.Many2one('hr.payslip.run', string='Payslip Batch', readonly=True, index=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', readonly=True, default=lambda self: self.env.company)
    date_from = fields.Date(string='First Day', required=True, readonly=True)
    date_to = fields.Date(string='Last Day', required=True, readonly=True)
    state = fields.Selection([('open', 'Open'), ('done', 'Settled')], default='open', required=True,
                             readonly=True, copy=False, index=True, tracking=True, string='Status')
    stage = fields.Selection([
        ('waiting', 'Days Not Over Yet'), ('supervisors', 'Supervisors Confirm'), ('hr', 'HR Settles'),
        ('done', 'Settled')], compute='_compute_stage', string='Step')
    x_waiting_on = fields.Char(string='Next', compute='_compute_stage')
    line_ids = fields.One2many('ksw.advance.review.line', 'review_id', string='Employees', readonly=True)
    employee_count = fields.Integer(string='Employees Paid Ahead', compute='_compute_counts')
    to_confirm_count = fields.Integer(string='Waiting for Supervisors', compute='_compute_counts')
    difference_count = fields.Integer(string='With a Difference', compute='_compute_counts')
    total_amount = fields.Float(string='To Deduct', digits=(16, 0), compute='_compute_counts', groups=AMOUNT_GROUPS)
    settled_by_id = fields.Many2one('res.users', string='Settled By', readonly=True, copy=False)
    settled_on = fields.Datetime(readonly=True, copy=False)
    x_notified = fields.Boolean(readonly=True, copy=False)
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action', search='_search_is_pending_my_action')

    # ------------------------------------------------------------------
    # Opened by the pay run
    # ------------------------------------------------------------------
    @api.model
    def _open_for_slips(self, slips):
        """Add confirmed payslips that paid days ahead to their batch's review."""
        reviews = self.browse()
        Day = self.env['ksw.advance.review.day'].sudo()
        for run in slips.payslip_run_id:
            mine = slips.filtered(lambda s: s.payslip_run_id == run and not s._ksw_advance_line())
            if not mine:
                continue
            review = self.search([('run_id', '=', run.id), ('state', '=', 'open')], limit=1)
            if not review:
                review = self.create({
                    'name': _('Days Paid in Advance: %(first)s to %(last)s',
                              first=format_date(self.env, run.x_advance_from, date_format='d MMM'),
                              last=format_date(self.env, run.date_end, date_format='d MMM y')),
                    'run_id': run.id, 'date_from': run.x_advance_from, 'date_to': run.date_end,
                    'company_id': mine[0].company_id.id or self.env.company.id,
                })
                review.message_post(body=_(
                    'Opened when the first payslips of %(run)s were confirmed. After %(last)s each supervisor '
                    'confirms these days for the attendance-sheet staff, then HR settles them.',
                    run=run.display_name, last=run.date_end), subtype_xmlid='mail.mt_note')
            reviews |= review
            lines = self.env['ksw.advance.review.line'].sudo().create(
                [review._line_vals(slip) for slip in mine])
            Day.create([
                {'line_id': line.id, 'date': day, 'is_rest': rest}
                for line in lines for day, rest in line._days_to_create()])
        return reviews

    def _line_vals(self, slip):
        self.ensure_one()
        employee = slip.employee_id.sudo()
        is_sheet = employee.x_is_attendance_sheet
        sheet = self.env['ksw.attendance.sheet'].sudo().search([
            ('employee_id', '=', employee.id), ('month', '=', str(slip.date_from.month)),
            ('year', '=', slip.date_from.year)], limit=1) if is_sheet else False
        return {
            'review_id': self.id, 'slip_id': slip.id, 'employee_id': employee.id,
            'department_id': employee.department_id.id,
            'manager_id': (sheet and sheet.manager_id or employee.parent_id).id,
            'sheet_id': sheet and sheet.id,
            'kind': 'sheet' if is_sheet else 'punch',
            'state': 'to_confirm' if is_sheet else 'ready',
            'daily_rate': slip._ksw_advance_daily_rate(),
            'date_to': self.date_to,
        }

    # ------------------------------------------------------------------
    # Where it stands
    # ------------------------------------------------------------------
    @api.depends('state', 'date_to', 'line_ids.state')
    def _compute_stage(self):
        today = fields.Date.context_today(self)
        for review in self:
            open_lines = review.sudo().line_ids.filtered(lambda l: l.state == 'to_confirm')
            text = ''
            if review.state == 'done':
                stage = 'done'
            elif not review.date_to or review.date_to >= today:
                stage = 'waiting'
                text = _('The last day is %(day)s. Supervisors confirm from the day after.',
                         day=format_date(self.env, review.date_to, date_format='d MMMM y')) if review.date_to else ''
            elif open_lines:
                stage = 'supervisors'
                names = open_lines.manager_id.sorted('name').mapped('name')
                text = _('Waiting for %(n)s supervisors: %(names)s', n=len(names),
                         names=', '.join(names[:6]) + ('…' if len(names) > 6 else ''))
                if not names:
                    text = _('%(n)s employees have no supervisor: the Sheet Manager confirms them.', n=len(open_lines))
            else:
                stage = 'hr'
                text = _('All days are confirmed. HR checks the differences and settles.')
            review.stage, review.x_waiting_on = stage, text

    @api.depends('line_ids.state', 'line_ids.day_ids')
    def _compute_counts(self):
        for review in self:
            lines = review.sudo().line_ids
            review.employee_count = len(lines)
            review.to_confirm_count = len(lines.filtered(lambda l: l.state == 'to_confirm'))
            differing = lines.filtered('has_difference')
            review.difference_count = len(differing)
            review.total_amount = sum(differing.mapped('amount'))

    def _pending_domain(self):
        """HR's step: the days are over and every supervisor confirmed."""
        if not _is_hr(self.env.user):
            return Domain.FALSE
        waiting = self.env['ksw.advance.review.line'].sudo().search([('state', '=', 'to_confirm')]).review_id
        return Domain([('state', '=', 'open'), ('date_to', '<', fields.Date.context_today(self)),
                       ('id', 'not in', waiting.ids)])

    @api.depends_context('uid')
    @api.depends('state', 'date_to', 'line_ids.state')
    def _compute_is_pending_my_action(self):
        pending = self.filtered('id').filtered_domain(self._pending_domain()) if self.ids else self.browse()
        for review in self:
            review.x_is_pending_my_action = review in pending

    def _search_is_pending_my_action(self, operator, value):
        return _pending_search(self, operator, value)

    # ------------------------------------------------------------------
    # HR settles
    # ------------------------------------------------------------------
    def action_settle(self):
        """Freeze the figures and raise one deduction per difference."""
        if not self.env.su and not _is_hr(self.env.user):
            raise UserError(_('Only HR settles the days paid in advance.'))
        for review in self:
            if review.state != 'open':
                raise UserError(_('%(review)s is already settled.', review=review.name))
            if review.date_to >= fields.Date.context_today(self):
                raise UserError(_('The days run to %(last)s. Settle them once they are over.', last=review.date_to))
            missing = review.sudo().line_ids.filtered(lambda l: l.state == 'to_confirm')
            if missing:
                raise UserError(_('%(n)s employees are not confirmed yet. %(who)s',
                                  n=len(missing), who=review.x_waiting_on or ''))
            review.sudo()._settle(self.env.user)
        return True

    def _settle(self, user):
        self.ensure_one()
        lines = self.line_ids
        # Read every live figure before the first line is frozen.
        found = [(line, line.summary, line.amount) for line in lines if line.has_difference]
        lines.day_ids._freeze()
        lines.write({'state': 'settled'})
        rows = []
        for line, summary, amount in found:
            reference = line._create_deduction()
            rows.append(Markup('<li>%(emp)s: %(what)s, %(amount)s SAR%(ref)s</li>') % {
                'emp': line.employee_id.name, 'what': summary, 'amount': '{:,.0f}'.format(amount),
                'ref': ' (%s)' % reference if reference else ''})
        for line in lines.filtered(lambda l: l.kind == 'punch'):
            dates = line.day_ids.mapped('date')
            if dates:
                line.slip_id._ksw_lapse_missing_punches_between(min(dates), max(dates))
        self.write({'state': 'done', 'settled_by_id': user.id, 'settled_on': fields.Datetime.now()})
        total = sum(amount for _line, _summary, amount in found)
        self.message_post(body=Markup('<strong>%(title)s</strong><ul>%(rows)s</ul>') % {
            'title': _('Settled by %(user)s: %(n)s of %(all)s employees with a difference, %(total)s SAR',
                       user=user.name, n=len(found), all=len(lines), total='{:,.0f}'.format(total)),
            'rows': Markup('').join(rows)}, subtype_xmlid='mail.mt_note')

    def action_view_lines(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.name, 'res_model': 'ksw.advance.review.line',
            'view_mode': 'list,form', 'domain': [('review_id', '=', self.id)],
            'views': [(self.env.ref('KSW_payroll.view_ksw_advance_review_line_list_hr').id, 'list'),
                      (self.env.ref('KSW_payroll.view_ksw_advance_review_line_form').id, 'form')],
            'context': {'search_default_with_difference': 1} if self.difference_count else {},
        }

    # ------------------------------------------------------------------
    # The day after the last day
    # ------------------------------------------------------------------
    @api.model
    def _cron_open_reviews(self):
        """Tell the supervisors, once, that their days can be confirmed."""
        reviews = self.search([('state', '=', 'open'), ('x_notified', '=', False),
                               ('date_to', '<', fields.Date.context_today(self))])
        for review in reviews:
            review._notify_supervisors()
            review.x_notified = True
        return len(reviews)

    def _notify_supervisors(self):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.state == 'to_confirm')
        for manager in lines.manager_id:
            if not manager.user_id:
                continue
            mine = lines.filtered(lambda l: l.manager_id == manager)
            # On a line, so opening it lands on the supervisor's own list.
            mine[0].message_notify(
                partner_ids=manager.user_id.partner_id.ids,
                subject=_('Confirm the days paid in advance: %(n)s employees', n=len(mine)),
                body=Markup('<p>%s</p><p>%s</p>') % (
                    _('Salaries were paid before the month ended. Days from %(first)s to %(last)s were paid as '
                      'worked for %(n)s employees of your team.', first=self.date_from, last=self.date_to, n=len(mine)),
                    _('Choose the days anyone was absent, then confirm the rest. You find them on Home, under '
                      'Waiting for You.')))
        if not lines:
            self._notify_hr()

    def _notify_hr(self):
        """Everything is confirmed: HR's turn."""
        self.ensure_one()
        users = self.env['res.users']
        for xmlid in HR_GROUPS:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                users |= group.sudo().all_user_ids.filtered(lambda u: u.active and not u.share)
        users -= self.env.ref('base.user_root')
        if users:
            self.message_notify(
                partner_ids=users.partner_id.ids,
                subject=_('%(review)s: ready to settle', review=self.name),
                body=_('Every day is confirmed. Check the differences and settle them: they are deducted from the '
                       'next payslip.'))


class KswAdvanceReviewLine(models.Model):
    _name = 'ksw.advance.review.line'
    _description = 'Days Paid in Advance to One Employee'
    _inherit = ['mail.thread']
    _order = 'review_id desc, employee_id'

    review_id = fields.Many2one('ksw.advance.review', string='Review', required=True, readonly=True, index=True,
                                ondelete='cascade')
    slip_id = fields.Many2one('hr.payslip', string='Payslip', required=True, readonly=True, index=True,
                              ondelete='cascade', groups=AMOUNT_GROUPS)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True, readonly=True, index=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    manager_id = fields.Many2one('hr.employee', string='Supervisor', readonly=True, index=True)
    sheet_id = fields.Many2one('ksw.attendance.sheet', string='Attendance Sheet', readonly=True, ondelete='set null')
    # On the line itself: a supervisor has no access to HR's review document.
    date_to = fields.Date(string='Last Day', required=True, readonly=True)
    kind = fields.Selection([('sheet', 'Attendance Sheet'), ('punch', 'Fingerprint')], string='Attendance By',
                            required=True, readonly=True)
    state = fields.Selection([
        ('to_confirm', 'To Confirm'), ('ready', 'Ready'), ('settled', 'Settled')],
        string='Status', required=True, readonly=True, index=True, tracking=True)
    confirmed_by_id = fields.Many2one('res.users', string='Confirmed By', readonly=True)
    confirmed_on = fields.Datetime(readonly=True)
    day_ids = fields.One2many('ksw.advance.review.day', 'line_id', string='Days')
    absent_day_ids = fields.Many2many(
        'ksw.advance.review.day', string='Absent Days', compute='_compute_absent_days',
        inverse='_inverse_absent_days', domain="[('line_id', '=', id), ('is_rest', '=', False)]",
        help='Choose the days the employee was absent. They are written on the attendance sheet.')
    days_paid = fields.Integer(string='Days Paid Ahead', compute='_compute_figures')
    summary = fields.Char(string='What Happened', compute='_compute_figures')
    has_difference = fields.Boolean(compute='_compute_figures', search='_search_has_difference')
    daily_rate = fields.Float(string='One Day', digits=(16, 2), readonly=True, groups=AMOUNT_GROUPS)
    amount = fields.Float(string='To Deduct', digits=(16, 0), compute='_compute_amount', groups=AMOUNT_GROUPS)
    can_confirm = fields.Boolean(compute='_compute_can_confirm')
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action', search='_search_is_pending_my_action')

    _one_line_per_slip = models.Constraint('UNIQUE(slip_id)', 'This payslip is already on a review.')

    @api.depends('employee_id', 'review_id.name')
    def _compute_display_name(self):
        for line in self:
            line.display_name = ' · '.join(filter(None, [
                line.employee_id.sudo().name, line.review_id.sudo().name])) or str(line.id)

    def _days_to_create(self):
        self.ensure_one()
        employee = self.employee_id.sudo()
        Sheet = self.env['ksw.attendance.sheet'].sudo()
        return [(day, not Sheet._is_workday(employee, day))
                for day in sorted(self.sudo().slip_id._ksw_advance_date_set())]

    # ------------------------------------------------------------------
    # Figures
    # ------------------------------------------------------------------
    @api.depends('state', 'day_ids')
    def _compute_absent_days(self):
        for line in self:
            line.absent_day_ids = line.day_ids.filtered(lambda d: d.status == 'absent' and not d.is_rest)

    @api.depends('state', 'day_ids')
    def _compute_figures(self):
        labels = dict(self.env['ksw.advance.review.day']._fields['status']._description_selection(self.env))
        asked = self._requests_waiting()
        for line in self:
            days = line.day_ids
            line.days_paid = len(days)
            parts = []
            for status in ('absent', 'away', 'out', 'late', 'missing', 'leave', 'taken'):
                found = days.filtered(lambda d: d.status == status).sorted('date')
                if found:
                    parts.append('%s: %s' % (labels[status], ', '.join(d._short_label() for d in found)))
            if asked.get(line.id):
                parts.append(_('Time off request waiting: %(what)s', what=asked[line.id]))
            line.summary = ' · '.join(parts) or (
                _('Worked') if days and all(d.status != 'waiting' for d in days) else '')
            line.has_difference = any(d.status in CHARGED for d in days)

    def _requests_waiting(self):
        """Time off asked for on these days and not decided yet: once
        approved it may excuse them, so HR sees it before settling."""
        lines = self.sudo().filtered(lambda l: l.state != 'settled' and l.day_ids)
        if not lines:
            return {}
        dates = lines.day_ids.mapped('date')
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', lines.employee_id.ids), ('state', 'in', ('confirm', 'validate1')),
            ('request_date_from', '<=', max(dates)), ('request_date_to', '>=', min(dates))])
        out = {}
        for line in lines:
            mine = leaves.filtered(lambda l: l.employee_id == line.employee_id)
            if mine:
                out[line.id] = ', '.join(mine.holiday_status_id.mapped('name'))
        return out

    @api.depends('state', 'day_ids')
    def _compute_amount(self):
        for line in self:
            line.amount = sum(line.day_ids.mapped('amount'))

    def _search_has_difference(self, operator, value):
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        found = self.sudo().search([]).filtered('has_difference')
        return [('id', 'in' if positive else 'not in', found.ids)]

    # ------------------------------------------------------------------
    # The supervisor's step
    # ------------------------------------------------------------------
    def _pending_domain(self):
        uid = self.env.uid
        mine = Domain([('manager_id.user_id', '=', uid)])
        if self.env.user.has_group(SHEET_MANAGER_GROUP):
            # Same rule as the sheets: nobody above him, the Sheet Manager.
            alone = self.env['ksw.advance.review.line'].sudo().search([('state', '=', 'to_confirm')]).filtered(
                lambda l: not l.manager_id.user_id or (l.manager_id == l.employee_id and not l._self_confirmed()))
            mine |= Domain([('id', 'in', alone.ids)])
        # sudo: which of his own lines the employee record lets him confirm.
        own = self.env['ksw.advance.review.line'].sudo().search([
            ('state', '=', 'to_confirm'), ('employee_id.user_id', '=', uid)]).filtered(lambda l: l._self_confirmed())
        return Domain([('state', '=', 'to_confirm'), ('date_to', '<', fields.Date.context_today(self))]) & (
            (Domain(['|', ('employee_id.user_id', '=', False), ('employee_id.user_id', '!=', uid)]) & mine)
            | Domain([('id', 'in', own.ids)]))

    def _self_confirmed(self):
        """No one is above the employee and a Sheet Manager lets them confirm
        their own attendance: the same rule as their sheet."""
        self.ensure_one()
        line = self.sudo()
        return line.manager_id == line.employee_id and bool(line.employee_id._ksw_confirms_own_attendance())

    @api.depends_context('uid')
    @api.depends('state', 'manager_id', 'employee_id', 'date_to')
    def _compute_is_pending_my_action(self):
        # sudo: a supervisor's own employee records are out of his reach.
        pending = self.sudo().filtered('id').filtered_domain(self._pending_domain()) if self.ids else self.browse()
        for line in self:
            line.x_is_pending_my_action = line.id in pending.ids

    def _search_is_pending_my_action(self, operator, value):
        return _pending_search(self, operator, value)

    def _confirm_denial(self, user):
        """Why ``user`` may not say what happened on these days ('' when he may)."""
        self.ensure_one()
        line = self.sudo()
        if line.kind != 'sheet':
            return _('%(name)s uses the fingerprint device: that attendance is corrected in Attendance.',
                     name=line.employee_id.name)
        if line.state == 'settled':
            return _('These days are already settled.')
        if line.employee_id.user_id and line.employee_id.user_id == user and not line._self_confirmed():
            return _('These are your own days: your manager confirms them.')
        if line.manager_id.user_id != user and not user.has_group(SHEET_MANAGER_GROUP):
            return _('Only %(name)s (the supervisor) or the Sheet Manager may confirm these days.',
                     name=line.manager_id.name or _('the supervisor'))
        return ''

    @api.depends_context('uid')
    @api.depends('state', 'manager_id', 'kind')
    def _compute_can_confirm(self):
        for line in self:
            line.can_confirm = not line._confirm_denial(self.env.user)

    def _inverse_absent_days(self):
        """Marked here, written on the attendance sheet."""
        for line in self:
            wanted = line.absent_day_ids
            if not self.env.su:
                reason = line._confirm_denial(self.env.user)
                if reason:
                    raise UserError(reason)
            days = line.sudo().day_ids.filtered(lambda d: not d.is_rest)
            to_absent = days.filtered(lambda d: d.id in wanted.ids and d.status != 'absent')
            to_present = days.filtered(lambda d: d.id not in wanted.ids and d.status == 'absent')
            locked = (to_absent | to_present).filtered(lambda d: d.status in ('away', 'taken', 'out'))
            if locked:
                raise UserError(_('%(day)s is not a day the employee was due to work, so it is not marked here.',
                                  day=locked[0].display_name))
            for value, chosen in ((False, to_absent), (True, to_present)):
                sheet_lines = line.sudo().sheet_id.line_ids.filtered(lambda l: l.date in chosen.mapped('date'))
                if sheet_lines:
                    sheet_lines.with_context(ksw_system_write=True, ksw_advance_review=True).write(
                        {'is_attended': value})
            # Read from the sheet, so nothing else tells these figures it moved.
            line.day_ids.invalidate_recordset(['status', 'minutes', 'amount'])
            line.invalidate_recordset(['absent_day_ids', 'summary', 'has_difference', 'amount'])
            line.sudo().review_id.invalidate_recordset(['difference_count', 'total_amount'])

    def action_confirm(self):
        """The supervisor's word on the selected employees."""
        if not self:
            raise UserError(_('Select the employees to confirm first.'))
        today = fields.Date.context_today(self)
        todo = self.filtered(lambda l: l.sudo().state == 'to_confirm')
        if not todo:
            raise UserError(_('The selected employees are already confirmed.'))
        for line in todo:
            reason = '' if self.env.su else line._confirm_denial(self.env.user)
            if reason:
                raise UserError(reason)
            if line.sudo().date_to >= today:
                raise UserError(_('The days run to %(last)s. Confirm them once they are over; you may already mark '
                                  'the absences.', last=line.sudo().date_to))
        todo.sudo().write({'state': 'ready', 'confirmed_by_id': self.env.uid, 'confirmed_on': fields.Datetime.now()})
        for review in todo.sudo().review_id:
            if review.state == 'open' and not review.to_confirm_count:
                review._notify_hr()
        return True

    def action_reopen(self):
        """HR sends an employee's days back to the supervisor."""
        if not self.env.su and not _is_hr(self.env.user):
            raise UserError(_('Only HR sends the days back to the supervisor.'))
        for line in self.sudo():
            if line.kind != 'sheet' or line.state != 'ready':
                raise UserError(_('Only confirmed attendance-sheet days, not settled yet, go back to the supervisor.'))
            line.write({'state': 'to_confirm', 'confirmed_by_id': False, 'confirmed_on': False})
            if line.manager_id.user_id:
                line.message_notify(
                    partner_ids=line.manager_id.user_id.partner_id.ids,
                    subject=_('Check the days paid in advance again: %(name)s', name=line.employee_id.name),
                    body=_('HR sent these days back to you. Check the absences, then confirm again.'))
        return True

    def write(self, vals):
        if not self.env.su and set(vals) - {'absent_day_ids'}:
            raise UserError(_('Choose the absent days, then confirm: nothing else is changed here.'))
        return super().write(vals)

    # ------------------------------------------------------------------
    # The deduction
    # ------------------------------------------------------------------
    def _create_deduction(self):
        """Raise the deduction and return its reference.

        Hook: ``ksw.deduction`` belongs to KSW_deduction, which depends on
        this module (same shape as ``_create_overpayment_deduction``)."""
        self.ensure_one()
        return ''

    def _ksw_is_charged(self):
        """Hook: False when the deduction this line raised was cancelled."""
        self.ensure_one()
        return True


class KswAdvanceReviewDay(models.Model):
    _name = 'ksw.advance.review.day'
    _description = 'Day Paid in Advance'
    _order = 'date'

    line_id = fields.Many2one('ksw.advance.review.line', required=True, readonly=True, index=True, ondelete='cascade')
    date = fields.Date(required=True, readonly=True)
    is_rest = fields.Boolean(string='Rest Day', readonly=True)
    status = fields.Selection(DAY_STATUS, string='What Happened', compute='_compute_actual')
    minutes = fields.Integer(string='Late or Early (min)', compute='_compute_actual')
    amount = fields.Float(string='To Deduct', digits=(16, 0), compute='_compute_day_amount', groups=AMOUNT_GROUPS)
    final_status = fields.Selection(DAY_STATUS, readonly=True)
    final_minutes = fields.Integer(readonly=True)
    final_amount = fields.Float(digits=(16, 0), readonly=True, groups=AMOUNT_GROUPS)

    @api.depends('date')
    @api.depends_context('lang')
    def _compute_display_name(self):
        for day in self:
            day.display_name = format_date(self.env, day.date, date_format='EEE d MMM') if day.date else str(day.id)

    def _short_label(self):
        self.ensure_one()
        label = format_date(self.env, self.date, date_format='d MMM')
        return _('%(day)s (%(n)s min)', day=label, n=self.minutes) if self.status == 'late' else label

    @api.depends('line_id.state', 'final_status', 'final_minutes')
    def _compute_actual(self):
        settled = self.filtered(lambda d: d.line_id.sudo().state == 'settled')
        for day in settled:
            day.status, day.minutes = day.final_status, day.final_minutes
        live = (self - settled).sudo()._actuals()
        for day in self - settled:
            day.status, day.minutes, _amount = live.get(day.id) or ('waiting', 0, 0.0)

    @api.depends('line_id.state', 'final_amount')
    def _compute_day_amount(self):
        settled = self.filtered(lambda d: d.line_id.sudo().state == 'settled')
        for day in settled:
            day.amount = day.sudo().final_amount
        live = (self - settled).sudo()._actuals()
        for day in self - settled:
            day.amount = (live.get(day.id) or ('waiting', 0, 0.0))[2]

    def _freeze(self):
        for day_id, (status, minutes, amount) in self.sudo()._actuals().items():
            self.browse(day_id).sudo().write(
                {'final_status': status, 'final_minutes': minutes, 'final_amount': amount})

    def _actuals(self):
        """``{day id: (status, minutes, amount)}`` read from attendance now.

        The payslip's own rules, on the terms it was paid on: an absence
        costs a day, lateness its minutes, a short Saturday only its
        scheduled hours, an undecided missing punch nothing.
        """
        out = {}
        if not self.ids:
            return out
        today = fields.Date.context_today(self)
        lines = self.line_id
        first, last = min(self.mapped('date')), max(self.mapped('date'))
        sheet_days = {
            (l.sheet_id.id, l.date): l for l in self.env['ksw.attendance.sheet.line'].search([
                ('sheet_id', 'in', lines.sheet_id.ids), ('date', '>=', first), ('date', '<=', last)])}
        rows = {}
        punch_staff = lines.filtered(lambda l: l.kind == 'punch').employee_id
        for att in self.env['hr.attendance'].search([
                ('employee_id', 'in', punch_staff.ids), ('check_in', '>=', fields.Datetime.to_datetime(first)),
                ('check_in', '<', fields.Datetime.to_datetime(last + timedelta(days=1)))]):
            rows.setdefault((att.employee_id.id, att.check_in.date()), self.env['hr.attendance'])
            rows[(att.employee_id.id, att.check_in.date())] |= att
        Payslip = self.env['hr.payslip']
        taken = {}
        for slip in Payslip.search([('x_month_paid_slip_id', 'in', lines.slip_id.ids), ('state', '=', 'done')]):
            taken.setdefault(slip.x_month_paid_slip_id.id, set()).update(
                fields.Date.to_date(d) for d in slip.x_advance_taken_dates or [])
        for line in lines:
            days = self.filtered(lambda d: d.line_id == line)
            employee, slip, rate = line.employee_id, line.slip_id, line.daily_rate
            start, end = min(days.mapped('date')), max(days.mapped('date'))
            outside = Payslip._dates_outside_contract(employee, start, end)
            paid_leave = unpaid_leave = None
            for day in days:
                d = day.date
                if d in taken.get(slip.id, ()):
                    out[day.id] = ('taken', 0, 0.0)
                    continue
                if d in outside:
                    out[day.id] = ('out', 0, round(rate))
                    continue
                if line.kind == 'sheet':
                    out[day.id] = self._sheet_actual(sheet_days.get((line.sheet_id.id, d)), day, rate, today)
                    continue
                if d >= today:
                    out[day.id] = ('waiting', 0, 0.0)
                    continue
                punches = rows.get((employee.id, d))
                if punches:
                    result = self._punch_actual(punches, slip, rate)
                    if result[0] != 'absent':
                        out[day.id] = result
                        continue
                if paid_leave is None:
                    paid_leave = Payslip._paid_leave_dates(employee, start, end)
                    unpaid_leave = Payslip._ksw_unpaid_leave_dates(employee, start, end)
                if not punches and d in paid_leave:
                    out[day.id] = ('leave', 0, 0.0)
                    continue
                amount = rate
                if d.weekday() == 5:
                    granted, hours = Payslip._saturday_weekend_extension(
                        employee, self.env['ksw.attendance.sheet']._get_employee_calendar(employee), d, d)
                    if d in granted:
                        amount = rate - rate / DAILY_HOURS * hours
                out[day.id] = ('away' if d in unpaid_leave else 'absent', 0, round(amount))
        return out

    @api.model
    def _sheet_actual(self, sheet_line, day, rate, today):
        if not sheet_line or sheet_line.is_attended:
            if day.date >= today:
                return ('waiting', 0, 0.0)
            return ('rest' if day.is_rest else 'worked', 0, 0.0)
        settled_by = sheet_line.x_settled_leave_id
        if settled_by and not sheet_line.x_leave_id and day.date < settled_by.request_date_from:
            # The vacation marked its whole month; he worked until he left.
            return ('worked', 0, 0.0)
        if sheet_line.x_leave_id or settled_by:
            return ('away', 0, round(rate))
        return ('absent', 0, round(rate))

    @api.model
    def _punch_actual(self, punches, slip, rate):
        """One day's rows on the payslip's rules (hr.attendance deduction)."""
        if all(p.x_net_is_absent for p in punches):
            return ('absent', 0, round(rate))
        if all(p.x_day_status in ('rest', 'rest_unpaid', 'holiday') for p in punches):
            return ('rest', 0, 0.0)
        if any(p.x_day_status == 'covered' for p in punches):
            return ('leave', 0, 0.0)
        if slip.struct_id.x_absence_only_deduction:
            return ('worked', 0, 0.0)
        held = punches.filtered(lambda p: (p.x_day_status == 'missing' and p.x_missing_decision != 'deduct')
                                or p.x_missing_decision == 'lapsed')
        if held:
            return ('missing', 0, 0.0)
        minutes = sum((p.x_net_late_minutes or 0.0) + (p.x_net_early_leave_minutes or 0.0) for p in punches)
        amount = round(min(minutes / DAILY_MINUTES * rate, rate))
        if minutes <= 0:
            return ('worked', 0, 0.0)
        return ('late' if amount else 'worked', round(minutes), amount)
