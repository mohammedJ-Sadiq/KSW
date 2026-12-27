from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from odoo.addons.KSW_form_guide import at_field

from .ksw_substitution import _OPEN

HR_APPROVER = 'KSW_annual_leave.group_annual_leave_hr'


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    x_substitute_user_id = fields.Many2one(
        'res.users', string='Substitute', copy=False, tracking=True, index=True,
        help='Does the approval steps only this employee can do, from the first day of the leave until the '
             'return is confirmed.')
    x_substitute_candidate_ids = fields.Many2many('res.users', compute='_compute_substitute_candidates')
    x_needs_substitute = fields.Boolean(compute='_compute_needs_substitute')
    x_substitute_required = fields.Boolean(
        compute='_compute_needs_substitute', help='The request cannot be approved until somebody is named.')
    x_sole_duties_html = fields.Html(compute='_compute_needs_substitute', sanitize=False)
    x_can_name_substitute = fields.Boolean(compute='_compute_can_name_substitute')
    x_substitution_ids = fields.One2many('ksw.substitution', 'leave_id', string='Substitutes')
    x_substitution_count = fields.Integer(compute='_compute_substitution_count')

    # ------------------------------------------------------------------
    # Who is away, who can stand in
    # ------------------------------------------------------------------
    @api.model
    def _ksw_employees_away(self, employees, date_from, date_to):
        """Employees with an approved full-day leave touching these days."""
        if not employees:
            return employees
        leaves = self.sudo().search([
            ('employee_id', 'in', employees.ids), ('state', 'in', ('confirm', 'validate1', 'validate')),
            ('request_date_from', '<=', date_to), ('request_date_to', '>=', date_from),
            ('request_unit_hours', '=', False), ('holiday_status_id.is_attendance_issue', '=', False)])
        return leaves.filtered(
            lambda l: l._is_past_gm_final()
            and not (l.x_return_state == 'hr_confirmed' and l.x_return_date and l.x_return_date <= date_from)
        ).employee_id

    @api.model
    def _ksw_substitute_candidates(self, employee):
        system = self.env.ref('base.group_system').sudo().all_user_ids
        users = self.env['hr.employee'].sudo().search([('user_id', '!=', False)]).user_id
        return users.filtered(lambda u: u.active and not u.share) - system - employee.sudo().user_id

    @api.model
    def _ksw_check_can_stand_in(self, user, employee, date_from, date_to):
        user, employee = user.sudo(), employee.sudo()
        if user == employee.user_id:
            raise UserError(_('Nobody stands in for himself.'))
        if user not in self._ksw_substitute_candidates(employee):
            raise UserError(_('%s cannot stand in: a substitute needs an active login and employee record, and '
                              'is not a Settings administrator.', user.name))
        person = user.employee_ids.filtered('active')[:1]
        if date_from and date_to and person in self._ksw_employees_away(person, date_from, date_to):
            raise UserError(_('%s is on leave in the same days. Choose somebody else.', user.name))

    @api.depends('employee_id')
    def _compute_substitute_candidates(self):
        for leave in self:
            leave.x_substitute_candidate_ids = self._ksw_substitute_candidates(leave.employee_id)

    # ------------------------------------------------------------------
    # The question
    # ------------------------------------------------------------------
    def _ksw_is_real_absence(self):
        """Full days away (never a late / early excuse or an hours request)."""
        self.ensure_one()
        return bool(self.employee_id and self.request_date_from and self.request_date_to
                    and not self.request_unit_hours and not self.holiday_status_id.is_attendance_issue)

    def _ksw_substitute_company(self):
        return self.employee_id.sudo().company_id or self.env.company.sudo()

    def _ksw_substitute_level(self):
        return self._ksw_substitute_company().x_substitute_level

    def _ksw_sole_duty_rows(self):
        self.ensure_one()
        company = self._ksw_substitute_company()
        if company.x_substitute_level == 'off' or not self._ksw_is_real_absence():
            return []
        days = (self.request_date_to - self.request_date_from).days + 1
        if not self.x_is_eos_leave and days < company.x_substitute_min_days:
            return []
        return self.env['ksw.approval.duty'].sudo()._ksw_scan(
            self.employee_id, self.request_date_from, self.request_date_to)

    @api.depends('employee_id', 'request_date_from', 'request_date_to', 'holiday_status_id', 'request_unit_hours',
                 'state', 'x_annual_approval_state')
    @api.depends_context('lang')
    def _compute_needs_substitute(self):
        for leave in self:
            rows = [] if (leave.state in ('refuse', 'cancel') or leave._ksw_substitute_settled()) \
                else leave._ksw_sole_duty_rows()
            leave.x_needs_substitute = bool(rows)
            leave.x_substitute_required = bool(rows) and leave._ksw_substitute_level() == 'block'
            html = Markup('')
            for row in rows:
                html += Markup('<li>%s</li>') % row['label']
            leave.x_sole_duties_html = Markup('<ul class="mb-0">%s</ul>') % html if rows else False

    def _ksw_substitute_settled(self):
        """Approved: from here on the substitute lives on its own page."""
        self.ensure_one()
        return self._is_past_gm_final()

    @api.depends_context('uid')
    @api.depends('x_substitution_ids')
    def _compute_substitution_count(self):
        """Only those this user may open: the button must not lead a manager
        or GM who approved the leave to an access error."""
        for leave in self:
            leave.x_substitution_count = len(leave.sudo().x_substitution_ids.with_env(self.env)._filtered_access('read'))

    @api.depends_context('uid')
    @api.depends('state', 'x_annual_approval_state', 'employee_id')
    def _compute_can_name_substitute(self):
        user = self.env.user
        is_hr = user.has_group(HR_APPROVER)
        for leave in self:
            leave.x_can_name_substitute = leave._ksw_can_name_substitute(user, is_hr)

    def _ksw_can_name_substitute(self, user, is_hr):
        """Whoever has the request in his hands: the employee before his
        manager signs, then the approver of the current step, or HR."""
        self.ensure_one()
        if self.state in ('refuse', 'cancel') or self._ksw_substitute_settled():
            return False
        if not self.id:
            return True
        if self.employee_id.sudo().user_id == user or (self.create_uid == user and not is_hr):
            return not self._left_owners_hands()
        return bool(is_hr or self._ksw_chain_pending(user, is_hr) or self.x_is_pending_my_action)

    def write(self, vals):
        if 'x_substitute_user_id' in vals and not self.env.su:
            user, is_hr = self.env.user, self.env.user.has_group(HR_APPROVER)
            for leave in self:
                if leave.x_substitute_user_id.id != (vals['x_substitute_user_id'] or False) \
                        and not leave._ksw_can_name_substitute(user, is_hr):
                    raise UserError(_('The substitute is named by the approver of the current step. After the final '
                                      'approval, HR changes it in Time Off, Substitutes.'))
        return super().write(vals)

    @api.constrains('x_substitute_user_id', 'employee_id')
    def _check_substitute_user(self):
        for leave in self.sudo().filtered('x_substitute_user_id'):
            if not leave._ksw_substitute_settled():
                self._ksw_check_can_stand_in(leave.x_substitute_user_id, leave.employee_id, leave.request_date_from,
                                             leave.request_date_to)

    def _ksw_check_substitute(self):
        """At every approval before the final one takes effect: is somebody
        named, and still free? Asked again because another approver of the same
        step may have been given leave in the same days since."""
        for leave in self:
            if not leave._uses_multi_step_chain(leave):
                continue
            rows = leave._ksw_sole_duty_rows()
            if rows and leave.x_substitute_user_id:
                try:
                    self._ksw_check_can_stand_in(leave.x_substitute_user_id, leave.employee_id,
                                                 leave.request_date_from, leave.request_date_to)
                except UserError as error:
                    raise at_field(error, leave, 'x_substitute_user_id') from None
            elif rows and leave._ksw_substitute_level() == 'block':
                raise at_field(UserError(_(
                    '%(name)s is the only one who can do these approval steps:\n%(duties)s\n\n'
                    'Choose who stands in from %(date)s until the return is confirmed.',
                    name=leave.employee_id.sudo().name, duties='\n'.join('- %s' % row['label'] for row in rows),
                    date=format_date(self.env, leave.request_date_from))), leave, 'x_substitute_user_id')

    def action_dm_approve(self):
        self._ksw_check_substitute()
        return super().action_dm_approve()

    def action_hr_approve(self):
        self._ksw_check_substitute()
        return super().action_hr_approve()

    def action_gm_initial_approve(self):
        self._ksw_check_substitute()
        return super().action_gm_initial_approve()

    def action_gm_final_approve(self):
        self._ksw_check_substitute()
        return super().action_gm_final_approve()

    # ------------------------------------------------------------------
    # Approval starts it, the return ends it
    # ------------------------------------------------------------------
    def _sync_gm_final_state(self):
        """Called by every route in and out of the final approval. For an end
        of service it runs before the employee is archived, while his duties
        can still be read."""
        result = super()._sync_gm_final_state()
        self._ksw_sync_substitution()
        return result

    def _action_validate(self, check_state=True):
        result = super()._action_validate(check_state=check_state)
        # Two-step types (sick leave, business trip) have no final GM step.
        self.filtered(lambda l: not l._uses_multi_step_chain(l))._ksw_sync_substitution()
        return result

    def _apply_confirmed_return(self):
        """The return was confirmed, or its date corrected."""
        result = super()._apply_confirmed_return()
        self.sudo().x_substitution_ids._ksw_sync()
        return result

    def _ksw_sync_substitution(self):
        Substitution = self.env['ksw.substitution'].sudo()
        for leave in self.sudo():
            existing = Substitution.search([('leave_id', '=', leave.id), ('state', 'in', _OPEN)])
            if existing or not leave._is_past_gm_final() or leave.x_return_state == 'hr_confirmed':
                existing._ksw_sync()
                continue
            # An extension carries on the same absence.
            running = Substitution.search([
                ('employee_id', '=', leave.employee_id.id), ('state', 'in', _OPEN), ('leave_id', '!=', False),
                ('is_leaving', '=', False), ('leave_id.x_return_state', '=', 'extended')], limit=1)
            if running and leave._ksw_is_real_absence():
                if running.date_to < leave.request_date_to:
                    running.write({'date_to': leave.request_date_to})
                continue
            rows = leave._ksw_sole_duty_rows()
            if not rows:
                continue
            today = Substitution._ksw_today()
            sub = Substitution.create({
                'employee_id': leave.employee_id.id, 'leave_id': leave.id, 'is_leaving': leave.x_is_eos_leave,
                # A leaver's login closes with this approval: nobody waits for
                # a last day.
                'date_from': today if leave.x_is_eos_leave else leave.request_date_from,
                'date_to': False if leave.x_is_eos_leave else leave.request_date_to,
                'line_ids': [(0, 0, {
                    'duty_id': row['duty'].id, 'description': row['label'], 'targets': row['targets'],
                    'substitute_id': leave.x_substitute_user_id.id}) for row in rows],
            })
            if leave.x_substitute_user_id:
                # Named on the request, seen by each of its approvers.
                sub.write({'named_by_id': self.env.uid, 'confirmed_by_id': self.env.uid,
                           'confirmed_date': fields.Datetime.now()})
            if sub.state == 'to_name' and not leave.x_substitute_user_id:
                sub._ksw_ask()
            sub._ksw_sync()

    @api.model
    def _ksw_catch_up_substitutions(self):
        today = self.env['ksw.substitution']._ksw_today()
        leaves = self.sudo().search([
            ('request_date_to', '>=', today), ('state', 'in', ('confirm', 'validate')),
            ('employee_id.user_id', '!=', False), ('request_unit_hours', '=', False),
            ('x_substitution_ids', '=', False)])
        leaves.filtered(lambda l: l._is_past_gm_final())._ksw_sync_substitution()

    def action_open_substitution(self):
        self.ensure_one()
        subs = self.sudo().x_substitution_ids.with_env(self.env)._filtered_access('read')
        action = {'type': 'ir.actions.act_window', 'name': _('Substitute'), 'res_model': 'ksw.substitution',
                  'view_mode': 'list,form', 'domain': [('id', 'in', subs.ids)]}
        if len(subs) == 1:
            action.update(view_mode='form', res_id=subs.id)
        return action
