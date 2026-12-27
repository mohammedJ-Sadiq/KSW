from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain

class HrLeave(models.Model):
    _inherit = 'hr.leave'

    # ==================================================================
    # Grouped by Kind (Waiting for Me opens so), every group opens: it is the
    # viewer's own work. Except for the company's HR leave manager, whose
    # vacations stay folded (Dec 2026): his approvals are the other time off;
    # a vacation's HR review is a job he opens on purpose. A list folds every
    # group unless web_read_group returns __fold; pivot and graph never get
    # the key (web_read_group sets the context, nothing else does).
    # ==================================================================
    # Same decorators as the core methods: without @api.model, call_kw takes
    # the RPC's first argument for record ids and every grouped list fails.
    @api.model
    @api.readonly
    def web_read_group(self, domain, groupby, *args, **kwargs):
        if groupby and groupby[0] == 'x_request_kind':
            self = self.with_context(ksw_kind_groups=True,
                                     ksw_fold_vacations=self._ksw_folds_vacations())
        return super(HrLeave, self).web_read_group(domain, groupby, *args, **kwargs)

    @api.model
    @api.readonly
    def formatted_read_group(self, domain, groupby=(), *args, **kwargs):
        groups = super().formatted_read_group(domain, groupby, *args, **kwargs)
        if self.env.context.get('ksw_kind_groups') and groupby and groupby[0] == 'x_request_kind':
            fold_vacations = self.env.context.get('ksw_fold_vacations')
            for group in groups:
                group['__fold'] = bool(fold_vacations and group.get('x_request_kind') == 'vacation')
        return groups

    def _ksw_folds_vacations(self):
        user = self.env.user
        return user in user.company_ids.sudo().x_hr_leave_manager_id

    def _is_annual_leave_logic(self):
        """Check if the leave is an annual vacation handled by KSW_annual_leave."""
        return self.holiday_status_id and self.holiday_status_id.is_annual_leave

    def action_approve(self, check_state=True):
        """Enforce Direct Manager approval for non-annual leaves.

        Core's action_approve() dispatches on ``can_validate`` *first*, and
        ``_get_next_states_by_state`` grants ``confirm -> validate`` to
        anyone holding hr_holidays.group_hr_holidays_user/_manager
        (is_officer) — so a Direct Manager who also holds a core Time-Off
        Officer/Administrator group is routed straight to
        _action_validate() while the request is still at 'confirm'.  That
        used to let them complete BOTH steps in one click; since the guard
        in _action_validate() closed that, the same routing bounced their
        legitimate *first* step with "Only the configured HR Manager can
        give the final approval" — the DM could no longer approve at all.

        Pin the first step for our two-step types: hand that subset to
        super() with ``check_state=False``, which is the flag core reads to
        pick the validate1 branch by validation type instead of by
        can_validate.  Everything else (validate1 -> validate, single-step
        types, annual leaves) keeps core's own routing untouched.
        """
        # The business unit may switch one of the two steps off (Dec 2026):
        # without the manager, HR approves from the start; without HR, the
        # manager's approval is the final one.
        hr_direct = self.browse()
        for leave in self:
            if leave._ksw_two_step() and leave.state == 'confirm' and not leave._ksw_step_runs('confirm'):
                hr_direct |= leave
        first_step = self.browse()
        for leave in self - hr_direct:
            if not leave._is_annual_leave_logic() and leave.state == 'confirm':
                # Direct manager is leave_manager_id or parent_id.user_id
                manager_user = leave.employee_id.leave_manager_id or leave.employee_id.parent_id.user_id
                
                if not self.env.su:
                    if not manager_user:
                        raise UserError(_("No direct manager user found for %s. Please assign a manager with a linked user to this employee.") % leave.employee_id.name)
                    
                    if self.env.user != manager_user:
                        raise UserError(_("Only the direct manager (%s) can approve this step.") % manager_user.name)

                if leave.validation_type == 'both':
                    first_step |= leave

        remaining = self - first_step - hr_direct
        if not self.env.su:
            # Before core's own routing, whose refusal only says "You cannot
            # approve this leave."
            for leave in remaining.filtered(lambda l: l.state == 'validate1' and l._ksw_two_step()):
                leave._ksw_check_second_step_user()
        res = True
        if remaining:
            res = super(HrLeave, remaining).action_approve(check_state=check_state)
        if first_step:
            # The DM identity check above is the authority for this subset;
            # it is stricter than core's own can_approve (which would let
            # any officer through), so nothing is loosened by skipping it.
            super(HrLeave, first_step).action_approve(check_state=False)
            final = first_step.filtered(lambda l: l.state == 'validate1' and not l._ksw_step_runs('validate1'))
            if final:
                # No HR step in this unit: the manager's approval validates.
                # The DM identity check above authorised it; core's
                # double-validation rule only knows the HR groups.
                final.sudo()._action_validate(check_state=False)
                final.sudo().write({'second_approver_id': False})   # no HR step was given
        if hr_direct:
            # _action_validate's own guard: only the HR approver.
            hr_direct._action_validate(check_state=False)
        return res

    def _check_double_validation_rules(self, employees, state):
        """Core lets only its time off officers validate a two-step request.
        Where the unit switched the HR step off, the request's own manager
        gives the final approval (read from the record, never the context)."""
        user = self.env.user
        if state == 'validate' and self and all(
                l._ksw_two_step() and not l._ksw_step_runs('validate1')
                and (l.employee_id.sudo().leave_manager_id or l.employee_id.sudo().parent_id.user_id) == user
                for l in self):
            return
        return super()._check_double_validation_rules(employees, state)

    def _ksw_two_step(self):
        """A two-step (manager, then HR) request outside the KSW chains."""
        return (not self._is_annual_leave_logic() and not self._uses_multi_step_chain(self)
                and self.validation_type == 'both')

    def _ksw_unit_chain(self):
        if self._ksw_two_step():
            return 'time_off', [('confirm', 'manager'), ('validate1', 'hr'), ('validate', False)]
        return super()._ksw_unit_chain()

    @api.depends('employee_id', 'holiday_status_id')
    def _compute_ksw_skipped_steps(self):
        """With one of its two steps off, a two-step request has no second
        approval to show."""
        super()._compute_ksw_skipped_steps()
        for leave in self.filtered(lambda l: l.x_skipped_steps and l._ksw_two_step()):
            leave.x_skipped_steps = 'validate1'

    def _ksw_two_step_pending(self, user):
        """Is this two-step request waiting on `user`? (one predicate for the
        flag, the filter and the buttons' routing)"""
        self.ensure_one()
        emp = self.employee_id.sudo()
        if emp.user_id == user:
            return False
        if self.state == 'confirm' and self._ksw_step_runs('confirm'):
            return (emp.leave_manager_id or emp.parent_id.user_id) == user
        if self.state in ('confirm', 'validate1'):
            return user in self._ksw_second_step_users()
        return False

    def _action_approve_attendance_based(self, check_state=True):
        """Override KSW_attendance_leave to remove second-step bypass."""
        attendance_leaves = self.filtered('x_attendance_ids')
        non_attendance = self - attendance_leaves

        if non_attendance:
            super(HrLeave, non_attendance)._action_approve_attendance_based(
                check_state=check_state)

        for leave in attendance_leaves:
            if not leave._is_annual_leave_logic():
                if check_state and leave.state != 'confirm':
                    raise ValidationError(_('Time off request must be confirmed ("To Approve") in order to approve it.'))

                current_employee = self.env.user.employee_id
                leave_no_track = leave.with_context(tracking_disable=True)

                if leave.holiday_status_id.leave_validation_type == 'both':
                    leave_no_track.write({
                        'state': 'validate1',
                        'first_approver_id': current_employee.id,
                    })
                else:
                    leave_no_track.write({
                        'state': 'validate',
                        'first_approver_id': current_employee.id,
                    })
                leave._validate_leave_request()
            else:
                super(HrLeave, leave)._action_approve_attendance_based(check_state=check_state)

    def _action_validate(self, check_state=True):
        """Override KSW_attendance_leave to ensure strict 2nd step for attendance leaves.

        This is the single choke point every route uses to finalise a leave
        into 'validate' — action_approve() calls it directly whenever
        can_validate is already True, which core grants to anyone holding
        hr_holidays.group_hr_holidays_user/_manager (is_officer) regardless
        of the current state. That let a Direct Manager who also happens to
        hold a Time-Off Officer/Administrator group jump confirm -> validate
        (or even refuse -> validate) in one click, completely skipping the
        HR Manager. The check below is therefore unconditional and applies
        before any state-specific branching, not just to the validate1 ->
        validate transition.
        """
        if not self.env.su:
            for leave in self:
                if not leave._is_annual_leave_logic() and leave.validation_type == 'both':
                    leave._ksw_check_second_step_user()

        attendance_leaves = self.filtered('x_attendance_ids')
        non_attendance = self - attendance_leaves

        if non_attendance:
            super(HrLeave, non_attendance)._action_validate(check_state=check_state)

        for leave in attendance_leaves:
            if not leave._is_annual_leave_logic():
                # Now replicate the write to 'validate' but correctly
                current_employee = self.env.user.employee_id
                att_no_track = leave.with_context(tracking_disable=True)
                
                if leave.state == 'validate1':
                    att_no_track.write({
                        'state': 'validate',
                        'second_approver_id': current_employee.id,
                    })
                else:
                    att_no_track.write({
                        'state': 'validate',
                        'first_approver_id': current_employee.id,
                    })
                
                leave._validate_leave_request()
                if not self.env.context.get('leave_fast_create'):
                    leave.filtered(lambda h: h.validation_type != 'no_validation').activity_update()
            else:
                super(HrLeave, leave)._action_validate(check_state=check_state)

    def _ksw_second_step_users(self):
        """Who gives the HR step of a two-step leave: the configured HR
        Manager, also when they signed the manager step as the employee's
        direct manager (user decision, 27 Dec 2026, KSWCO 5458; it went to
        another HR approver before). Never the employee themselves."""
        self.ensure_one()
        return self.company_id.x_hr_leave_manager_id - self.employee_id.sudo().user_id

    def _ksw_signed_manager_step(self):
        """The vacation chain's HR step, same decision: the HR Manager may
        give it after signing as direct manager. Other HR approvers may not."""
        self.ensure_one()
        if self.env.user == self.company_id.sudo().x_hr_leave_manager_id:
            return False
        return super()._ksw_signed_manager_step()

    @api.model
    def _ksw_hr_step_domain(self, user):
        """Same decision for the Waiting for Me search."""
        return list(Domain(super()._ksw_hr_step_domain(user)) | Domain([
            ('x_annual_approval_state', '=', 'pending_hr'),
            ('company_id.x_hr_leave_manager_id', '=', user.id)]))

    def _ksw_waiting_users(self):
        """Name the HR Manager as a holder of the vacation chain's HR step,
        also when they signed the manager step."""
        users = super()._ksw_waiting_users()
        hr_manager = self.company_id.sudo().x_hr_leave_manager_id
        if (self.x_stage == 'hr' and self._uses_multi_step_chain(self)
                and hr_manager.has_group('KSW_annual_leave.group_annual_leave_hr')):
            users |= hr_manager - self.employee_id.sudo().user_id
        return users

    def _ksw_check_second_step_user(self):
        """Refuse anyone but the HR Manager, naming them."""
        self.ensure_one()
        if not self.company_id.x_hr_leave_manager_id:
            raise UserError(_("HR Leave Manager is not configured in settings."))
        approvers = self._ksw_second_step_users()
        user = self.env.user
        if user in approvers:
            return
        raise UserError(_("Only the HR Manager can give the final approval of this request: %s.") % (
            ', '.join(approvers.sudo().mapped('name')) or '-'))

    @api.depends_context('uid')
    @api.depends('first_approver_id', 'holiday_status_id')
    def _compute_can_validate(self):
        """Core offers Validate to every time off officer; on a two-step
        request it belongs to the HR Manager only."""
        super()._compute_can_validate()
        if self.env.su:
            return
        for leave in self:
            if leave.can_validate and leave.state == 'validate1' and leave._ksw_two_step():
                leave.can_validate = self.env.user in leave._ksw_second_step_users()

    def _get_responsible_for_approval(self):
        """Direct activities to the configured HR Manager for the second step."""
        if not self._is_annual_leave_logic():
            if self.validation_type == 'both' and (
                    self.state == 'validate1' or (self.state == 'confirm' and not self._ksw_step_runs('confirm'))):
                users = self._ksw_second_step_users()
                if users:
                    return users
        return super()._get_responsible_for_approval()

    # ==================================================================
    # Waiting for you (Dec 2026): the two-step leaves (sick, business trip,
    # excuses) were never on Home; the KSW chain's filter only knew the
    # multi-step states.
    # ==================================================================
    @api.depends_context('uid')
    @api.depends('x_annual_approval_state', 'state', 'employee_id', 'employee_id.leave_manager_id',
                 'employee_id.department_id.x_effective_gm_id',
                 'employee_id.department_id.x_effective_accountant_ids', 'first_approver_id')
    def _compute_is_pending_my_action(self):
        super()._compute_is_pending_my_action()
        user = self.env.user
        for leave in self:
            if leave._is_annual_leave_logic() or leave.validation_type != 'both' or not leave.id \
                    or leave.employee_id.sudo().user_id == user:
                continue
            if leave.state in ('confirm', 'validate1'):
                leave.x_is_pending_my_action = leave._ksw_two_step_pending(user)

    def _search_is_pending_my_action(self, operator, value):
        domain = super()._search_is_pending_my_action(operator, value)
        if operator in ('in', 'not in'):
            positive_wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive_wanted = (operator == '=') == bool(value)
        else:
            return domain
        uid = self.env.uid
        two_step = [('holiday_status_id.leave_validation_type', '=', 'both'), ('employee_id.user_id', '!=', uid),
                    ('state', 'in', ('confirm', 'validate1'))]
        # SQL narrows, the predicate decides (a unit may have switched a step off).
        candidates = self.sudo().search(two_step)
        user = self.env.user
        extra = Domain([('id', 'in', candidates.filtered(
            lambda l: l._ksw_two_step() and l._ksw_two_step_pending(user)).ids)])
        if positive_wanted:
            return Domain.OR([Domain(domain), extra])
        return Domain.AND([Domain(domain), ~extra])

    # ==================================================================
    # Deletion — the request may be withdrawn as long as the next
    # approver in the DM -> HR chain hasn't acted yet.
    # ==================================================================

    @api.ondelete(at_uninstall=False)
    def _unlink_if_correct_states(self):
        """Let whoever is waiting on the next step withdraw the request.

        - state == 'confirm' (DM hasn't approved yet): the creator of the
          request may delete it. This covers a supervisor/assistant who
          raised the leave on the employee's behalf, not just the employee
          themselves (Odoo core's own-leave rule only recognises
          employee_id.user_id == env.user).
        - state == 'validate1' (DM approved, HR hasn't yet): the DM may
          delete it, since they are the one who put it there and can
          equally decide to withdraw it instead of waiting on HR.

        Leaves that don't qualify (wrong state, wrong user, annual leaves —
        handled by KSW_annual_leave's own chain-aware override) fall
        through to super(), which still grants its own bypasses (Settings
        Administrator, Time Off Administrator, own-untouched-request, etc.)
        — never dropped, per the mixed-batch filter rule.
        """
        remaining = self.browse()
        for leave in self:
            if leave._is_annual_leave_logic() or leave.state not in ('confirm', 'validate1'):
                remaining += leave
                continue

            user = self.env.user
            manager_user = leave.employee_id.leave_manager_id or leave.employee_id.parent_id.user_id
            hr_manager = leave.company_id.x_hr_leave_manager_id

            if leave.state == 'confirm':
                allowed = user == leave.create_uid or (manager_user and user == manager_user)
            else:  # validate1
                allowed = (manager_user and user == manager_user) or (hr_manager and user == hr_manager)

            if not allowed:
                remaining += leave

        if remaining:
            return super(HrLeave, remaining)._unlink_if_correct_states()
        return None
