# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResUsers(models.Model):
    """Manager -> assistant delegation.

    A direct manager may nominate one or more assistants who PREPARE
    requests (time off of any type, loan requests) for that manager's
    direct reports. The manager keeps every approval step personally:
    nothing here grants approval authority anywhere in KSW.

    This is a deliberate **two-key** design. The link below is inert on
    its own -- `_ksw_assisted_manager_ids()` returns an empty list unless
    the assistant ALSO holds `group_manager_assistant`, which only an
    administrator can grant. Naming an assistant is therefore safe; the
    capability group is the real gate.

    Why the field lives on `res.users` rather than `hr.employee`: an
    `ir.rule` domain can only reference `user`, `company_id` and
    `company_ids`, and `Environment.user` is sudo'd (odoo/api.py). So
    `user.x_assisted_manager_ids.ids` resolves in Python at rule-compile
    time to a flat id list, producing a plain
    `('<path>.user_id', 'in', [4, 17])` term. That beats a dotted path
    into the m2m on three counts: no subquery, no comodel record-rule
    interaction, and an empty list degrades to "matches nothing" -- the
    correct fallback for a user nobody has delegated to.
    """
    _inherit = 'res.users'

    x_assistant_ids = fields.Many2many(
        'res.users',
        relation='ksw_manager_assistant_rel',
        column1='manager_id',
        column2='assistant_id',
        string='Assistants',
        domain=[('share', '=', False)],
        help="Users allowed to PREPARE time off and loan requests for this "
             "manager's direct reports. They can never approve any step. "
             "Has no effect unless the assistant also holds the "
             "'Manager Assistant' access right.",
    )

    # Same relation table with the columns swapped: a true inverse that
    # costs no extra storage.
    #
    # Writable on purpose. The link can be set from EITHER side, because an
    # administrator granting somebody the Manager Assistant right is looking
    # at the *assistant's* user form -- being forced to go find each
    # manager's record instead is how you end up with the right granted and
    # the delegation empty, which is silently inert. Nothing is widened by
    # this: writing res.users needs base.group_erp_manager either way, so
    # anyone who can set this could already have set x_assistant_ids on the
    # manager's record.
    x_assisted_manager_ids = fields.Many2many(
        'res.users',
        relation='ksw_manager_assistant_rel',
        column1='assistant_id',
        column2='manager_id',
        string='Managers I Assist',
        domain=[('share', '=', False)],
        help="Managers whose direct reports this user may prepare time off "
             "and loan requests for. Has no effect unless this user also "
             "holds the 'Manager Assistant' access right.",
    )

    x_has_manager_assistant_right = fields.Boolean(
        string='Has Manager Assistant Right',
        compute='_compute_x_manager_delegation_summary',
        help="Technical: drives the delegation banners on the user form.",
    )

    x_effective_managers_display = fields.Char(
        string='Currently Assists',
        compute='_compute_x_manager_delegation_summary',
        help="The managers whose teams this user can actually prepare "
             "requests for right now, automatic and explicit combined.",
    )

    @api.depends('group_ids', 'x_assisted_manager_ids',
                 'employee_ids.parent_id.user_id',
                 'employee_ids.leave_manager_id')
    def _compute_x_manager_delegation_summary(self):
        for user in self:
            has_right = user.has_group(
                'KSW_base_security.group_manager_assistant')
            user.x_has_manager_assistant_right = has_right
            if not has_right:
                user.x_effective_managers_display = False
                continue
            managers = self.browse(user._ksw_assisted_manager_ids())
            user.x_effective_managers_display = ', '.join(
                managers.mapped('name')) or False

    def _ksw_headed_department_ids(self):
        """Departments this user heads (hr.department.manager_id), with their
        sub-departments."""
        self.ensure_one()
        employees = self.sudo().employee_ids
        if not employees:
            return []
        Department = self.env['hr.department'].sudo().with_context(active_test=False)
        heads = Department.search([('manager_id', 'in', employees.ids)])
        return Department.search([('id', 'child_of', heads.ids)]).ids if heads else []

    def _ksw_assisted_department_ids(self):
        """The one scope of a Manager Assistant in every app (Dec 2026, user's
        decision): the departments the managers he assists head, with their
        sub-departments. Empty without the role (_ksw_assisted_manager_ids).
        Read by record rules (`user._ksw_assisted_department_ids()`) and by
        ksw.assistant.review.mixin, which finds the confirming manager by the
        same reach, so scope and confirmer never disagree."""
        self.ensure_one()
        ids = set()
        for manager in self.sudo().browse(self._ksw_assisted_manager_ids()):
            ids |= set(manager._ksw_headed_department_ids())
        return sorted(ids)

    def _ksw_gm_escalation_employee_ids(self):
        """Ids of the employees whose GM step this user decides because they
        are General Managers themselves: the Group Head and whoever signs for
        him decide a unit GM's own requests (Dec 2026). Record rules call it
        (`user._ksw_gm_escalation_employee_ids()`), as with the assistants."""
        self.ensure_one()
        company = self.sudo().company_id
        heads = (company.x_group_head_id | company.x_group_head_acting_ids)
        if self not in heads.sudo().user_id:
            return []
        Dept = self.env['hr.department'].sudo()
        gms = (Dept.search([('x_gm_id', '!=', False)]).mapped('x_gm_id') | company.x_default_gm_id
               | self.env['ksw.business.unit'].sudo().search([]).mapped('gm_id'))
        return [e.id for e in gms if e.sudo().user_id != self]

    # Roles whose work is company-wide by design. hr.group_hr_user alone is
    # not enough: the Time Off GM / accountant and Workshop Manager tiers imply
    # it (through hr_holidays.group_hr_holidays_user and KSW_fleet's vehicle
    # confirm), so "all employees" for hr_user made a unit GM see the whole
    # company (KSWCO, Dec 2026: T. Shakhs, 468 of 468 employees).
    KSW_COMPANY_WIDE_HR = (
        'hr.group_hr_manager', 'base.group_system',
        'KSW_annual_leave.group_annual_leave_hr', 'KSW_annual_leave.group_leave_officer',
        'om_hr_payroll.group_hr_payroll_user', 'KSW_payroll.group_hr_payroll_reviewer',
        'KSW_documents.group_document_officer', 'KSW_vehicle_custody.group_custody_hr',
        'KSW_employee_transfer.group_transfer_hr', 'hr_attendance.group_hr_attendance_manager',
    )

    def _ksw_company_wide_hr(self):
        """Does this user hold an HR role that covers every employee?

        Either a company-wide role (KSW_COMPANY_WIDE_HR), or "Employees /
        Officer" granted on purpose, i.e. directly rather than implied by a
        scoped tier. Used in record rules: ``[(1, '=', 1)] if
        user._ksw_company_wide_hr() else [(0, '=', 1)]``.
        """
        self.ensure_one()
        user = self.sudo()
        if user._is_superuser():
            return True
        if self.env.ref('hr.group_hr_user') in user.group_ids:
            return True
        return any(user.has_group(x) for x in self.KSW_COMPANY_WIDE_HR
                   if self.env.ref(x, raise_if_not_found=False))

    # Reads every employee, changes none: the Payroll Reviewer.
    KSW_COMPANY_WIDE_READ_ONLY = ('KSW_payroll.group_hr_payroll_reviewer',)

    def _ksw_company_wide_hr_edit(self):
        """May this user change any employee? The read-only roles of
        KSW_COMPANY_WIDE_HR do not count: a Payroll Reviewer who also holds
        Employees / Officer by implication (a Time Off accountant, a GM) could
        edit and create every employee (Dec 2026)."""
        self.ensure_one()
        user = self.sudo()
        if user._is_superuser() or self.env.ref('hr.group_hr_user') in user.group_ids:
            return True
        return any(user.has_group(x) for x in self.KSW_COMPANY_WIDE_HR
                   if x not in self.KSW_COMPANY_WIDE_READ_ONLY and self.env.ref(x, raise_if_not_found=False))

    # Core "Employees / Officer" rules that grant every employee's record, rewritten so
    # they cover everyone only for a company-wide HR role; anyone else holding the group
    # by implication keeps their own records (Dec 2026: 15 supervisors could edit other
    # employees' skills and resumes). Odoo's base.group_user read rules (skills and
    # resumes readable by colleagues) are left as they are.
    KSW_SCOPED_CORE_RULES = (
        'hr_skills.hr_resume_rule_employee_hr_user', 'hr_skills.hr_skill_rule_hr_user',
        'hr_skills.hr_employee_skill_report_hr_user', 'hr_skills.hr_employee_skill_history_report_hr_user',
        'hr_homeworking.homeworking_admin_rule',
    )

    @api.model
    def _ksw_scope_core_hr_rules(self):
        """Called from security/scope_rules.xml on every update of this module."""
        domain = "[(1, '=', 1)] if user._ksw_company_wide_hr() else [('employee_id.user_id', '=', user.id)]"
        for xmlid in self.KSW_SCOPED_CORE_RULES:
            rule = self.env.ref(xmlid, raise_if_not_found=False)
            if rule and rule.domain_force != domain:
                rule.sudo().write({'domain_force': domain})
        return True

    def _ksw_assisted_manager_ids(self):
        """Ids of the managers this user may prepare requests for.

        Two sources, unioned:

          1. **Automatic** -- this user's OWN manager (`parent_id.user_id`
             and `leave_manager_id` on their employee record). An assistant
             almost always reports to the manager they assist, so granting
             the access right is enough for the common case; nobody has to
             remember a second setup step that gives no feedback when it is
             missed.
          2. **Explicit** -- `x_assisted_manager_ids`, for an assistant who
             also supports a manager they do NOT report to (a shared
             secretary, a cross-department PA).

        Empty unless the capability group is held. This helper is the single
        source of truth: every Python guard in KSW_annual_leave and
        KSW_deduction calls it, AND the ir.rule domains call it too
        (`user._ksw_assisted_manager_ids()` -- verified to pass safe_eval),
        so the two can never disagree about scope.
        """
        self.ensure_one()
        if not self.has_group('KSW_base_security.group_manager_assistant'):
            return []
        user_sudo = self.sudo()
        manager_ids = set(user_sudo.x_assisted_manager_ids.ids)
        for employee in user_sudo.employee_ids:
            if employee.parent_id.user_id:
                manager_ids.add(employee.parent_id.user_id.id)
            if employee.leave_manager_id:
                manager_ids.add(employee.leave_manager_id.id)
        # Never yourself: an assistant who is also a manager must not gain
        # their own team through this route -- that is the Supervisor tier's
        # job, and it would silently widen scope on every self-managed record.
        manager_ids.discard(self.id)
        return sorted(manager_ids)

    def _ksw_gm_department_ids(self):
        """Ids of the departments this user is the effective GM of.

        The counterpart of `_ksw_assisted_manager_ids` for the other KSW
        delegation axis. Record-rule domains read the stored path
        (`department_id.x_effective_gm_id.user_id`) directly and do NOT go
        through here -- one SQL join beats a Python-computed id list that
        grows with the department count. This helper exists for the Python
        guards and for the error messages that have to name what the user
        CAN reach.

        sudo() because a GM has no `hr.department` model access of his own;
        reading who he is responsible for is an identity question, not a
        scope one.
        """
        self.ensure_one()
        if not self.id:
            return []
        return self.env['hr.department'].sudo().with_context(
            active_test=False,
        ).search([('x_effective_gm_id.user_id', '=', self.id)]).ids

    def _ksw_signs_for_ids(self):
        """Ids of the users whose decisions this user may sign: himself, and the
        General Managers he is named to sign for (on a unit or a department).

        For documents that carry one GM by name (a commission month, a client
        multiplier change, a helpdesk approval): ask `gm_id in user._ksw_signs_for_ids()`,
        never `gm_id == user`, or whoever signs for the GM is locked out
        (audit H15, Dec 2026). Record rules call it too."""
        self.ensure_one()
        ids = {self.id}
        people = self.sudo().employee_ids
        if people:
            units = self.env['ksw.business.unit'].sudo().search([('gm_acting_ids', 'in', people.ids)])
            departments = self.env['hr.department'].sudo().search([('x_gm_acting_ids', 'in', people.ids)])
            ids.update((units.gm_id | departments.x_gm_id).user_id.ids)
        return sorted(ids)

    def _ksw_accountant_department_ids(self):
        """Ids of the departments this user may clear the accounting step of.

        The accounting mirror of `_ksw_gm_department_ids`, and sudo'd for
        the same reason: an accounting approver has no `hr.department`
        model access of his own, and reading who he is responsible for is
        an identity question rather than a scope one.
        """
        self.ensure_one()
        if not self.id:
            return []
        return self.env['hr.department'].sudo().with_context(
            active_test=False,
        ).search([('x_effective_accountant_ids.user_id', '=', self.id)]).ids

    # Both sides listed: the link is writable from either, and a constrains
    # only fires for the field actually present in vals.
    @api.constrains('x_assistant_ids', 'x_assisted_manager_ids')
    def _check_no_self_delegation(self):
        for user in self:
            if user in user.x_assistant_ids or user in user.x_assisted_manager_ids:
                raise ValidationError(
                    _("A user cannot be their own assistant."))
